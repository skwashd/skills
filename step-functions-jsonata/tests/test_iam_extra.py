"""--extra-iam is additive. Only a "Resolves" entry for an exact unresolved
state path clears it; any other gap still needs --allow-unresolved-iam,
and every remaining path is reported when that is given."""
from __future__ import annotations

import json

import pytest

import _infer_iam
from test_iam import EMITTERS, FN, _emit, _machine, _task

DOC = _machine(
    Score=_task(FN),
    First=_task("arn:aws:states:::madeup:doThing"),
    Second=_task("arn:aws:states:::aws-sdk:kinesis:putRecords"),
)
PATHS = ["$.States.First", "$.States.Second"]
UNRELATED = [{"Effect": "Allow", "Action": ["s3:ListAllMyBuckets"], "Resource": "*"}]
FIRST = {"Effect": "Allow", "Action": ["madeup:DoThing"], "Resource": "arn:aws:madeup:::thing/1",
         "Condition": {"StringEquals": {"aws:RequestedRegion": "us-east-1"}}}
SECOND = {"Effect": "Allow", "Action": ["kinesis:PutRecords"],
          "Resource": "arn:aws:kinesis:us-east-1:123456789012:stream/s"}


def _extra(tmp_path, data):
    f = tmp_path / "extra.json"
    f.write_text(json.dumps(data))
    return str(f)


def _text(out):
    return "\n".join(p.read_text() for p in out.iterdir()
                     if p.suffix in (".tf", ".json", ".yaml", ".ts"))


@pytest.mark.parametrize("name", EMITTERS)
@pytest.mark.parametrize("data", [
    UNRELATED,
    {"Statement": UNRELATED},
    {"Resolves": {PATHS[0]: [FIRST]}},
    {"Resolves": {"$.States.Score": [FIRST]}, "Statement": [SECOND]},
], ids=["unrelated-list", "unrelated-document", "partial", "wrong-path"])
def test_extras_do_not_clear_unlisted_paths(name, data, tmp_path, write_asl, capsys):
    mod, _ = EMITTERS[name]
    with pytest.raises(SystemExit) as e:
        _emit(mod, write_asl(DOC), tmp_path / "out", "--extra-iam", _extra(tmp_path, data))
    assert e.value.code == _infer_iam.EXIT_UNRESOLVED
    err = capsys.readouterr().err
    assert PATHS[1] in err


@pytest.mark.parametrize("name", EMITTERS)
def test_resolving_every_path_emits_the_statements(name, tmp_path, write_asl):
    mod, _ = EMITTERS[name]
    out = tmp_path / "out"
    extra = _extra(tmp_path, {"Resolves": {PATHS[0]: [FIRST], PATHS[1]: [SECOND]},
                              "Statement": UNRELATED})
    assert _emit(mod, write_asl(DOC), out, "--extra-iam", extra) == 0
    text = _text(out)
    for action in ("madeup:DoThing", "kinesis:PutRecords", "s3:ListAllMyBuckets"):
        assert action in text
    assert "aws:RequestedRegion" in text


@pytest.mark.parametrize("name", EMITTERS)
def test_acceptance_keeps_conditions_and_reports_every_remaining_path(name, tmp_path, write_asl,
                                                                      capsys):
    mod, _ = EMITTERS[name]
    out = tmp_path / "out"
    extra = _extra(tmp_path, {"Statement": [FIRST]})
    assert _emit(mod, write_asl(DOC), out, "--extra-iam", extra, "--allow-unresolved-iam") == 0
    err = capsys.readouterr().err
    assert all(p in err for p in PATHS)
    assert "aws:RequestedRegion" in _text(out)


def test_stale_resolves_path_warns_but_still_adds(tmp_path, write_asl, capsys):
    mod, _ = EMITTERS["cloudformation"]
    out = tmp_path / "out"
    extra = _extra(tmp_path, {"Resolves": {PATHS[0]: [FIRST], PATHS[1]: [SECOND],
                                           "$.States.Gone": [UNRELATED[0]]}})
    assert _emit(mod, write_asl(DOC), out, "--extra-iam", extra) == 0
    assert "$.States.Gone" in capsys.readouterr().err
    assert "s3:ListAllMyBuckets" in _text(out)


@pytest.mark.parametrize("data,msg", [
    ({"Resolves": []}, "Resolves"),
    ({"Resolves": {PATHS[0]: [{"Effect": "Allow"}]}}, "needs an Action"),
    ("nope", "expected"),
])
def test_malformed_extras_are_rejected(data, msg, tmp_path, write_asl):
    mod, _ = EMITTERS["cli"]
    with pytest.raises(SystemExit) as e:
        _emit(mod, write_asl(DOC), tmp_path / "out", "--extra-iam", _extra(tmp_path, data))
    assert msg in str(e.value.code)
