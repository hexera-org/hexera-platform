# Responsibility: Verify every tool Opus is given (the engineer's own list, every workspace package's registered tool for
#   the lead and the worker, the checker's): every field is typed, a string-or-object field is one of the few that truly
#   are both, every required field is a property, and each tool carries exactly ONE example that validates against its
#   own schema (shared dev a4bc4847, 20 Dec: a family turn of ~3 min with Opus unsure of a command's op).
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pytest

from meshpipeline.engineer import tools as TL
from meshpipeline.engineer import ws_registry as R

_TYPES: dict[str, Any] = {"string": str, "array": list, "object": Mapping, "boolean": bool}


def _every_tool() -> list[dict[str, Any]]:
    R.load_all()
    out, seen = [], set()
    for spec in [*TL.EVERY, *R.tools("lead"), *R.tools("worker"), TL.CHECKER_LOOK, *TL.CHECKER, *TL.CHECKER_REPORT]:
        key = (spec["function"]["name"], spec["function"]["description"])
        if key not in seen:
            seen.add(key)
            out.append(spec)
    return out


TOOLS = _every_tool()
IDS = [t["function"]["name"] for t in TOOLS]

#: the only fields that are truly one thing or another: a place (a name or a region), a view of a look sheet (a name or
#: a close-up), a measured value or a bar that is a number or a word
_BOTH = [TL._PLACE, TL._VIEW]


def _is_type(value: Any, kind: str) -> bool:
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return isinstance(value, _TYPES[kind])


def errors(value: Any, schema: Mapping[str, Any], path: str = "$") -> list[str]:
    """A small JSON Schema check (type, enum, properties, required, items, anyOf, additionalProperties): jsonschema is
    not installed in the product's venv."""
    if "anyOf" in schema:
        if not any(not errors(value, s, path) for s in schema["anyOf"]):
            return [f"{path}: matches none of anyOf"]
        return []
    out: list[str] = []
    kind = schema.get("type")
    if kind is not None and not _is_type(value, kind):
        return [f"{path}: {json.dumps(value)} is not {kind}"]
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{path}: {value!r} not in {schema['enum']}")
    if isinstance(value, Mapping):
        props = schema.get("properties") or {}
        out += [f"{path}: missing {k}" for k in schema.get("required") or [] if k not in value]
        extra = schema.get("additionalProperties")
        for k, v in value.items():
            if k in props:
                out += errors(v, props[k], f"{path}.{k}")
            elif extra is False:
                out.append(f"{path}: {k} is not a field")
            elif isinstance(extra, Mapping):
                out += errors(v, extra, f"{path}.{k}")
    if isinstance(value, list) and isinstance(schema.get("items"), Mapping):
        for i, v in enumerate(value):
            out += errors(v, schema["items"], f"{path}[{i}]")
    return out


def untyped(schema: Mapping[str, Any], path: str) -> list[str]:
    """Every field without a type (an anyOf counts when each choice has one and it is one of _BOTH or number-or-word)."""
    out: list[str] = []
    if "anyOf" in schema:
        kinds = sorted(str(s.get("type")) for s in schema["anyOf"])
        if not (schema in _BOTH or kinds == ["number", "string"]):
            out.append(f"{path}: anyOf {kinds} is not one of the fields that are truly both")
        for i, s in enumerate(schema["anyOf"]):
            out += untyped(s, f"{path}|{i}")
        return out
    if "type" not in schema:
        return [f"{path}: no type"]
    for k, v in (schema.get("properties") or {}).items():
        out += untyped(v, f"{path}.{k}")
    if schema.get("type") == "object":
        missing = [k for k in schema.get("required") or [] if k not in (schema.get("properties") or {})]
        out += [f"{path}: required {k} is not a property" for k in missing]
    if schema.get("type") == "array":
        items = schema.get("items")
        out += [f"{path}[]: no items schema"] if not isinstance(items, Mapping) else untyped(items, f"{path}[]")
    if isinstance(schema.get("additionalProperties"), Mapping):
        out += untyped(schema["additionalProperties"], f"{path}{{*}}")
    return out


def test_every_tool_is_walked():
    names = set(IDS)
    assert {"propose_family", "fix_family", "study_round", "propose_study", "set_size", "reply", "verdict",
            "report_to_lead", "look_worker"} <= names
    assert len(TOOLS) >= 60


@pytest.mark.parametrize("spec", TOOLS, ids=IDS)
def test_every_field_is_typed(spec):
    params = spec["function"]["parameters"]
    assert params["type"] == "object"
    assert untyped(params, spec["function"]["name"]) == []


@pytest.mark.parametrize("spec", TOOLS, ids=IDS)
def test_every_tool_has_exactly_one_example_and_it_fits_its_schema(spec):
    text = spec["function"]["description"]
    assert text.count(TL.EXAMPLE_MARK) == 1, "one example per tool, on the description's last line"
    assert text.splitlines()[-1].startswith(TL.EXAMPLE_MARK)
    example = TL.example_of(spec)
    assert isinstance(example, dict)
    assert errors(example, spec["function"]["parameters"]) == []


def test_the_validator_catches_a_wrong_shape():
    """(the check above can fail: an op written as an object is not a command)"""
    family = next(t for t in TOOLS if t["function"]["name"] == "propose_family")
    bad = {"ratio": 1.3, "commands": [{"op": {"size": {"where": ["all"], "size_mm": 2.5}}}]}
    assert errors(bad, family["function"]["parameters"]) == ["$.commands[0].op: {\"size\": {\"where\": [\"all\"], "
                                                             "\"size_mm\": 2.5}} is not string"]


def test_a_command_s_op_is_a_plain_string_and_its_fields_are_its_set_tool_s():
    """THE AMBIGUITY OF a4bc4847: the old item typed only op, and op's own description held a whole object."""
    op = TL.COMMAND["properties"]["op"]
    assert op["type"] == "string" and "{" not in op["description"] and set(op["enum"]) == set(TL.COMMAND_OPS)
    assert {"size", "graded_size", "layers", "growth", "mesh_faces_as_one", "auto_refinement"} <= set(TL.COMMAND_OPS)
    assert "unit" not in TL.COMMAND_OPS and "rework" not in TL.COMMAND_OPS
    for name, field in TL.COMMAND["properties"].items():
        assert "type" in field or "anyOf" in field, name
    for op_name in TL.COMMAND_OPS:
        assert errors(TL.command_example(op_name), TL.COMMAND) == [], op_name
    props = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in TOOLS}
    assert props["propose_family"]["commands"]["items"] == TL.COMMAND
    assert props["fix_family"]["fix"]["items"] == TL.COMMAND
    for name in ("propose_study", "study_round"):
        assert props[name]["points"]["items"]["properties"]["commands"]["items"] == TL.COMMAND, name
