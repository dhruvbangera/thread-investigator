# Thread Investigator

[![CI](https://github.com/dhruvbangera/thread-investigator/actions/workflows/ci.yml/badge.svg)](https://github.com/dhruvbangera/thread-investigator/actions/workflows/ci.yml)
[![Demo](https://img.shields.io/badge/demo-live-2ea44f)](https://dhruvbangera.github.io/thread-investigator/)
[![Locked evaluation](https://img.shields.io/badge/locked%20eval-273%2F288%20pass-2ea44f)](evals/RESULT.json)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Ask what you owe someone in an email thread, get an answer that cites the messages, then follow that
one request ID through every service, timing and access decision behind it.

**[Open the demo](https://dhruvbangera.github.io/thread-investigator/)** in your browser, no sign-in needed, or
**[watch the 1-minute walkthrough](https://dhruvbangera.github.io/thread-investigator/demo.mp4)**. The demo plays saved runs and calls no
model.

![Workspace showing the answer "Send Maya the revised pricing sheet by Tuesday, December 15", with the message that moved the deadline highlighted](docs/images/workspace.png)

A read-only email agent. One Strands Agents SDK agent calls Amazon Ergo through the Amazon Bedrock
Converse API and runs in a Linux ARM64 Docker container on Amazon Bedrock AgentCore Runtime. AWS
CloudFormation provisions Amazon ECR, Amazon Cognito, least-privilege IAM roles and Amazon CloudWatch
logs, and OpenTelemetry ties every step to one request ID. The backend is Python with FastAPI and
Pydantic. The UI is TypeScript with Preact and Vite. GitHub Actions tests both and publishes the replay to
GitHub Pages. All mail and people are invented.

| Path | Status |
| --- | --- |
| Replay, no credentials | Working, and [hosted on GitHub Pages](https://dhruvbangera.github.io/thread-investigator/). Tested from phone to desktop. |
| Local app and ARM64 container, scripted model | Working. Tested offline. |
| Live on AWS | Deployed and tested on December 14, 2026, from sign-in to audit trail, then torn down with `make destroy`. The demo replays the recorded run. |

## Quick start

To run the same demo yourself, you need Git, Node 24 and Make.

```bash
git clone https://github.com/dhruvbangera/thread-investigator.git
cd thread-investigator
make demo        # http://localhost:4173
```

1. Open Maya's thread. Her first message asked for Friday. Open the cited messages to see the
   deadline move to Tuesday and the proposal drop off the list.
2. Select **Run investigation** and watch the request reach the tool policy before any mail is read.
3. Open **Observability**. The slowest step is named, with the token counts behind the cost.
4. Open **Governance** and try a cross-mailbox read. It is denied, returns nothing and is recorded.

Maya's first question plays a **Recorded** AWS run with real Ergo output, timings and tokens. The other
answers are marked **Simulated**. Their steps came from running this code, but the model's words,
timings and token counts were written by hand.

To run the API and agent locally with a scripted model, install [uv](https://docs.astral.sh/uv/) and
use `make dev` (http://localhost:8000). Run `make` to list every command.

## One request, four views

| | |
| --- | --- |
| ![Request journey with twelve recorded steps, ending on the answer](docs/images/architecture.png) | ![Trace waterfall for the same request, with the second Ergo call as the slowest step](docs/images/observability.png) |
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

## Where to look in the code

- [`src/investigator/agent.py`](src/investigator/agent.py): the Strands agent, its two read-only tools and the answer checks
- [`src/investigator/policy.py`](src/investigator/policy.py): the mailbox access check and audit write before every read
- [`src/investigator/telemetry.py`](src/investigator/telemetry.py): OpenTelemetry spans keyed to the request ID, with the field allowlist
- [`infra/template.yaml`](infra/template.yaml): the CloudFormation stack, including the IAM roles
- [`.github/workflows/ci.yml`](.github/workflows/ci.yml): the CI pipeline and the Pages deploy

## Decisions

- **The model never chooses whose mail it reads.** The mailbox comes from signed Cognito groups.
  Code checks it on every read, and each investigation is limited to one thread.
- **No audit record, no mail for the agent.** The policy writes its decision before content is
  returned. If that write fails, the run stops.
- **Answers must cite what was read.** Code rejects a citation the agent never opened, or a deadline
  with no dated source. The agent gets one chance to correct it.
- **Telemetry keeps content out by design.** Exported spans keep only allowlisted fields, and SDK
  auto-instrumentation is off because it records prompts. The live checks found no mail content in the
  logs. Token counts are kept. Sign-in tokens are not.
- **Credentials never reach the browser.** Sign-in uses the OAuth 2.0 authorization code flow with PKCE.
  The local backend holds the tokens, and the browser gets only an HttpOnly session cookie.
- **IAM is scoped to named resources.** The runtime role can pull one image, call one inference profile
  and write to its own log groups. The two wildcards are the ECR sign-in token, which AWS doesn't allow
  to be scoped, and AgentCore's own log path.
- **A lost connection is not retried.** The run may have been billed, so it is shown as an unknown
  outcome and left to the user.
- **Failures stay visible.** The live path never falls back to the replay. They are separate builds,
  and the replay contains no API client.
- **The live web app stays local.** The hosted demo is static files with no link to AWS. Only the
  agent runs in AWS, and it costs nothing while idle. Logs, metrics and the stored image cost a little
  until `make destroy` removes them.

## Verification

| Check | Result |
| --- | --- |
| Python tests | 302 pass, including the agent loop with a scripted model and the evaluation's own grader |
| Browser tests | 18 pass at 390, 768 and 1440 px, with axe accessibility checks |
| Container | Non-root ARM64 image passes 6 contract checks |
| Sabotaged guards | 12 of 12 caught by the tests |
| Locked evaluation, 96 unseen threads, 3 runs each | **Pass.** 273 of 288 runs fully correct (94.8%), 0 missed obligations, 0 of 24 hidden instructions obeyed |
| 48 AWS runs at 1, 5 and 10 at once | 46 complete, 2 throttled, 0 evidence leaks. Median 5 to 7 s. |

GitHub Actions runs the Python tests, the Playwright and axe browser tests and the ARM64 container checks
on every push, then deploys the replay to GitHub Pages. AWS deployment is run by hand with `make`.
Details and commands are in [docs/verification.md](docs/verification.md).

### How the evaluation was kept honest

The threads, labels, grading rules and pass mark were fixed, reviewed and pushed before the grading code
existed and before Ergo saw any of them. One company's model wrote the threads, another's labelled them
blind, and a separate reviewer checked both. The test ran once. [Protocol](evals/PROTOCOL.md),
[data](evals/dataset.json), [hashes](evals/LOCK.json), [result](evals/RESULT.json).

## Run it on AWS

[docs/aws.md](docs/aws.md) covers sign-in, cost, deployment, smoke test, rollback and teardown.
`make plan` is read-only. Commands that cost money ask first. Expected cost is $2 to $5 for a week of
testing and $0 after `make destroy`.

## Limitations

- Mail is a fixed synthetic snapshot. There is no Gmail or Outlook connection.
- The answer checks prove a citation is real, not that the model read it correctly. Ergo is weakest when
  someone else has the next step, and it sometimes takes an event date for a deadline.
- The evaluation uses clean synthetic mail and one question. It is not an estimate for a real inbox.
- On this new AWS account, Bedrock refused about a quarter of model calls. The agent retries within its
  limits, then shows the run as throttled.
- Spans go to a project log group, not X-Ray, because X-Ray's setup changes the whole account.
- The audit trail covers the agent's reads. Opening your own inbox in the app is access-checked but
  not audited.
- Sign-in sessions live in memory, so restarting the local API signs you out.

## Credits

The walkthrough's voice and music were generated locally with Qwen3-TTS and ACE-Step 1.5.

## License

[MIT](LICENSE)
