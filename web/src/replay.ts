import recorded from "../../fixtures/recorded.json";
import bundle from "../../fixtures/replay.json";
import { type Audit, type Investigation, type Session, type Source, SourceError, type Thread, type Trace } from "./types";

/** Serves the saved bundle. Makes no network requests of any kind. */
interface Bundle {
  session: Session;
  threads: Omit<Thread, "latest">[];
  runs: { investigation: Investigation; trace: Trace; audit: Audit }[];
}

// A recorded run is listed first, so it replaces the simulated answer to the same question.
const data = { ...bundle, runs: [...recorded, ...bundle.runs] } as unknown as Bundle;
const latest = new Map<string, string>();
const checked = new Set<string>();

function run(id: string) {
  const found = data.runs.find((r) => r.investigation.request_id === id);
  if (!found) throw new SourceError(404, "not_found");
  return found;
}

export const source: Source = {
  freeText: false,
  session: async () => data.session,
  threads: async () => data.threads,
  thread: async (id) => {
    const found = data.threads.find((t) => t.thread_id === id);
    if (!found) throw new SourceError(404, "not_found");
    const chosen = latest.get(id);
    const saved = chosen ? run(chosen) : data.runs.find((r) => r.investigation.thread_id === id);
    return { ...found, latest: saved?.investigation ?? null };
  },
  investigate: async (threadId, question) => {
    const found = data.runs.find(
      (r) => r.investigation.thread_id === threadId && r.investigation.question === question,
    );
    if (!found) throw new SourceError(404, "question_not_recorded");
    latest.set(threadId, found.investigation.request_id);
    return found.investigation;
  },
  investigation: async (id) => run(id).investigation,
  trace: async (id) => run(id).trace,
  audit: async (id) => {
    const { audit } = run(id);
    const events = audit.events.filter((e) => e.operation !== "isolation_check" || checked.has(id));
    return { ...audit, events };
  },
  isolationCheck: async (id) => {
    run(id);
    checked.add(id);
  },
  signOut: async () => {},
};
