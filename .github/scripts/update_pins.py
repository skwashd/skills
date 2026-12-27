#!/usr/bin/env python3
"""Move the version pins the skills quote to the newest release that has cleared cooldown.

Three kinds of pin are kept current:

1. SHA-pinned actions, anywhere in a tracked text file:
       uses: owner/repo@<40-hex-sha> # vX.Y.Z
2. The zizmor tool version passed to zizmorcore/zizmor-action:
       with:
         version: "X.Y.Z"
3. tflint plugin versions:
       version = "X.Y.Z"
       source  = "github.com/owner/repo"

Prose that names a version as a fact ("since v7.0.0", "requires >= 1.28.0") is left
alone: those are statements about history or a floor, not pins.

A release is eligible once it has been published for COOLDOWN_DAYS, the same window the
skills ask of Dependabot. Pins only ever move forward.

Usage:
    python3 .github/scripts/update_pins.py            # rewrite files, print a summary
    python3 .github/scripts/update_pins.py --check    # print the summary, change nothing

Set GITHUB_TOKEN to avoid the 60 requests/hour unauthenticated API limit.
Exit status: 0 on success (whether or not anything changed), 1 if a lookup failed.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.request

COOLDOWN_DAYS = 3
API = "https://api.github.com"
TEXT_SUFFIXES = {".md", ".yml", ".yaml", ".hcl", ".json", ".tf"}

# Paths that are never rewritten.
EXCLUDED_PREFIXES = (
    # GITHUB_TOKEN cannot push workflow changes; Dependabot keeps these current.
    ".github/workflows/",
    # Third-party skills, vendored as submodules.
    ".external/",
    # Fixtures whose versions are the evidence the eval is about.
    "ci-failure-triage/evals/files/",
    "github-actions-security/evals/files/stale-pins/",
)

ACTION_PIN = re.compile(
    r"(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)(?P<path>(?:/[A-Za-z0-9_./-]+)?)"
    r"@(?P<sha>[0-9a-f]{40})(?P<gap>\s*#\s*)(?P<tag>v?\d+\.\d+\.\d+)"
)
ZIZMOR_VERSION = re.compile(
    r"(?P<head>zizmorcore/zizmor-action@[^\n]*\n\s*with:\n\s*version:\s*\")"
    r"(?P<version>\d+\.\d+\.\d+)(?=\")"
)
TFLINT_PLUGIN = re.compile(
    r"(?P<head>version\s*=\s*\")(?P<version>\d+\.\d+\.\d+)"
    r"(?P<tail>\"\s*\n\s*source\s*=\s*\"github\.com/(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\")"
)
SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


class LookupFailed(Exception):
    pass


def api_get(path: str):
    request = urllib.request.Request(
        f"{API}{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "skills-update-pins",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise LookupFailed(f"GET {path}: {error}") from error


def parse_version(tag: str) -> tuple[int, int, int] | None:
    match = SEMVER.match(tag)
    return tuple(int(part) for part in match.groups()) if match else None


class Releases:
    """Newest eligible release per repository, looked up once each."""

    def __init__(self, now: datetime.datetime) -> None:
        self.cutoff = now - datetime.timedelta(days=COOLDOWN_DAYS)
        self._latest: dict[str, tuple[str, tuple[int, int, int]] | None] = {}
        self._shas: dict[tuple[str, str], str] = {}

    def latest(self, repo: str) -> tuple[str, tuple[int, int, int]] | None:
        """Return (tag, version) of the newest stable release past cooldown, if any."""
        if repo not in self._latest:
            best = None
            for release in api_get(f"/repos/{repo}/releases?per_page=50"):
                if release.get("draft") or release.get("prerelease"):
                    continue
                version = parse_version(release.get("tag_name", ""))
                published = release.get("published_at")
                if version is None or not published:
                    continue
                if datetime.datetime.fromisoformat(published) > self.cutoff:
                    continue
                if best is None or version > best[1]:
                    best = (release["tag_name"], version)
            self._latest[repo] = best
        return self._latest[repo]

    def sha(self, repo: str, tag: str) -> str:
        """Resolve a tag to its commit SHA. /commits/{ref} skips annotated tag objects."""
        key = (repo, tag)
        if key not in self._shas:
            sha = api_get(f"/repos/{repo}/commits/{tag}").get("sha", "")
            if not re.fullmatch(r"[0-9a-f]{40}", sha):
                raise LookupFailed(f"{repo}@{tag}: no commit SHA in response")
            self._shas[key] = sha
        return self._shas[key]


def newer(releases: Releases, repo: str, current: str) -> tuple[str, str] | None:
    """Return (tag, bare version) when an eligible release is newer than `current`."""
    current_version = parse_version(current)
    latest = releases.latest(repo)
    if current_version is None or latest is None or latest[1] <= current_version:
        return None
    tag = latest[0]
    return tag, tag.removeprefix("v")


def rewrite(text: str, releases: Releases, changes: set[str]) -> str:
    def action(match: re.Match) -> str:
        repo = match["repo"]
        found = newer(releases, repo, match["tag"])
        if found is None:
            return match[0]
        tag, bare = found
        # Keep the comment in the style it already has (with or without the leading v).
        shown = tag if match["tag"].startswith("v") else bare
        changes.add(f"`{repo}` {match['tag']} → {shown}")
        return f"{repo}{match['path']}@{releases.sha(repo, tag)}{match['gap']}{shown}"

    def zizmor(match: re.Match) -> str:
        found = newer(releases, "zizmorcore/zizmor", match["version"])
        if found is None:
            return match[0]
        changes.add(f"`zizmor` {match['version']} → {found[1]}")
        return f"{match['head']}{found[1]}"

    def tflint(match: re.Match) -> str:
        found = newer(releases, match["repo"], match["version"])
        if found is None:
            return match[0]
        changes.add(f"`{match['repo']}` {match['version']} → {found[1]}")
        return f"{match['head']}{found[1]}{match['tail']}"

    # The zizmor pass runs first: it anchors on the action line the next pass rewrites.
    text = ZIZMOR_VERSION.sub(zizmor, text)
    text = ACTION_PIN.sub(action, text)
    return TFLINT_PLUGIN.sub(tflint, text)


def tracked_files(root: pathlib.Path) -> list[pathlib.Path]:
    listing = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True, text=True
    ).stdout
    files = []
    for name in filter(None, listing.split("\0")):
        path = root / name
        if name.startswith(EXCLUDED_PREFIXES) or path.suffix not in TEXT_SUFFIXES:
            continue
        # Symlinked skills point into .external/, and submodules are not files.
        if path.is_symlink() or not path.is_file():
            continue
        files.append(path)
    return files


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="report changes without writing")
    args = parser.parse_args()

    root = pathlib.Path(
        subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], check=True, capture_output=True, text=True
        ).stdout.strip()
    )
    releases = Releases(datetime.datetime.now(datetime.UTC))
    changes: set[str] = set()
    touched: list[str] = []

    try:
        for path in tracked_files(root):
            original = path.read_text(encoding="utf-8")
            updated = rewrite(original, releases, changes)
            if updated != original:
                touched.append(str(path.relative_to(root)))
                if not args.check:
                    path.write_text(updated, encoding="utf-8")
    except LookupFailed as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    if not changes:
        print("All pins are current.")
        return 0

    print(f"Releases published at least {COOLDOWN_DAYS} days ago:\n")
    for change in sorted(changes):
        print(f"- {change}")
    print("\nFiles changed:\n")
    for name in touched:
        print(f"- `{name}`")
    return 0


if __name__ == "__main__":
    sys.exit(main())
