#!/usr/bin/env bash
# run-suite.sh — run one pytest suite offline and record its counts.
#
#   .github/scripts/run-suite.sh <name> <pytest path>...
#
# Each suite runs in its own process (the skills' test helpers share module
# names). The run fails if pytest fails, if it collected nothing, or if any
# test was skipped: a skip here would mean a missing dependency, since every
# test in these suites runs without AWS, tflint or a model client. A row is
# appended to $GITHUB_STEP_SUMMARY when it is set.
set -euo pipefail

[ "$#" -ge 2 ] || { echo "usage: $0 name path..." >&2; exit 64; }
name=$1
shift

here=$(cd "$(dirname "$0")" && pwd)
junit="${RUNNER_TEMP:-${TMPDIR:-/tmp}}/junit-$name.xml"
rm -f "$junit"

rc=0
"$here/offline.sh" uv run --no-sync pytest -q -rs -p no:cacheprovider \
  --junitxml="$junit" "$@" || rc=$?

uv run --no-sync python - "$name" "$junit" "$rc" "$@" <<'PY' || { [ "$rc" -ne 0 ] || rc=1; }
import os
import sys
import xml.etree.ElementTree as ET

name, junit, rc, paths = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4:]
counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
if os.path.exists(junit):
    root = ET.parse(junit).getroot()
    for suite in ([root] if root.tag == "testsuite" else root.iter("testsuite")):
        for k in counts:
            counts[k] += int(suite.get(k, 0))
passed = counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"]
problems = []
if rc:
    problems.append(f"pytest exited {rc}")
if counts["tests"] == 0:
    problems.append("no tests collected")
if counts["skipped"]:
    problems.append(f"{counts['skipped']} skipped (a dependency is missing?)")
outcome = "pass" if not problems else "FAIL: " + "; ".join(problems)
paths_md = ", ".join(f"`{p}`" for p in paths)
row = (f"| {name} | {paths_md} | {passed} | {counts['failures'] + counts['errors']} "
       f"| {counts['skipped']} | {outcome} |")
print(row)
summary = os.environ.get("GITHUB_STEP_SUMMARY")
if summary:
    with open(summary, "a") as f:
        f.write(row + "\n")
sys.exit(1 if problems else 0)
PY

exit "$rc"
