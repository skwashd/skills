"""End to end: validate.sh with a real tflint and the real
dave-says plugin, on a root module that calls a nested module with no
.tflint.hcl of its own.

These tests need tflint on PATH (or TFLINT_BIN) and network access to GitHub
the first time, because `tflint --init` downloads the plugin. They are
skipped when tflint is missing. Set TFLINT_PLUGIN_DIR to reuse a plugin cache
between runs.

terraform is not needed: TF_BIN=true turns the fmt and validate steps into
no-ops, so the tests exercise only the tflint calls.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "validate.sh"
TFLINT = os.environ.get("TFLINT_BIN") or shutil.which("tflint")
pytestmark = pytest.mark.skipif(not TFLINT, reason="tflint not installed")

CONFIG = """\
plugin "dave-says" {
  enabled = true
  version = "0.4.1"
  source  = "github.com/skwashd/tflint-ruleset-dave-says"
}
"""


@pytest.fixture(scope="session")
def plugin_dir(tmp_path_factory):
    return os.environ.get("TFLINT_PLUGIN_DIR") or str(tmp_path_factory.mktemp("tflint-plugins"))


@pytest.fixture
def project(tmp_path, plugin_dir):
    root = tmp_path / "proj"
    nested = root / "modules" / "logs"
    nested.mkdir(parents=True)
    (root / ".tflint.hcl").write_text(CONFIG)
    (root / "main.tf").write_text('module "logs" {\n  source = "./modules/logs"\n}\n')
    (nested / "main.tf").write_text(
        'resource "aws_cloudwatch_log_group" "app" {\n  name = "app"\n}\n')
    (nested / "s3.tf").write_text(
        'resource "aws_s3_bucket_acl" "data" {\n  bucket = "data"\n  acl    = "public-read"\n}\n')

    env = {k: v for k, v in os.environ.items() if k not in ("TFLINT_CONFIG_FILE", "GITHUB_TOKEN")}
    env.update(TF_BIN="true", TFLINT_PLUGIN_DIR=plugin_dir,
               PATH=f"{Path(TFLINT).parent}:{env['PATH']}")

    def run(*args, **extra_env):
        r = subprocess.run(["bash", str(SCRIPT), "--format=json", *args], cwd=root,
                           env={**env, **extra_env}, capture_output=True, text=True, timeout=300)
        report = next((json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")), None)
        assert report is not None, f"no tflint JSON (exit {r.returncode}):\n{r.stdout}\n{r.stderr}"
        assert not report["errors"], report["errors"]
        return {(i["rule"]["name"], i["range"]["filename"]) for i in report["issues"]}

    run.root = root
    return run


def test_nested_module_is_linted_with_root_config(project):
    issues = project()
    assert ("dave_cloudwatch_log_retention", "modules/logs/main.tf") in issues
    assert ("dave_s3_no_public_acl", "modules/logs/s3.tf") in issues


def test_per_module_mode_shows_the_gap_the_fix_closes(project):
    # Control: without the shared config the nested module silently loses the
    # dave-says rules. If this ever fails, tflint changed how it loads config
    # under --recursive and validate.sh's workaround should be revisited.
    issues = project(TFLINT_PER_MODULE_CONFIG="1")
    assert not any(rule.startswith("dave_") for rule, _ in issues)


def test_fix_applies_autofix_in_nested_module(project):
    project("--fix")
    assert 'acl    = "private"' in (project.root / "modules" / "logs" / "s3.tf").read_text()
