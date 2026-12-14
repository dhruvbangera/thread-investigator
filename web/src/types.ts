export type Mode = "simulated" | "recorded" | "local" | "live";
export type Status =
  | "accepted"
  | "running"
  | "validating"
  | "completed"
  | "incomplete"
  | "denied"
  | "failed"
  | "unknown_outcome";

export interface Session {
  mode: Mode;
  user: { mailbox: string; operator: boolean; expires_at: number | null } | null;
  csrf: string | null;
  as_of: string;
  timezone: string;
  policy_version: string;
}

export interface Header {
  thread_id: string;
  subject: string;
  participant: string;
  last_message_at: string;
  message_count: number;
  snippet: string;
}

export interface Message {
  id: string;
  sender: string;
  role: string;
  sent_at: string;
  text: string;
}

export interface Answer {
  state: "action_required" | "waiting_on_other" | "resolved" | "unclear";
  action: string | null;
  owner: "me" | "counterparty" | null;
  due_date: string | null;
  evidence_ids: string[];
  reason: string;
}

export interface Investigation {
  request_id: string;
  thread_id: string;
  question: string;
  mode: Mode;
  snapshot: string;
  status: Status;
  accepted_at: number;
  completed_at: number | null;
  answer: Answer | null;
  error_code: string | null;
}

export interface Thread extends Header {
  messages: Message[];
  questions: string[];
  latest: Investigation | null;
}

export interface Span {
  request_id: string;
  trace_id: string;
  span_id: string;
  parent_id: string | null;
  name: string;
  service: string;
  start_us: number;
  duration_us: number;
  outcome: "ok" | "denied" | "error";
  attributes: Record<string, number | boolean | string>;
}

export interface CloudWatch {
  state: "not_applicable" | "pending" | "confirmed" | "unavailable";
  expected: number;
  matched: number;
}

export interface Usage {
  model_calls: number;
  tool_calls: number;
  retries: number;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
}

export interface Trace {
  request_id: string;
  trace_id: string;
  mode: Mode;
  status: Status;
  spans: Span[];
  usage: Usage | null;
  estimated_cost_usd: number | null;
  rates: { input: number; output: number; as_of: string };
  clock_shift_us: number;
  cloudwatch: CloudWatch;
}

export interface AuditEvent {
  event_id: string;
  request_id: string;
  parent_request_id: string | null;
  actor: string;
  operation: string;
  target: string;
  policy_version: string;
  decision: "allow" | "deny";
  reason: string;
  returned_messages: number;
  at: string;
}

export interface Audit {
  request_id: string;
  mode: Mode;
  policy_version: string;
  events: AuditEvent[];
  cloudwatch: CloudWatch;
}

/** Where the views get their data. The replay and the API implement the same contract. */
export interface Source {
  freeText: boolean;
  session(): Promise<Session>;
  threads(): Promise<Header[]>;
  thread(id: string): Promise<Thread>;
  investigate(threadId: string, question: string): Promise<Investigation>;
  investigation(id: string): Promise<Investigation>;
  trace(id: string): Promise<Trace>;
  audit(id: string): Promise<Audit>;
  isolationCheck(id: string): Promise<void>;
  signOut(): Promise<void>;
}

export class SourceError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(code);
  }
}

export const isPending = (status: Status) =>
  status === "accepted" || status === "running" || status === "validating";
