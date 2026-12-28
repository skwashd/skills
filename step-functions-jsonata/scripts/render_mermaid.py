#!/usr/bin/env python3
"""
Render a JSONata-mode ASL state machine as a Mermaid flowchart.

Mermaid is chosen because it renders inline in GitHub, many IDEs, and most
markdown previewers, which makes diagrams trivially reviewable. The output
is text; pipe it into a file or paste it into a markdown block.

Usage:
    python scripts/render_mermaid.py workflow.asl.json > workflow.mmd
    python scripts/render_mermaid.py workflow.asl.json --direction LR
"""
from __future__ import annotations

import argparse
import json
import re
import sys


_ID_SAFE = re.compile(r"[^A-Za-z0-9_]")


class _Ids:
    """Allocate Mermaid node IDs. Every node, subgraph and start/end marker
    goes through here, so IDs are always [A-Za-z0-9_]+ and two different
    keys never share an ID, even when their names normalise the same
    ("Order Items" vs "Order_Items"). Prefixes (s_, g_, START, END) keep
    IDs clear of Mermaid's lowercase `end` keyword and of the o/x edge
    shorthands."""

    def __init__(self) -> None:
        self._by_key: dict[tuple, str] = {}
        self._used: set[str] = set()

    def get(self, *key: str) -> str:
        if key in self._by_key:
            return self._by_key[key]
        base = _ID_SAFE.sub("_", "_".join(key)) or "n"
        if base[0].isdigit():
            base = f"n_{base}"
        nid, n = base, 2
        while nid in self._used:
            nid, n = f"{base}_{n}", n + 1
        self._used.add(nid)
        self._by_key[key] = nid
        return nid


def _text(s: str) -> str:
    """Escape a label for use inside Mermaid double quotes. Mermaid reads
    `#name;` and `#123;` as entity codes and renders labels as HTML, so `#`
    is escaped first (a state named "Step #2;" would otherwise lose its
    text), then the quote and angle brackets."""
    return (s.replace("#", "#35;").replace('"', "#quot;")
             .replace("<", "#lt;").replace(">", "#gt;"))


def _label(state: dict, name: str) -> str:
    t = state.get("Type", "Unknown")
    # Compact label showing state type and, for Task, a short Resource tag.
    if t == "Task":
        r = state.get("Resource", "")
        short = r.split(":")[-1] if r else ""
        return f"{_text(name)}<br/><small>Task · {_text(short)}</small>"
    return f"{_text(name)}<br/><small>{_text(str(t))}</small>"


def _emit_branch(
    machine: dict, out: list[str], ids: _Ids, scope: tuple = (), indent: int = 1
) -> None:
    pad = "    " * indent
    states = machine.get("States") or {}
    start = machine.get("StartAt")
    node = lambda n: ids.get("s", *scope, n)  # noqa: E731

    # Declare states with labels
    for name, state in states.items():
        if not isinstance(state, dict):
            continue
        node_id = node(name)
        label = _label(state, name)
        t = state.get("Type")
        if t in ("Succeed", "Fail"):
            out.append(f'{pad}{node_id}(("{label}"))')
        elif t == "Choice":
            out.append(f'{pad}{node_id}{{"{label}"}}')
        else:
            out.append(f'{pad}{node_id}["{label}"]')

    # StartAt edge
    if isinstance(start, str) and start in states:
        out.append(f"{pad}{ids.get('START', *scope)}([Start]) --> {node(start)}")

    # Transition edges
    for name, state in states.items():
        if not isinstance(state, dict):
            continue
        src = node(name)
        t = state.get("Type")
        if t == "Choice":
            for i, rule in enumerate(state.get("Choices") or []):
                if isinstance(rule, dict) and "Next" in rule:
                    out.append(f"{pad}{src} -->|Choice {i}| {node(rule['Next'])}")
            if "Default" in state:
                out.append(f"{pad}{src} -.->|Default| {node(state['Default'])}")
        else:
            if "Next" in state:
                out.append(f"{pad}{src} --> {node(state['Next'])}")
            if state.get("End") is True:
                out.append(f"{pad}{src} --> {ids.get('END', *scope)}([End])")

        for i, catch in enumerate(state.get("Catch") or []):
            if isinstance(catch, dict) and "Next" in catch:
                errs = _text(",".join(catch.get("ErrorEquals") or []))
                out.append(f'{pad}{src} -.->|"Catch: {errs}"| {node(catch["Next"])}')

    # Recurse into Parallel branches and Map ItemProcessor
    for name, state in states.items():
        if not isinstance(state, dict):
            continue
        if state.get("Type") == "Parallel":
            for bi, branch in enumerate(state.get("Branches") or []):
                sub = (*scope, name, f"B{bi}")
                out.append(f'{pad}subgraph {ids.get("g", *sub)}["{_text(name)} / branch {bi}"]')
                _emit_branch(branch, out, ids, sub, indent + 1)
                out.append(f"{pad}end")
        if state.get("Type") == "Map":
            processor = state.get("ItemProcessor")
            if isinstance(processor, dict):
                sub = (*scope, name, "I")
                out.append(f'{pad}subgraph {ids.get("g", *sub)}["{_text(name)} / iteration"]')
                _emit_branch(processor, out, ids, sub, indent + 1)
                out.append(f"{pad}end")


def render(machine: dict, direction: str = "TB") -> str:
    out: list[str] = [f"flowchart {direction}"]
    _emit_branch(machine, out, _Ids())
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Render a JSONata-mode ASL file as Mermaid.")
    ap.add_argument("path", help="path to ASL JSON file")
    ap.add_argument("--direction", default="TB", choices=["TB", "BT", "LR", "RL"],
                    help="Mermaid flowchart direction (default: TB)")
    args = ap.parse_args(argv)
    with open(args.path) as f:
        doc = json.load(f)
    sys.stdout.write(render(doc, direction=args.direction))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
