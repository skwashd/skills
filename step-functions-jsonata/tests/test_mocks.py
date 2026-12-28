"""Mock payloads follow the TestState contract: the result is a JSON string
shaped for the state type."""
from __future__ import annotations

import json

import _aws_test_state as ts


def _decode(state, override=None):
    mock = ts._default_mock(state, override)
    assert isinstance(mock["result"], str)  # API requires a JSON string
    return mock, json.loads(mock["result"])


def test_task_mock_result_is_a_json_string():
    mock, result = _decode({"Type": "Task", "Resource": "arn:aws:states:::lambda:invoke"})
    assert result == {}
    assert mock["fieldValidationMode"] == "NONE"
    json.loads(json.dumps(mock))  # outer layer round-trips


def test_parallel_mock_has_one_entry_per_branch():
    state = {"Type": "Parallel", "Branches": [{}, {}]}
    mock, result = _decode(state)
    assert result == [{}, {}]
    assert mock == {"result": json.dumps([{}, {}]), "fieldValidationMode": "NONE"}


def test_map_mock_is_array_unless_result_writer():
    assert _decode({"Type": "Map"})[1] == []
    assert _decode({"Type": "Map", "ResultWriter": {"Resource": "arn:aws:states:::s3:putObject"}})[1] == {}


def test_user_result_value_override():
    _, result = _decode({"Type": "Task"}, {"Payload": {"total": 42}})
    assert result == {"Payload": {"total": 42}}


def test_user_full_mock_override_keeps_validation_mode():
    mock, result = _decode({"Type": "Task"}, {"result": {"Item": {}}, "fieldValidationMode": "STRICT"})
    assert mock["fieldValidationMode"] == "STRICT"
    assert result == {"Item": {}}


def test_error_output_override_passes_through():
    mock = ts._default_mock({"Type": "Task"}, {"errorOutput": {"error": "X", "cause": "y"}})
    assert mock["errorOutput"] == {"error": "X", "cause": "y"}
    assert "result" not in mock
