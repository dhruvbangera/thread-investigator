import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { Architecture } from "./architecture";
import { MODE, STATUS, displayId, explain, firstName } from "./format";
import { Governance } from "./governance";
import { VIEWS, type View, toThread, toView, useLoad, useMedia, useRoute } from "./hooks";
import { Observability } from "./observability";
import { source } from "./source";
import { type Session, SourceError, isPending } from "./types";
import { Detail, Inbox } from "./workspace";

const TITLES: Record<View, string> = {
  workspace: "Workspace",
  architecture: "Architecture",
  observability: "Observability",
  governance: "Governance",
};
const POLL_MS = 600;
const POLL_LIMIT_MS = 100_000;
const TELEMETRY_WAITS = [3000, 6000, 12_000, 24_000, 48_000];

function Notice({ title, children }: { title: string; children: ComponentChildren }) {
  return (
    <main class="notice">
      <h1>{title}</h1>
      {children}
    </main>
  );
}

function SignIn({ session }: { session: Session }) {
  const failed = new URLSearchParams(location.search).get("sign_in") === "failed";
  if (session.mode === "local") {
    return (
      <Notice title="Choose a test identity">
        <p>Local test mode uses two synthetic mailboxes and a scripted model. It makes no AWS calls.</p>
        <p class="follow">
          <a class="primary" href="/auth/login?user=demo-a">
            Inbox A, operator
          </a>
          <a class="secondary" href="/auth/login?user=demo-b">
            Inbox B
          </a>
        </p>
      </Notice>
    );
  }
  return (
    <Notice title="Sign in to the synthetic inbox">
      {failed && (
        <p class="bad" role="alert">
          Sign-in didn’t finish. Start again from this page.
        </p>
      )}
      <p>Cognito handles the sign-in. Your tokens stay on the local server and never reach this page.</p>
      <p class="follow">
        <a class="primary" href="/auth/login">
          Sign in with Cognito
        </a>
      </p>
    </Notice>
  );
}

export function App() {
  const session = useLoad("session", source.session);
  if (session.error) {
    return (
      <Notice title="Can’t reach the app">
        <p>{explain(session.error)}</p>
        <button type="button" class="primary" onClick={session.reload}>
          Try again
        </button>
      </Notice>
    );
  }
  if (!session.data) return <Notice title="Loading…">{null}</Notice>;
  if (!session.data.user) return <SignIn session={session.data} />;
  return <Main session={session.data} />;
}

function Main({ session }: { session: Session }) {
  const route = useRoute();
  const narrow = useMedia("(max-width: 800px)");
  const [query, setQuery] = useState("");
  const [played, setPlayed] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<{ thread: string; code: string } | null>(null);
  const scroll = useRef(0);

  const threads = useLoad("threads", source.threads);
  const direct = useLoad(route.requestId, () => source.investigation(route.requestId ?? ""));
  const onList = !route.requestId && !route.threadId;
  const threadId =
    route.threadId ??
    direct.data?.thread_id ??
    (onList && !narrow ? (threads.data?.[0]?.thread_id ?? null) : null);
  const thread = useLoad(threadId, () => source.thread(threadId ?? ""));
  const item = route.requestId ? direct.data : (thread.data?.latest ?? null);
  const requestId = item?.request_id ?? route.requestId;
  const settled = item !== null && !isPending(item.status);
  const trace = useLoad(settled ? `trace:${requestId}` : null, () => source.trace(requestId ?? ""));
  const audit = useLoad(
    settled && route.view === "governance" ? `audit:${requestId}` : null,
    () => source.audit(requestId ?? ""),
  );

  // Poll only while this request is pending, and stop on navigation or after the time limit.
  const reload = route.requestId ? direct.reload : thread.reload;
  useEffect(() => {
    if (!item || !isPending(item.status)) return;
    if (Date.now() / 1000 - item.accepted_at > POLL_LIMIT_MS / 1000) return;
    const timer = setTimeout(reload, POLL_MS);
    return () => clearTimeout(timer);
  }, [item, reload]);

  // CloudWatch can lag behind the answer. Look again with growing gaps, then leave it to the user.
  const attempts = useRef({ key: "", count: 0 });
  const viewed = route.view === "governance" ? audit : trace;
  const waiting = viewed.data?.cloudwatch.state === "pending";
  useEffect(() => {
    if (!waiting || (route.view !== "governance" && route.view !== "observability")) return;
    const key = `${route.view}:${requestId}`;
    if (attempts.current.key !== key) attempts.current = { key, count: 0 };
    const wait = TELEMETRY_WAITS[attempts.current.count];
    if (wait === undefined) return;
    const timer = setTimeout(() => {
      attempts.current.count += 1;
      viewed.reload();
    }, wait);
    return () => clearTimeout(timer);
  }, [waiting, viewed.data, route.view, requestId]);

  useEffect(() => {
    document.title = `${TITLES[route.view]} · Thread Investigator`;
    if (onList) scrollTo(0, scroll.current);
    else scrollTo(0, 0);
  }, [route.view, route.requestId, route.threadId]);

  useEffect(() => {
    if (!onList) return;
    const remember = () => {
      scroll.current = scrollY;
    };
    addEventListener("scroll", remember, { passive: true });
    return () => removeEventListener("scroll", remember);
  }, [onList]);

  async function run(question: string) {
    if (!threadId || submitting) return;
    const started = location.hash;
    setSubmitting(threadId);
    setSubmitError(null);
    try {
      const accepted = await source.investigate(threadId, question);
      thread.reload();
      setPlayed(accepted.request_id);
      // If the user has moved on, leave them where they are. The result is saved under its thread.
      if (location.hash === started) location.hash = toView(accepted.request_id, "architecture");
    } catch (error) {
      setSubmitError({ thread: threadId, code: error instanceof SourceError ? error.code : "unexpected" });
    } finally {
      setSubmitting(null);
    }
  }

  const mode = item?.mode ?? session.mode;
  const person = thread.data ? firstName(thread.data.participant) : "";
  return (
    <>
      <a class="skip" href="#main" onClick={(e) => {
        e.preventDefault();
        document.getElementById("main")?.focus();
      }}>
        Skip to content
      </a>
      <header class="top">
        <a class="brand" href="#/">
          <span class="mark" aria-hidden="true" />
          Thread Investigator
        </a>
        <nav aria-label="Views">
          {VIEWS.map((view) => (
            <a
              key={view}
              href={requestId ? toView(requestId, view) : "#/"}
              aria-current={view === route.view ? "page" : undefined}
              aria-disabled={!requestId && view !== "workspace" ? "true" : undefined}
            >
              {TITLES[view]}
            </a>
          ))}
        </nav>
        <div class="who">
          <span>Inbox {session.user?.mailbox}</span>
          {source.freeText && (
            <button type="button" class="link" onClick={() => source.signOut()}>
              Sign out
            </button>
          )}
        </div>
      </header>
      <section class="context" aria-label="Selected request">
        <span class={`mode ${mode}`} title={MODE[mode].note}>
          {MODE[mode].label}
        </span>
        {requestId && !(onList && narrow) && (
          <>
            {route.view !== "workspace" && threads.data && (
              <select
                aria-label="Investigation"
                value={threadId ?? ""}
                onChange={async (e) => {
                  const next = await source.thread(e.currentTarget.value);
                  location.hash = next.latest
                    ? toView(next.latest.request_id, route.view)
                    : toThread(next.thread_id);
                }}
              >
                {threads.data.map((t) => (
                  <option value={t.thread_id}>{t.subject}</option>
                ))}
              </select>
            )}
            <code title={requestId}>{displayId(requestId)}</code>
            {item && <span class="status">{STATUS[item.status]}</span>}
          </>
        )}
      </section>
      <main id="main" tabIndex={-1}>
        {route.requestId && direct.error ? (
          <section class="panel">
            <h1>Can’t open this investigation</h1>
            <p>{explain(direct.error)}</p>
            <a href="#/">Go to the inbox</a>
          </section>
        ) : route.view === "workspace" ? (
          <div class={`layout ${onList ? "" : "reading"}`}>
            {threads.data ? (
              <Inbox
                threads={threads.data}
                selected={threadId}
                query={query}
                onQuery={setQuery}
                session={session}
              />
            ) : (
              <aside class="inbox empty">{threads.error ? explain(threads.error) : "Loading threads…"}</aside>
            )}
            {thread.data ? (
              <Detail
                key={thread.data.thread_id}
                thread={thread.data}
                item={item}
                session={session}
                freeText={source.freeText}
                busy={submitting === threadId}
                error={submitError?.thread === threadId ? submitError.code : null}
                onRun={run}
              />
            ) : (
              <article class="detail empty">{thread.error ? explain(thread.error) : "Loading the thread…"}</article>
            )}
          </div>
        ) : !item || !settled ? (
          <section class="panel" aria-live="polite">
            <p class="eyebrow">{item ? STATUS[item.status] : "Loading"}</p>
            <h1>{item ? "The investigation is running" : "Loading the investigation"}</h1>
            <div class="progress" role="progressbar" aria-label="Investigation running" />
            <p class="muted">Its recorded steps appear here as soon as it finishes.</p>
          </section>
        ) : route.view === "governance" ? (
          <Governance
            key={requestId}
            audit={audit.data}
            error={audit.error}
            requestId={item.request_id}
            session={session}
            onChange={audit.reload}
          />
        ) : !trace.data ? (
          <section class="panel">
            <p>{trace.error ? explain(trace.error) : "Loading the trace…"}</p>
          </section>
        ) : route.view === "architecture" ? (
          <Architecture
            key={requestId}
            trace={trace.data}
            item={item}
            person={person}
            spanId={route.spanId}
            autoplay={played === requestId}
            onPlayed={() => setPlayed(null)}
          />
        ) : (
          <Observability trace={trace.data} spanId={route.spanId} onRefresh={trace.reload} />
        )}
      </main>
    </>
  );
}
