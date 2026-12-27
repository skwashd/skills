"""test-state mocks every call by default and never runs after earlier
layers reported errors."""
from __future__ import annotations

import json

import pytest

import validate

ROLE = "arn:aws:iam::123456789012:role/sfn"
TASKS = {
    "Invoke": "arn:aws:states:::lambda:invoke",
    "Put": "arn:aws:states:::dynamodb:putItem",
    "Publish": "arn:aws:states:::sns:publish",
    "Send": "arn:aws:states:::sqs:sendMessage",
}


def _doc():
    names = list(TASKS)
    states = {}
    for i, n in enumerate(names):
        st = {"Type": "Task", "Resource": TASKS[n], "TimeoutSeconds": 10,
              "Arguments": {"x": "{% $states.input.x %}"}}
        if i + 1 < len(names):
            st["Next"] = names[i + 1]
        else:
            st["End"] = True
        states[n] = st
    return {"QueryLanguage": "JSONata", "StartAt": names[0], "States": states}


@pytest.fixture
def creds_ok(monkeypatch):
    import _probe_creds
    monkeypatch.setattr(_probe_creds, "probe", lambda *a, **k: (True, "ok"))


@pytest.fixture
def aws_ok(fake_aws):
    fake_aws.reply("validate-state-machine-definition", stdout={"result": "OK", "diagnostics": []})
    fake_aws.reply("test-state", stdout={"status": "SUCCEEDED", "nextState": ""})
    return fake_aws


def test_every_task_is_mocked_even_with_a_role(write_asl, creds_ok, aws_ok, capsys):
    rc = validate.main([str(write_asl(_doc())), "--test-states", "--role-arn", ROLE, "--json"])
    calls = aws_ok.calls("test-state")
    assert len(calls) == len(TASKS)
    for argv in calls:
        assert "--mock" in argv
        assert "--role-arn" not in argv
    out = json.loads(capsys.readouterr().out)
    assert out["live_call_targets"] == []
    assert rc in (0, 2)


def test_live_calls_need_explicit_opt_in_and_are_listed(write_asl, creds_ok, aws_ok, capsys):
    validate.main([str(write_asl(_doc())), "--test-states", "--allow-live-calls",
                   "--role-arn", ROLE, "--json"])
    calls = aws_ok.calls("test-state")
    assert all("--role-arn" in a and "--mock" not in a for a in calls)
    captured = capsys.readouterr()
    targets = json.loads(captured.out)["live_call_targets"]
    assert {t["state_name"] for t in targets} == set(TASKS)
    assert "LIVE test-state call: Put" in captured.err


def test_allow_live_calls_without_role_is_rejected(write_asl):
    with pytest.raises(SystemExit):
        validate.main([str(write_asl(_doc())), "--test-states", "--allow-live-calls"])


def test_invalid_definition_makes_no_test_state_calls(write_asl, creds_ok, aws_ok, capsys):
    doc = _doc()
    doc["States"]["Invoke"]["Next"] = "Nowhere"
    rc = validate.main([str(write_asl(doc)), "--test-states", "--json"])
    assert rc == 1
    assert aws_ok.calls("test-state") == []
    out = json.loads(capsys.readouterr().out)
    assert "earlier layers" in out["test_state_skipped_reason"]
