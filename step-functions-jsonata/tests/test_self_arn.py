"""A Distributed Map's execution role is scoped to its own state machine:
states:StartExecution on the state machine ARN and states:DescribeExecution
on its executions, never "*". Every emitter spells that ARN in its own
syntax and none leaves the marker behind."""
from __future__ import annotations

import json
import os
import subprocess

import yaml

import _infer_iam
import emit_cdk
import emit_cli
import emit_cloudformation
import emit_sam
import emit_terraform

NAME = "orders-batch"
DOC = {
    "QueryLanguage": "JSONata",
    "StartAt": "Fan",
    "States": {"Fan": {
        "Type": "Map", "End": True,
        "ItemProcessor": {"ProcessorConfig": {"Mode": "DISTRIBUTED", "ExecutionType": "STANDARD"},
                          "StartAt": "Leaf", "States": {"Leaf": {"Type": "Pass", "End": True}}},
    }},
}
CFN_SM = {"Fn::Sub": f"arn:${{AWS::Partition}}:states:${{AWS::Region}}:${{AWS::AccountId}}:stateMachine:{NAME}"}
CFN_EXEC = {"Fn::Sub": f"arn:${{AWS::Partition}}:states:${{AWS::Region}}:${{AWS::AccountId}}:execution:{NAME}:*"}


def _emit(mod, tmp_path, write_asl):
    out = tmp_path / "out"
    assert mod.main(["--asl", str(write_asl(DOC)), "--name", NAME, "--outdir", str(out)]) == 0
    return out


def _child_statement(statements):
    [st] = [s for s in statements if "states:StartExecution" in s["Action"]]
    assert st["Action"] == ["states:StartExecution", "states:DescribeExecution"]
    return st


def test_resolver_names_own_arn_not_wildcard():
    [g] = [g for g in _infer_iam.resolve(DOC).grants if "states:StartExecution" in g.actions]
    assert g.resources == [_infer_iam.SELF_STATE_MACHINE, _infer_iam.SELF_EXECUTIONS]


def test_cloudformation_builds_arn_from_fixed_name(tmp_path, write_asl):
    tpl = json.loads((_emit(emit_cloudformation, tmp_path, write_asl) / "template.json").read_text())
    res = tpl["Resources"]
    [sm] = [r for r in res.values() if r["Type"] == "AWS::StepFunctions::StateMachine"]
    assert sm["Properties"]["StateMachineName"] == NAME
    [role] = [r for r in res.values() if r["Type"] == "AWS::IAM::Role"]
    stmts = role["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    assert _child_statement(stmts)["Resource"] == [CFN_SM, CFN_EXEC]


def test_sam_builds_arn_from_fixed_name(tmp_path, write_asl):
    from test_emit_sam import _CfnLoader
    tpl = yaml.load((_emit(emit_sam, tmp_path, write_asl) / "template.yaml").read_text(),
                    Loader=_CfnLoader)
    props = tpl["Resources"]["StateMachine"]["Properties"]
    assert props["Name"] == NAME
    stmts = [s for p in props["Policies"] for s in p["Statement"]]
    assert _child_statement(stmts)["Resource"] == [CFN_SM, CFN_EXEC]


def test_terraform_refers_to_the_state_machine(tmp_path, write_asl):
    tf = (_emit(emit_terraform, tmp_path, write_asl) / "state_machine.tf").read_text()
    assert "${StateMachineName}" not in tf and "${Partition}" not in tf
    assert "aws_sfn_state_machine.this.arn,\n" in tf
    assert ('"${replace(aws_sfn_state_machine.this.arn, ":stateMachine:", ":execution:")}:*"'
            in tf)


def test_cdk_builds_arn_from_stack_tokens(tmp_path, write_asl):
    out = _emit(emit_cdk, tmp_path, write_asl)
    [ts_file] = out.glob("*.ts")
    ts = ts_file.read_text()
    assert "${StateMachineName}" not in ts
    prefix = "arn:${cdk.Aws.PARTITION}:states:${cdk.Aws.REGION}:${cdk.Aws.ACCOUNT_ID}:"
    assert f"`{prefix}stateMachine:{NAME}`" in ts
    assert f"`{prefix}execution:{NAME}:*`" in ts
    assert f"stateMachineName: '{NAME}'" in ts


def test_cli_fills_arn_for_caller_partition_region_and_account(tmp_path, write_asl, fake_aws):
    out = _emit(emit_cli, tmp_path, write_asl)
    assert "${SfnAccountId}" in (out / "policy.json").read_text()
    fake_aws.reply("get-caller-identity",
                   stdout="111122223333\tarn:aws-us-gov:iam::111122223333:user/dev\n")
    fake_aws.reply("list-state-machines", stdout="")
    r = subprocess.run(["bash", "deploy.sh"], cwd=out, capture_output=True, text=True,
                       env={**os.environ, "AWS_REGION": "us-gov-west-1"})
    assert r.returncode == 0, r.stderr
    [policy] = [json.loads(c) for c in fake_aws.file_args("put-role-policy")]
    prefix = "arn:aws-us-gov:states:us-gov-west-1:111122223333:"
    assert _child_statement(policy["Statement"])["Resource"] == [
        f"{prefix}stateMachine:{NAME}", f"{prefix}execution:{NAME}:*"]
    [create] = fake_aws.calls("create-state-machine")
    logging = json.loads(create[create.index("--logging-configuration") + 1])
    log_arn = logging["destinations"][0]["cloudWatchLogsLogGroup"]["logGroupArn"]
    assert log_arn.startswith("arn:aws-us-gov:logs:us-gov-west-1:111122223333:")


def test_cli_without_distributed_map_still_deploys(tmp_path, write_asl, fake_aws):
    out = tmp_path / "plain"
    asl = write_asl({"QueryLanguage": "JSONata", "StartAt": "Done",
                     "States": {"Done": {"Type": "Succeed"}}}, "plain.asl.json")
    assert emit_cli.main(["--asl", str(asl), "--name", NAME, "--outdir", str(out)]) == 0
    fake_aws.reply("get-caller-identity", stdout="111122223333\tarn:aws:iam::111122223333:root\n")
    fake_aws.reply("list-state-machines", stdout="")
    r = subprocess.run(["bash", "deploy.sh"], cwd=out, capture_output=True, text=True,
                       env={**os.environ, "AWS_REGION": "us-east-1"})
    assert r.returncode == 0, r.stderr
    assert len(fake_aws.file_args("put-role-policy")) == 1
