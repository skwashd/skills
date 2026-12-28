"""IAM inference resolves known patterns, scopes static targets,
and every emitter refuses to drop unresolved permissions silently."""
from __future__ import annotations

import argparse
import json

import pytest

import _infer_iam
import emit_cdk
import emit_cli
import emit_cloudformation
import emit_sam
import emit_terraform

FN = "arn:aws:lambda:us-east-1:123456789012:function:score"


def _task(resource, args=None, **extra):
    st = {"Type": "Task", "Resource": resource, "TimeoutSeconds": 30, "End": True, **extra}
    if args is not None:
        st["Arguments"] = args
    return st


def _machine(**states):
    names = list(states)
    for i, n in enumerate(names[:-1]):
        states[n].pop("End", None)
        states[n]["Next"] = names[i + 1]
    return {"QueryLanguage": "JSONata", "StartAt": names[0], "States": states}


def _grants(doc):
    perms = _infer_iam.resolve(doc)
    return {g.path.rsplit(".", 1)[-1]: g for g in perms.grants}, perms.unresolved


def test_direct_lambda_arn_is_granted_and_scoped():
    g, unresolved = _grants(_machine(Score=_task(FN)))
    assert not unresolved
    assert g["Score"].actions == ["lambda:InvokeFunction"]
    assert g["Score"].resources == [FN, f"{FN}:*"]


def test_lambda_invoke_scopes_static_function_name():
    g, _ = _grants(_machine(A=_task("arn:aws:states:::lambda:invoke", {"FunctionName": f"{FN}:live"})))
    assert g["A"].resources == [f"{FN}:live"]


@pytest.mark.parametrize("fn", ["{% $states.input.fn %}", "${ScoreFnArn}"])
def test_dynamic_function_name_stays_wildcard(fn):
    g, _ = _grants(_machine(A=_task("arn:aws:states:::lambda:invoke", {"FunctionName": fn})))
    assert g["A"].resources == ["*"]


def test_bedrock_optimised_and_sdk():
    model = "arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-text-express-v1"
    g, unresolved = _grants(_machine(
        Opt=_task("arn:aws:states:::bedrock:invokeModel", {"ModelId": model}),
        Sdk=_task("arn:aws:states:::aws-sdk:bedrockruntime:invokeModel"),
        Conv=_task("arn:aws:states:::aws-sdk:bedrockruntime:converse"),
    ))
    assert not unresolved
    assert g["Opt"].actions == ["bedrock:InvokeModel"] and g["Opt"].resources == [model]
    assert g["Sdk"].actions == ["bedrock:InvokeModel"]
    assert g["Conv"].actions == ["bedrock:InvokeModel"]


def test_unmapped_sdk_action_is_unresolved_with_prefix_mapped_hint():
    # sfn is the SDK name, states the IAM prefix: the hint uses the IAM one,
    # but a hint never becomes a grant.
    g, unresolved = _grants(_machine(A=_task("arn:aws:states:::aws-sdk:sfn:listStateMachines")))
    assert "A" not in g
    [u] = unresolved
    assert u.path == "$.States.A" and "states:ListStateMachines" in u.reason


def test_distributed_map_s3_reader_writer_and_child_starts():
    doc = _machine(M={
        "Type": "Map", "End": True, "MaxConcurrency": 10,
        "ItemReader": {"Resource": "arn:aws:states:::s3:listObjectsV2",
                       "Arguments": {"Bucket": "in-bucket", "Prefix": "data/"}},
        "ResultWriter": {"Resource": "arn:aws:states:::s3:putObject",
                         "Arguments": {"Bucket": "out-bucket", "Prefix": "runs"}},
        "ItemProcessor": {"ProcessorConfig": {"Mode": "DISTRIBUTED", "ExecutionType": "EXPRESS"},
                          "StartAt": "Leaf", "States": {"Leaf": {"Type": "Pass", "End": True}}},
    })
    perms = _infer_iam.resolve(doc)
    assert not perms.unresolved
    by_action = {a: g.resources for g in perms.grants for a in g.actions}
    assert by_action["s3:ListBucket"] == ["arn:aws:s3:::in-bucket"]
    assert "arn:aws:s3:::in-bucket/data/*" in [r for g in perms.grants if "s3:GetObject" in g.actions
                                               and g.path.endswith("ItemReader") for r in g.resources]
    assert by_action["s3:PutObject"] == ["arn:aws:s3:::out-bucket/runs/*"]
    assert "s3:AbortMultipartUpload" in by_action
    assert "states:StartExecution" in by_action


def test_activity_needs_no_grant_and_is_not_unresolved():
    g, unresolved = _grants(_machine(
        A=_task("arn:aws:states:us-east-1:123456789012:activity:review")))
    assert g == {} and unresolved == []


def test_unknown_resource_is_reported_with_its_path():
    doc = _machine(P={"Type": "Parallel", "End": True, "Branches": [
        {"StartAt": "X", "States": {"X": _task("arn:aws:states:::madeup:doThing")}}]})
    _, unresolved = _grants(doc)
    assert [(u.path, u.resource) for u in unresolved] == [
        ("$.States.P.Branches[0].States.X", "arn:aws:states:::madeup:doThing")]


UNKNOWN_DOC = _machine(
    Score=_task(FN),
    Mystery=_task("arn:aws:states:::madeup:doThing"),
)
EMITTERS = {
    "terraform": (emit_terraform, "state_machine.tf"),
    "cloudformation": (emit_cloudformation, "template.json"),
    "cli": (emit_cli, "policy.json"),
    "sam": (emit_sam, "template.yaml"),
    "cdk": (emit_cdk, None),
}


def _emit(mod, asl, out, *extra):
    argv = ["--asl", str(asl), "--name", "Sm", "--outdir", str(out), *extra]
    return mod.main(argv)


@pytest.mark.parametrize("name", EMITTERS)
def test_emitters_refuse_unresolved_permissions(name, tmp_path, write_asl):
    mod, _ = EMITTERS[name]
    with pytest.raises(SystemExit) as e:
        _emit(mod, write_asl(UNKNOWN_DOC), tmp_path / "out")
    assert e.value.code == _infer_iam.EXIT_UNRESOLVED


@pytest.mark.parametrize("name", EMITTERS)
def test_emitters_with_extra_iam_include_it_and_no_placeholders(name, tmp_path, write_asl):
    mod, _ = EMITTERS[name]
    extra = tmp_path / "extra.json"
    extra.write_text(json.dumps({"Resolves": {"$.States.Mystery": [
        {"Effect": "Allow", "Action": ["madeup:DoThing"], "Resource": "arn:aws:madeup:::thing/1"}]}}))
    out = tmp_path / "out"
    assert _emit(mod, write_asl(UNKNOWN_DOC), out, "--extra-iam", str(extra)) == 0
    text = "\n".join(p.read_text() for p in out.iterdir() if p.suffix in (".tf", ".json", ".yaml", ".ts"))
    assert "madeup:DoThing" in text
    assert "lambda:InvokeFunction" in text and FN in text
    assert "UNKNOWN" not in text and "add manually" not in text
    assert '"Action": []' not in text


def test_policy_for_emit_never_has_empty_actions():
    args = argparse.Namespace(extra_iam=None, allow_unresolved_iam=True)
    policy = _infer_iam.policy_for_emit(UNKNOWN_DOC, args)
    assert all(s["Action"] for s in policy["Statement"])
