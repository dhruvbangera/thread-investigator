# Verification

Last run on December 13, 2026, on an Apple silicon Mac.

## Offline

| Command | What it checks | Result |
| --- | --- | --- |
| `make check` | Lint, types, 145 Python tests, replay matches the code, both web builds | Pass |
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
- The replay's timings and token counts were written by hand.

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

| Check | Status |
| --- | --- |
| Deploy, Cognito sign-in, live answer, spans and audit in CloudWatch | Pending, no account connected |
| Content check on telemetry stored in CloudWatch | Pending |
| Ergo on the 30 labelled threads | Pending |
| 1, 5 and 10 concurrent requests | Pending |
| Rollback, teardown and final cost | Pending |
