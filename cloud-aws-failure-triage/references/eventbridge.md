# EventBridge Routing Playbook

For "the event was published but nothing happened". The failure is somewhere on a fixed path — walk it in order and confirm each hop with evidence rather than intuition.

## The Path

```
producer → bus (PutEvents) → rule (pattern match) → [cross-bus target → rule on second bus] → target (SFn/Lambda/queue) → input transformer → consumer
```

## Step 1: Did the Event Reach the Bus?

Start with evidence that already exists. None of these change anything:

- Producer-side confirmation: `PutEvents` returns per-entry failures — check the producer's logs for `FailedEntryCount` and the logged event payload.
- Rule metrics: `MatchedEvents` and `TriggeredRules` for the rule in CloudWatch (`aws cloudwatch get-metric-statistics --namespace AWS/Events --metric-name MatchedEvents --dimensions Name=RuleName,Value=<rule> ...`). Zero matches while the producer reports success points at the pattern (Step 2).
- Any existing archive on the bus (`aws events list-archives`), the target's DLQ, and the consumer's own logs.
- A captured or logged event plus the rule's pattern, tested offline with `aws events test-event-pattern` (Step 2). This is usually enough to find the mismatch.

**Live capture is a change to the account, not a read.** A temporary debug rule with a CloudWatch Logs target captures events exactly as the bus sees them. It also creates resources, may need a log-group resource policy, costs money, and copies event payloads (possibly personal or secret data) into logs. Any test event you publish to make it fire also reaches every existing rule that matches it. Propose it only when the read-only evidence above cannot answer the question, and only after the user explicitly agrees. When you propose it:

- Scope the pattern to the event in question (its `source` and `detail-type`), never account-wide.
- Use a log group created for this with a short retention (1 day), and name both so they are obviously temporary.
- If you publish a test event, use synthetic data, and first check which existing rules match it (`aws events list-rules`, then `test-event-pattern` against each relevant pattern). Tell the user which consumers it will trigger.
- State the cleanup up front, and do it even if the probe fails: `remove-targets`, `delete-rule`, delete the log group (and any resource policy you added). Then confirm with `list-rules --name-prefix` and `describe-log-groups` that nothing is left.

## Step 2: Does the Rule Pattern Actually Match the Event?

This is the most common failure. Compare the captured event JSON against the rule pattern field by field:

- **Every field in the pattern is ANDed**; every value list is ORed. A single extra constrained field silently kills the match.
- **Case matters.** `detail-type: ["Bucket Created"]` does not match `bucket created`.
- **Pattern values must be arrays.** `"detail-type": "X"` instead of `["X"]` is invalid/non-matching.
- **Nesting must mirror the event exactly** — matching `detail.status` requires `{"detail": {"status": [...]}}`.
- **`source` and `detail-type` drift** between producer and rule is the classic bug: the producer emits `myapp.provisioner` while the rule matches `myapp-provisioner`.

Test offline without deploying:

```bash
aws events test-event-pattern --event-pattern file://pattern.json --event file://event.json
```

Where rules live in IaC (rules.json files, Terraform), fix the source file, not the console.

## Step 3: Cross-Bus Routing

Bus-to-bus forwarding needs three things, and each missing one fails silently:

1. A rule on the source bus whose **target is the destination bus ARN**.
2. An IAM **role on that target** allowing `events:PutEvents` to the destination bus (targets to another bus don't use resource policies alone).
3. The destination bus **resource policy** allowing the source account/rule if crossing accounts.

Then the destination bus needs its own rule — matching on it repeats Step 2 there. Remember the envelope: a forwarded event keeps its original `source`/`detail-type` — rules on the second bus match the original fields, not anything about the forwarding.

## Step 4: Did the Target Get Invoked, and Did It Fail?

The rule matching is not the same as the target succeeding:

- `aws cloudwatch get-metric-statistics` (or the console) for the rule's `Invocations` and `FailedInvocations` metrics: invocations>0 with failures>0 means routing works and the target/permissions/transformer is broken.
- Check the rule target's **DLQ** if configured — failed events with error codes land there.
- Target permission failures (EventBridge not allowed to `states:StartExecution` / `lambda:InvokeFunction`) show as FailedInvocations. See the IAM playbook.

## Step 5: Input Transformers

A transformer that produces output the target rejects fails at invocation, after a successful match:

- Every `<placeholder>` in the template must exist in `InputPathsMap`, and every referenced path must exist in the actual event — a missing path yields literal `<placeholder>` text or invalid JSON.
- The output must be the exact shape the target expects (Step Functions input schema, Lambda event contract). Validate by taking the captured event from Step 1, applying the transform by hand, and checking the result against what the target's first state/handler reads.
- Quoting: `"<field>"` produces a JSON string; bare `<field>` splices raw JSON. Mixing these up produces double-quoted strings or broken JSON.

## Verify

Confirm the fix at the error surface. The cheapest check is the next real event and the rule's `Invocations`/`FailedInvocations` metrics, or the target's own effect (execution started, log line written). Publishing a test event end-to-end is a live action: do it only with the user's agreement, with synthetic data, knowing which consumers it reaches. If you created any debug rule, target, log group or resource policy, remove it and confirm it is gone, even if the investigation was abandoned partway.
