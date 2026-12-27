"""Statement IDs are unique across the complete policy, which IAM requires."""
from __future__ import annotations

import argparse
import json

import _infer_iam


def _task(table):
    return {"Type": "Task", "Resource": "arn:aws:states:::dynamodb:getItem",
            "Arguments": {"TableName": table}, "TimeoutSeconds": 5, "End": True}


def _sids(policy):
    sids = [s["Sid"] for s in policy["Statement"] if "Sid" in s]
    assert len(sids) == len(set(sids)), sids
    assert all(s.isalnum() for s in sids), sids
    return sids


def test_punctuation_variants_do_not_collide():
    doc = {"StartAt": "Get-Item", "States": {
        "Get-Item": {**_task("a"), "End": False, "Next": "GetItem"}, "GetItem": _task("b")}}
    assert _sids(_infer_iam.infer_policy(doc))[:2] == ["GetItem", "GetItem2"]


def test_same_name_in_two_branches_with_distinct_resources():
    branch = lambda t: {"StartAt": "Load", "States": {"Load": _task(t)}}
    doc = {"StartAt": "P", "States": {"P": {"Type": "Parallel", "End": True,
                                             "Branches": [branch("a"), branch("b")]}}}
    _sids(_infer_iam.infer_policy(doc))


def test_names_that_sanitise_to_empty_and_fixed_names():
    doc = {"StartAt": "---", "States": {
        "---": {**_task("a"), "End": False, "Next": "!!!"},
        "!!!": {**_task("b"), "End": False, "Next": "CloudWatchLogs"},
        "CloudWatchLogs": {**_task("c"), "End": False, "Next": "XRay"},
        "XRay": _task("d")}}
    policy = _infer_iam.infer_policy(doc)
    sids = _sids(policy)
    assert sids[:4] == ["Unnamed", "Unnamed2", "CloudWatchLogs2", "XRay2"]
    builtin = {s["Sid"]: s["Action"] for s in policy["Statement"][-2:]}
    assert builtin["CloudWatchLogs"][0].startswith("logs:")
    assert builtin["XRay"][0].startswith("xray:")


def test_extra_iam_sids_are_deduplicated(tmp_path):
    extra = tmp_path / "x.json"
    extra.write_text(json.dumps([{"Sid": "XRay", "Effect": "Allow", "Action": "s3:GetObject",
                                  "Resource": "*"}]))
    doc = {"StartAt": "A", "States": {"A": _task("a")}}
    policy = _infer_iam.policy_for_emit(doc, argparse.Namespace(
        extra_iam=str(extra), allow_unresolved_iam=False))
    sids = _sids(policy)
    assert sids.count("XRay") == 1 and "XRay2" in sids
