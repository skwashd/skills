"""Every tflint call shares the root config under --recursive.

terraform and tflint are replaced by stubs that log their argv, so these
check the invocations. test_validate_sh_integration.py checks real lint
output."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "validate.sh"


@pytest.fixture
def project(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "calls.jsonl"
    for tool in ("terraform", "tflint"):
        exe = bindir / tool
        exe.write_text(f"#!{sys.executable}\nimport json,sys\n"
                       f"open({str(log)!r},'a').write(json.dumps([{tool!r}]+sys.argv[1:])+'\\n')\n")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    proj = tmp_path / "proj"
    (proj / "modules" / "nested").mkdir(parents=True)
    (proj / ".tflint.hcl").write_text("# root config\n")

    def run(*args, env=None, cwd=proj, rc=0):
        e = {k: v for k, v in os.environ.items()
             if k not in ("TFLINT_CONFIG_FILE", "TFLINT_PER_MODULE_CONFIG")}
        e.update(PATH=f"{bindir}:{os.environ['PATH']}", **(env or {}))
        r = subprocess.run(["bash", str(SCRIPT), *args], cwd=cwd, env=e, capture_output=True, text=True)
        assert r.returncode == rc, r.stderr
        calls = [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
        log.unlink(missing_ok=True)
        run.stdout, run.stderr = r.stdout, r.stderr
        return [c[1:] for c in calls if c[0] == "tflint"]

    run.root = proj
    return run


def test_root_config_passed_to_init_and_lint(project):
    cfg = str(project.root / ".tflint.hcl")
    assert project() == [["--init", "--config", cfg], ["--recursive", "--config", cfg]]


def test_root_config_passed_to_fix(project):
    cfg = str(project.root / ".tflint.hcl")
    assert project("--fix") == [["--init", "--config", cfg],
                                ["--recursive", "--fix", "--config", cfg]]


@pytest.mark.parametrize("args", [
    ["--config=/x/y.hcl"], ["--config", "/x/y.hcl"], ["-c", "/x/y.hcl"], ["-c/x/y.hcl"]],
    ids=["long-equals", "long-space", "short-space", "short-attached"])
def test_user_config_reaches_init_and_lint(project, args):
    # init must install the plugins the user's config declares, not the root's.
    assert project(*args) == [["--init", "--config", "/x/y.hcl"],
                              ["--recursive", "--config", "/x/y.hcl"]]


def test_user_config_reaches_fix(project):
    assert project("--fix", "-c", "/x/y.hcl") == [
        ["--init", "--config", "/x/y.hcl"], ["--recursive", "--fix", "--config", "/x/y.hcl"]]


@pytest.mark.parametrize("args", [["-c", "rel/conf.hcl"], ["--config=rel/conf.hcl"]])
def test_relative_user_config_is_made_absolute_against_the_start_dir(project, args):
    sub = project.root / "modules"
    cfg = str(sub / "rel" / "conf.hcl")
    assert project(*args, cwd=sub) == [["--init", "--config", cfg],
                                       ["--recursive", "--config", cfg]]


def test_config_path_with_spaces_stays_one_argument(project):
    cfg = "/x/my configs/lint.hcl"
    assert project("--config", cfg) == [["--init", "--config", cfg],
                                        ["--recursive", "--config", cfg]]
    assert "'/x/my configs/lint.hcl'" in project.stdout or r"my\ configs" in project.stdout


def test_lint_only_flags_stay_out_of_init(project):
    init, lint = project("--format=json", "-c", "/x/y.hcl", "--minimum-failure-severity=error")
    assert init == ["--init", "--config", "/x/y.hcl"]
    assert lint == ["--recursive", "--config", "/x/y.hcl",
                    "--format=json", "--minimum-failure-severity=error"]


@pytest.mark.parametrize("args", [["--config"], ["-c"], ["--config="], ["--config", "--fix"],
                                  ["-c", "/a.hcl", "--config=/b.hcl"]],
                         ids=["long-last", "short-last", "long-empty", "flag-as-value", "twice"])
def test_bad_config_flags_fail_before_any_tool_runs(project, args):
    assert project(*args, rc=64) == []
    assert "config" in project.stderr


def test_env_config_is_respected(project):
    assert project(env={"TFLINT_CONFIG_FILE": "/x/y.hcl"}) == [["--init"], ["--recursive"]]


def test_per_module_mode_initialises_recursively(project):
    assert project(env={"TFLINT_PER_MODULE_CONFIG": "1"}) == [["--recursive", "--init"],
                                                              ["--recursive"]]


def test_explicit_config_wins_over_per_module_mode(project):
    assert project("-c", "/x/y.hcl", env={"TFLINT_PER_MODULE_CONFIG": "1"}) == [
        ["--init", "--config", "/x/y.hcl"], ["--recursive", "--config", "/x/y.hcl"]]
