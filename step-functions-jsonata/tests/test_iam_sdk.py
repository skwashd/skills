"""SDK integrations get an IAM grant only from a verified mapping. The API
name is not an IAM action: HeadObject is authorised by s3:GetObject and
ListObjectsV2 by s3:ListBucket. An SDK action with no verified mapping is
reported as unresolved, with the guessed action as a hint, and never
becomes an Allow statement."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

import _infer_iam
import validate
from test_iam import EMITTERS, _emit, _machine, _task

SDK = "arn:aws:states:::aws-sdk:"
TEMPLATES = sorted((Path(__file__).resolve().parent.parent / "templates").glob("*.asl.json"))


def _policy(doc):
    args = argparse.Namespace(extra_iam=None, allow_unresolved_iam=False)
    return _infer_iam.policy_for_emit(doc, args, include_logging=False, include_xray=False)


def _statement(policy, sid):
    [st] = [s for s in policy["Statement"] if s["Sid"] == sid]
    return st


def test_head_object_and_list_objects_v2_use_the_real_actions():
    policy = _policy(_machine(
        Head=_task(SDK + "s3:headObject", {"Bucket": "in-bucket", "Key": "data/a.json"}),
        List=_task(SDK + "s3:listObjectsV2", {"Bucket": "in-bucket", "Prefix": "data/"}),
    ))
    head, lst = _statement(policy, "Head"), _statement(policy, "List")
    assert head["Action"] == ["s3:GetObject"]
    assert head["Resource"] == "arn:aws:s3:::in-bucket/data/a.json"
    assert lst["Action"] == ["s3:ListBucket"]
    assert lst["Resource"] == "arn:aws:s3:::in-bucket"
    text = json.dumps(policy)
    assert "s3:HeadObject" not in text and "s3:ListObjectsV2" not in text


def test_version_specific_reads_and_deletes_need_the_version_action():
    policy = _policy(_machine(
        Get=_task(SDK + "s3:getObject",
                  {"Bucket": "b", "Key": "k", "VersionId": "{% $states.input.v %}"}),
        Del=_task(SDK + "s3:deleteObject", {"Bucket": "b", "Key": "k", "VersionId": "3"}),
        Plain=_task(SDK + "s3:getObject", {"Bucket": "b", "Key": "other"}),
    ))
    assert _statement(policy, "Get")["Action"] == ["s3:GetObject", "s3:GetObjectVersion"]
    assert _statement(policy, "Del")["Action"] == ["s3:DeleteObject", "s3:DeleteObjectVersion"]
    assert _statement(policy, "Plain")["Action"] == ["s3:GetObject"]


def test_computed_bucket_or_key_widens_only_what_is_unknown():
    policy = _policy(_machine(
        AnyKey=_task(SDK + "s3:headObject", {"Bucket": "b", "Key": "{% $states.input.k %}"}),
        AnyBucket=_task(SDK + "s3:putObject", {"Bucket": "${Bucket}", "Key": "k"}),
    ))
    assert _statement(policy, "AnyKey")["Resource"] == "arn:aws:s3:::b/*"
    assert _statement(policy, "AnyBucket")["Resource"] == "*"


def test_bedrock_converse_mapping_is_kept():
    model = "arn:aws:bedrock:us-east-1::foundation-model/amazon.nova-pro-v1:0"
    policy = _policy(_machine(C=_task(SDK + "bedrockruntime:converse", {"ModelId": model})))
    st = _statement(policy, "C")
    assert st["Action"] == ["bedrock:InvokeModel"] and st["Resource"] == model


UNMAPPED = _machine(Copy=_task(SDK + "s3:copyObject",
                               {"Bucket": "b", "Key": "k", "CopySource": "src/k"}))


def test_unmapped_sdk_action_is_unresolved_not_guessed():
    perms = _infer_iam.resolve(UNMAPPED)
    assert perms.grants == []
    [u] = perms.unresolved
    assert u.path == "$.States.Copy" and "s3:CopyObject" in u.reason


def test_validator_warns_with_the_state_path(write_asl, capsys):
    rc = validate.main([str(write_asl(UNMAPPED)), "--no-aws", "--json"])
    issues = json.loads(capsys.readouterr().out)["issues"]
    [w] = [i for i in issues if i["code"] == "W_IAM_UNRESOLVED"]
    assert w["path"] == "$.States.Copy"
    assert rc == 3  # warnings, but L3 did not run


@pytest.mark.parametrize("name", EMITTERS)
def test_every_emitter_refuses_the_guess_by_default(name, tmp_path, write_asl):
    mod, _ = EMITTERS[name]
    with pytest.raises(SystemExit) as e:
        _emit(mod, write_asl(UNMAPPED), tmp_path / "out")
    assert e.value.code == _infer_iam.EXIT_UNRESOLVED
    assert not (tmp_path / "out").exists() or not any(
        "CopyObject" in p.read_text() for p in (tmp_path / "out").iterdir() if p.is_file())


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_shipped_templates_resolve_every_permission(path):
    assert _infer_iam.resolve(json.loads(path.read_text())).unresolved == []
