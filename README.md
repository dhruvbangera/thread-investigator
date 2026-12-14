# Thread Investigator

Ask what you owe someone in an email thread, get an answer that cites the messages, then follow that
one request ID through every service, timing and access decision behind it.

![Workspace showing the answer "Send Maya the revised pricing sheet by Tuesday, December 15", with the message that moved the deadline highlighted](docs/images/workspace.png)

A read-only email agent built with Strands Agents, Amazon Ergo on Bedrock and AgentCore Runtime. All
mail and people are invented.

| Path | Status |
| --- | --- |
| Replay, no credentials | Working. Tested in a browser from phone to desktop. |
| Local app and ARM64 container, scripted model | Working. Tested offline. |
| Live on AWS | Built, **not deployed yet**. No real Ergo call has been made. |

## Quick start

You need Node 24 and Make.

```bash
make demo        # http://localhost:4173
```

1. Open Maya's thread. Her first message asked for Friday. Open the cited messages to see the
   deadline move to Tuesday and the proposal drop off the list.
2. Select **Run investigation** and watch the request reach the tool policy before any mail is read.
3. Open **Observability**. The slowest step is named, with the token counts behind the cost.
4. Open **Governance** and try a cross-mailbox read. It is denied, returns nothing and is recorded.

The replay is marked **Simulated**. Its steps and access decisions came from running this code. The
model's words, timings and token counts were written by hand, so they say nothing about real speed.

To run the API and agent locally with a scripted model, install [uv](https://docs.astral.sh/uv/) and
use `make dev` (http://localhost:8000). Run `make` to list every command.

## One request, four views

| | |
| --- | --- |
| ![Request journey with twelve steps, paused at the tool policy check](docs/images/architecture.png) | ![Trace waterfall for the same request, with the second Ergo call as the slowest step](docs/images/observability.png) |
| **Architecture** plays the recorded steps. Each one shows its code, AWS service and duration. | **Observability** shows the same steps as a waterfall, with tokens, retries and estimated cost. |

![Audit trail for the same request, ending in a denied cross-mailbox read](docs/images/governance.png)

**Governance** lists what the agent can do and every allow or deny decision for the request.

## Architecture

![Trust boundaries between the local machine, the AWS account and the AgentCore container](docs/architecture.png)

The diagram shows the live path. [Mermaid source](docs/architecture.mmd). The agent returns a typed
answer:

```json
{
  "state": "action_required",
  "action": "Send Maya the revised pricing sheet",
  "owner": "me",
  "due_date": "2026-12-15",
  "evidence_ids": ["maya-02", "maya-03"],
  "reason": "Maya moved the deadline and confirmed she already has the proposal."
}
```

## Decisions

- **The model never chooses whose mail it reads.** The mailbox comes from signed Cognito groups.
  Code checks it on every read, and each investigation is limited to one thread.
- **No audit record, no mail for the agent.** The policy writes its decision before content is
  returned. If that write fails, the run stops.
- **Answers must cite what was read.** Code rejects a citation the agent never opened, or a deadline
  with no dated source. The agent gets one chance to correct it.
- **Telemetry can't carry content.** Spans pass through an allowlist of fields, so prompts, messages
  and tokens have no way in. SDK auto-instrumentation is off because it captures them.
- **A lost connection is not retried.** The run may have been billed, so it is shown as an unknown
  outcome and left to the user.
- **Failures stay visible.** The live path never falls back to the replay. They are separate builds,
  and the replay contains no API client.
- **The web app stays local.** Only the agent runs in AWS, so nothing bills while idle except cents
  of storage.

## Verification

| Check | Result |
| --- | --- |
| Python tests | 136 pass, including 30 labelled threads run through the agent loop with a scripted model |
| Browser tests | 18 pass at 390, 768 and 1440 px, with axe accessibility checks |
| Container | Non-root ARM64 image passes 6 contract checks |
| Sabotaged guards | 12 of 12 caught by the tests |
| Ergo accuracy, AWS latency, cloud concurrency | Not measured yet |

Details and commands are in [docs/verification.md](docs/verification.md).

## Run it on AWS

[docs/aws.md](docs/aws.md) covers sign-in, cost, deployment, smoke test, rollback and teardown.
`make plan` is read-only. Commands that cost money ask first. Expected cost is $2 to $5 for a week of
testing and $0 after `make destroy`.

## Limitations

- Mail is a fixed synthetic snapshot. There is no Gmail or Outlook connection.
- The checks prove a citation is real, not that the model read it correctly. `make evaluate` measures
  that against the 30 labelled threads once AWS is connected.
- Spans go to a project log group, not X-Ray, because X-Ray's setup changes the whole account.
- The audit trail covers the agent's reads. Opening your own inbox in the app is access-checked but
  not audited.
- Sign-in sessions live in memory, so restarting the local API signs you out.

Next: deploy, score Ergo on the labelled threads and add a recorded live run beside the simulated one.
