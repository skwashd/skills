"""An incomplete eval run can never pass the threshold.

The Anthropic SDK is replaced by a fake module, so no API calls are made."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import types
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "run-evals.py"


def _load():
    spec = importlib.util.spec_from_file_location("run_evals", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _msg(text, stop="end_turn"):
    return types.SimpleNamespace(
        content=[types.SimpleNamespace(text=text)], stop_reason=stop,
        usage=types.SimpleNamespace(input_tokens=1, output_tokens=1))


class FakeMessages:
    """`plan` maps eval id → dict(eval=..., grade=...), where each value is
    "ok", "raise", "truncated", "short" (too few grades), "fail" or "stop"."""

    def __init__(self, plan):
        self.plan = plan

    def create(self, **kw):
        text = kw["messages"][0]["content"]
        eid = int(re.search(r"EVAL-(\d+)", text).group(1))
        step = self.plan[eid]
        if "system" in kw:  # running the eval
            if step["eval"] == "raise":
                raise RuntimeError("boom")
            return _msg(f"response for EVAL-{eid}", "max_tokens" if step["eval"] == "stop" else "end_turn")
        g = step["grade"]
        if g == "raise":
            raise RuntimeError("grader down")
        if g == "truncated":
            return _msg('{"grades": [', "max_tokens")
        verdict = "FAIL" if g == "fail" else "PASS"
        n = 1 if g == "short" else 2
        grades = [{"text": f"e{i}", "verdict": verdict, "reason": "r"} for i in range(n)]
        return _msg(json.dumps({"grades": grades}))


@pytest.fixture
def run(tmp_path, monkeypatch):
    def _run(plan, *extra):
        evals = {"skill_name": "t", "evals": [
            {"id": i, "name": f"case{i}", "prompt": f"EVAL-{i}", "expected_output": "",
             "files": [], "expectations": ["e0", "e1"]} for i in plan]}
        skill = tmp_path / "skill"
        (skill / "evals").mkdir(parents=True, exist_ok=True)
        (skill / "SKILL.md").write_text("skill")
        (skill / "evals" / "evals.json").write_text(json.dumps(evals))
        fake = types.ModuleType("anthropic")
        fake.Anthropic = lambda: types.SimpleNamespace(messages=FakeMessages(plan))
        monkeypatch.setitem(sys.modules, "anthropic", fake)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
        out = tmp_path / "runs"
        monkeypatch.setattr(sys, "argv", ["run-evals", "--skill", str(skill / "SKILL.md"),
                                          "--evals", str(skill / "evals" / "evals.json"),
                                          "--output-dir", str(out), "--workers", "1", *extra])
        rc = _load().main()
        summaries = list(out.glob("*/summary.json"))
        return rc, (json.loads(summaries[0].read_text()) if summaries else None)
    return _run


OK = {"eval": "ok", "grade": "ok"}


def test_one_perfect_and_three_ungraded_fails(run):
    rc, summary = run({
        1: OK,
        2: {"eval": "raise", "grade": "ok"},
        3: {"eval": "ok", "grade": "raise"},
        4: {"eval": "ok", "grade": "truncated"},
    })
    assert rc == 1
    cov = summary["coverage"]
    assert cov["selected"] == [1, 2, 3, 4] and cov["graded"] == [1]
    assert set(cov["errors"]) == {"2", "3", "4"}
    assert summary["overall_score"] == 1.0  # quality of what was graded is kept


def test_short_grade_list_does_not_shrink_denominator(run):
    rc, summary = run({1: OK, 2: {"eval": "ok", "grade": "short"}})
    assert rc == 1
    assert "1 grades for 2 expectations" in summary["coverage"]["errors"]["2"]


def test_truncated_eval_response_is_not_graded(run):
    rc, summary = run({1: OK, 2: {"eval": "stop", "grade": "ok"}})
    assert rc == 1
    assert summary["coverage"]["graded"] == [1]


def test_complete_passing_run_exits_0(run):
    rc, summary = run({1: OK, 2: OK})
    assert rc == 0
    assert summary["coverage"]["complete"] is True


def test_complete_failing_run_exits_1(run):
    rc, summary = run({1: {"eval": "ok", "grade": "fail"}, 2: {"eval": "ok", "grade": "fail"}})
    assert rc == 1
    assert summary["coverage"]["complete"] is True and summary["overall_score"] == 0.0


def test_no_grade_requires_every_response(run):
    assert run({1: OK, 2: {"eval": "raise", "grade": "ok"}}, "--no-grade")[0] == 1
    assert run({1: OK, 2: OK}, "--no-grade")[0] == 0
