# AWS runbook

Everything below runs in **us-east-2** (Ohio) in your own account. `make deploy`, `make smoke-live`,
`make evaluate` and `make load LIVE=1` cost money and ask before they start.

## 1. Account and sign-in

You need an AWS account, Docker running, the AWS CLI 2.32 or later, uv and Node 24.

1. Create an account at <https://aws.amazon.com>. Accounts on the new AWS experience can only create
   resources in one Region. If yours isn't us-east-2, change `REGION` in `scripts/aws.py` and
   `scripts/evaluate.py`.
2. Accounts from the advanced sign-up need MFA on the root user and a separate admin user. Deploying
   creates IAM roles, so it needs broad rights. The running agent does not get them.
3. Sign in from the terminal. A browser opens and no access key is created.

   ```bash
   aws login --profile thread-investigator --region us-east-2
   make plan
   ```

`make plan` is read-only. It shows the masked account number, the resources, the expected cost and
whether the Ergo profile is visible. Set `TI_AWS_PROFILE` to use another profile name.

## 2. Budget

The target is $20 for the week, with $2 to $5 expected. AWS does not enforce that target. The
limits that do apply are in code:

| Limit | Value |
| --- | --- |
| Per investigation | 6 model calls including retries, 6 reads, 64 KiB of mail, 8,192 output tokens per call, 60 s |
| `make smoke-live` | 1 investigation |
| `make evaluate` | 30 investigations, stops past $1 of estimated inference |
| `make load LIVE=1` | 48 investigations, stops past $2 of estimated inference |

These stops use reported tokens, so the call that crosses a limit is still billed. You can also add
an AWS Budgets alert in the console. Alerts can arrive hours late.

## 3. Deploy

```bash
make deploy      # type the project name to confirm
make smoke-live
make live        # http://localhost:8000
```

Deploying needs a clean Git tree, because the image is tagged with the commit. It has four steps:
base resources, the ARM64 image, the AgentCore runtime pinned to the image digest, then two
synthetic users. Passwords for `demo-a` and `demo-b` go to `.local/demo-users.json`, readable only
by you.

| Resource | Purpose |
| --- | --- |
| Cognito user pool, client, domain, 3 groups | Sign-in and the trusted mailbox mapping |
| ECR repository | Private images, scanned on push |
| AgentCore runtime | Runs the container with a JWT authorizer |
| 2 log groups | Spans (7 days) and audit events (30 days) |
| Runtime role | Ergo only, write to the two log groups, pull this image |
| Ops reader role | Read the two log groups only |

## 4. Verify

`make smoke-live` signs in through Cognito, runs the Maya question once and checks the answer, the
spans and audit events in CloudWatch, the denied cross-mailbox read and that stored telemetry holds
no mail content, including the log group AgentCore writes itself. `make record` then scrubs that run and
adds it to the demo, marked Recorded. Review the file before committing it. `make evaluate` scores all 30 labelled cases against Ergo.

## 5. Roll back

`make rollback` points the runtime at the last different image that was deployed from this machine.
Run `make smoke-live` afterwards.

## 6. Tear down

```bash
make inventory
make destroy     # type the project name to confirm
```

This deletes the stack, its images, users and logs, plus the service log group AgentCore creates
outside the stack. Log groups are matched by this project's runtime IDs, never by name alone. It then lists what remains and fails if anything does. The expected cost
afterwards is $0. Billing data can lag by a day, so check it the next day.

## Troubleshooting

| Symptom | Cause |
| --- | --- |
| `OptInRequired` or `needs a subscription` | A new account is still activating. Wait, then run `make plan` again. |
| `Cannot use AWS profile` | The sign-in expired. Run `aws login` again. |
| Ergo returns access denied | The account can't use the model yet. Check it in the Bedrock console. The app never switches models. |
| `The first creation failed and rolled back` | Run `make destroy`, fix the listed reason, deploy again. |
| CloudWatch status stays pending | Log delivery is late. The answer is already stored. Don't run it again. |
| `Unknown outcome` | The connection dropped after sending. The run may have been billed, so it is never resent. |
