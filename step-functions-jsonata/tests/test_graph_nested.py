"""Graph checks recurse into Parallel branches and Map processors, each
with its own scope."""
from __future__ import annotations

import _graph_analyze


def _issues(doc, target="STANDARD"):
    return {(i.code, i.path) for i in _graph_analyze.analyze(doc, target).issues}


def _codes(doc, target="STANDARD"):
    return {c for c, _ in _issues(doc, target)}


def _parallel(branch):
    return {"StartAt": "P", "States": {
        "P": {"Type": "Parallel", "Branches": [branch], "Next": "Done"},
        "Done": {"Type": "Succeed"}}}


def test_missing_next_in_branch():
    doc = _parallel({"StartAt": "A", "States": {"A": {"Type": "Pass", "Next": "Nope"}}})
    assert ("E_NEXT_MISSING", "$.States.P.Branches[0].States.A.Next") in _issues(doc)


def test_reference_to_parent_state_does_not_resolve():
    doc = _parallel({"StartAt": "A", "States": {"A": {"Type": "Pass", "Next": "Done"}}})
    assert ("E_NEXT_MISSING", "$.States.P.Branches[0].States.A.Next") in _issues(doc)


def test_invalid_startat_and_unreachable_in_map_processor():
    doc = {"StartAt": "M", "States": {"M": {"Type": "Map", "End": True, "ItemProcessor": {
        "StartAt": "Ghost", "States": {"X": {"Type": "Succeed"}}}}}}
    issues = _issues(doc)
    assert ("E_STARTAT_MISSING", "$.States.M.ItemProcessor.StartAt") in issues
    assert ("W_UNREACHABLE", "$.States.M.ItemProcessor.States.X") in issues


def test_valid_map_inside_parallel_is_clean():
    inner_map = {"Type": "Map", "End": True, "ItemProcessor": {
        "StartAt": "Leaf", "States": {"Leaf": {"Type": "Pass", "End": True}}}}
    doc = _parallel({"StartAt": "M", "States": {"M": inner_map}})
    assert not [i for i in _graph_analyze.analyze(doc).issues if i.severity == "error"]


def test_distributed_express_child_rejects_sync():
    doc = {"StartAt": "M", "States": {"M": {
        "Type": "Map", "End": True, "MaxConcurrency": 10,
        "ItemProcessor": {
            "ProcessorConfig": {"Mode": "DISTRIBUTED", "ExecutionType": "EXPRESS"},
            "StartAt": "Run", "States": {"Run": {
                "Type": "Task", "TimeoutSeconds": 60, "End": True,
                "Resource": "arn:aws:states:::ecs:runTask.sync"}}}}}}
    assert ("E_EXPRESS_SYNC", "$.States.M.ItemProcessor.States.Run.Resource") in _issues(doc)
    # Same child as STANDARD executions is fine.
    doc["States"]["M"]["ItemProcessor"]["ProcessorConfig"]["ExecutionType"] = "STANDARD"
    assert "E_EXPRESS_SYNC" not in _codes(doc)


def test_inline_map_child_inherits_parent_type():
    doc = {"StartAt": "M", "States": {"M": {"Type": "Map", "End": True, "ItemProcessor": {
        "StartAt": "Cb", "States": {"Cb": {"Type": "Task", "TimeoutSeconds": 60, "End": True,
                                         "Resource": "arn:aws:states:::sqs:sendMessage.waitForTaskToken"}}}}}}
    assert "E_EXPRESS_TOKEN" in _codes(doc, "EXPRESS")
    assert "E_EXPRESS_TOKEN" not in _codes(doc, "STANDARD")
