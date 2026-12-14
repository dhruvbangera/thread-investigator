import { useEffect, useRef, useState } from "preact/hooks";
import { STATUS, dueDate, explain, firstName, headline, initials, listTime, when } from "./format";
import { toThread, toView } from "./hooks";
import type { Header, Investigation, Session, Thread } from "./types";
import { isPending } from "./types";

export function Inbox(props: {
  threads: Header[];
  selected: string | null;
  query: string;
  onQuery: (value: string) => void;
  session: Session;
}) {
  const wanted = props.query.trim().toLowerCase();
  const shown = props.threads.filter((t) =>
    `${t.participant} ${t.subject}`.toLowerCase().includes(wanted),
  );
  return (
    <aside class="inbox" aria-label="Inbox">
      <div class="inbox-head">
        <h2>Inbox</h2>
        <small>
          {props.threads.length} {props.threads.length === 1 ? "thread" : "threads"}
        </small>
        <input
          type="search"
          aria-label="Search threads"
          placeholder="Search by name or subject"
          value={props.query}
          onInput={(e) => props.onQuery(e.currentTarget.value)}
        />
      </div>
      <ul>
        {shown.map((t) => (
          <li key={t.thread_id}>
            <a
              href={toThread(t.thread_id)}
              class="thread"
              aria-current={t.thread_id === props.selected ? "true" : undefined}
            >
              <span class="avatar" data-tint={t.participant.length % 4} aria-hidden="true">
                {initials(t.participant)}
              </span>
              <span class="thread-text">
                <b>{t.participant}</b>
                <small>{listTime(t.last_message_at, props.session.as_of, props.session.timezone)}</small>
                <span>{t.subject}</span>
              </span>
            </a>
          </li>
        ))}
      </ul>
      {shown.length === 0 && (
        <p class="empty" role="status">
          No threads match “{props.query}”.
        </p>
      )}
    </aside>
  );
}

function Result(props: { item: Investigation; person: string; onCite: (id: string) => void; messages: string[] }) {
  const { item, person } = props;
  if (isPending(item.status)) {
    return (
      <section class="answer" aria-live="polite">
        <p class="eyebrow">{STATUS[item.status]}</p>
        <p class="question">{item.question}</p>
        <div class="progress" role="progressbar" aria-label="Investigation running" />
        <p class="muted">The answer appears here once its citations have been checked.</p>
      </section>
    );
  }
  if (!item.answer) {
    return (
      <section class="answer" role="alert">
        <p class={`eyebrow ${item.status === "denied" || item.status === "failed" ? "bad" : "warn"}`}>
          {STATUS[item.status]}
        </p>
        <p class="question">{item.question}</p>
        <h1>No answer for this run</h1>
        <p>{explain(item.error_code)}</p>
        {item.status === "unknown_outcome" && (
          <p class="muted">It won’t be sent again automatically. Running it again starts a new, separately billed request.</p>
        )}
      </section>
    );
  }
  const { answer } = item;
  return (
    <section class="answer" aria-live="polite">
      <p class="eyebrow">Answer</p>
      <p class="question">{item.question}</p>
      <h1>{headline(answer, person)}</h1>
      <p class="reason">{answer.reason}</p>
      <dl class="facts">
        <div>
          <dt>Owner</dt>
          <dd>{answer.owner === "me" ? "You" : answer.owner ? person : answer.state === "unclear" ? "Not established" : "Nobody"}</dd>
        </div>
        <div>
          <dt>Due</dt>
          <dd>
            {answer.due_date
              ? dueDate(answer.due_date, "short")
              : answer.state === "resolved"
                ? "Nothing due"
                : "Not stated"}
          </dd>
        </div>
        <div>
          <dt>Evidence</dt>
          <dd class="cites">
            {answer.evidence_ids.map((id) => (
              <button type="button" class="cite" data-cite={id} onClick={() => props.onCite(id)}>
                Message {props.messages.indexOf(id) + 1}
              </button>
            ))}
          </dd>
        </div>
      </dl>
    </section>
  );
}

export function Detail(props: {
  thread: Thread;
  item: Investigation | null;
  session: Session;
  freeText: boolean;
  error: string | null;
  busy: boolean;
  onRun: (question: string) => void;
}) {
  const { thread, item, session } = props;
  const person = firstName(thread.participant);
  const [question, setQuestion] = useState(item?.question ?? thread.questions[0] ?? "");
  const [all, setAll] = useState(false);
  const [cited, setCited] = useState<string | null>(null);
  const list = useRef<HTMLOListElement>(null);

  useEffect(() => {
    setCited(null);
    setAll(false);
    setQuestion(item?.question ?? thread.questions[0] ?? "");
  }, [thread.thread_id, item?.request_id]);

  const evidence = item?.answer?.evidence_ids ?? [];
  const onlyEvidence = evidence.length > 0 && !all;
  const shown = thread.messages.filter((m) => !onlyEvidence || evidence.includes(m.id));

  useEffect(() => {
    if (!cited) return;
    const target = list.current?.querySelector<HTMLElement>(`[data-message="${cited}"]`);
    target?.scrollIntoView({ block: "center" });
    target?.focus({ preventScroll: true });
  }, [cited]);

  const back = () => {
    const opener = document.querySelector<HTMLElement>(`[data-cite="${cited}"]`);
    setCited(null);
    opener?.focus();
  };

  const pending = props.busy || (item !== null && isPending(item.status));
  return (
    <article class="detail" onKeyDown={(e) => e.key === "Escape" && cited && back()}>
      <a class="back" href="#/">
        ← Inbox
      </a>
      <header class="subject">
        <h2>{thread.subject}</h2>
        <small>
          {thread.participant} · {thread.message_count} {thread.message_count === 1 ? "message" : "messages"}
        </small>
      </header>

      <form
        class="ask"
        onSubmit={(e) => {
          e.preventDefault();
          props.onRun(question);
        }}
      >
        <fieldset disabled={pending}>
          <legend class="sr">Ask about this thread</legend>
          <div class="presets">
            {thread.questions.map((q) => (
              <label>
                <input type="radio" name="question" checked={question === q} onChange={() => setQuestion(q)} />
                <span>{q}</span>
              </label>
            ))}
          </div>
          {props.freeText && (
            <input
              type="text"
              aria-label="Your question"
              minLength={3}
              maxLength={300}
              required
              value={question}
              onInput={(e) => setQuestion(e.currentTarget.value)}
            />
          )}
          <button type="submit" class="primary">
            {pending ? "Running…" : "Run investigation"}
          </button>
        </fieldset>
        {props.error && (
          <p class="bad" role="alert">
            {explain(props.error)}
          </p>
        )}
        {!props.freeText && (
          <small class="muted">This demo plays saved runs, so it offers set questions and calls no model.</small>
        )}
      </form>

      {item ? (
        <Result
          item={item}
          person={person}
          messages={thread.messages.map((m) => m.id)}
          onCite={(id) => setCited(id)}
        />
      ) : (
        <section class="answer">
          <p class="eyebrow">Ready</p>
          <h1>What does this thread need from you?</h1>
          <p class="muted">Choose a question, then run the investigation. The agent can read only this thread.</p>
        </section>
      )}

      {item && !isPending(item.status) && (
        <p class="follow">
          <a href={toView(item.request_id, "architecture")}>Follow this request</a>
          <a href={toView(item.request_id, "observability")}>Inspect its trace</a>
        </p>
      )}

      <section aria-labelledby="messages-title">
        <div class="row">
          <h2 id="messages-title">{onlyEvidence ? "Supporting messages" : "Full thread"}</h2>
          {evidence.length > 0 && evidence.length < thread.messages.length && (
            <button type="button" class="link" onClick={() => setAll(!all)}>
              {all ? "Show evidence only" : `Show all ${thread.messages.length} messages`}
            </button>
          )}
        </div>
        <ol class="messages" ref={list}>
          {shown.map((m) => (
            <li
              key={m.id}
              data-message={m.id}
              tabIndex={-1}
              class={cited === m.id ? "message cited" : "message"}
            >
              <span class="avatar" data-tint={m.sender.length % 4} aria-hidden="true">
                {initials(m.sender)}
              </span>
              <div>
                <p class="message-head">
                  <b>{m.sender}</b>
                  <small>
                    Message {thread.messages.indexOf(m) + 1} · {when(m.sent_at, session.timezone)}
                  </small>
                </p>
                <p>{m.text}</p>
                {cited === m.id && (
                  <button type="button" class="link" onClick={back}>
                    Back to the answer
                  </button>
                )}
              </div>
            </li>
          ))}
        </ol>
      </section>

    </article>
  );
}
