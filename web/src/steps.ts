import type { Span } from "./types";

/** Fixed descriptions of each kind of span. Numbers and outcomes always come from the trace. */
export interface Step {
  service: string;
  action: string;
  what: string;
  trigger: string;
  code: string;
  aws: string;
}

const STEPS: Record<string, Step> = {
  "workspace.request": {
    service: "Workspace",
    action: "Submit the question",
    what: "The local API checks the session, records the request once and puts it in the queue. This span stays open until the answer is stored.",
    trigger: "Run investigation",
    code: "api/dispatch.py · Dispatcher",
    aws: "None. Runs on the developer’s machine.",
  },
  "agentcore.invoke": {
    service: "AgentCore",
    action: "Start an isolated session",
    what: "The API calls the runtime with the user’s access token and a new session ID. AgentCore validates the token before the container sees it.",
    trigger: "Request dispatched",
    code: "api/transport.py · AgentCoreRuntime",
    aws: "Amazon Bedrock AgentCore Runtime",
  },
  "runtime.handle": {
    service: "AgentCore",
    action: "Bind the request",
    what: "The container validates the body, then sets the time, call and evidence limits for this run.",
    trigger: "POST /invocations",
    code: "investigator/handler.py · Runtime.handle",
    aws: "Amazon Bedrock AgentCore Runtime",
  },
  "identity.verify": {
    service: "Cognito",
    action: "Verify the access token",
    what: "The container checks the signature, issuer, client, scope and expiry again, then reads the mailbox from signed claims. Sign-in itself happened earlier and isn’t timed here.",
    trigger: "Request bound",
    code: "investigator/identity.py · TokenVerifier",
    aws: "Amazon Cognito signing keys",
  },
  "agent.run": {
    service: "Strands",
    action: "Run the agent loop",
    what: "The agent gets the question, the mailbox clock and two read-only tools. It holds no message text yet.",
    trigger: "Thread access allowed",
    code: "investigator/agent.py · Investigation",
    aws: "None. The Strands Agents SDK runs in the container.",
  },
  "model.call": {
    service: "Bedrock · Ergo",
    action: "Call the model",
    what: "Ergo either asks for a tool or returns a structured answer. Every attempt counts against the limit, including retries.",
    trigger: "Agent loop",
    code: "investigator/agent.py · CallMeter",
    aws: "Amazon Bedrock Converse, US inference profile",
  },
  "policy.check": {
    service: "Tool policy",
    action: "Check access",
    what: "Code compares the thread’s owner with the verified mailbox and writes an audit event before any content is returned.",
    trigger: "A read was requested",
    code: "investigator/policy.py · decide",
    aws: "CloudWatch Logs, restricted audit group",
  },
  "mailbox.read": {
    service: "Mailbox",
    action: "Read the thread",
    what: "The adapter returns messages in order, within the evidence limit. Only the messages returned here can be cited.",
    trigger: "Access allowed",
    code: "investigator/policy.py · ScopedMail.get_thread",
    aws: "None. Synthetic mail ships with the image.",
  },
  "mailbox.search": {
    service: "Mailbox",
    action: "Search permitted threads",
    what: "Only threads this run may read are searched, matched and counted.",
    trigger: "Access allowed",
    code: "investigator/policy.py · ScopedMail.search_threads",
    aws: "None. Synthetic mail ships with the image.",
  },
  "answer.validate": {
    service: "Validator",
    action: "Check the citations",
    what: "Code confirms that every cited message was read in this run and that a stated deadline has a source.",
    trigger: "Structured answer returned",
    code: "investigator/validate.py · problems",
    aws: "None. Runs in the container.",
  },
  "response.check": {
    service: "Workspace",
    action: "Store and show the answer",
    what: "The API checks the result against its own copy of the thread, then stores the answer, trace and audit events together.",
    trigger: "Runtime replied",
    code: "api/dispatch.py · Dispatcher",
    aws: "None. Runs on the developer’s machine.",
  },
};

export function describe(span: Span): Step {
  const step = STEPS[span.name] ?? {
    service: span.service,
    action: span.name,
    what: "No description is available for this span.",
    trigger: "Unknown",
    code: span.name,
    aws: "Unknown",
  };
  if (span.name === "model.call") {
    if (span.outcome === "error") return { ...step, action: "Model call failed" };
    return { ...step, action: span.attributes.attempt === 1 ? "Choose a tool" : "Answer from the evidence" };
  }
  if (span.name === "policy.check") {
    const operation = span.attributes.operation;
    const action = operation === "investigate" ? "Check thread access" : `Check ${operation}`;
    return { ...step, action };
  }
  return step;
}

export const FIELDS: Record<string, string> = {
  attempt: "Attempt",
  cache_read_tokens: "Cache read tokens",
  cache_write_tokens: "Cache write tokens",
  decision: "Decision",
  error_code: "Error code",
  evidence_bytes: "Evidence bytes",
  input_tokens: "Input tokens",
  model_id: "Model",
  operation: "Operation",
  output_tokens: "Output tokens",
  policy_version: "Policy version",
  reason: "Reason",
  returned_messages: "Messages returned",
  runtime_revision: "Runtime revision",
  status: "Status",
  stop_reason: "Stop reason",
  truncated: "Truncated",
};

/** Spans that contain other spans measure waiting, so they can't be the slowest step. */
export function slowest(spans: Span[]): Span | null {
  const parents = new Set(spans.map((s) => s.parent_id));
  const leaves = spans.filter((s) => !parents.has(s.span_id));
  return leaves.reduce<Span | null>((a, b) => (a && a.duration_us >= b.duration_us ? a : b), null);
}

export function depth(span: Span, spans: Span[]): number {
  const parent = spans.find((s) => s.span_id === span.parent_id);
  return parent ? 1 + depth(parent, spans) : 0;
}
