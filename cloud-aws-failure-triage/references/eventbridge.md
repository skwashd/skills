# EventBridge Routing Playbook

For "the event was published but nothing happened". The failure is somewhere on a fixed path — walk it in order and confirm each hop with evidence rather than intuition.

## The Path

```
producer → bus (PutEvents) → rule (pattern match) → [cross-bus target → rule on second bus] → target (SFn/Lambda/queue) → input transformer → consumer
```

## Step 0: Pin Down the Bus, Account and Region

Every metric and API call below is scoped to one account and one region, and rule names are only unique per bus: `orders-created` can exist on the default bus and on a custom bus at once. Before reading any metric, record:

- **Account and region** the bus lives in (`aws sts get-caller-identity`, and the region of the bus ARN). For cross-account or cross-region routing, each hop is read in its own account and region.
- **Bus name**: `default` or the custom bus name from the rule ARN (`arn:aws:events:<region>:<account>:rule/<bus>/<rule>` for a custom bus, `rule/<rule>` for the default bus).
- **Where its metrics are published.** The default bus and a *Custom Event Bus - Classic* publish rule metrics to `AWS/Events`; the newer *Custom Event Bus* publishes to `AWS/EventsV2` with `EventBus` and `Subscriber` dimensions and no `RuleName`. Rather than guess the type, ask CloudWatch which dimension sets exist (read-only):

  ```bash
  aws cloudwatch list-metrics --namespace AWS/Events --dimensions Name=RuleName,Value=<rule>
  aws cloudwatch list-metrics --namespace AWS/EventsV2 --dimensions Name=EventBus,Value=<bus>
  ```

  Pick the namespace and the exact dimension set that names this bus. `list-metrics` only shows metrics that had data in roughly the last two weeks, so an empty result means "no recent data under that name", not "wrong type".

**Dimensions decide which rule you are reading.** In `AWS/Events`, metrics with only the `RuleName` dimension refer to the **default** bus; metrics with both `EventBusName` and `RuleName` refer to a Classic custom bus. Querying `RuleName` alone for a custom-bus rule therefore reads the default bus's same-named rule (or nothing).

| Bus | Namespace | Dimensions for a rule's `MatchedEvents` / `Invocations` |
|---|---|---|
| default | `AWS/Events` | `RuleName=<rule>` |
| Custom Event Bus - Classic | `AWS/Events` | `EventBusName=<bus>` and `RuleName=<rule>` |
| Custom Event Bus | `AWS/EventsV2` | `EventBus=<bus>` and `Subscriber=<subscriber>` (metrics such as `FilterMatched`, `TargetInvocations`, `EventsDropped`) |

`FailedInvocations`, `DeadLetterInvocations`, `InvocationsSentToDlq` and `InvocationsFailedToBeSentToDlq` are documented with the `RuleName` dimension only. If `list-metrics` shows them only under `RuleName` and the same rule name exists on more than one bus, do not attribute them to one bus from the metric alone: corroborate with that rule's DLQ, the target's own logs, or the newer namespace.

**A missing datapoint is not a measured zero.** EventBridge sends many of these metrics (`Invocations`, `FailedInvocations`, `InvocationsSentToDlq`, and others) only when they are non-zero, a minute's datapoint can arrive late or not at all, and `TriggeredRules` does not appear until a rule first fires. No datapoints can mean no traffic, or the wrong account, region, namespace or dimension set. Treat "no failures" as established only when the same query returns datapoints for a sibling metric (for example `Invocations` > 0 alongside no `FailedInvocations`) over the same period and dimensions.

Worked example: rules named `orders-created` exist on the default bus and on the Classic custom bus `orders`, both in `123456789012`/`us-east-1`. The producer writes to `orders`. `get-metric-statistics --namespace AWS/Events --metric-name MatchedEvents --dimensions Name=RuleName,Value=orders-created` returns the **default** bus rule's matches (or nothing), not the one under investigation. The right query adds `Name=EventBusName,Value=orders`. What it returns decides the next step:

- **Datapoints with a `Sum` of 0** over a period when the producer's `PutEvents` to `orders` succeeded (`FailedEntryCount` 0) are a measured zero: events arrived and the rule matched none of them. Go to the pattern (Step 2).
- **No datapoints** is not a zero, so it does not point at the pattern yet. Corroborate first. Check that `list-metrics` shows `MatchedEvents` under `EventBusName=orders` and `RuleName=orders-created`. Check that the producer's logs show the call targeted `orders` in this account and region. Run `test-event-pattern` with the captured event against the rule's pattern. Only a `false` result from that test, with the event confirmed on the bus, establishes a pattern mismatch.
- **Datapoints only in `us-west-2`, or in a different account,** mean you were looking at the wrong bus all along.

## Step 1: Did the Event Reach the Bus?

Start with evidence that already exists. None of these change anything:

- Producer-side confirmation: `PutEvents` returns per-entry failures — check the producer's logs for `FailedEntryCount` and the logged event payload.
- Rule metrics: `MatchedEvents` and `TriggeredRules` for the rule in CloudWatch, using the namespace and dimension set from Step 0 (default bus: `--dimensions Name=RuleName,Value=<rule>`; Classic custom bus: `--dimensions Name=EventBusName,Value=<bus> Name=RuleName,Value=<rule>`). Measured zero matches while the producer reports success points at the pattern (Step 2); no datapoints at all is not yet zero (Step 0).
- Any existing archive on the bus (`aws events list-archives`), the target's DLQ, and the consumer's own logs.
- A captured or logged event plus the rule's pattern, checked with `aws events test-event-pattern` (Step 2). This is usually enough to find the mismatch.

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

Test the pattern without deploying anything:

```bash
aws events test-event-pattern --event-pattern file://pattern.json --event file://event.json
```

This is a **remote, read-only API call**, not a local check: it sends the pattern and the event to the EventBridge endpoint in the selected region, so it needs network access and credentials allowed `events:TestEventPattern`. It creates nothing, publishes nothing and reaches no rule or target, so it needs no opt-in. The event is still sent to AWS, so use the captured event only where sending it to the account's own EventBridge endpoint is acceptable, and redact personal or secret fields otherwise (`detail` values the pattern does not constrain can be replaced). The event must be a complete envelope (`id`, `source`, `detail-type`, `account`, `time`, `region`, `resources`, `detail`).

Where rules live in IaC (rules.json files, Terraform), fix the source file, not the console.

## Step 3: Cross-Bus Routing

Bus-to-bus forwarding needs three things, and each missing one fails silently:

1. A rule on the source bus whose **target is the destination bus ARN**.
2. An IAM **role on that target** allowing `events:PutEvents` to the destination bus (targets to another bus don't use resource policies alone).
3. The destination bus **resource policy** allowing the source account/rule if crossing accounts.

Then the destination bus needs its own rule — matching on it repeats Step 2 there. Remember the envelope: a forwarded event keeps its original `source`/`detail-type` — rules on the second bus match the original fields, not anything about the forwarding.

## Step 4: Did the Target Get Invoked, and Did It Fail?

The rule matching is not the same as the target succeeding:

- `aws cloudwatch get-metric-statistics` (or the console) for the rule's `Invocations` and `FailedInvocations` metrics, with the namespace and dimensions from Step 0: invocations>0 with failures>0 means routing works and the target/permissions/transformer is broken. Invocations>0 and no `FailedInvocations` datapoints means none failed only because `FailedInvocations` is sent only when non-zero; mind its `RuleName`-only dimension when rule names repeat across buses. On a newer Custom Event Bus, read `TargetInvocations`, `EventsDropped` and `OnFailureDestinationDelivered` in `AWS/EventsV2` instead.
- Check the rule target's **DLQ** if configured — failed events with error codes land there.
- Target permission failures (EventBridge not allowed to `states:StartExecution` / `lambda:InvokeFunction`) show as FailedInvocations. See the IAM playbook.

## Step 5: Input Transformers

A transformer that produces output the target rejects fails at invocation, after a successful match:

- Every `<placeholder>` in the template must exist in `InputPathsMap`, and every referenced path must exist in the actual event — a missing path yields literal `<placeholder>` text or invalid JSON.
- The output must be the exact shape the target expects (Step Functions input schema, Lambda event contract). Validate by taking the captured event from Step 1, applying the transform by hand, and checking the result against what the target's first state/handler reads.
- Quoting: `"<field>"` produces a JSON string; bare `<field>` splices raw JSON. Mixing these up produces double-quoted strings or broken JSON.

## Verify

Confirm the fix at the error surface. The cheapest check is the next real event and the rule's `Invocations`/`FailedInvocations` metrics (same account, region, namespace and dimensions as in Step 0), or the target's own effect (execution started, log line written). Publishing a test event end-to-end is a live action: do it only with the user's agreement, with synthetic data, knowing which consumers it reaches. If you created any debug rule, target, log group or resource policy, remove it and confirm it is gone, even if the investigation was abandoned partway.
