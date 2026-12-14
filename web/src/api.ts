import { type Session, type Source, SourceError } from "./types";

let csrf = "";

async function call<T>(path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: body === undefined ? "GET" : "POST",
      credentials: "same-origin",
      headers:
        body === undefined
          ? headers
          : { "Content-Type": "application/json", "X-CSRF-Token": csrf, ...headers },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new SourceError(0, "server_unreachable");
  }
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))) as { detail?: unknown };
    throw new SourceError(
      response.status,
      typeof detail.detail === "string" ? detail.detail : "request_failed",
    );
  }
  return (await response.json()) as T;
}

const at = (id: string, part = "") => `/api/investigations/${encodeURIComponent(id)}${part}`;

// One key per unsettled submission. A retry after a lost reply returns the same investigation.
const keys = new Map<string, string>();

export const source: Source = {
  freeText: true,
  session: async () => {
    const session = await call<Session>("/api/session");
    csrf = session.csrf ?? "";
    return session;
  },
  threads: () => call("/api/threads"),
  thread: (id) => call(`/api/threads/${encodeURIComponent(id)}`),
  investigate: async (thread_id, question) => {
    const payload = JSON.stringify([thread_id, question]);
    const key = keys.get(payload) ?? crypto.randomUUID();
    keys.set(payload, key);
    try {
      const accepted = await call<Awaited<ReturnType<Source["investigate"]>>>(
        "/api/investigations",
        { thread_id, question },
        { "Idempotency-Key": key },
      );
      keys.delete(payload);
      return accepted;
    } catch (error) {
      if (error instanceof SourceError && error.status !== 0) keys.delete(payload);
      throw error;
    }
  },
  investigation: (id) => call(at(id)),
  trace: (id) => call(at(id, "/trace")),
  audit: (id) => call(at(id, "/audit")),
  isolationCheck: async (id) => {
    await call("/api/isolation-check", { parent_request_id: id });
  },
  signOut: async () => {
    const { redirect } = await call<{ redirect: string }>("/auth/logout", {});
    location.assign(redirect);
  },
};
