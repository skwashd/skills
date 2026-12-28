#!/usr/bin/env python3
"""
Validate an AWS Step Functions ASL document in JSONata mode.

Runs four layers, in order:

  L1  JSON Schema (JSONata-only, Draft 2020-12)
  L2  Graph + JSONata syntax + $states scope + IAM inference
  L3  `aws stepfunctions validate-state-machine-definition`   (needs creds)
  L4  `aws stepfunctions test-state`, per state, mocked        (opt-in, needs creds)
      Every Task/Map/Parallel is mocked. Real service calls need both
      --allow-live-calls and --role-arn, and the targets are listed first.
      L4 runs only when L1 and L2 are clean and L3 returned OK.

Exit codes:
  0  clean: L1, L2 and L3 passed (and L4, when requested)
  1  errors: an ERROR in any layer, AWS returned FAIL, or AWS returned an
     unexpected result
  2  warnings only: every layer ran, no errors, warnings present
  3  no errors found, but L3 did not run (no credentials, --no-aws, or the
     AWS call was unavailable: timeout, denied, malformed response).
     Validation is incomplete; warnings may also be present. Callers that
     require AWS validation must treat 3 as a failure.
  4  setup error: a required dependency (jsonschema or jsonata-python) is
     missing, so nothing was validated. Install requirements.txt.
  64 usage error: bad or missing arguments, so nothing was read. Never a
     pass; distinct from 2 so a caller accepting warnings cannot accept it.

Usage:
  python scripts/validate.py workflow.asl.json
  python scripts/validate.py workflow.asl.json --target-type EXPRESS
  python scripts/validate.py workflow.asl.json --test-states
  python scripts/validate.py workflow.asl.json --test-states --allow-live-calls \
      --role-arn arn:aws:iam::...:role/...   # really invokes request-response Tasks
  python scripts/validate.py workflow.asl.json --json         # machine-readable output
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any

# Make scripts/ importable regardless of where we're invoked from.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import _graph_analyze  # noqa: E402
import _infer_iam      # noqa: E402
import _jsonata_syntax as _jsyntax  # noqa: E402
import _probe_creds    # noqa: E402
import _cli            # noqa: E402


EXIT_SETUP = 4

try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None  # reported by _missing_dependencies()


def _missing_dependencies() -> list[str]:
    missing = []
    if Draft202012Validator is None:
        missing.append("jsonschema")
    if not _jsyntax.HAS_PARSER:
        missing.append("jsonata-python")
    return missing


# ---------------------------------------------------------------------------
# Pretty output
# ---------------------------------------------------------------------------

# Do not emit ANSI colors when stdout is not a TTY.
_USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None

def _c(code: str, s: str) -> str:
    if not _USE_COLOR:
        return s
    return f"\033[{code}m{s}\033[0m"


_SEV_LABEL = {
    "error":   _c("31;1", "ERROR"),    # red bold
    "warning": _c("33;1", "WARN "),    # yellow bold
    "info":    _c("36",   "INFO "),    # cyan
}


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

@dataclass
class ValidateReport:
    issues: list[_graph_analyze.Issue] = field(default_factory=list)
    schema_errors: list[dict] = field(default_factory=list)
    jsonata_errors: list[tuple[str, str]] = field(default_factory=list)
    aws_validate_diagnostics: list[dict] = field(default_factory=list)
    aws_validate_unavailable_reason: str = ""
    aws_validate_result: str = ""   # OK | FAIL | UNAVAILABLE | SKIPPED | <unexpected>
    test_state_results: list[dict] = field(default_factory=list)
    test_state_skipped_reason: str = ""
    live_call_targets: list[dict] = field(default_factory=list)
    creds_reason: str = ""
    creds_ok: bool = False
    dynamic_skipped: bool = False
    iam_policy: dict = field(default_factory=dict)
    layers: dict = field(default_factory=dict)


def _load_schema() -> dict:
    schema_path = os.path.join(_HERE, "..", "schemas", "asl-jsonata.schema.json")
    with open(schema_path) as f:
        return json.load(f)


_JSONPATH_LEGACY_FIELDS = {
    "InputPath", "OutputPath", "Parameters", "ResultSelector", "ResultPath",
    "Result", "ItemsPath", "MaxConcurrencyPath", "MaxItemsPath",
    "MaxItemsPerBatchPath", "MaxInputBytesPerBatchPath",
    "ToleratedFailureCountPath", "ToleratedFailurePercentagePath",
    "TimeoutSecondsPath", "HeartbeatSecondsPath",
    "SecondsPath", "TimestampPath", "ErrorPath", "CausePath", "Iterator",
}
_JSONPATH_CHOICE_OPERATORS = {
    "Variable", "And", "Or", "Not",
    "StringEquals", "StringEqualsPath", "StringLessThan", "StringLessThanPath",
    "StringGreaterThan", "StringGreaterThanPath", "StringLessThanEquals",
    "StringLessThanEqualsPath", "StringGreaterThanEquals", "StringMatches",
    "NumericEquals", "NumericEqualsPath", "NumericLessThan",
    "NumericLessThanPath", "NumericGreaterThan", "NumericGreaterThanPath",
    "NumericLessThanEquals", "NumericGreaterThanEquals",
    "BooleanEquals", "BooleanEqualsPath",
    "TimestampEquals", "TimestampEqualsPath", "TimestampLessThan",
    "TimestampLessThanPath", "TimestampGreaterThan",
    "TimestampGreaterThanPath", "TimestampLessThanEquals",
    "TimestampGreaterThanEquals",
    "IsPresent", "IsNull", "IsNumeric", "IsString", "IsBoolean", "IsTimestamp",
}


def _explain_schema_error(err, instance) -> str:
    """Turn a jsonschema error into a short, human-friendly message."""
    # Primary intervention: detect JSONPath-era fields in state objects and
    # name them explicitly rather than dumping the whole state body.
    if isinstance(instance, dict):
        found_legacy = [k for k in instance if k in _JSONPATH_LEGACY_FIELDS]
        if found_legacy:
            return (f"JSONPath-era field(s) forbidden in JSONata mode: "
                    f"{', '.join(found_legacy)}")
        if instance.get("Type") == "Choice":
            legacy_choice = [
                k for rule in (instance.get("Choices") or []) if isinstance(rule, dict)
                for k in rule if k in _JSONPATH_CHOICE_OPERATORS
            ]
            if legacy_choice:
                uniq = sorted(set(legacy_choice))
                return (f"Choice rule uses JSONPath operator(s) {', '.join(uniq)}; "
                        "in JSONata mode, Choice rules have only Condition and Next "
                        "(plus optional Output/Assign/Comment)")
    return err.message


def run_layer_1(doc: dict) -> list[dict]:
    """JSON Schema validation. Returns a list of error dicts with path + message."""
    schema = _load_schema()
    validator = Draft202012Validator(schema)
    errors = []
    for err in validator.iter_errors(doc):
        # Build JSON Pointer-ish path
        path = "$"
        for part in err.absolute_path:
            if isinstance(part, int):
                path += f"[{part}]"
            else:
                path += f".{part}"
        errors.append({
            "path": path,
            "message": _explain_schema_error(err, err.instance),
            "validator": err.validator,
        })
    return errors


def run_layer_2(doc: dict, target_type: str) -> tuple[
    _graph_analyze.AnalysisResult, list[tuple[str, str]]
]:
    """Graph analysis + per-expression JSONata syntax check."""
    analysis = _graph_analyze.analyze(doc, target_type=target_type)
    jsonata_errors = _jsyntax.walk_and_check(doc)
    return analysis, jsonata_errors


def run_layer_3(definition_str: str, target_type: str) -> Any:
    """AWS official validator. Returns AwsValidateResult."""
    import _aws_validate
    return _aws_validate.run_from_string(definition_str, target_type) \
        if hasattr(_aws_validate, "run_from_string") else None


def _aws_validate_from_path(path: str, target_type: str):
    import _aws_validate
    return _aws_validate.run(path, target_type)


def run_layer_4(definition_str: str, doc: dict, role_arn: str | None,
                allow_live: bool = False, mocks: dict | None = None) -> list[dict]:
    import _aws_test_state
    results = _aws_test_state.run_all(
        definition_str, doc.get("States") or {}, role_arn, allow_live=allow_live,
        mocks=mocks,
    )
    return [
        {
            "state_name": r.state_name, "ok": r.ok, "status": r.status,
            "error": r.error, "next_state": r.next_state,
        }
        for r in results
    ]


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def _print_banner(text: str) -> None:
    line = "─" * min(len(text), 78)
    print(line)
    print(text)
    print(line)


def _print_human(report: ValidateReport, show_iam: bool) -> None:
    _print_banner("Layer 1 — JSON Schema")
    if not report.schema_errors:
        print(_c("32", "  ✓ schema clean"))
    else:
        for e in report.schema_errors:
            print(f"  {_SEV_LABEL['error']} {e['path']}: {e['message']}")

    _print_banner("Layer 2 — Graph & JSONata")
    for e_path, e_msg in report.jsonata_errors:
        print(f"  {_SEV_LABEL['error']} {e_path}: {e_msg}")
    for issue in report.issues:
        print(f"  {_SEV_LABEL[issue.severity]} [{issue.code}] {issue.path}: {issue.message}")
    if not report.issues and not report.jsonata_errors:
        print(_c("32", "  ✓ graph clean"))

    _print_banner("Layer 3 — aws validate-state-machine-definition")
    if report.aws_validate_unavailable_reason:
        print(_c("33", f"  ⚠ skipped: {report.aws_validate_unavailable_reason}"))
    elif not report.aws_validate_diagnostics:
        print(_c("32", "  ✓ AWS validation clean"))
    else:
        for d in report.aws_validate_diagnostics:
            sev = d.get("severity", "ERROR").lower()
            label = _SEV_LABEL.get(
                "error" if sev.startswith("error") else "warning", sev.upper()
            )
            print(f"  {label} [{d.get('code','')}] {d.get('location','')}: {d.get('message','')}")

    if report.test_state_skipped_reason:
        _print_banner("Layer 4 — test-state (per state)")
        print(_c("33", f"  ⚠ skipped: {report.test_state_skipped_reason}"))
    if report.test_state_results:
        _print_banner("Layer 4 — test-state (per state)")
        for t in report.live_call_targets:
            print(_c("33", f"  ⚠ LIVE call: {t['state_name']} → {t['resource']}"))
        for r in report.test_state_results:
            icon = _c("32", "✓") if r["ok"] else _c("31", "✗")
            line = f"  {icon} {r['state_name']} status={r['status']}"
            if r.get("next_state"):
                line += f" → {r['next_state']}"
            if r.get("error"):
                line += f"  {r['error']}"
            print(line)

    if report.creds_reason and not report.creds_ok:
        _print_banner("Credentials")
        print(_c("33", f"  ⚠ AWS creds unavailable ({report.creds_reason}); "
                        "L3/L4 were skipped"))

    _print_banner("Layer status")
    print("  " + "  ".join(f"{k}={v}" for k, v in report.layers.items()))

    if show_iam and report.iam_policy:
        _print_banner("Proposed IAM execution-role policy (review before deploying)")
        print(json.dumps(report.iam_policy, indent=2))


def _layer_status(report: ValidateReport, test_states: bool) -> dict:
    l3_err = any((d.get("severity", "ERROR")).upper().startswith("ERROR")
                 for d in report.aws_validate_diagnostics)
    if report.aws_validate_result in ("SKIPPED", "UNAVAILABLE"):
        l3 = report.aws_validate_result.lower()
    else:
        l3 = "fail" if l3_err else "pass"
    if not test_states:
        l4 = "not-requested"
    elif report.test_state_skipped_reason or report.dynamic_skipped:
        l4 = "skipped"
    else:
        l4 = "fail" if any(not r["ok"] for r in report.test_state_results) else "pass"
    return {
        "L1": "fail" if report.schema_errors else "pass",
        "L2": "fail" if (report.jsonata_errors or any(
            i.severity == "error" for i in report.issues)) else "pass",
        "L3": l3,
        "L4": l4,
    }


def _print_json(report: ValidateReport) -> None:
    print(json.dumps({
        "layers": report.layers,
        "schema_errors": report.schema_errors,
        "jsonata_errors": [{"path": p, "message": m} for p, m in report.jsonata_errors],
        "issues": [
            {"severity": i.severity, "code": i.code, "path": i.path, "message": i.message}
            for i in report.issues
        ],
        "aws_validate": {
            "result": report.aws_validate_result,
            "diagnostics": report.aws_validate_diagnostics,
            "skipped_reason": report.aws_validate_unavailable_reason,
        },
        "test_state_results": report.test_state_results,
        "test_state_skipped_reason": report.test_state_skipped_reason,
        "live_call_targets": report.live_call_targets,
        "credentials": {"ok": report.creds_ok, "reason": report.creds_reason},
        "iam_policy": report.iam_policy,
    }, indent=2))


def _has_blocking_errors(report: ValidateReport) -> bool:
    return bool(report.schema_errors) or bool(report.jsonata_errors) or any(
        i.severity == "error" for i in report.issues
    ) or any(
        (d.get("severity", "ERROR")).upper().startswith("ERROR")
        for d in report.aws_validate_diagnostics
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main(argv: list[str]) -> int:
    ap = _cli.Parser(description="Validate a JSONata-mode Step Functions ASL file.")
    ap.add_argument("path", help="path to the ASL JSON file")
    ap.add_argument("--target-type", choices=["STANDARD", "EXPRESS"], default="STANDARD")
    ap.add_argument("--test-states", action="store_true",
                    help="also run `aws stepfunctions test-state` per state (requires creds)")
    ap.add_argument("--allow-live-calls", action="store_true",
                    help="with --test-states, call request-response Tasks for real instead "
                         "of mocking them (needs --role-arn; really invokes the services)")
    ap.add_argument("--mocks",
                    help="JSON file mapping top-level state names to a mock for test-state: "
                         "either a result value or a full mock object "
                         "({\"result\": ..., \"fieldValidationMode\": \"STRICT\"})")
    ap.add_argument("--role-arn",
                    help="execution-role ARN, used only with --allow-live-calls")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of human output")
    ap.add_argument("--show-iam", action="store_true",
                    help="print proposed IAM execution-role policy")
    ap.add_argument("--no-aws", action="store_true",
                    help="skip L3/L4 even if creds are present")
    args = ap.parse_args(argv)
    missing = _missing_dependencies()
    if missing:
        req = os.path.join(_HERE, "..", "requirements.txt")
        print(f"SETUP ERROR: required dependencies missing: {', '.join(missing)}. "
              f"Nothing was validated. Install with: pip install -r {os.path.normpath(req)}",
              file=sys.stderr)
        return EXIT_SETUP
    if args.allow_live_calls and not (args.test_states and args.role_arn):
        ap.error("--allow-live-calls needs --test-states and --role-arn")

    try:
        with open(args.path) as f:
            raw = f.read()
            doc = json.loads(raw)
    except (OSError, json.JSONDecodeError) as e:
        print(f"ERROR: could not read or parse {args.path}: {e}", file=sys.stderr)
        return 1

    mocks = None
    if args.mocks:
        try:
            with open(args.mocks) as f:
                mocks = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            print(f"ERROR: could not read or parse {args.mocks}: {e}", file=sys.stderr)
            return 1

    report = ValidateReport()

    # L1
    report.schema_errors = run_layer_1(doc)

    # L2
    analysis, jsonata_errors = run_layer_2(doc, args.target_type)
    report.issues = analysis.issues
    report.jsonata_errors = jsonata_errors

    # IAM preview: unresolved permissions are warnings, so they surface
    # before anyone emits deployment scaffolding.
    try:
        perms = _infer_iam.resolve(doc)
        report.iam_policy = _infer_iam.build_policy(perms)
        for u in perms.unresolved:
            report.issues.append(_graph_analyze.Issue(
                "warning", "W_IAM_UNRESOLVED", u.path,
                f"could not infer IAM permissions for {u.resource} ({u.reason}); "
                "the deploy emitters will refuse to write a policy until you supply them "
                f'with --extra-iam under "Resolves" keyed by {u.path}'))
    except Exception as e:  # noqa: BLE001
        report.iam_policy = {"error": str(e)}

    # L3 / L4 gate
    if not args.no_aws:
        ok, reason = _probe_creds.probe()
        report.creds_ok, report.creds_reason = ok, reason
        if ok:
            res = _aws_validate_from_path(args.path, args.target_type)
            report.aws_validate_result = res.result
            if res.result == "UNAVAILABLE":
                report.aws_validate_unavailable_reason = res.error
                report.dynamic_skipped = True
            elif res.result in ("OK", "FAIL"):
                report.aws_validate_diagnostics = list(res.diagnostics)
                has_err = any((d.get("severity", "ERROR")).upper().startswith("ERROR")
                              for d in report.aws_validate_diagnostics)
                if res.result == "FAIL" and not has_err:
                    report.aws_validate_diagnostics.append({
                        "severity": "ERROR", "code": "AWS_RESULT_FAIL", "location": "",
                        "message": "AWS returned result FAIL without an ERROR diagnostic",
                    })
            else:
                report.aws_validate_diagnostics = [{
                    "severity": "ERROR", "code": "AWS_RESULT_UNEXPECTED", "location": "",
                    "message": f"unexpected validate-state-machine-definition result: {res.result!r}",
                }]
            if args.test_states:
                # test-state runs only after AWS accepted the definition. An
                # unavailable, failed or unexpected L3 result carries no
                # ERROR diagnostic of its own, so checking diagnostics alone
                # would let live calls (which can write) run unvalidated.
                if _has_blocking_errors(report):
                    report.test_state_skipped_reason = (
                        "earlier layers reported errors; fix them before test-state")
                elif report.aws_validate_result != "OK":
                    report.test_state_skipped_reason = (
                        f"AWS validation result was {report.aws_validate_result or 'empty'}, not OK"
                        + (f" ({report.aws_validate_unavailable_reason})"
                           if report.aws_validate_unavailable_reason else "")
                        + "; test-state runs only after AWS accepts the definition")
                else:
                    import _aws_test_state
                    report.live_call_targets = [
                        {"state_name": n, "resource": r}
                        for n, r in _aws_test_state.live_targets(
                            doc.get("States") or {}, args.allow_live_calls, args.role_arn)
                    ]
                    for t in report.live_call_targets:
                        print(f"LIVE test-state call: {t['state_name']} → {t['resource']}",
                              file=sys.stderr)
                    report.test_state_results = run_layer_4(
                        raw, doc, args.role_arn, allow_live=args.allow_live_calls,
                        mocks=mocks)
        else:
            report.aws_validate_unavailable_reason = f"no credentials: {reason}"
            report.aws_validate_result = "SKIPPED"
            report.dynamic_skipped = True
            if args.test_states:
                report.test_state_skipped_reason = (
                    f"AWS validation did not run (no credentials: {reason})")
    else:
        report.aws_validate_unavailable_reason = "--no-aws specified"
        report.aws_validate_result = "SKIPPED"
        report.dynamic_skipped = True
        if args.test_states:
            report.test_state_skipped_reason = "--no-aws specified"

    report.layers = _layer_status(report, args.test_states)

    # Emit
    if args.json:
        _print_json(report)
    else:
        _print_human(report, show_iam=args.show_iam)

    # Exit code
    has_l1 = bool(report.schema_errors)
    has_l2_err = any(i.severity == "error" for i in report.issues) or bool(report.jsonata_errors)
    has_l3_err = any(
        (d.get("severity", "ERROR")).upper().startswith("ERROR")
        for d in report.aws_validate_diagnostics
    )
    has_l4_err = any(not r["ok"] for r in report.test_state_results)
    if has_l1 or has_l2_err or has_l3_err or has_l4_err:
        return 1
    has_warnings = any(i.severity == "warning" for i in report.issues) or any(
        (d.get("severity", "")).upper() == "WARNING"
        for d in report.aws_validate_diagnostics
    )
    # Incomplete validation outranks warnings: a warnings-only result must
    # mean every layer ran.
    if report.dynamic_skipped:
        return 3
    if has_warnings:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
