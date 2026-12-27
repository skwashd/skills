"""Every outcome of the AWS validation call (L3) maps to an exit code that
never reports success for a definition AWS did not accept."""
from __future__ import annotations

import json

import pytest

import validate

CLEAN = {"QueryLanguage": "JSONata", "StartAt": "Done", "States": {"Done": {"Type": "Succeed"}}}
WARN = {"QueryLanguage": "JSONata", "StartAt": "T", "States": {"T": {
    "Type": "Task", "Resource": "arn:aws:states:::lambda:invoke", "End": True}}}  # no timeout


@pytest.fixture
def creds_ok(monkeypatch):
    import _probe_creds
    monkeypatch.setattr(_probe_creds, "probe", lambda *a, **k: (True, "ok"))


def _run(write_asl, doc, capsys, *extra):
    rc = validate.main([str(write_asl(doc)), "--json", *extra])
    return rc, json.loads(capsys.readouterr().out)


SUB = "validate-state-machine-definition"


def test_ok_without_warnings_exits_0(write_asl, creds_ok, fake_aws, capsys):
    fake_aws.reply(SUB, stdout={"result": "OK", "diagnostics": []})
    rc, out = _run(write_asl, CLEAN, capsys)
    assert rc == 0
    assert out["layers"]["L3"] == "pass"


def test_fail_with_empty_diagnostics_exits_1(write_asl, creds_ok, fake_aws, capsys):
    fake_aws.reply(SUB, stdout={"result": "FAIL", "diagnostics": []})
    rc, out = _run(write_asl, CLEAN, capsys)
    assert rc == 1
    assert out["layers"]["L3"] == "fail"


@pytest.mark.parametrize("reply", [
    {"rc": 255, "stderr": "AccessDeniedException"},
    {"stdout": "not json"},
])
def test_unavailable_exits_3(write_asl, creds_ok, fake_aws, capsys, reply):
    fake_aws.reply(SUB, **reply)
    rc, out = _run(write_asl, CLEAN, capsys)
    assert rc == 3
    assert out["layers"]["L3"] == "unavailable"
    assert out["aws_validate"]["skipped_reason"]


def test_unexpected_result_is_blocking(write_asl, creds_ok, fake_aws, capsys):
    fake_aws.reply(SUB, stdout={"diagnostics": []})  # no result field
    rc, _ = _run(write_asl, CLEAN, capsys)
    assert rc == 1


def test_local_errors_survive_aws_ok(write_asl, creds_ok, fake_aws, capsys):
    fake_aws.reply(SUB, stdout={"result": "OK", "diagnostics": []})
    bad = {"QueryLanguage": "JSONata", "StartAt": "Missing", "States": {"Done": {"Type": "Succeed"}}}
    rc, out = _run(write_asl, bad, capsys)
    assert rc == 1
    assert out["layers"]["L2"] == "fail"


def test_warnings_with_aws_run_exit_2(write_asl, creds_ok, fake_aws, capsys):
    fake_aws.reply(SUB, stdout={"result": "OK", "diagnostics": []})
    rc, _ = _run(write_asl, WARN, capsys)
    assert rc == 2


def test_warnings_without_aws_exit_3_not_2(write_asl, capsys):
    rc, out = _run(write_asl, WARN, capsys, "--no-aws")
    assert rc == 3
    assert out["layers"]["L3"] == "skipped"
