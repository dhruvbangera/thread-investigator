import { useEffect, useState } from "preact/hooks";
import { Fields } from "./architecture";
import { MODE, count, ms, usd } from "./format";
import { toView } from "./hooks";
import { depth, describe, slowest } from "./steps";
import type { CloudWatch, Trace } from "./types";

export function CloudWatchStatus(props: { state: CloudWatch; noun: string; onRefresh: () => void }) {
  const { state, matched, expected } = props.state;
  if (state === "not_applicable") return null;
  const text = {
    confirmed: `CloudWatch holds all ${expected} ${props.noun}.`,
    pending: `CloudWatch holds ${matched} of ${expected} ${props.noun} so far. Delivery can take a minute.`,
    unavailable: `CloudWatch couldn’t be read, so these ${props.noun} come from the runtime’s own report.`,
  }[state];
  return (
    <p class={`cloudwatch ${state}`} role="status">
      <span>{text}</span>
      {state !== "confirmed" && (
        <button type="button" class="link" onClick={props.onRefresh}>
          Check again
        </button>
      )}
    </p>
  );
}

export function Observability(props: { trace: Trace; spanId: string | null; onRefresh: () => void }) {
  const { trace } = props;
  const { spans, usage } = trace;
  const [open, setOpen] = useState<string | null>(props.spanId);
  useEffect(() => {
    setOpen(props.spanId);
    if (props.spanId) {
      document.getElementById(`span-${props.spanId}`)?.scrollIntoView({ block: "center" });
    }
  }, [props.spanId]);

  const root = spans.find((s) => s.name === "workspace.request");
  const longest = slowest(spans);
  if (!root) {
    return (
      <>
        <div class="view-head">
          <h1>Request trace</h1>
        </div>
        <p>This run recorded no spans, so there is nothing to time.</p>
      </>
    );
  }
  const total = root.duration_us;
  const errors = spans.filter((s) => s.outcome === "error" && s.name !== "workspace.request").length;
  const cached = (usage?.cache_read_tokens ?? 0) + (usage?.cache_write_tokens ?? 0);
  const tokens =
    usage?.input_tokens == null || usage.output_tokens == null
      ? null
      : usage.input_tokens + usage.output_tokens + cached;
  return (
    <>
      <div class="view-head">
        <h1>Request trace</h1>
        {longest && (
          <p>
            The slowest step was <b>{describe(longest).service}</b> (“{describe(longest).action}”). It took{" "}
            {ms(longest.duration_us)}, {Math.round((100 * longest.duration_us) / total)}% of the total.
          </p>
        )}
      </div>
      <dl class="metrics">
        <div>
          <dt>Total time</dt>
          <dd>{ms(total)}</dd>
        </div>
        <div>
          <dt>Model calls</dt>
          <dd>{count(usage?.model_calls)}</dd>
        </div>
        <div>
          <dt>Tokens</dt>
          <dd>{count(tokens)}</dd>
        </div>
        <div>
          <dt>Inference cost, estimated</dt>
          <dd>{usd(trace.estimated_cost_usd)}</dd>
        </div>
        <div>
          <dt>Retries</dt>
          <dd>{count(usage?.retries)}</dd>
        </div>
        <div>
          <dt>Errors</dt>
          <dd>{count(errors)}</dd>
        </div>
      </dl>
      <CloudWatchStatus state={trace.cloudwatch} noun="runtime spans" onRefresh={props.onRefresh} />

      <section class="panel" aria-labelledby="spans-title">
        <div class="row">
          <h2 id="spans-title">Spans</h2>
          <small>Select a span for its recorded fields</small>
        </div>
        <div class="axis" aria-hidden="true">
          <span>0</span>
          <span>{ms(total / 2)}</span>
          <span>{ms(total)}</span>
        </div>
        <ol class="waterfall">
          {spans.map((s) => {
            const step = describe(s);
            const left = Math.max(0, Math.min(100, (100 * (s.start_us - root.start_us)) / total));
            const width = Math.min(100 - left, (100 * s.duration_us) / total);
            const expanded = open === s.span_id;
            return (
              <li key={s.span_id} id={`span-${s.span_id}`} class={expanded ? "open" : ""}>
                <button
                  type="button"
                  aria-expanded={expanded}
                  onClick={() => setOpen(expanded ? null : s.span_id)}
                >
                  <span class="span-name" style={{ "--depth": depth(s, spans) }}>
                    <b>{step.service}</b>
                    <small>{step.action}</small>
                  </span>
                  <span class="track" aria-hidden="true">
                    <span
                      class={`bar ${s === longest ? "longest" : ""}`}
                      data-outcome={s.outcome}
                      data-service={s.service}
                      style={{ left: `${left}%`, width: `${width}%` }}
                    />
                  </span>
                  <span class="span-time">
                    {ms(s.duration_us)}
                    {s.outcome !== "ok" && (
                      <span class="tag bad">{s.outcome === "denied" ? "Denied" : "Failed"}</span>
                    )}
                  </span>
                </button>
                {expanded && (
                  <div class="span-detail">
                    <dl class="fields">
                      <div>
                        <dt>Span</dt>
                        <dd>
                          <code>{s.name}</code> <code>{s.span_id}</code>
                        </dd>
                      </div>
                      <div>
                        <dt>Started</dt>
                        <dd>{ms(s.start_us - root.start_us)} after the request</dd>
                      </div>
                    </dl>
                    <Fields attributes={s.attributes} />
                    <a href={toView(trace.request_id, "architecture", s.span_id)}>Show it in the journey</a>
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      </section>

      <details class="panel">
        <summary>How these numbers are calculated</summary>
        <p>
          Total time runs from accepting the request to storing the answer. Spans nest and can overlap, so they
          don’t add up to it.
        </p>
        <p>
          Cost uses {count(usage?.input_tokens)} input and {count(usage?.output_tokens)} output tokens at $
          {trace.rates.input.toFixed(2)} and ${trace.rates.output.toFixed(2)} per million, the US Ergo rates on{" "}
          {trace.rates.as_of}. The {count(cached)} cached input tokens are priced separately. Runtime, logs and storage aren’t included.
        </p>
        <p>
          Trace <code>{trace.trace_id}</code>. Spans never record prompts, messages, names or tokens used to sign in.
        </p>
        {trace.clock_shift_us !== 0 && (
          <p>
            The runtime’s clock differed from this machine’s, so its spans were moved by {ms(Math.abs(trace.clock_shift_us))} to
            line up. Durations are unchanged.
          </p>
        )}
      </details>
      <p class="follow">
        <a href={toView(trace.request_id)}>Return to the answer</a>
        <a href={toView(trace.request_id, "governance")}>Review access decisions</a>
      </p>
      <p class="muted note">{MODE[trace.mode].note}</p>
    </>
  );
}
