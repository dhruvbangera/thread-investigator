import { useEffect, useRef, useState } from "preact/hooks";
import diagram from "../../docs/architecture.svg";
import { MODE, headline, ms } from "./format";
import { toView, useMedia } from "./hooks";
import { FIELDS, describe, slowest } from "./steps";
import type { Investigation, Span, Trace } from "./types";

const STEP_MS = 900;
const OUTCOME = { ok: "", denied: "Denied", error: "Failed" };

export function Fields({ attributes }: { attributes: Record<string, number | boolean | string> }) {
  const entries = Object.entries(attributes).filter(([k, v]) => FIELDS[k] && v !== "");
  if (entries.length === 0) return <p class="muted">This span recorded no extra fields.</p>;
  return (
    <dl class="fields">
      {entries.map(([key, value]) => (
        <div key={key}>
          <dt>{FIELDS[key]}</dt>
          <dd>{typeof value === "boolean" ? (value ? "Yes" : "No") : typeof value === "number" ? value.toLocaleString("en-US") : value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Architecture(props: {
  trace: Trace;
  item: Investigation;
  person: string;
  spanId: string | null;
  autoplay: boolean;
  onPlayed: () => void;
}) {
  const { trace, item } = props;
  const spans = trace.spans;
  const last = spans.length - 1;
  const reduced = useMedia("(prefers-reduced-motion: reduce)");
  const narrow = useMedia("(max-width: 800px)");
  const medium = useMedia("(max-width: 1180px)");
  const columns = narrow ? 1 : medium ? 3 : 4;
  const linked = spans.findIndex((s) => s.span_id === props.spanId);
  const [index, setIndex] = useState(linked >= 0 ? linked : last);
  const [playing, setPlaying] = useState(false);
  const map = useRef<HTMLOListElement>(null);

  useEffect(() => {
    if (linked >= 0) setIndex(linked);
  }, [linked]);

  useEffect(() => {
    if (!props.autoplay) return;
    props.onPlayed();
    if (reduced) return;
    setIndex(0);
    setPlaying(true);
  }, [props.autoplay]);

  useEffect(() => {
    if (!playing) return;
    if (index >= last) {
      setPlaying(false);
      return;
    }
    const timer = setTimeout(() => setIndex(index + 1), STEP_MS);
    return () => clearTimeout(timer);
  }, [playing, index, last]);

  useEffect(() => {
    if (playing && narrow) {
      map.current?.children[index]?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }, [index, playing, narrow]);

  const span = spans[index];
  const root = spans[0];
  if (!span || !root) return null;
  const step = describe(span);
  const choose = (i: number) => {
    setPlaying(false);
    setIndex(Math.max(0, Math.min(last, i)));
  };
  const longest = slowest(spans);
  const enclosing = new Set(spans.map((s) => s.parent_id));
  const time = (s: Span) => `${ms(s.duration_us)}${enclosing.has(s.span_id) ? " overall" : ""}`;

  const inspector = (
    <section class="inspector" aria-live={playing ? "off" : "polite"} aria-label="Selected step">
      <p class="eyebrow">
        Step {index + 1} of {spans.length}
      </p>
      <h2>{step.service}</h2>
      <p class="inspector-action">
        {step.action}
        {span.outcome !== "ok" && <span class="tag bad">{OUTCOME[span.outcome]}</span>}
      </p>
      <p>{step.what}</p>
      {index === last && item.answer && (
        <p class="inspector-answer">{headline(item.answer, props.person)}</p>
      )}
      <dl class="fields">
        <div>
          <dt>Started by</dt>
          <dd>{step.trigger}</dd>
        </div>
        <div>
          <dt>Code</dt>
          <dd>
            <code>{step.code}</code>
          </dd>
        </div>
        <div>
          <dt>AWS service</dt>
          <dd>{step.aws}</dd>
        </div>
        <div>
          <dt>Duration</dt>
          <dd>
            {time(span)}
            {span === longest && " · slowest step"}
          </dd>
        </div>
      </dl>
      <h3>Recorded fields</h3>
      <Fields attributes={span.attributes} />
      <a href={toView(trace.request_id, "observability", span.span_id)}>Find it in the trace</a>
    </section>
  );

  return (
    <>
      <div class="view-head">
        <h1>Request journey</h1>
        <p class="muted">
          Every step this request took, in order. Playback runs at a fixed pace and makes no new calls.
        </p>
      </div>
      <div class="player" role="group" aria-label="Playback">
        <button
          type="button"
          class="primary"
          onClick={() => {
            if (playing) return setPlaying(false);
            if (index >= last) setIndex(0);
            setPlaying(true);
          }}
        >
          {playing ? "Pause" : index >= last ? "Replay" : "Play"}
        </button>
        <button type="button" class="square" aria-label="Previous step" disabled={index === 0} onClick={() => choose(index - 1)}>
          ←
        </button>
        <button type="button" class="square" aria-label="Next step" disabled={index === last} onClick={() => choose(index + 1)}>
          →
        </button>
        <input
          type="range"
          min={0}
          max={last}
          value={index}
          aria-label="Step"
          aria-valuetext={`Step ${index + 1}, ${step.service}, ${step.action}`}
          onInput={(e) => choose(Number(e.currentTarget.value))}
        />
        <output>{ms(span.start_us - root.start_us)} in</output>
      </div>
      <div class="journey">
        <ol class="map" ref={map} style={{ "--columns": columns }}>
          {spans.map((s, i) => {
            const row = Math.floor(i / columns);
            const offset = i % columns;
            const reverse = row % 2 === 1;
            const turn = offset === columns - 1;
            const direction = i === last ? "end" : turn ? "down" : reverse ? "left" : "right";
            const label = describe(s);
            const state = i === index ? "active" : i > index && !reduced ? "future" : "done";
            return (
              <li
                key={s.span_id}
                data-direction={direction}
                data-state={state}
                style={{ gridRow: row + 1, gridColumn: reverse ? columns - offset : offset + 1 }}
              >
                <button type="button" aria-current={i === index ? "step" : undefined} onClick={() => choose(i)}>
                  <small>
                    {i + 1} · {time(s)}
                  </small>
                  <b>{label.service}</b>
                  <span>{label.action}</span>
                  {s.outcome !== "ok" && <span class="tag bad">{OUTCOME[s.outcome]}</span>}
                </button>
                {narrow && i === index && inspector}
              </li>
            );
          })}
        </ol>
        {!narrow && inspector}
      </div>
      <p class="follow">
        <a href={toView(trace.request_id)}>Return to the answer</a>
        <a href={toView(trace.request_id, "governance")}>Review access decisions</a>
        <a href={diagram} target="_blank" rel="noreferrer">
          Open the full AWS diagram
        </a>
      </p>
      <p class="muted note">{MODE[trace.mode].note}</p>
    </>
  );
}
