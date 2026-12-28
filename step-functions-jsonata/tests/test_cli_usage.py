"""Usage errors exit 64 from the real CLIs, never 2 (the validator's
warnings code and the emitters' unresolved-IAM refusal), and make no AWS
calls. --help still exits 0."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
VALIDATE = ROOT / "scripts" / "validate.py"
TEMPLATE = ROOT / "templates" / "standard-sequential-lambda.asl.json"
EMITTERS = ["emit_cdk", "emit_cli", "emit_cloudformation", "emit_sam", "emit_terraform"]


def _run(script, *args, env=None):
    return subprocess.run([sys.executable, str(script), *args], capture_output=True,
                          text=True, env={**os.environ, **(env or {})})


@pytest.mark.parametrize("args", [
    [],                                                            # missing path
    [str(TEMPLATE), "--bogus"],                                    # unknown option
    [str(TEMPLATE), "--target-type", "TURBO"],                     # invalid choice
    [str(TEMPLATE), "--allow-live-calls"],                         # incomplete live flags
    [str(TEMPLATE), "--test-states", "--allow-live-calls"],
], ids=["missing-path", "unknown-option", "bad-target-type", "live-alone", "live-without-role"])
def test_validator_usage_errors_exit_64_without_aws_calls(args, fake_aws):
    r = _run(VALIDATE, *args)
    assert r.returncode == 64, r.stderr
    assert "usage:" in r.stderr
    assert fake_aws.calls() == []


def test_validator_help_exits_0():
    assert _run(VALIDATE, "--help").returncode == 0


def test_genuine_warnings_still_exit_2(write_asl, fake_aws, tmp_path):
    fake_aws.reply("validate-state-machine-definition", stdout={"result": "OK", "diagnostics": []})
    fake_aws.reply("get-caller-identity", stdout={"Account": "123456789012"})
    doc = json.loads(TEMPLATE.read_text())
    first = doc["States"][doc["StartAt"]]
    first.pop("TimeoutSeconds", None)  # W_TASK_NO_TIMEOUT: a warning, not an error
    creds = tmp_path / "credentials"
    creds.write_text("[default]\naws_access_key_id=AKIAFAKE\naws_secret_access_key=fake\n")
    r = _run(VALIDATE, str(write_asl(doc)), "--json",
             env={"AWS_SHARED_CREDENTIALS_FILE": str(creds), "AWS_ACCESS_KEY_ID": "AKIAFAKE",
                  "AWS_SECRET_ACCESS_KEY": "fake", "AWS_EC2_METADATA_DISABLED": "true"})
    out = json.loads(r.stdout)
    assert out["aws_validate"]["result"] == "OK", out
    assert any(i["severity"] == "warning" for i in out["issues"])
    assert r.returncode == 2


@pytest.mark.parametrize("emitter", EMITTERS)
@pytest.mark.parametrize("args", [[], ["--asl", str(TEMPLATE), "--bogus"]],
                         ids=["missing-required", "unknown-option"])
def test_emitter_usage_errors_exit_64(emitter, args, tmp_path):
    r = _run(ROOT / "scripts" / "deploy" / f"{emitter}.py", *args, "--outdir", str(tmp_path / "o"))
    assert r.returncode == 64, r.stderr
    assert not (tmp_path / "o").exists()
