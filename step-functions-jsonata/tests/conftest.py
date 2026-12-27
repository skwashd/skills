"""Shared fixtures. No test here talks to AWS: `fake_aws` puts a stub `aws`
executable first on PATH that records its argv and replies from a script."""
from __future__ import annotations

import json
import os
import stat
import sys
import textwrap
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parent.parent
SCRIPTS = SKILL / "scripts"
TEMPLATES = SKILL / "templates"
for p in (SCRIPTS, SCRIPTS / "deploy"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


class FakeAws:
    """Stub AWS CLI. `replies` maps a subcommand (e.g. "test-state") to a
    dict with optional `rc`, `stdout` (str or JSON-able) and `stderr`."""

    def __init__(self, root: Path):
        self.root = root
        self.log = root / "calls.jsonl"
        self.files_log = root / "files.jsonl"
        self.replies_file = root / "replies.json"
        self.replies: dict[str, dict] = {}
        exe = root / "aws"
        exe.write_text(textwrap.dedent(f"""\
            #!{sys.executable}
            import json, sys
            argv = sys.argv[1:]
            with open({str(self.log)!r}, "a") as f:
                f.write(json.dumps(argv) + "\\n")
            # Keep what file:// arguments held: callers often pass temp files.
            for a in argv:
                if a.startswith("file://"):
                    with open({str(self.files_log)!r}, "a") as f:
                        f.write(json.dumps([argv[:2], open(a[7:]).read()]) + "\\n")
            replies = json.load(open({str(self.replies_file)!r}))
            sub = argv[1] if len(argv) > 1 else ""
            r = replies.get(sub, replies.get("*", {{"stdout": "{{}}"}}))
            out = r.get("stdout", "")
            if not isinstance(out, str):
                out = json.dumps(out)
            sys.stdout.write(out)
            sys.stderr.write(r.get("stderr", ""))
            sys.exit(r.get("rc", 0))
            """))
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        self.save()

    def reply(self, sub: str, **kw) -> None:
        self.replies[sub] = kw
        self.save()

    def save(self) -> None:
        self.replies_file.write_text(json.dumps(self.replies))

    def file_args(self, sub: str) -> list[str]:
        """Contents of the file:// arguments passed to `sub`, in call order."""
        if not self.files_log.exists():
            return []
        rows = [json.loads(l) for l in self.files_log.read_text().splitlines() if l]
        return [content for argv, content in rows if len(argv) > 1 and argv[1] == sub]

    def calls(self, sub: str | None = None) -> list[list[str]]:
        if not self.log.exists():
            return []
        rows = [json.loads(l) for l in self.log.read_text().splitlines() if l]
        return [r for r in rows if sub is None or (len(r) > 1 and r[1] == sub)]


@pytest.fixture
def fake_aws(tmp_path, monkeypatch):
    root = tmp_path / "awsbin"
    root.mkdir()
    fa = FakeAws(root)
    monkeypatch.setenv("PATH", f"{root}{os.pathsep}{os.environ['PATH']}")
    return fa


@pytest.fixture
def write_asl(tmp_path):
    def _write(doc: dict, name: str = "sm.asl.json") -> Path:
        p = tmp_path / name
        p.write_text(json.dumps(doc, indent=2))
        return p
    return _write
