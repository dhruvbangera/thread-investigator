# Verification

Last run on December 14, 2026, on an Apple silicon Mac.

## Offline

| Command | What it checks | Result |
| --- | --- | --- |
| `make check` | Lint, types, 150 Python tests, replay matches the code, both web builds | Pass |
| `make test-ui` | 18 browser tests across the replay and the local app | Pass |
| `make smoke-local` | Health, ARM64, non-root, one answer, missing token, foreign thread | 6 of 6 pass |
| `make load` | Concurrency and evidence isolation with a scripted model | 48 of 48 complete, 0 leaks |
| `cfn-lint infra/template.yaml` | CloudFormation template | No findings |

The browser tests cover all four views at 390, 768 and 1440 px, axe accessibility rules, keyboard
citations, reduced motion, deep links, reload, back, late responses, delayed telemetry, an unknown
outcome and a second user. They also confirm the replay requests only its own static files.

### What the offline numbers don't show

- The model is scripted, so the 30 labelled threads test the pipeline and validator, not Ergo.
- `make load` timings measure this laptop and a fake model. They are not a performance claim.
- Only `recorded-maya-001` has real timings and token counts. The simulated runs' were written by hand.

### Sabotage test

Each guard below was disabled in a scratch copy. The Python tests failed every time, as they should.

| Area | Guards disabled |
| --- | --- |
| Tool policy | Mailbox owner, investigation scope, stop on audit failure |
| Tokens | Token type, client, scope, nonce |
| API | Run ownership, operator role |
| Answer | Unread citations, undated deadlines |
| Telemetry | Field allowlist |

## AWS

Run on December 14, 2026, in us-east-2 on a new Free plan account.

| Check | Result |
| --- | --- |
| `make deploy` | Pass, including five updates |
| `make smoke-live` | 11 of 11 checks pass: sign-in, answer, citations, spans and audit in CloudWatch, denied cross-mailbox read, no mail content in logs |
| Live run in a browser | Pass: Cognito sign-in, answer, trace, denied read, reload |
| `make evaluate` | 27 of 30 |
| `make load LIVE=1` | 46 of 48 complete, 0 evidence leaks, every trace complete |
| `make rollback` | Pass: the earlier image passed the live check, and so did the redeploy after it |
| Teardown and final bill | Not run yet |

All live testing used about $0.80 of inference, estimated from token counts. Runtime and logs are
extra.

### Ergo on 30 labelled threads

Scored on commit 1630d51. Later commits changed retries and telemetry, not the prompt.

| Missed case | Ergo said | Label |
| --- | --- | --- |
| Someone else took the task in a group thread | Waiting on them | Resolved |
| You handed the task to someone else | Waiting on them | Resolved |
| The message dates the event, not the reply | Due on the event date | No due date |

27 of 30 is not a clean held-out score. The first full run scored 18. Eleven of its 12 misses
ran out of model calls or were throttled, often because Ergo searched before opening the thread it was
given. I then told it to
open that thread first, added a retry and replaced test thread IDs such as `owner-delivered`, which
hinted at the answer. No expected answer changed. Action wording is read by a person, not scored.

### Load

| At once | Attempted | Completed | Throttled | p50 | p95 |
| --- | --- | --- | --- | --- | --- |
| 1 | 3 | 3 | 0 | 6.3 s | 6.5 s |
| 5 | 15 | 15 | 0 | 5.2 s | 8.1 s |
| 10 | 30 | 28 | 2 | 7.4 s | 18.9 s |

Times run from accepting the request to storing the answer, for completed runs only. This is a small
sample, not a capacity claim. Bedrock refused 39 of 145 model calls although the published quota is far
higher, so the same test completed 21, then 43, then 46 runs. Part of that rise is luck. The last step
also raised the cap from four model attempts to six.

### Found only on AWS

- Span IDs repeated across AgentCore instances, so most stored traces under load were missing steps.
  Span IDs now come from the operating system, and the load test fails on an incomplete trace.
- Throttled runs were reported as hitting the model-call limit. They now say throttled.
