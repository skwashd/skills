"""
Thin wrapper around `aws stepfunctions test-state`.

We test states one at a time. Every Task, Map and Parallel state is mocked
by default, so this layer never calls a real service: test-state with a role
and no mock really invokes the integration (a DynamoDB PutItem writes, an
SNS Publish sends). Request-response Tasks are called for real only when the
caller passes allow_live=True and a role ARN; `live_targets()` lists them so
the caller can show what will be called before anything runs.

This is a sanity-check layer, not a substitute for real integration tests.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field

import _arn


@dataclass
class TestStateResult:
    state_name: str
    ok: bool
    status: str = ""
    error: str = ""
    next_state: str = ""
    inspection: dict = field(default_factory=dict)


_MOCKABLE = ("Task", "Map", "Parallel")


def _can_call_live(state: dict) -> bool:
    """Only plain request-response Tasks can run unmocked; .sync, callbacks,
    activities, Map and Parallel always need a mock."""
    return (state.get("Type") == "Task"
            and _arn.integration_pattern(state.get("Resource")) == _arn.REQUEST_RESPONSE)


def _use_mock(state: dict, allow_live: bool, role_arn: str | None) -> bool:
    if state.get("Type") not in _MOCKABLE:
        return False
    return not (allow_live and role_arn and _can_call_live(state))


def live_targets(states: dict, allow_live: bool, role_arn: str | None) -> list[tuple[str, str]]:
    """(state name, Resource) for every state that would be called for real."""
    return [
        (name, body.get("Resource", ""))
        for name, body in states.items()
        if isinstance(body, dict) and body.get("Type") in _MOCKABLE
        and not _use_mock(body, allow_live, role_arn)
    ]


def _default_mock(state: dict) -> dict:
    """Emit a minimal STRICT mock that returns an empty result object."""
    return {
        "result": {},
        "fieldValidationMode": "NONE",
    }


def run_one(
    state_machine_definition_str: str,
    state_name: str,
    state_body: dict,
    role_arn: str | None,
    sample_input: dict | None,
    timeout_s: float = 30.0,
    allow_live: bool = False,
) -> TestStateResult:
    cli = shutil.which("aws")
    if cli is None:
        return TestStateResult(state_name=state_name, ok=False,
                               error="aws CLI not found on PATH")

    args = [
        cli, "stepfunctions", "test-state",
        "--definition", state_machine_definition_str,
        "--state-name", state_name,
        "--inspection-level", "DEBUG",
        "--output", "json",
    ]
    if sample_input is not None:
        args.extend(["--input", json.dumps(sample_input)])

    if _use_mock(state_body, allow_live, role_arn):
        args.extend(["--mock", json.dumps(_default_mock(state_body))])
    elif state_body.get("Type") in _MOCKABLE:
        args.extend(["--role-arn", role_arn])

    try:
        proc = subprocess.run(args, capture_output=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return TestStateResult(state_name=state_name, ok=False,
                               error="aws test-state timed out")

    stdout = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
    stderr = (proc.stderr or b"").decode("utf-8", errors="replace").strip()

    if proc.returncode != 0:
        return TestStateResult(state_name=state_name, ok=False,
                               error=f"cli rc={proc.returncode}: {stderr or stdout}")

    try:
        response = json.loads(stdout) if stdout else {}
    except json.JSONDecodeError as e:
        return TestStateResult(state_name=state_name, ok=False,
                               error=f"could not parse aws response: {e}")

    status = response.get("status", "")
    ok = status == "SUCCEEDED"
    err = response.get("error", "") or ""
    cause = response.get("cause", "") or ""
    return TestStateResult(
        state_name=state_name,
        ok=ok,
        status=status,
        error=f"{err} {cause}".strip(),
        next_state=response.get("nextState", ""),
        inspection=response.get("inspectionData", {}) or {},
    )


def run_all(
    definition_str: str,
    states: dict,
    role_arn: str | None,
    sample_input: dict | None = None,
    allow_live: bool = False,
) -> list[TestStateResult]:
    results: list[TestStateResult] = []
    for name, body in states.items():
        if not isinstance(body, dict):
            continue
        results.append(run_one(definition_str, name, body, role_arn, sample_input,
                               allow_live=allow_live))
    return results
