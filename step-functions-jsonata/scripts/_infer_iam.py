"""
Infer an execution-role IAM policy from the Task Resource ARNs used in an ASL
document.

One resolver (`resolve`) serves the validator's preview and every deploy
emitter, so they cannot disagree. For each Task, Map ItemReader/ResultWriter
and Distributed Map it returns either a grant (actions + resources) or an
*unresolved* entry naming the state path and Resource. Nothing is papered over
with a placeholder action: emitters refuse to write a deployment-ready policy
while anything is unresolved, unless the caller supplies the missing
statements (`--extra-iam`) or explicitly accepts the gap
(`--allow-unresolved-iam`).

Resources are scoped when the target is a static literal in `Arguments`
(a Lambda function ARN or name, a DynamoDB table, an SNS topic, an SQS queue
URL, a nested state machine, a Bedrock model ARN, S3 bucket/key/prefix).
Anything computed by JSONata (`{% ... %}`) or filled at deploy time
(`${Placeholder}`) cannot be known here and falls back to "*". Always review
the emitted policy before deploying; KMS keys and resource-based policies are
not covered.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from typing import Callable, Optional

import _arn


@dataclass
class Grant:
    path: str
    resource: str
    actions: list[str]
    resources: list[str] = field(default_factory=lambda: ["*"])
    conditions: dict = field(default_factory=dict)


@dataclass
class Unresolved:
    path: str
    resource: str
    reason: str


@dataclass
class Permissions:
    grants: list[Grant] = field(default_factory=list)
    unresolved: list[Unresolved] = field(default_factory=list)


# -- The state machine's own ARN -----------------------------------------
# A Distributed Map needs states:StartExecution on its own state machine and
# states:DescribeExecution on its executions (AWS Step Functions developer
# guide, "IAM policies for using Distributed Map states"). The definition
# does not contain its own name or ARN, so the policy carries these markers.
# They read as a pattern in the validator's preview; emitters must replace
# them (bind_self) because each IaC tool spells partition, region and
# account differently.
SELF_STATE_MACHINE = "arn:${Partition}:states:${Region}:${AccountId}:stateMachine:${StateMachineName}"
SELF_EXECUTIONS = "arn:${Partition}:states:${Region}:${AccountId}:execution:${StateMachineName}:*"


def self_arns(prefix: str, name: str, suffix: str = "") -> dict[str, str]:
    """Marker -> replacement for an ARN spelled `prefix + stateMachine:name`,
    where `prefix` already holds the tool's own "arn:<partition>:states:
    <region>:<account>:" expression."""
    return {SELF_STATE_MACHINE: f"{prefix}stateMachine:{name}{suffix}",
            SELF_EXECUTIONS: f"{prefix}execution:{name}:*{suffix}"}


def bind_self(policy: dict, replacements: dict[str, object]) -> dict:
    """Replace the SELF_* markers in every statement's Resource. A
    replacement may be any JSON value (e.g. a CloudFormation Fn::Sub)."""
    def swap(r):
        return replacements.get(r, r) if isinstance(r, str) else r
    for st in policy["Statement"]:
        res = st.get("Resource")
        st["Resource"] = [swap(r) for r in res] if isinstance(res, list) else swap(res)
    return policy


def assert_bound(text: str) -> str:
    """Fail an emitter that would write an unreplaced SELF_* marker."""
    if "${StateMachineName}" in text:
        raise SystemExit("internal error: state machine ARN marker left in emitted policy")
    return text


# -- Static-value helpers -------------------------------------------------

def _static(value: object) -> Optional[str]:
    """A literal string usable in a policy: not JSONata, not a ${Placeholder}."""
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("{%") or "${" in value:
        return None
    return value


def _partition(resource: str) -> str:
    m = re.match(r"^arn:(aws[a-z\-]*):", resource)
    return m.group(1) if m else "aws"


def _lambda_resources(fn: Optional[str], partition: str) -> list[str]:
    """Function ARN (or name) → the ARNs lambda:InvokeFunction needs.
    An unqualified function also needs `:*` so versions/aliases work."""
    if not fn:
        return ["*"]
    if fn.startswith("arn:"):
        arn = fn
    elif re.fullmatch(r"[A-Za-z0-9\-_]+(:[A-Za-z0-9\-_$]+)?", fn):
        arn = f"arn:{partition}:lambda:*:*:function:{fn}"
    else:
        return ["*"]
    qualified = len(arn.split(":")) > 7
    return [arn] if qualified else [arn, f"{arn}:*"]


def _arg(state: dict, key: str) -> Optional[str]:
    args = state.get("Arguments")
    return _static(args.get(key)) if isinstance(args, dict) else None


# -- Scopers: (state, resource) -> resource ARNs -------------------------

def _scope_lambda_invoke(state: dict, resource: str) -> list[str]:
    return _lambda_resources(_arg(state, "FunctionName"), _partition(resource))


def _scope_ddb(state: dict, resource: str) -> list[str]:
    table = _arg(state, "TableName")
    if not table:
        return ["*"]
    if table.startswith("arn:"):
        return [table]
    return [f"arn:{_partition(resource)}:dynamodb:*:*:table/{table}"]


def _scope_ddb_query(state: dict, resource: str) -> list[str]:
    # Query/Scan may target an index; grant the table and its indexes.
    base = _scope_ddb(state, resource)
    return base if base == ["*"] else [base[0], f"{base[0]}/index/*"]


def _scope_arg_arn(key: str) -> Callable[[dict, str], list[str]]:
    def scope(state: dict, resource: str) -> list[str]:
        v = _arg(state, key)
        return [v] if v and v.startswith("arn:") else ["*"]
    return scope


def _scope_sqs(state: dict, resource: str) -> list[str]:
    url = _arg(state, "QueueUrl")
    m = re.fullmatch(r"https://sqs\.([a-z0-9\-]+)\.amazonaws\.com(?:\.cn)?/(\d{12})/([A-Za-z0-9\-_.]+)",
                     url or "")
    if not m:
        return ["*"]
    return [f"arn:{_partition(resource)}:sqs:{m.group(1)}:{m.group(2)}:{m.group(3)}"]


def _wildcard(state: dict, resource: str) -> list[str]:
    return ["*"]


# -- Mapping table ---------------------------------------------------------

# (regex on Resource, IAM actions, scoper). First match wins.
_P = r"^arn:aws[a-z\-]*:states:::"
_RULES: list[tuple[re.Pattern[str], list[str], Callable[[dict, str], list[str]]]] = [
    (re.compile(_P + r"lambda:invoke(\.waitForTaskToken)?$"),
     ["lambda:InvokeFunction"], _scope_lambda_invoke),

    (re.compile(_P + r"states:startExecution\.sync(:2)?$"),
     ["states:StartExecution", "states:DescribeExecution", "states:StopExecution",
      "events:PutTargets", "events:PutRule", "events:DescribeRule"], _wildcard),
    (re.compile(_P + r"states:startExecution(\.waitForTaskToken)?$"),
     ["states:StartExecution"], _scope_arg_arn("StateMachineArn")),

    (re.compile(_P + r"(aws-sdk:)?dynamodb:getItem$"), ["dynamodb:GetItem"], _scope_ddb),
    (re.compile(_P + r"(aws-sdk:)?dynamodb:putItem$"), ["dynamodb:PutItem"], _scope_ddb),
    (re.compile(_P + r"(aws-sdk:)?dynamodb:updateItem$"), ["dynamodb:UpdateItem"], _scope_ddb),
    (re.compile(_P + r"(aws-sdk:)?dynamodb:deleteItem$"), ["dynamodb:DeleteItem"], _scope_ddb),
    (re.compile(_P + r"aws-sdk:dynamodb:query$"), ["dynamodb:Query"], _scope_ddb_query),
    (re.compile(_P + r"aws-sdk:dynamodb:scan$"), ["dynamodb:Scan"], _scope_ddb_query),

    (re.compile(_P + r"sns:publish(\.waitForTaskToken)?$"),
     ["sns:Publish"], _scope_arg_arn("TopicArn")),
    (re.compile(_P + r"sqs:sendMessage(\.waitForTaskToken)?$"),
     ["sqs:SendMessage"], _scope_sqs),

    (re.compile(_P + r"events:putEvents(\.waitForTaskToken)?$"), ["events:PutEvents"], _wildcard),

    (re.compile(_P + r"ecs:runTask\.sync$"),
     ["ecs:RunTask", "ecs:StopTask", "ecs:DescribeTasks", "iam:PassRole",
      "events:PutTargets", "events:PutRule", "events:DescribeRule"], _wildcard),
    (re.compile(_P + r"ecs:runTask(\.waitForTaskToken)?$"), ["ecs:RunTask", "iam:PassRole"], _wildcard),

    (re.compile(_P + r"batch:submitJob\.sync(:2)?$"),
     ["batch:SubmitJob", "batch:DescribeJobs", "batch:TerminateJob",
      "events:PutTargets", "events:PutRule", "events:DescribeRule"], _wildcard),

    (re.compile(_P + r"glue:startJobRun\.sync$"),
     ["glue:StartJobRun", "glue:GetJobRun", "glue:GetJobRuns", "glue:BatchStopJobRun"], _wildcard),
    (re.compile(_P + r"glue:startJobRun(\.waitForTaskToken)?$"), ["glue:StartJobRun"], _wildcard),

    (re.compile(_P + r"sagemaker:createTrainingJob\.sync$"),
     ["sagemaker:CreateTrainingJob", "sagemaker:DescribeTrainingJob",
      "sagemaker:StopTrainingJob", "iam:PassRole",
      "events:PutTargets", "events:PutRule", "events:DescribeRule"], _wildcard),

    (re.compile(_P + r"athena:startQueryExecution\.sync$"),
     ["athena:StartQueryExecution", "athena:GetQueryExecution",
      "athena:GetQueryResults", "athena:StopQueryExecution"], _wildcard),

    # Optimised Bedrock integration
    (re.compile(_P + r"bedrock:invokeModel$"),
     ["bedrock:InvokeModel"], _scope_arg_arn("ModelId")),

    (re.compile(_P + r"apigateway:invoke(\.waitForTaskToken)?$"), ["execute-api:Invoke"], _wildcard),

]

# Generic AWS SDK integration: arn:aws:states:::aws-sdk:SVC:ACTION
_SDK = re.compile(_P + r"aws-sdk:([a-z0-9\-]+):([a-zA-Z0-9]+)(\.waitForTaskToken)?$")

# SDK service names whose IAM prefix differs. Names from
# https://docs.aws.amazon.com/step-functions/latest/dg/supported-services-awssdk.html
_SDK_IAM_PREFIX = {
    "bedrockruntime": "bedrock",
    "sfn": "states",
    "cloudwatchlogs": "logs",
    "elasticloadbalancingv2": "elasticloadbalancing",
    "efs": "elasticfilesystem",
    "eventbridge": "events",
    "sesv2": "ses",
}


def _s3_object(state: dict, resource: str) -> list[str]:
    bucket, key = _arg(state, "Bucket"), _arg(state, "Key")
    if not bucket:
        return ["*"]
    return [f"arn:{_partition(resource)}:s3:::{bucket}/{key if key else '*'}"]


def _s3_bucket(state: dict, resource: str) -> list[str]:
    bucket = _arg(state, "Bucket")
    return [f"arn:{_partition(resource)}:s3:::{bucket}"] if bucket else ["*"]


def _versioned(plain: str, versioned: str) -> Callable[[dict], list[str]]:
    """S3 authorises a request for a specific VersionId with the *Version
    action. The VersionId may be computed, so its presence is what counts."""
    def actions(state: dict) -> list[str]:
        args = state.get("Arguments")
        has_version = isinstance(args, dict) and "VersionId" in args
        return [plain, versioned] if has_version else [plain]
    return actions


def _fixed(*actions: str) -> Callable[[dict], list[str]]:
    return lambda state: list(actions)


# SDK integrations with a verified IAM mapping, keyed by (IAM prefix, SDK
# action). The IAM action often differs from the API name: HeadObject is
# authorised by s3:GetObject and ListObjectsV2 by s3:ListBucket, so the
# capitalised API name would be an action that does not exist. Anything not
# listed here (or in _RULES) is reported as unresolved rather than guessed.
# Sources: the Amazon S3 API reference permission notes for each operation,
# and the Amazon Bedrock Converse API reference.
_SDK_ACTIONS: dict[tuple[str, str], tuple[Callable[[dict], list[str]],
                                          Callable[[dict, str], list[str]]]] = {
    ("s3", "getObject"): (_versioned("s3:GetObject", "s3:GetObjectVersion"), _s3_object),
    ("s3", "headObject"): (_versioned("s3:GetObject", "s3:GetObjectVersion"), _s3_object),
    ("s3", "putObject"): (_fixed("s3:PutObject"), _s3_object),
    ("s3", "deleteObject"): (_versioned("s3:DeleteObject", "s3:DeleteObjectVersion"), _s3_object),
    ("s3", "listObjectsV2"): (_fixed("s3:ListBucket"), _s3_bucket),
    ("s3", "listObjects"): (_fixed("s3:ListBucket"), _s3_bucket),
    ("bedrock", "invokeModel"): (_fixed("bedrock:InvokeModel"), _scope_arg_arn("ModelId")),
    ("bedrock", "converse"): (_fixed("bedrock:InvokeModel"), _scope_arg_arn("ModelId")),
    ("bedrock", "invokeModelWithResponseStream"):
        (_fixed("bedrock:InvokeModelWithResponseStream"), _scope_arg_arn("ModelId")),
    ("bedrock", "converseStream"):
        (_fixed("bedrock:InvokeModelWithResponseStream"), _scope_arg_arn("ModelId")),
}

_DIRECT_LAMBDA = re.compile(r"^arn:aws[a-z\-]*:lambda:[a-z0-9\-]+:\d{12}:function:[A-Za-z0-9\-_]+(:[A-Za-z0-9\-_$]+)?$")


_HTTP_INVOKE = re.compile(_P + r"http:invoke$")


def _resolve_http(path: str, state: dict, resource: str, out: Permissions) -> None:
    """HTTP Task: the AWS HTTP Task page lists states:InvokeHTTPEndpoint (on
    the state machine's own ARN, optionally limited by the states:HTTPMethod
    and states:HTTPEndpoint condition keys), events:RetrieveConnectionCredentials
    on the connection, and Secrets Manager reads on the connection's secret."""
    p = _partition(resource)
    args = state.get("Arguments") if isinstance(state.get("Arguments"), dict) else {}
    cond: dict = {}
    method = _static(args.get("Method"))
    if method:
        cond.setdefault("StringEquals", {})["states:HTTPMethod"] = method
    endpoint = _static(args.get("ApiEndpoint"))
    if endpoint and "QueryParameters" not in args:
        # With QueryParameters the endpoint the condition sees may differ from
        # ApiEndpoint, so only an endpoint used as written is pinned.
        cond.setdefault("StringEquals", {})["states:HTTPEndpoint"] = endpoint
    out.grants.append(Grant(path, resource, ["states:InvokeHTTPEndpoint"],
                            [SELF_STATE_MACHINE], cond))
    # The connection can be named in InvocationConfig (which AWS recommends
    # for public and private HTTPS calls) or in Authentication. Grant every
    # literal connection ARN; any computed one widens the grant to "*".
    conns: list[str] = []
    computed = False
    for block in ("InvocationConfig", "Authentication"):
        cfg = args.get(block)
        if not isinstance(cfg, dict) or "ConnectionArn" not in cfg:
            continue
        conn = _static(cfg.get("ConnectionArn"))
        if conn and conn.startswith("arn:"):
            if conn not in conns:
                conns.append(conn)
        else:
            computed = True
    out.grants.append(Grant(path, resource, ["events:RetrieveConnectionCredentials"],
                            conns if conns and not computed else ["*"]))
    out.grants.append(Grant(path, resource,
                            ["secretsmanager:GetSecretValue", "secretsmanager:DescribeSecret"],
                            [f"arn:{p}:secretsmanager:*:*:secret:events!connection/*"]))


def _resolve_task(path: str, state: dict, resource: str, out: Permissions) -> None:
    if _arn.integration_pattern(resource) == _arn.ACTIVITY:
        return  # the worker polls the activity; the execution role needs nothing
    if _HTTP_INVOKE.match(resource):
        _resolve_http(path, state, resource, out)
        return
    if _DIRECT_LAMBDA.match(resource):
        out.grants.append(Grant(path, resource, ["lambda:InvokeFunction"],
                                _lambda_resources(resource, _partition(resource))))
        return
    for pattern, actions, scoper in _RULES:
        if pattern.match(resource):
            out.grants.append(Grant(path, resource, list(actions), scoper(state, resource)))
            return
    m = _SDK.match(resource)
    if m:
        service, action = m.group(1), m.group(2)
        prefix = _SDK_IAM_PREFIX.get(service, service)
        mapped = _SDK_ACTIONS.get((prefix, action))
        if mapped:
            actions, scoper = mapped
            out.grants.append(Grant(path, resource, actions(state), scoper(state, resource)))
            return
        guess = f"{prefix}:{action[:1].upper()}{action[1:]}"
        out.unresolved.append(Unresolved(
            path, resource,
            f"no verified IAM mapping for this SDK action; the API name suggests {guess}, "
            "which may not exist or may not be enough (check the Service Authorization "
            "Reference)"))
        return
    out.unresolved.append(Unresolved(path, resource, "no IAM mapping for this Resource"))


def _s3_bucket_arn(bucket: str, partition: str) -> str:
    return f"arn:{partition}:s3:::{bucket}"


def _resolve_reader(path: str, reader: dict, out: Permissions) -> None:
    resource = reader.get("Resource")
    if not isinstance(resource, str):
        return
    p = _partition(resource)
    args = reader.get("Arguments") if isinstance(reader.get("Arguments"), dict) else {}
    bucket, key, prefix = (_static(args.get(k)) for k in ("Bucket", "Key", "Prefix"))
    if re.match(_P + r"s3:getObject$", resource):
        res = [f"{_s3_bucket_arn(bucket, p)}/{key}"] if bucket and key else ["*"]
        out.grants.append(Grant(path, resource, ["s3:GetObject"], res))
    elif re.match(_P + r"s3:listObjectsV2$", resource):
        out.grants.append(Grant(path, resource, ["s3:ListBucket"],
                                [_s3_bucket_arn(bucket, p)] if bucket else ["*"]))
        objects = f"{_s3_bucket_arn(bucket, p)}/{prefix or ''}*" if bucket else "*"
        out.grants.append(Grant(path, resource, ["s3:GetObject"], [objects]))
    else:
        out.unresolved.append(Unresolved(path, resource, "unsupported ItemReader Resource"))


def _resolve_writer(path: str, writer: dict, out: Permissions) -> None:
    resource = writer.get("Resource")
    if not isinstance(resource, str):
        return
    if not re.match(_P + r"s3:putObject$", resource):
        out.unresolved.append(Unresolved(path, resource, "unsupported ResultWriter Resource"))
        return
    args = writer.get("Arguments") if isinstance(writer.get("Arguments"), dict) else {}
    bucket, prefix = _static(args.get("Bucket")), _static(args.get("Prefix"))
    res = (f"{_s3_bucket_arn(bucket, _partition(resource))}/{prefix.rstrip('/') + '/' if prefix else ''}*"
           if bucket else "*")
    out.grants.append(Grant(path, resource,
                            ["s3:PutObject", "s3:GetObject", "s3:ListMultipartUploadParts",
                             "s3:AbortMultipartUpload"], [res]))


def _walk(machine: dict, path: str, out: Permissions) -> None:
    states = machine.get("States") or {}
    if not isinstance(states, dict):
        return
    for name, state in states.items():
        if not isinstance(state, dict):
            continue
        sp = f"{path}.States.{name}"
        t = state.get("Type")
        if t == "Task":
            resource = state.get("Resource")
            if isinstance(resource, str):
                _resolve_task(sp, state, resource, out)
        elif t == "Parallel":
            for i, branch in enumerate(state.get("Branches") or []):
                if isinstance(branch, dict):
                    _walk(branch, f"{sp}.Branches[{i}]", out)
        elif t == "Map":
            proc = state.get("ItemProcessor") or {}
            if isinstance(proc, dict):
                _walk(proc, f"{sp}.ItemProcessor", out)
                cfg = proc.get("ProcessorConfig") or {}
                if cfg.get("Mode") == "DISTRIBUTED":
                    # The parent starts and describes child executions of
                    # itself. Its own ARN is not in the definition, so the
                    # grant names it with SELF_* markers that every emitter
                    # replaces with its own syntax (bind_self).
                    out.grants.append(Grant(sp, "Distributed Map",
                                            ["states:StartExecution", "states:DescribeExecution"],
                                            [SELF_STATE_MACHINE, SELF_EXECUTIONS]))
            if isinstance(state.get("ItemReader"), dict):
                _resolve_reader(f"{sp}.ItemReader", state["ItemReader"], out)
            if isinstance(state.get("ResultWriter"), dict):
                _resolve_writer(f"{sp}.ResultWriter", state["ResultWriter"], out)


def resolve(doc: dict) -> Permissions:
    out = Permissions()
    if isinstance(doc, dict):
        _walk(doc, "$", out)
    return out


# -- Policy construction ---------------------------------------------------

_LOGGING = {
    "Sid": "CloudWatchLogs",
    "Effect": "Allow",
    "Action": [
        "logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery",
        "logs:DeleteLogDelivery", "logs:ListLogDeliveries", "logs:PutResourcePolicy",
        "logs:DescribeResourcePolicies", "logs:DescribeLogGroups", "logs:PutLogEvents",
    ],
    "Resource": "*",
}
_XRAY = {
    "Sid": "XRay",
    "Effect": "Allow",
    "Action": ["xray:PutTraceSegments", "xray:PutTelemetryRecords",
               "xray:GetSamplingRules", "xray:GetSamplingTargets"],
    "Resource": "*",
}


def _resource_value(resources: list[str]):
    return resources[0] if len(resources) == 1 else resources


def build_policy(perms: Permissions, include_logging: bool = True,
                 include_xray: bool = True) -> dict:
    """PolicyDocument for the resolved grants only. Identical grants
    (same actions and resources) are merged into one statement."""
    statements: list[dict] = []
    seen: dict[tuple, dict] = {}
    for g in perms.grants:
        key = (tuple(g.actions), tuple(g.resources), json.dumps(g.conditions, sort_keys=True))
        if key in seen:
            continue
        stmt = {
            "Sid": _sid_safe(g.path.rsplit(".States.", 1)[-1]),
            "Effect": "Allow",
            "Action": list(g.actions),
            "Resource": _resource_value(g.resources),
        }
        if g.conditions:
            stmt["Condition"] = g.conditions
        seen[key] = stmt
        statements.append(stmt)
    if include_logging:
        statements.append(dict(_LOGGING))
    if include_xray:
        statements.append(dict(_XRAY))
    return {"Version": "2012-10-17", "Statement": unique_sids(statements)}


def unique_sids(statements: list[dict]) -> list[dict]:
    """Make every Sid alphanumeric and unique across the whole policy, as IAM
    requires. The built-in CloudWatchLogs and XRay statements keep their
    names; any other statement whose sanitised Sid is taken gets the lowest
    free numeric suffix (GetItem, GetItem2, ...). Deterministic for a given
    input order."""
    def builtin(st: dict) -> bool:
        return any(st.get("Sid") == b["Sid"] and st.get("Action") == b["Action"]
                   for b in (_LOGGING, _XRAY))

    taken = {st["Sid"] for st in statements if builtin(st)}
    for st in statements:
        if "Sid" not in st or builtin(st):
            continue
        base = _sid_safe(str(st["Sid"]))
        sid, n = base, 2
        while sid in taken:
            sid, n = f"{base}{n}", n + 1
        taken.add(sid)
        st["Sid"] = sid
    return statements


def infer_policy(doc: dict, include_logging: bool = True,
                 include_xray: bool = True) -> dict:
    """PolicyDocument for everything that could be resolved. Use `resolve`
    to see what could not."""
    return build_policy(resolve(doc), include_logging, include_xray)


_SID_SAFE = re.compile(r"[^A-Za-z0-9]")


def _sid_safe(s: str) -> str:
    return _SID_SAFE.sub("", s) or "Unnamed"


# -- Emitter support -------------------------------------------------------

EXIT_UNRESOLVED = 2


def add_emit_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--extra-iam",
                    help="JSON file of IAM statements to add to the execution-role policy. "
                         "A list of statements or a policy document is added as is and does "
                         "not clear unresolved permissions. To resolve them, use an object "
                         'whose "Resolves" maps each unresolved state path (as reported, e.g. '
                         '"$.States.Copy") to the statements that cover it; an optional '
                         '"Statement" list is added as well.')
    ap.add_argument("--allow-unresolved-iam", action="store_true",
                    help="emit even though some permissions are still unresolved; "
                         "the role will lack them until you add them")


def _check_statements(stmts: object, where: str) -> list[dict]:
    if isinstance(stmts, dict):
        stmts = [stmts]
    if not isinstance(stmts, list) or not all(isinstance(s, dict) for s in stmts):
        raise SystemExit(f"--extra-iam {where}: expected a list of statements")
    for s in stmts:
        if not s.get("Action") and not s.get("NotAction"):
            raise SystemExit(f"--extra-iam {where}: every statement needs an Action")
    return stmts


def _load_extra(path: Optional[str]) -> tuple[list[dict], dict[str, list[dict]]]:
    """(statements to add, {state path: statements that resolve it})."""
    if not path:
        return [], {}
    with open(path) as f:
        data = json.load(f)
    if isinstance(data, list):
        return _check_statements(data, path), {}
    if not isinstance(data, dict):
        raise SystemExit(f"--extra-iam {path}: expected a list, a policy document or an "
                         'object with "Resolves"')
    additive = _check_statements(data.get("Statement", []), path)
    resolves = data.get("Resolves", {})
    if not isinstance(resolves, dict):
        raise SystemExit(f'--extra-iam {path}: "Resolves" must map state paths to statements')
    return additive, {k: _check_statements(v, f"{path} Resolves[{k!r}]")
                      for k, v in resolves.items()}


def policy_for_emit(doc: dict, args: argparse.Namespace, include_logging: bool = True,
                    include_xray: bool = True) -> dict:
    """Build the policy an emitter writes, or exit if any unresolved
    permission is neither resolved by path in --extra-iam nor explicitly
    accepted. Extra statements are always added; only a "Resolves" entry
    for that exact state path clears an unresolved permission."""
    perms = resolve(doc)
    additive, resolves = _load_extra(getattr(args, "extra_iam", None))
    unresolved_paths = {u.path for u in perms.unresolved}
    for path in resolves:
        if path not in unresolved_paths:
            print(f"WARNING: --extra-iam resolves {path}, which has no unresolved permission; "
                  "its statements are still added", file=sys.stderr)
    remaining = [u for u in perms.unresolved if u.path not in resolves]
    if remaining:
        lines = "\n".join(f"  {u.path}: {u.resource} ({u.reason})" for u in remaining)
        if not getattr(args, "allow_unresolved_iam", False):
            print("ERROR: could not infer IAM permissions for:\n" + lines + "\n"
                  'Supply them in --extra-iam under "Resolves", keyed by these state paths, '
                  "or pass --allow-unresolved-iam to emit a role that lacks them.",
                  file=sys.stderr)
            raise SystemExit(EXIT_UNRESOLVED)
        print("WARNING: --allow-unresolved-iam: the role lacks permissions for:\n" + lines,
              file=sys.stderr)
    policy = build_policy(perms, include_logging, include_xray)
    extra = additive + [st for path in resolves for st in resolves[path]]
    policy["Statement"] = unique_sids(policy["Statement"] + [dict(st) for st in extra])
    return policy


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: _infer_iam.py <path-to-asl.json>", file=sys.stderr)
        sys.exit(2)
    with open(sys.argv[1]) as f:
        doc = json.load(f)
    perms = resolve(doc)
    print(json.dumps(build_policy(perms), indent=2))
    for u in perms.unresolved:
        print(f"UNRESOLVED {u.path}: {u.resource} ({u.reason})", file=sys.stderr)
    sys.exit(1 if perms.unresolved else 0)
