#!/usr/bin/env python3
"""Read a CloudFormation YAML template into plain Python data.

CloudFormation's short tags (!Ref, !Sub, !GetAtt, !If and the rest) become
the long forms ({"Ref": ...}, {"Fn::Sub": ...}), so the result can be checked
by the tests or written out as a JSON template. Used by
cloudformation/tests/test_templates.py and scripts/cfn/import-template.py.
Needs PyYAML; nothing here touches the network.
"""
from __future__ import annotations

import yaml


class _Loader(yaml.SafeLoader):
    pass


def _construct(tag: str):
    def build(loader: yaml.SafeLoader, node: yaml.Node):
        if isinstance(node, yaml.ScalarNode):
            value = loader.construct_scalar(node)
            if tag == "Ref":
                return {"Ref": value}
            if tag == "Fn::GetAtt":
                resource, _, attribute = value.partition(".")
                return {"Fn::GetAtt": [resource, attribute]}
            return {tag: value}
        if isinstance(node, yaml.SequenceNode):
            return {tag: loader.construct_sequence(node, deep=True)}
        return {tag: loader.construct_mapping(node, deep=True)}
    return build


_TAGS = {
    "Ref": "Ref", "Condition": "Condition", "Sub": "Fn::Sub", "GetAtt": "Fn::GetAtt",
    "Join": "Fn::Join", "Select": "Fn::Select", "Split": "Fn::Split", "If": "Fn::If",
    "Equals": "Fn::Equals", "Not": "Fn::Not", "And": "Fn::And", "Or": "Fn::Or",
    "FindInMap": "Fn::FindInMap", "GetAZs": "Fn::GetAZs", "ImportValue": "Fn::ImportValue",
    "Base64": "Fn::Base64", "Cidr": "Fn::Cidr",
}
for _short, _long in _TAGS.items():
    _Loader.add_constructor("!" + _short, _construct(_long))


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        return yaml.load(handle, Loader=_Loader)  # noqa: S506 (a SafeLoader subclass)
