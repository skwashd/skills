"""Every Mermaid ID is safe and distinct, and labels show state names as
written."""
from __future__ import annotations

import re

import render_mermaid

ID = r"[A-Za-z0-9_]+"


def _leaf(name):
    return {"StartAt": name, "States": {name: {"Type": "Pass", "End": True}}}


DOC = {"StartAt": "Order Items", "States": {
    "Order Items": {"Type": "Parallel", "Next": "Order-Items", "Branches": [_leaf("Step A"), _leaf("Step-A")]},
    "Order-Items": {"Type": "Map", "Next": "Order_Items", "ItemProcessor": _leaf("Say \"hi\"")},
    "Order_Items": {"Type": "Succeed"},
}}


def _ids(text):
    ids = set()
    for line in text.splitlines()[1:]:
        line = line.strip()
        if line == "end":
            continue
        if line.startswith("subgraph "):
            ids.add(line.split()[1].split("[")[0])
            continue
        line = re.sub(r'\|[^|]*\|', " ", line)  # edge labels
        line = re.sub(r'"[^"]*"', '""', line)  # node labels
        for tok in re.split(r"\s*-\.->\s*|\s*-->\s*", line):
            ids.add(re.match(r"[^\[\(\{]*", tok).group(0).strip())
    return {i for i in ids if i}


def test_all_ids_are_mermaid_safe():
    text = render_mermaid.render(DOC)
    ids = _ids(text)
    assert ids
    bad = [i for i in ids if not re.fullmatch(ID, i)]
    assert not bad, bad


def test_names_that_normalise_alike_get_distinct_nodes():
    text = render_mermaid.render(DOC)
    decls = [l.strip() for l in text.splitlines() if '["' in l or '(("' in l]
    ids = [re.match(ID, d).group(0) for d in decls if not d.startswith("subgraph")]
    assert len(ids) == len(set(ids))
    # three top-level states + two branch leaves + one iteration leaf
    assert len(ids) == 6


def test_start_and_end_markers_in_nested_scopes_are_distinct():
    text = render_mermaid.render(DOC)
    starts = set(re.findall(r"(\S+)\(\[Start\]\)", text))
    ends = set(re.findall(r"(\S+)\(\[End\]\)", text))
    assert len(starts) == 4 and len(ends) == 3  # root + 3 nested
    assert all(re.fullmatch(ID, i) for i in starts | ends)


def test_labels_keep_names_and_escape_quotes():
    text = render_mermaid.render(DOC)
    assert "Order Items / branch 0" in text
    assert "Say #quot;hi#quot;" in text


def test_root_end_marker_is_not_the_end_keyword():
    text = render_mermaid.render(_leaf("Only"))
    assert "--> END([End])" in text
    assert not re.search(r"(^|\s)end[_(\[]", text)


def test_hash_and_angle_brackets_are_escaped():
    # Mermaid reads "#e;" as an entity code and renders labels as HTML.
    assert render_mermaid._text('Step #2; <b>"x"</b>') == \
        "Step #35;2; #lt;b#gt;#quot;x#quot;#lt;/b#gt;"
