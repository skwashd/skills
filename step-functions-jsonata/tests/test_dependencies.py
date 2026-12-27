"""Missing jsonschema or jsonata-python is a setup error (exit 4), never a
warning or a silently skipped check."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

import _jsonata_syntax
from conftest import SCRIPTS, TEMPLATES

WARN_TEMPLATE = TEMPLATES / "express-defensive.asl.json"


def _run_without(tmp_path, module):
    blocker = tmp_path / "block" / module
    blocker.mkdir(parents=True)
    (blocker / "__init__.py").write_text("raise ImportError('blocked for test')\n")
    env = {**os.environ, "PYTHONPATH": str(blocker.parent)}
    return subprocess.run([sys.executable, str(SCRIPTS / "validate.py"), str(WARN_TEMPLATE),
                           "--no-aws"], env=env, capture_output=True, text=True)


@pytest.mark.parametrize("module,dist", [("jsonschema", "jsonschema"), ("jsonata", "jsonata-python")])
def test_missing_dependency_exits_4_not_2(tmp_path, module, dist):
    r = _run_without(tmp_path, module)
    assert r.returncode == 4, r.stderr
    assert dist in r.stderr
    assert "Nothing was validated" in r.stderr


def test_genuine_warning_run_is_not_4():
    r = subprocess.run([sys.executable, str(SCRIPTS / "validate.py"), str(WARN_TEMPLATE), "--no-aws"],
                       capture_output=True, text=True)
    assert r.returncode == 3  # warnings present, AWS skipped


def test_malformed_expression_is_rejected():
    ok, err = _jsonata_syntax.check_expression("{% 1 + %}")
    assert not ok and "syntax error" in err


def test_without_parser_expressions_fail_closed(monkeypatch):
    monkeypatch.setattr(_jsonata_syntax, "HAS_PARSER", False)
    ok, err = _jsonata_syntax.check_expression("{% $states.input %}")
    assert not ok and "not installed" in err
