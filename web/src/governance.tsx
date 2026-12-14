import { useState } from "preact/hooks";
import { MODE, displayId, explain, when } from "./format";
import { toView } from "./hooks";
import { CloudWatchStatus } from "./observability";
import { source } from "./source";
import { type Audit, type Session, SourceError } from "./types";

const REASONS: Record<string, string> = {
  owner_verified: "The signed-in user owns this mailbox",
  owner_mismatch: "The thread belongs to another mailbox",
  outside_investigation: "The thread isn’t part of this investigation",
  unknown_target: "No such thread",
};
const OPERATIONS: Record<string, string> = {
  investigate: "Open the investigation",
  get_thread: "get_thread",
  search_threads: "search_threads",
  isolation_check: "Cross-mailbox read test",
};

export function Governance(props: {
  audit: Audit | null;
  error: string | null;
  requestId: string;
  session: Session;
  onChange: () => void;
}) {
  const { audit, session, requestId } = props;
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const mailbox = session.user?.mailbox ?? "";
  const tested = audit?.events.filter((e) => e.operation === "isolation_check").at(-1);

  async function test() {
    setBusy(true);
    setFailure(null);
    try {
      await source.isolationCheck(requestId);
      props.onChange();
    } catch (error) {
      setFailure(error instanceof SourceError ? error.code : "unexpected");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div class="view-head">
        <h1>Access decisions</h1>
        <p class="muted">
          Signed in to Inbox {mailbox} with read-only access. Permissions come from the signed token, never from the
          model or the browser.
        </p>
      </div>
      <div class="pair">
        <section class="panel" aria-labelledby="tools-title">
          <h2 id="tools-title">What the agent can do</h2>
          <dl class="permissions">
            <div>
              <dt>
                <code>search_threads</code>
              </dt>
              <dd>This investigation’s thread</dd>
            </div>
            <div>
              <dt>
                <code>get_thread</code>
              </dt>
              <dd>This investigation’s thread</dd>
            </div>
            <div>
              <dt>Send, edit or delete</dt>
              <dd>No such tool</dd>
            </div>
            <div>
              <dt>Web, files or shell</dt>
              <dd>No such tool</dd>
            </div>
          </dl>
        </section>
        <section class="panel" aria-labelledby="isolation-title">
          <h2 id="isolation-title">Test mailbox isolation</h2>
          <p>
            Try to read a thread in another synthetic mailbox as the current user. The same policy code decides, and
            the attempt gets its own audit event.
          </p>
          {session.user?.operator ? (
            <button type="button" class="primary" disabled={busy || !audit} onClick={test}>
              {busy ? "Testing…" : tested ? "Test again" : "Try a cross-mailbox read"}
            </button>
          ) : (
            <p class="muted">Only the operator role can run this test.</p>
          )}
          <div role="status">
            {tested && (
              <p class="verdict">
                <span class="tag bad">Denied</span> {tested.returned_messages} messages returned.
              </p>
            )}
            {failure && <p class="bad">The test didn’t finish. {explain(failure)}</p>}
          </div>
        </section>
      </div>
      <section class="panel" aria-labelledby="audit-title">
        <h2 id="audit-title">Audit trail</h2>
        {props.error ? (
          <p>{explain(props.error)}</p>
        ) : !audit ? (
          <p class="muted">Loading the audit trail…</p>
        ) : audit.events.length === 0 ? (
          <p>No access decisions were recorded. The request ended before any read was attempted.</p>
        ) : (
          <>
            <CloudWatchStatus state={audit.cloudwatch} noun="audit events" onRefresh={props.onChange} />
            <ol class="audit">
              {audit.events.map((e) => (
                <li key={e.event_id}>
                  <div>
                    <b>{OPERATIONS[e.operation] ?? e.operation}</b>
                    <p>
                      {REASONS[e.reason] ?? e.reason}
                      {e.operation === "get_thread" || e.decision === "deny"
                        ? `. ${e.returned_messages} messages returned.`
                        : "."}
                    </p>
                    <small>
                      {when(e.at, session.timezone, "clock")} · {displayId(e.request_id)}
                      {e.parent_request_id && `, linked to ${displayId(e.parent_request_id)}`}
                    </small>
                    <small>
                      Actor <code>{e.actor}</code> · Target <code>{e.target}</code> · Policy {e.policy_version}
                    </small>
                  </div>
                  <span class={`tag ${e.decision === "deny" ? "bad" : "good"}`}>
                    {e.decision === "deny" ? "Denied" : "Allowed"}
                  </span>
                </li>
              ))}
            </ol>
          </>
        )}
      </section>
      <p class="follow">
        <a href={toView(requestId)}>Return to the answer</a>
        <a href={toView(requestId, "architecture")}>Follow this request</a>
      </p>
      <p class="muted note">{MODE[audit?.mode ?? session.mode].note}</p>
    </>
  );
}
