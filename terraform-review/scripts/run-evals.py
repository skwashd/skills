#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.13"
# dependencies = [
#     "anthropic==0.102.0",
# ]
# ///
"""Run terraform-review skill evals against the Anthropic API.

Loads evals.json, runs each eval with SKILL.md as the system prompt, then
asks a grading model to score each expectation against the response. Writes
responses, grades, and a summary to a timestamped output directory.

Suggested placement: scripts/run_evals.py at the same level as evals/.

Usage with uv (recommended — handles dependencies automatically):
  export ANTHROPIC_API_KEY=...
  uv run scripts/run_evals.py --skill SKILL.md --evals evals/evals.json

Or, since the shebang invokes uv, execute directly:
  ./scripts/run_evals.py --skill SKILL.md --evals evals/evals.json

Or with plain python (requires `pip install anthropic` first):
  python scripts/run_evals.py --skill SKILL.md --evals evals/evals.json

Flags:
  --skill PATH           Path to SKILL.md (required)
  --evals PATH           Path to evals.json (required)
  --output-dir DIR       Where to save results (default: eval-runs)
  --model NAME           Model used to run evals (default: claude-sonnet-5-5)
  --grader-model NAME    Model used to grade (default: claude-sonnet-5-5)
  --eval-ids 1,3         Only run these eval IDs (default: all)
  --threshold 0.80       Minimum pass rate before exit 1 (default: 0.80)
  --workers N            Parallel eval runs (default: 4)
  --no-grade             Skip grading; just save responses

Exit codes:
  0   Every selected eval ran and was fully graded, and the overall score is
      at or above --threshold (with --no-grade: every response was saved)
  1   Below --threshold, no grades were produced, or the run is incomplete:
      an eval or grader call failed, a response or grade was cut short, or
      the grader did not return one valid verdict per expectation. Coverage
      is reported separately from quality, and partial results are kept.
  2   Configuration error (missing key, bad paths, etc.)
"""

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

# anthropic is imported lazily inside main() so `--help` works without the SDK installed


# ---------------------------------------------------------------------------
# Eval execution
# ---------------------------------------------------------------------------

def build_user_message(eval_def: dict, skill_dir: Path) -> str:
    """Assemble the prompt plus inline file contents into one user message.

    `files` entries are relative to the skill root (the official skill-creator
    schema), and may name a directory, in which case every file under it is
    inlined. Fixture names using the `dot-` convention (dot-github,
    dot-CLAUDE.md) are presented under their real names.
    """
    parts = [eval_def["prompt"]]

    for rel_path in eval_def.get("files", []):
        target = skill_dir / rel_path
        if not target.exists():
            raise FileNotFoundError(f"Eval input missing: {target}")
        paths = sorted(p for p in target.rglob("*") if p.is_file()) if target.is_dir() else [target]
        for file_path in paths:
            shown = str(file_path.relative_to(skill_dir))
            shown = shown.replace("dot-github", ".github").replace("dot-CLAUDE.md", "CLAUDE.md")
            parts.append(f"\n\n### `{shown}`\n```\n{file_path.read_text()}\n```")

    return "".join(parts)


def run_eval(client, eval_def: dict, skill_dir: Path, skill_content: str, model: str) -> dict:
    """Send one eval to the API and return the response text + token counts."""
    user_message = build_user_message(eval_def, skill_dir)

    response = client.messages.create(
        model=model,
        # Sonnet 5.5 thinks by default, and thinking counts toward max_tokens.
        max_tokens=16000,
        system=skill_content,
        messages=[{"role": "user", "content": user_message}],
    )

    text = "\n".join(b.text for b in response.content if hasattr(b, "text"))

    return {
        "id": eval_def["id"],
        "name": eval_def["name"],
        "response": text,
        # "max_tokens" or "refusal" here means the response was cut short or declined.
        "stop_reason": response.stop_reason,
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
    }


# ---------------------------------------------------------------------------
# Grading
# ---------------------------------------------------------------------------

GRADING_PROMPT = """You are grading a Claude response against a list of expectations.

For each expectation, add an object to "grades" with these keys:
  - "text": the expectation string verbatim
  - "verdict": one of "PASS", "FAIL", "PARTIAL"
  - "reason": a one-sentence justification

Be strict: PASS only if the response clearly satisfies the expectation;
PARTIAL if it gestures at the right idea but misses detail; FAIL otherwise.

EXPECTATIONS:
{expectations_json}

RESPONSE TO GRADE:
{response}
"""

GRADES_SCHEMA = {
    "type": "object",
    "properties": {
        "grades": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "verdict": {"type": "string", "enum": ["PASS", "FAIL", "PARTIAL"]},
                    "reason": {"type": "string"},
                },
                "required": ["text", "verdict", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["grades"],
    "additionalProperties": False,
}


def grade_response(client, eval_def: dict, response_text: str, model: str) -> dict:
    """Have the grader model judge the response against the eval's expectations."""
    prompt = GRADING_PROMPT.format(
        expectations_json=json.dumps(eval_def["expectations"], indent=2),
        response=response_text,
    )

    completion = client.messages.create(
        model=model,
        # Thinking counts toward max_tokens on Sonnet 5.5.
        max_tokens=16000,
        messages=[{"role": "user", "content": prompt}],
        output_config={"format": {"type": "json_schema", "schema": GRADES_SCHEMA}},
    )

    text = "\n".join(b.text for b in completion.content if hasattr(b, "text")).strip()

    # Structured output is only guaranteed complete on a normal stop (not max_tokens or refusal).
    if completion.stop_reason != "end_turn":
        return {"error": f"grader stopped with {completion.stop_reason}", "raw": text}

    return {"grades": json.loads(text)["grades"]}


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def score_grades(grades: list[dict]) -> tuple[int, int, int, float]:
    """Return (passes, partials, fails, score) where partial = 0.5."""
    passes = sum(1 for g in grades if g.get("verdict") == "PASS")
    partials = sum(1 for g in grades if g.get("verdict") == "PARTIAL")
    fails = sum(1 for g in grades if g.get("verdict") == "FAIL")
    score = passes + 0.5 * partials
    return passes, partials, fails, score


def check_grades(eval_def: dict, grades: list[dict]) -> str | None:
    """Return why a grade set is unusable, or None if it covers every
    expectation exactly once with a known verdict."""
    expected = len(eval_def["expectations"])
    if len(grades) != expected:
        return f"grader returned {len(grades)} grades for {expected} expectations"
    bad = [g.get("verdict") for g in grades if g.get("verdict") not in ("PASS", "PARTIAL", "FAIL")]
    if bad:
        return f"grader returned unknown verdict(s): {bad}"
    return None


def write_summary_md(path: Path, summary: dict) -> None:
    """Human-readable summary, in addition to the JSON one."""
    cov = summary["coverage"]
    score = (f"{summary['overall_score']:.1%} ({summary['overall_points']:.1f} / {summary['overall_total']})"
             if summary["overall_total"] else "n/a (nothing graded)")
    lines = [
        f"# Eval run summary",
        "",
        f"- **Run timestamp:** {summary['timestamp']}",
        f"- **Eval model:** `{summary['model']}`",
        f"- **Grader model:** `{summary['grader_model']}`",
        f"- **Coverage:** {len(cov['graded'])} / {len(cov['selected'])} evals graded"
        + ("" if cov["complete"] else " — **INCOMPLETE**"),
        f"- **Overall score (graded evals only):** {score}",
        "",
        "| ID | Name | Pass | Partial | Fail | Total | Score |",
        "|---:|------|----:|--------:|----:|------:|------:|",
    ]
    for e in summary["evals"]:
        total = e["passes"] + e["partials"] + e["fails"]
        score = (e["passes"] + 0.5 * e["partials"]) / total if total else 0.0
        lines.append(
            f"| {e['id']} | {e['name']} | {e['passes']} | {e['partials']} | "
            f"{e['fails']} | {total} | {score:.1%} |"
        )
    if cov["errors"]:
        lines += ["", "## Not graded", ""]
        lines += [f"- eval {i}: {why}" for i, why in sorted(cov["errors"].items())]
    path.write_text("\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run terraform-review skill evals against the Anthropic API.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--skill", type=Path, required=True, help="Path to SKILL.md")
    parser.add_argument("--evals", type=Path, required=True, help="Path to evals.json")
    parser.add_argument("--output-dir", type=Path, default=Path("eval-runs"))
    parser.add_argument("--model", default="claude-sonnet-5-5", help="Model for running evals")
    parser.add_argument("--grader-model", default="claude-sonnet-5-5", help="Model for grading")
    parser.add_argument("--eval-ids", help="Comma-separated eval IDs to run (default: all)")
    parser.add_argument("--threshold", type=float, default=0.80, help="Min pass rate before exit 1")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--no-grade", action="store_true", help="Skip grading; just save responses")
    args = parser.parse_args()

    try:
        import anthropic
    except ImportError:
        sys.stderr.write(
            "error: anthropic SDK not installed.\n"
            "  Recommended: run with `uv run` (handles dependencies automatically).\n"
            "  Or install manually: `pip install anthropic`.\n"
        )
        return 2

    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.stderr.write("error: ANTHROPIC_API_KEY env var not set\n")
        return 2

    for p in (args.skill, args.evals):
        if not p.exists():
            sys.stderr.write(f"error: not found: {p}\n")
            return 2

    skill_content = args.skill.read_text()
    evals_data = json.loads(args.evals.read_text())
    # evals.json lives at <skill>/evals/evals.json; `files` paths are relative
    # to the skill root, per the skill-creator schema.
    skill_dir = args.evals.parent.parent

    evals_to_run = evals_data["evals"]
    if args.eval_ids:
        wanted = {int(x) for x in args.eval_ids.split(",")}
        evals_to_run = [e for e in evals_to_run if e["id"] in wanted]
        if not evals_to_run:
            sys.stderr.write(f"error: no evals match --eval-ids={args.eval_ids}\n")
            return 2

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = args.output_dir / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)

    client = anthropic.Anthropic()

    print(f"Running {len(evals_to_run)} eval(s)")
    print(f"  Eval model:    {args.model}")
    print(f"  Grader model:  {args.grader_model}")
    print(f"  Output dir:    {run_dir}\n")

    # --- Run evals in parallel ---------------------------------------------
    # Coverage is tracked by eval ID so a failure can never shrink the
    # denominator unnoticed.
    selected = sorted(e["id"] for e in evals_to_run)
    errors: dict[int, str] = {}
    results = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {
            pool.submit(run_eval, client, e, skill_dir, skill_content, args.model): e
            for e in evals_to_run
        }
        for fut in as_completed(futures):
            eval_def = futures[fut]
            try:
                result = fut.result()
            except Exception as exc:
                print(f"  ✗ eval {eval_def['id']} ({eval_def['name']}) — ERROR: {exc}")
                errors[eval_def["id"]] = f"eval call failed: {exc}"
                continue
            response_path = run_dir / f"eval-{result['id']}-{result['name']}-response.md"
            response_path.write_text(result["response"])
            if result.get("stop_reason") not in (None, "end_turn"):
                print(f"  ✗ eval {result['id']} ({result['name']}) — response stopped with "
                      f"{result['stop_reason']}; saved but not graded")
                errors[result["id"]] = f"response stopped with {result['stop_reason']}"
                continue
            print(
                f"  ✓ eval {result['id']:>2} ({result['name']}): "
                f"{result['output_tokens']} output tokens"
            )
            results.append(result)

    if args.no_grade:
        print(f"\nSkipping grading (--no-grade). {len(results)} / {len(selected)} responses saved.")
        for i, why in sorted(errors.items()):
            print(f"  missing eval {i}: {why}")
        return 1 if errors else 0

    # --- Grade --------------------------------------------------------------
    print(f"\nGrading {len(results)} response(s)...")
    summary_evals = []
    overall_points = 0.0
    overall_total = 0

    for result in sorted(results, key=lambda r: r["id"]):
        eval_def = next(e for e in evals_to_run if e["id"] == result["id"])
        try:
            grading = grade_response(client, eval_def, result["response"], args.grader_model)
        except Exception as exc:
            print(f"  ! eval {result['id']} — grader call failed: {exc}")
            errors[result["id"]] = f"grader call failed: {exc}"
            continue

        if "error" in grading:
            print(f"  ! eval {result['id']} — {grading['error']}")
            (run_dir / f"eval-{result['id']}-{result['name']}-grader-raw.txt").write_text(grading["raw"])
            errors[result["id"]] = grading["error"]
            continue

        grades = grading["grades"]
        problem = check_grades(eval_def, grades)
        if problem:
            print(f"  ! eval {result['id']} — {problem}")
            (run_dir / f"eval-{result['id']}-{result['name']}-grades.json").write_text(
                json.dumps(grades, indent=2))
            errors[result["id"]] = problem
            continue
        passes, partials, fails, score = score_grades(grades)
        total = passes + partials + fails

        (run_dir / f"eval-{result['id']}-{result['name']}-grades.json").write_text(
            json.dumps(grades, indent=2)
        )

        rate = score / total if total else 0.0
        print(
            f"  eval {result['id']:>2} ({result['name']}): "
            f"{passes}P {partials}~ {fails}F / {total} ({rate:.1%})"
        )

        summary_evals.append({
            "id": result["id"],
            "name": result["name"],
            "passes": passes,
            "partials": partials,
            "fails": fails,
        })
        overall_points += score
        overall_total += total

    # --- Summary -----------------------------------------------------------
    graded = sorted(e["id"] for e in summary_evals)
    complete = graded == selected
    overall = overall_points / overall_total if overall_total else 0.0
    print(f"\nCoverage: {len(graded)} / {len(selected)} evals graded")
    if overall_total:
        print(f"Overall (graded evals only): {overall_points:.1f} / {overall_total} ({overall:.1%})")
    print(f"Threshold: {args.threshold:.0%}")

    summary = {
        "timestamp": timestamp,
        "model": args.model,
        "grader_model": args.grader_model,
        "evals": summary_evals,
        "overall_score": overall,
        "overall_points": overall_points,
        "overall_total": overall_total,
        "threshold": args.threshold,
        "coverage": {
            "selected": selected,
            "graded": graded,
            "errors": {str(k): v for k, v in sorted(errors.items())},
            "complete": complete,
        },
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    write_summary_md(run_dir / "summary.md", summary)

    if overall_total == 0:
        print("\nNo grades produced.")
        return 1
    if not complete:
        print(f"❌ Incomplete run: {len(selected) - len(graded)} eval(s) not graded — "
              "the score does not cover the whole suite.")
        for i, why in sorted(errors.items()):
            print(f"  eval {i}: {why}")
        return 1
    if overall < args.threshold:
        print("❌ Below threshold.")
        return 1
    print("✅ At or above threshold.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
