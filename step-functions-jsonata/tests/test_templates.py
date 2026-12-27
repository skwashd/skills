"""Regression guard: every shipped template stays free of L1/L2 errors."""
from __future__ import annotations

import json

import pytest

import validate
from conftest import TEMPLATES

TEMPLATE_FILES = sorted(TEMPLATES.glob("*.asl.json"))


@pytest.mark.parametrize("path", TEMPLATE_FILES, ids=lambda p: p.name)
def test_template_has_no_local_errors(path, capsys):
    rc = validate.main([str(path), "--no-aws", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert out["schema_errors"] == []
    assert out["jsonata_errors"] == []
    assert [i for i in out["issues"] if i["severity"] == "error"] == []
    assert rc in (2, 3), rc
