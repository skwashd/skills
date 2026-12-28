"""HTTP Tasks get states:InvokeHTTPEndpoint on the state machine's own ARN,
limited to the method and endpoint when they are literal, alongside the
connection and secret grants. Every emitter binds the ARN in its own
syntax and leaves no marker behind."""
from __future__ import annotations

import json
import os
import subprocess

import pytest
import yaml

import _infer_iam
import emit_cdk
import emit_cli
import emit_cloudformation
import emit_sam
import emit_terraform

NAME = "orders-http"
CONN = "arn:aws:events:us-east-1:123456789012:connection/Stripe/81210c42-8af1-456b-9c4a-6ff02fc664ac"
ENDPOINT = "https://api.example.com/v1/orders"
SECRET = "arn:aws:secretsmanager:*:*:secret:events!connection/*"
CFN = "arn:${AWS::Partition}:states:${AWS::Region}:${AWS::AccountId}:"


def _http(endpoint=ENDPOINT, **extra):
    args = {"ApiEndpoint": endpoint, "Method": "POST",
            "Authentication": {"ConnectionArn": CONN}, **extra}
    return {"Type": "Task", "Resource": "arn:aws:states:::http:invoke", "Arguments": args}


def _doc(*states):
    names = [n for n, _ in states]
    out = {}
    for i, (n, st) in enumerate(states):
        st = dict(st)
        st["Next" if i + 1 < len(names) else "End"] = names[i + 1] if i + 1 < len(names) else True
        out[n] = st
    return {"QueryLanguage": "JSONata", "StartAt": names[0], "States": out}


DMAP = {"Type": "Map",
        "ItemProcessor": {"ProcessorConfig": {"Mode": "DISTRIBUTED", "ExecutionType": "STANDARD"},
                          "StartAt": "Leaf", "States": {"Leaf": {"Type": "Pass", "End": True}}}}
STATIC = _doc(("Call", _http()))


def _by_action(statements, action):
    [st] = [s for s in statements if action in s["Action"]]
    return st


def _emit(mod, doc, tmp_path, write_asl):
    out = tmp_path / "out"
    assert mod.main(["--asl", str(write_asl(doc)), "--name", NAME, "--outdir", str(out)]) == 0
    return out


def test_static_http_task_grants_invoke_with_conditions():
    perms = _infer_iam.resolve(STATIC)
    assert not perms.unresolved
    policy = _infer_iam.build_policy(perms, include_logging=False, include_xray=False)
    inv = _by_action(policy["Statement"], "states:InvokeHTTPEndpoint")
    assert inv["Action"] == ["states:InvokeHTTPEndpoint"]
    assert inv["Resource"] == _infer_iam.SELF_STATE_MACHINE
    assert inv["Condition"] == {"StringEquals": {"states:HTTPMethod": "POST",
                                                 "states:HTTPEndpoint": ENDPOINT}}
    assert _by_action(policy["Statement"], "events:RetrieveConnectionCredentials")["Resource"] == CONN
    assert _by_action(policy["Statement"], "secretsmanager:GetSecretValue")["Resource"] == SECRET


@pytest.mark.parametrize("doc", [
    _doc(("Call", _http("{% $states.input.url %}"))),
    _doc(("Call", _http(QueryParameters={"page": "1"}))),
], ids=["computed-endpoint", "query-parameters"])
def test_endpoint_condition_only_when_used_as_written(doc):
    policy = _infer_iam.build_policy(_infer_iam.resolve(doc), False, False)
    inv = _by_action(policy["Statement"], "states:InvokeHTTPEndpoint")
    assert inv["Condition"] == {"StringEquals": {"states:HTTPMethod": "POST"}}
    assert inv["Resource"] == _infer_iam.SELF_STATE_MACHINE


OTHER = "arn:aws:events:ap-southeast-2:123456789012:connection/example/abc"


def _conn_resource(args):
    task = {"Type": "Task", "Resource": "arn:aws:states:::http:invoke",
            "Arguments": {"ApiEndpoint": ENDPOINT, "Method": "GET", **args}}
    policy = _infer_iam.build_policy(_infer_iam.resolve(_doc(("Call", task))), False, False)
    return _by_action(policy["Statement"], "events:RetrieveConnectionCredentials")["Resource"]


@pytest.mark.parametrize("block", ["InvocationConfig", "Authentication"])
def test_literal_connection_is_scoped_in_either_block(block):
    assert _conn_resource({block: {"ConnectionArn": OTHER}}) == OTHER


@pytest.mark.parametrize("args,expected", [
    # InvocationConfig without an ARN must not hide Authentication's.
    ({"InvocationConfig": {}, "Authentication": {"ConnectionArn": CONN}}, CONN),
    ({"InvocationConfig": {"ConnectionArn": OTHER}, "Authentication": {"ConnectionArn": OTHER}}, OTHER),
    ({"InvocationConfig": {"ConnectionArn": OTHER}, "Authentication": {"ConnectionArn": CONN}},
     [OTHER, CONN]),
    ({"InvocationConfig": {"ConnectionArn": "{% $states.input.conn %}"},
      "Authentication": {"ConnectionArn": CONN}}, "*"),
    ({"InvocationConfig": "not-an-object", "Authentication": ["nor-this"]}, "*"),
    ({}, "*"),
], ids=["empty-invocation-config", "same-in-both", "different-in-each", "one-computed",
        "wrong-types", "none"])
def test_connection_blocks_combined(args, expected):
    assert _conn_resource(args) == expected


def test_cloudformation(tmp_path, write_asl):
    tpl = json.loads((_emit(emit_cloudformation, STATIC, tmp_path, write_asl) / "template.json").read_text())
    [role] = [r for r in tpl["Resources"].values() if r["Type"] == "AWS::IAM::Role"]
    stmts = role["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    inv = _by_action(stmts, "states:InvokeHTTPEndpoint")
    assert inv["Resource"] == {"Fn::Sub": f"{CFN}stateMachine:{NAME}"}
    assert inv["Condition"]["StringEquals"]["states:HTTPMethod"] == "POST"
    assert _by_action(stmts, "events:RetrieveConnectionCredentials")["Resource"] == CONN
    assert _by_action(stmts, "secretsmanager:DescribeSecret")["Resource"] == SECRET


def test_sam(tmp_path, write_asl):
    from test_emit_sam import _CfnLoader
    tpl = yaml.load((_emit(emit_sam, STATIC, tmp_path, write_asl) / "template.yaml").read_text(),
                    Loader=_CfnLoader)
    stmts = [s for p in tpl["Resources"]["StateMachine"]["Properties"]["Policies"]
             for s in p["Statement"]]
    assert _by_action(stmts, "states:InvokeHTTPEndpoint")["Resource"] == {
        "Fn::Sub": f"{CFN}stateMachine:{NAME}"}
    assert _by_action(stmts, "events:RetrieveConnectionCredentials")["Resource"] == CONN


def test_terraform(tmp_path, write_asl):
    tf = (_emit(emit_terraform, STATIC, tmp_path, write_asl) / "state_machine.tf").read_text()
    assert "${StateMachineName}" not in tf
    block = tf[tf.index('"states:InvokeHTTPEndpoint"'):]
    assert block.index("aws_sfn_state_machine.this.arn") < block.index('"states:HTTPMethod"')
    assert CONN in tf and SECRET in tf


def test_cdk(tmp_path, write_asl):
    [ts_file] = _emit(emit_cdk, STATIC, tmp_path, write_asl).glob("*.ts")
    ts = ts_file.read_text()
    [line] = [l for l in ts.splitlines() if "states:InvokeHTTPEndpoint" in l]
    assert f"stateMachine:{NAME}`" in line and "${StateMachineName}" not in ts
    assert CONN in ts


def test_cli_deploy_binds_the_machine(tmp_path, write_asl, fake_aws):
    out = _emit(emit_cli, STATIC, tmp_path, write_asl)
    fake_aws.reply("get-caller-identity", stdout="111122223333\tarn:aws:iam::111122223333:user/dev\n")
    fake_aws.reply("list-state-machines", stdout="")
    r = subprocess.run(["bash", "deploy.sh"], cwd=out, capture_output=True, text=True,
                       env={**os.environ, "AWS_REGION": "us-east-1"})
    assert r.returncode == 0, r.stderr
    [policy] = [json.loads(c) for c in fake_aws.file_args("put-role-policy")]
    inv = _by_action(policy["Statement"], "states:InvokeHTTPEndpoint")
    assert inv["Resource"] == f"arn:aws:states:us-east-1:111122223333:stateMachine:{NAME}"
    assert _by_action(policy["Statement"], "events:RetrieveConnectionCredentials")["Resource"] == CONN


def test_http_and_distributed_map_share_the_binding(tmp_path, write_asl):
    doc = _doc(("Call", _http()), ("Fan", DMAP))
    tpl = json.loads((_emit(emit_cloudformation, doc, tmp_path, write_asl) / "template.json").read_text())
    [role] = [r for r in tpl["Resources"].values() if r["Type"] == "AWS::IAM::Role"]
    stmts = role["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    sm = {"Fn::Sub": f"{CFN}stateMachine:{NAME}"}
    assert _by_action(stmts, "states:InvokeHTTPEndpoint")["Resource"] == sm
    assert _by_action(stmts, "states:StartExecution")["Resource"] == [
        sm, {"Fn::Sub": f"{CFN}execution:{NAME}:*"}]
    assert len({s["Sid"] for s in stmts}) == len(stmts)
    assert "${StateMachineName}" not in json.dumps(tpl)
