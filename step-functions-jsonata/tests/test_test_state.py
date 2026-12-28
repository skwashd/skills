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


# -- test-state needs an explicit AWS validation OK -------------------------

LIVE = ["--test-states", "--allow-live-calls", "--role-arn", ROLE, "--json"]


@pytest.mark.parametrize("how", ["timeout", "access-denied"])
def test_unavailable_validation_blocks_live_calls(how, write_asl, creds_ok, fake_aws,
                                                  monkeypatch, capsys):
    if how == "timeout":
        import subprocess
        import _aws_validate

        def timeout(*a, **k):
            raise subprocess.TimeoutExpired(cmd="aws", timeout=1)
        monkeypatch.setattr(_aws_validate.subprocess, "run", timeout)
    else:
        fake_aws.reply("validate-state-machine-definition", rc=254, stdout="",
                       stderr="An error occurred (AccessDeniedException): not authorized")
    rc = validate.main([str(write_asl(_doc())), *LIVE])
    out = json.loads(capsys.readouterr().out)
    assert rc == 3
    assert fake_aws.calls("test-state") == []
    assert "UNAVAILABLE, not OK" in out["test_state_skipped_reason"]
    assert out["layers"]["L4"] == "skipped"


@pytest.mark.parametrize("reply", [
    {"stdout": {"result": "FAIL", "diagnostics": []}},
    {"stdout": {"result": "MAYBE", "diagnostics": []}},
    {"stdout": {"diagnostics": []}},
])
def test_failed_or_unexpected_validation_blocks_live_calls(reply, write_asl, creds_ok,
                                                           fake_aws, capsys):
    fake_aws.reply("validate-state-machine-definition", **reply)
    rc = validate.main([str(write_asl(_doc())), *LIVE])
    assert rc == 1
    assert fake_aws.calls("test-state") == []
    assert json.loads(capsys.readouterr().out)["test_state_skipped_reason"]


def test_local_error_blocks_live_calls_even_when_aws_accepts(write_asl, creds_ok, aws_ok,
                                                             capsys):
    doc = _doc()
    doc["States"]["Invoke"]["Next"] = "Nowhere"
    rc = validate.main([str(write_asl(doc)), *LIVE])
    assert rc == 1
    assert aws_ok.calls("test-state") == []


def test_validation_ok_sends_role_to_eligible_tasks_only(write_asl, creds_ok, aws_ok):
    doc = _doc()
    doc["States"]["Send"].pop("End")
    doc["States"]["Send"]["Next"] = "Child"
    doc["States"]["Child"] = {
        "Type": "Task", "Resource": "arn:aws:states:::states:startExecution.sync:2",
        "Arguments": {"StateMachineArn": "arn:aws:states:us-east-1:123456789012:stateMachine:c"},
        "End": True}
    validate.main([str(write_asl(doc)), *LIVE])
    by_state = {a[a.index("--state-name") + 1]: a for a in aws_ok.calls("test-state")}
    assert set(by_state) == set(TASKS) | {"Child"}
    for name in TASKS:
        assert by_state[name][by_state[name].index("--role-arn") + 1] == ROLE
        assert "--mock" not in by_state[name]
    assert "--mock" in by_state["Child"] and "--role-arn" not in by_state["Child"]


@pytest.mark.parametrize("flags", [["--no-aws"], []])
def test_skip_reason_is_recorded_when_validation_cannot_run(flags, write_asl, capsys,
                                                            monkeypatch):
    import _probe_creds
    monkeypatch.setattr(_probe_creds, "probe", lambda *a, **k: (False, "no_credentials_configured"))
    rc = validate.main([str(write_asl(_doc())), "--test-states", "--json", *flags])
    out = json.loads(capsys.readouterr().out)
    assert rc == 3
    assert out["test_state_skipped_reason"]
