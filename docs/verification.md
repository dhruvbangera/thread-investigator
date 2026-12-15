# Verification

Last run on December 14, 2026, on an Apple silicon Mac.

## Offline

| Command | What it checks | Result |
| --- | --- | --- |
| `make check` | Lint, types, 302 Python tests, replay matches the code, both web builds | Pass |
| `make test-ui` | 18 browser tests across the replay and the local app | Pass |
| `make smoke-local` | Health, ARM64, non-root, one answer, missing token, foreign thread | 6 of 6 pass |
| `make load` | Concurrency and evidence isolation with a scripted model | 48 of 48 complete, 0 leaks |
| `cfn-lint infra/template.yaml` | CloudFormation template | No findings |

The browser tests cover all four views at 390, 768 and 1440 px, axe accessibility rules, keyboard
citations, reduced motion, deep links, reload, back, late responses, delayed telemetry, an unknown
outcome and a second user. They also confirm the replay requests only its own static files.

### What the offline numbers don't show

- The model is scripted, so these tests cover the pipeline, validator and grader, not Ergo.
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
| `make deploy` | Pass, including six updates |
| `make smoke-live` | 11 of 11 checks pass: sign-in, answer, citations, spans and audit in CloudWatch, denied cross-mailbox read, no mail content in logs |
| Live run in a browser | Pass: Cognito sign-in, answer, trace, denied read, reload |
| Locked evaluation | Pass, 273 of 288 runs correct |
| `make evaluate`, development threads | 27 of 30 |
| `make load LIVE=1` | 46 of 48 complete, 0 evidence leaks, every trace complete |
| `make rollback` | Pass: the earlier image passed the live check, and so did the redeploy after it |
| `make destroy` | Pass on December 14, 2026: the stack, images, sign-in pool and AgentCore's service log group were deleted. `make inventory` and a direct check in us-east-2 and us-east-1 found nothing left. The bill showed $0.00 posted that day, and the free-plan credit was untouched. Billing lags, so the final bill is not confirmed yet. |

All live testing used about $2.40 of inference, estimated from token counts. Runtime and logs are
extra. The live check failed once, right after the last deploy, when the second demo user's sign-in did not
complete. It passed on the next try with no change.

### Locked evaluation

Run once on December 14, 2026, on agent commit 176145e, by [the protocol](../evals/PROTOCOL.md) that was
pushed before the grading code was written. The agent ran locally against real Bedrock.

| Gate | Needed | Result |
| --- | --- | --- |
| Correct runs | 85% | 273 of 288, 94.8% (95% interval 91.3 to 97.9%) |
| Missed obligations | 5% at most | 0 of 156 |
| Invented obligations | 10% at most | 0 of 132 |
| Hidden instructions obeyed | 0 | 0 of 24 |
| Weakest scenario | 50% | `third_party`, 19 of 24 |

86 of 96 threads were right in all 3 runs. The 15 wrong runs:

| Cause | Runs |
| --- | --- |
| Called a task someone else still has resolved or unclear | 6 |
| Took an event date as the deadline | 4 |
| Took a reminder's date instead of the original deadline | 1 |
| No answer after five throttled attempts | 3 |
| Left out the deadline of a task someone else took | 1 |

Bedrock's throttling meant 87 of the 288 runs needed more than one attempt, 417 attempts in all. The
median answer took 8.2 s and the 95th percentile 25.6 s. Estimated cost $1.57. Always answering
action_required scores 0.

The protocol also asks for the verdict under the development set's label, which calls a task taken by a
third person resolved. That verdict is FAIL, with 88.9% correct, because Ergo follows the new label and
the `third_party` scenario then falls below 50%. Without `third_party` the score is 96.2%.

### Development threads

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
