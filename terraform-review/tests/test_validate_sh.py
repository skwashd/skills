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

    def run(*args, env=None):
        e = {k: v for k, v in os.environ.items() if k != "TFLINT_CONFIG_FILE"}
        e.update(PATH=f"{bindir}:{os.environ['PATH']}", **(env or {}))
        r = subprocess.run(["bash", str(SCRIPT), *args], cwd=proj, env=e, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        calls = [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
        log.unlink(missing_ok=True)
        return [c[1:] for c in calls if c[0] == "tflint"]

    run.root = proj
    return run


def test_root_config_passed_to_init_and_lint(project):
    cfg = str(project.root / ".tflint.hcl")
    init, lint = project()
    assert init == ["--init", "--config", cfg]
    assert lint[:3] == ["--recursive", "--config", cfg]


def test_root_config_passed_to_fix(project):
    cfg = str(project.root / ".tflint.hcl")
    _, fix = project("--fix")
    assert fix[:4] == ["--recursive", "--fix", "--config", cfg]


@pytest.mark.parametrize("arg", ["--config=/x/y.hcl", "-c/x/y.hcl"])
def test_user_config_flag_is_respected(project, arg):
    _, lint = project(arg)
    assert lint == ["--recursive", arg]


def test_env_config_is_respected(project):
    init, lint = project(env={"TFLINT_CONFIG_FILE": "/x/y.hcl"})
    assert init == ["--init"] and lint == ["--recursive"]


def test_per_module_mode_initialises_recursively(project):
    init, lint = project(env={"TFLINT_PER_MODULE_CONFIG": "1"})
    assert init == ["--recursive", "--init"] and lint == ["--recursive"]
