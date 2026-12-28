"""The SAM template uses a valid alphanumeric logical ID and puts the
state machine's name in its Name property."""
from __future__ import annotations

import re

import pytest
import yaml

import emit_sam


class _CfnLoader(yaml.SafeLoader):
    pass


_CfnLoader.add_multi_constructor("!", lambda loader, tag, node: {
    tag: loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode)
    else loader.construct_sequence(node)})

DOC = {"QueryLanguage": "JSONata", "StartAt": "Done", "States": {"Done": {"Type": "Succeed"}}}


@pytest.mark.parametrize("name", ["my-state-machine", "my_state_machine", "Orders", "StateMachineLogGroup"])
def test_logical_ids_valid_and_refs_resolve(name, tmp_path, write_asl):
    out = tmp_path / "out"
    assert emit_sam.main(["--asl", str(write_asl(DOC)), "--name", name, "--outdir", str(out)]) == 0
    tpl = yaml.load((out / "template.yaml").read_text(), Loader=_CfnLoader)
    resources = tpl["Resources"]
    assert all(re.fullmatch(r"[A-Za-z0-9]+", k) for k in resources)
    assert len(resources) == 2  # no collision even when the name matches a logical ID
    sm = resources["StateMachine"]
    assert sm["Properties"]["Name"] == name
    assert tpl["Outputs"]["StateMachineArn"]["Value"] == {"Ref": "StateMachine"}
    assert resources["StateMachineLogGroup"]["Properties"]["LogGroupName"] == f"/aws/vendedlogs/states/{name}"
