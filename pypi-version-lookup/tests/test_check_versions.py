"""The cooldown gate fails closed: missing, malformed or too-recent upload
times and incomplete responses never print a pin. Uses a fixed clock."""
from __future__ import annotations

import datetime
import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "check_versions.py"
NOW = datetime.datetime(2026, 12, 27, 12, 0, tzinfo=datetime.UTC)


def _load():
    spec = importlib.util.spec_from_file_location("check_versions", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _release(hours_old=None, yanked=False, times=None):
    if times is None:
        times = [] if hours_old is None else [
            (NOW - datetime.timedelta(hours=hours_old)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")]
    return {"info": {"version": "1.2.3", "yanked": yanked},
            "urls": [{"upload_time_iso_8601": t} for t in times]}


@pytest.fixture
def gate(monkeypatch, capsys):
    def run(data, *flags):
        mod = _load()
        monkeypatch.setattr(mod, "_now", lambda: NOW)
        monkeypatch.setattr(mod, "fetch", lambda pkg: data)
        monkeypatch.setattr(sys, "argv", ["check_versions.py", *flags, "requests"])
        rc = mod.main()
        return rc, capsys.readouterr()
    return run


@pytest.mark.parametrize("hours,rc", [(71.99, 1), (72, 0), (72.01, 0)])
def test_boundary(gate, hours, rc):
    assert gate(_release(hours), "--max-age-hours", "72")[0] == rc


@pytest.mark.parametrize("data", [
    _release(None),                                   # no files: missing time
    _release(times=["not-a-time"]),                   # malformed
    _release(times=["2026-12-20T00:00:00"]),          # naive, no offset
    {"info": {}, "urls": []},                         # no version
])
def test_missing_or_malformed_fails(gate, data):
    rc, out = gate(data, "--max-age-hours", "72")
    assert rc == 1
    assert "requests==" not in out.out


def test_yanked_fails_even_when_old(gate):
    rc, out = gate(_release(500, yanked=True), "--max-age-hours", "72")
    assert rc == 1 and "YANKED" in out.out


def test_earliest_file_time_is_used(gate):
    old = (NOW - datetime.timedelta(hours=100)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    new = (NOW - datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    assert gate(_release(times=[new, old]), "--max-age-hours", "72")[0] == 0
