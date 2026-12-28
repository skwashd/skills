"""deploy.sh fills only ${Name} placeholders and leaves JSONata such as
$states and $count untouched."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import emit_cli

EXPR = "{% $count($states.input.items) + $myVar + $QueueUrl %}"
DOC = {
    "QueryLanguage": "JSONata",
    "StartAt": "Send",
    "States": {
        "Send": {
            "Type": "Task",
            "Resource": "arn:aws:states:::sqs:sendMessage",
            "Arguments": {"QueueUrl": "${QueueUrl}", "MessageBody": EXPR},
            "End": True,
        }
    },
}


def _emit(tmp_path, write_asl):
    asl = write_asl(DOC)
    out = tmp_path / "out"
    assert emit_cli.main(["--asl", str(asl), "--name", "sm", "--outdir", str(out)]) == 0
    return out


def _render(out, env):
    full = {"PATH": os.environ["PATH"], **env}
    return subprocess.run(
        [sys.executable, str(out / "render_asl.py"), str(out / "sm.asl.json"),
         str(out / "rendered.json"), "QueueUrl"],
        env=full, capture_output=True, text=True)


def test_deploy_sh_no_longer_uses_envsubst(tmp_path, write_asl):
    out = _emit(tmp_path, write_asl)
    sh = (out / "deploy.sh").read_text()
    assert "envsubst" not in sh
    assert 'python3 render_asl.py "${ASL_FILE}" "${RENDERED_ASL}" QueueUrl' in sh
    subprocess.run(["bash", "-n", str(out / "deploy.sh")], check=True)


def test_only_braced_placeholder_changes_even_with_colliding_env(tmp_path, write_asl):
    out = _emit(tmp_path, write_asl)
    env = {"QueueUrl": "https://sqs/q", "states": "X", "count": "Y", "myVar": "Z"}
    r = _render(out, env)
    assert r.returncode == 0, r.stderr
    args = json.loads((out / "rendered.json").read_text())["States"]["Send"]["Arguments"]
    assert args["QueueUrl"] == "https://sqs/q"
    assert args["MessageBody"] == EXPR  # $states, $count, $myVar, $QueueUrl untouched


def test_missing_placeholder_value_fails(tmp_path, write_asl):
    out = _emit(tmp_path, write_asl)
    r = _render(out, {})
    assert r.returncode != 0
    assert "QueueUrl" in r.stderr
    assert not (out / "rendered.json").exists()
