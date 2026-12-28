"""Integration patterns (.sync, .sync:2, .waitForTaskToken, activities) are
recognised only on the ARNs that can carry them, so a Lambda version or
alias such as `function:fn:2` is never mistaken for `.sync:2`."""
from __future__ import annotations

import pytest

import _arn
import _graph_analyze

FN = "arn:aws:lambda:us-east-1:123456789012:function:fn"


@pytest.mark.parametrize("resource,expected", [
    (f"{FN}:2", _arn.REQUEST_RESPONSE),
    (f"{FN}:3", _arn.REQUEST_RESPONSE),
    (f"{FN}:live", _arn.REQUEST_RESPONSE),
    (FN, _arn.REQUEST_RESPONSE),
    ("arn:aws:states:::lambda:invoke", _arn.REQUEST_RESPONSE),
    ("arn:aws:states:::lambda:invoke.waitForTaskToken", _arn.CALLBACK),
    ("arn:aws:states:::ecs:runTask.sync", _arn.SYNC),
    ("arn:aws:states:::states:startExecution.sync:2", _arn.SYNC),
    ("arn:aws:states:us-east-1:123456789012:activity:review", _arn.ACTIVITY),
    (None, _arn.REQUEST_RESPONSE),
])
def test_integration_pattern(resource, expected):
    assert _arn.integration_pattern(resource) == expected


def _express_codes(resource):
    doc = {"StartAt": "A", "States": {"A": {
        "Type": "Task", "Resource": resource, "TimeoutSeconds": 5, "End": True}}}
    return {i.code for i in _graph_analyze.analyze(doc, "EXPRESS").issues}


def test_lambda_version_2_is_allowed_in_express():
    assert "E_EXPRESS_SYNC" not in _express_codes(f"{FN}:2")
    assert _express_codes(f"{FN}:2") == _express_codes(f"{FN}:3")


def test_sync_still_rejected_in_express():
    assert "E_EXPRESS_SYNC" in _express_codes("arn:aws:states:::states:startExecution.sync:2")
