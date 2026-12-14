import type { Answer, Mode, Status } from "./types";

export const MODE: Record<Mode, { label: string; note: string }> = {
  simulated: {
    label: "Simulated",
    note: "The steps and access decisions came from running this code. The model's words, timings and token counts were written by hand.",
  },
  recorded: {
    label: "Recorded",
    note: "A saved AWS run on synthetic mail. Opening it makes no new requests.",
  },
  local: {
    label: "Local test",
    note: "Real API, policy and validator with a scripted model. No AWS calls.",
  },
  live: {
    label: "Live AWS · synthetic inbox",
    note: "Real AWS calls on synthetic mail.",
  },
};

/** Saved runs have readable IDs. Live ones are UUIDs, shortened for display only. */
export const displayId = (id: string) =>
  /^[0-9a-f]{8}-/.test(id) ? `TI-${id.slice(0, 6).toUpperCase()}` : id;

export const initials = (name: string) =>
  name
    .split(" ")
    .map((part) => part[0])
    .join("");

export const firstName = (name: string) => name.split(" ")[0] ?? name;

export function when(iso: string, zone: string, style: "long" | "short" | "clock" = "long") {
  const options: Intl.DateTimeFormatOptions =
    style === "short"
      ? { weekday: "short" }
      : style === "clock"
        ? { hour: "numeric", minute: "2-digit", second: "2-digit" }
        : { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" };
  return new Intl.DateTimeFormat("en-US", { ...options, timeZone: zone }).format(new Date(iso));
}

/** Time for today's mail, weekday for anything older, relative to the mailbox clock. */
export function listTime(iso: string, now: string, zone: string) {
  const day = (value: string) =>
    new Intl.DateTimeFormat("en-CA", { timeZone: zone }).format(new Date(value));
  if (day(iso) !== day(now)) return when(iso, zone, "short");
  return new Intl.DateTimeFormat("en-US", {
    hour: "numeric",
    minute: "2-digit",
    timeZone: zone,
  }).format(new Date(iso));
}

export function dueDate(date: string, style: "long" | "short" = "long") {
  const [year = 0, month = 1, day = 1] = date.split("-").map(Number);
  return new Intl.DateTimeFormat("en-US", {
    weekday: "long",
    month: style === "long" ? "long" : "short",
    day: "numeric",
    timeZone: "UTC",
  }).format(Date.UTC(year, month - 1, day));
}

export function headline(answer: Answer, person: string) {
  switch (answer.state) {
    case "action_required":
      return answer.due_date
        ? `${answer.action} by ${dueDate(answer.due_date)}.`
        : `${answer.action}.`;
    case "waiting_on_other":
      return `Nothing from you yet. ${person} has the next step.`;
    case "resolved":
      return `You don’t owe ${person} anything.`;
    case "unclear":
      return "It’s unclear who owns this.";
  }
}

export const ms = (us: number) => {
  const value = us / 1000;
  if (value >= 10_000) return `${(value / 1000).toFixed(1)} s`;
  return value >= 10 ? `${Math.round(value).toLocaleString("en-US")} ms` : `${value.toFixed(1)} ms`;
};

export const count = (value: number | null | undefined) =>
  value == null ? "Unavailable" : value.toLocaleString("en-US");

export const usd = (value: number | null | undefined) =>
  value == null ? "Unavailable" : `$${value.toFixed(5)}`;

export const STATUS: Record<Status, string> = {
  accepted: "Accepted",
  running: "Running",
  validating: "Checking the answer",
  completed: "Completed",
  incomplete: "Incomplete",
  denied: "Denied",
  failed: "Failed",
  unknown_outcome: "Outcome unknown",
};

const ERRORS: Record<string, string> = {
  access_denied: "This thread isn’t available to your account.",
  action_missing: "The answer named no action, so it isn’t shown.",
  audit_unavailable: "The audit log couldn’t be written, so the read was stopped.",
  citation_not_delivered: "The answer cited messages that were never read, so it isn’t shown.",
  connection_lost: "The connection dropped after the request was sent. It may have run and been billed.",
  deadline_before_evidence: "The answer gave a deadline earlier than the message it cites, so it isn’t shown.",
  deadline_not_cited: "The answer gave a deadline without a message that states one, so it isn’t shown.",
  evidence_missing: "The answer cited no messages, so it isn’t shown.",
  idempotency_key_reused: "That submission conflicts with an earlier one. Try again.",
  interrupted: "The local server stopped while this was running. It may have run and been billed.",
  invalid_output: "The model didn’t return an answer in the expected format.",
  invalid_response: "The runtime’s reply couldn’t be read. It may have run and been billed.",
  limit_model_calls: "The run reached its model call limit before it had an answer.",
  limit_tool_calls: "The run reached its read limit before it had an answer.",
  model_error: "The model call failed.",
  not_dispatched: "The local server restarted before this was sent. Nothing ran.",
  not_found: "That investigation doesn’t exist, or it isn’t yours.",
  operator_role_required: "Your account can’t view access decisions. They need the operator role.",
  owner_missing: "The answer didn’t say who owns the action, so it isn’t shown.",
  quota_exceeded: "The AWS account has reached a service quota.",
  resolved_with_action: "The answer contradicted itself, so it isn’t shown.",
  result_rejected: "The result didn’t match this request, so it isn’t shown.",
  runtime_error: "The runtime returned an error. It may have run and been billed.",
  runtime_not_found: "The deployed runtime wasn’t found. Check the deployment.",
  runtime_unreachable: "The runtime couldn’t be reached. Nothing ran.",
  server_unreachable: "The local server isn’t responding. Check that it’s running.",
  throttled: "AWS is limiting requests right now. Wait a moment, then run it again.",
  timeout: "The run passed its 60-second limit and was stopped.",
  token_rejected: "AWS didn’t accept your sign-in. Sign out, then sign in again.",
  too_many_investigations: "Too many investigations are running. Wait for one to finish.",
};

export const explain = (code: string | null) =>
  (code && ERRORS[code]) || "Something went wrong. Nothing was retried automatically.";
