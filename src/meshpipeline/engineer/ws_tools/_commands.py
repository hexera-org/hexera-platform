# Responsibility: THE BUILD COMMANDS A LEAD TOOL IS GIVEN, READ OR REFUSED IN ONE PLACE (shared dev a4bc4847, 20 Dec: a
#   "coarse, medium and fine" turn took about 3 minutes with Opus unsure "whether the op field wants an object rather
#   than a plain string"): the shapes Opus may write by mistake that say one thing only are read as the command they
#   say (op under an object, the fields nested in args, set_size for size, a lone place for a list), and anything else
#   is refused with the exact shape wanted and an example for that op.
# Owns: read(items, field) -> (commands, refusal); flow_open(session, lists) -> a refusal; for_builds(session, lists) -> (the lists with what the user set, what Opus
#   is told of it).
# Boundaries: shape and field types only; what a command asks is checked where it is built (engineer/controls.py by
#   the worker, application/version_service.py by the family). A command already in the engineer's shape goes through
#   as it is. Not a tool module: ws_registry.load_all skips names starting with "_".
# Collaborates with: engineer/tools.py (COMMAND, COMMAND_OPS, command_example), application/build_commands.py (a
#   command written as a tool call), engineer/ws_tools/versions.py and study_lead.py (the tools that take commands).
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from meshpipeline.application import build_commands as BC
from meshpipeline.engineer import tools as TL

_NESTS = ("args", "arguments", "input", "parameters", "fields", "settings")
_NAME_KEYS = ("op", "name", "tool", "command", "type")
_JSON_TYPES: dict[str, type | tuple[type, ...]] = {"string": str, "number": (int, float), "integer": int, "boolean": bool, "array": list,
               "object": Mapping}


def _op_name(value: Any) -> str:
    """"size" from "size" or "set_size"; "" when it names no command."""
    name = str(value or "").strip()
    for got in (name, name.removeprefix("set_"), TL._OP_OF.get(name, "")):
        if got in TL.COMMAND_OPS:
            return got
    return ""


def _flat(c: Mapping[str, Any]) -> dict[str, Any] | None:
    """The command flat ({"op": "size", ...}) when its shape says one command only, else None."""
    c = dict(c)
    op = c.get("op")
    if isinstance(op, Mapping):
        inner = dict(op)
        name = next((inner.pop(k) for k in _NAME_KEYS if isinstance(inner.get(k), str)), None)
        if name is None and len(inner) == 1 and isinstance(next(iter(inner.values())), Mapping):
            # {"op": {"size": {"where": [...], "size_mm": 2.5}}}
            (name, fields), = inner.items()
            inner = dict(fields)
        if name is None or not _op_name(name):
            return None
        rest = {k: v for k, v in c.items() if k != "op"}
        c = {"op": _op_name(name), **rest, **inner}
    elif isinstance(op, str):
        if _op_name(op):
            c["op"] = _op_name(op)
    else:
        got = BC.as_command(c)
        if got is None:
            return None
        c = dict(got)
    for k in _NESTS:
        if isinstance(c.get(k), Mapping):
            nested = dict(c.pop(k))
            c = {**c, **{n: v for n, v in nested.items() if n != "op"}}
    return c


def _a(word: str) -> str:
    return f"{'an' if word[0] in 'aeiou' else 'a'} {word}"


def _fixed_types(c: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The command with a lone place made a list and a number written as text made a number; or the first field whose
    type is wrong, in words."""
    fields = TL.COMMAND["properties"]
    for k, v in list(c.items()):
        want = (fields.get(k) or {}).get("type")
        if not isinstance(want, str) or want not in _JSON_TYPES:
            continue
        if want == "array" and isinstance(v, (str, Mapping)):
            c[k] = v = [v]
        elif want in ("number", "integer") and isinstance(v, str):
            try:
                c[k] = v = float(v.strip())
            except ValueError:
                return c, f"{k} must be {_a(want)}, not the text {json.dumps(v)}"
        if want == "integer" and isinstance(v, float) and v.is_integer():
            c[k] = v = int(v)
        ok = isinstance(v, _JSON_TYPES[want]) and not (want in ("number", "integer") and isinstance(v, bool)) \
            and not (want == "integer" and isinstance(v, float))
        if not ok:
            return c, f"{k} must be {_a(want)}, not {json.dumps(v, default=str)}"
    return c, ""


def _refusal(field: str, i: int, why: str, op: str = "") -> str:
    example = TL.command_example(op if op in TL.COMMAND_OPS else "size")
    return (f"{field}[{i}] was not read: {why}. Write each command flat, op a plain string beside its set_* tool's "
            f"own fields, e.g. {json.dumps(example)}; another: {json.dumps(TL.command_example('growth'))}. The ops: "
            f"{', '.join(TL.COMMAND_OPS)}")


def read(items: Any, field: str = "commands") -> tuple[list[dict[str, Any]], str]:
    """(the commands flat, "") or ([], the refusal for the first one that is not a command, with the shape wanted)."""
    if items is None:
        return [], ""
    if isinstance(items, Mapping):
        items = [items]
    if not isinstance(items, list):
        return [], (f"{field} must be a list of commands, not {type(items).__name__}: "
                    f"[{json.dumps(TL.command_example('size'))}]")
    out: list[dict[str, Any]] = []
    for i, c in enumerate(items):
        if not isinstance(c, Mapping):
            return [], _refusal(field, i, f"it is {json.dumps(c, default=str)[:80]}, not an object")
        flat = _flat(c)
        if flat is None:
            op = c.get("op")
            why = ("op is an object; it is the command's name as a plain string" if isinstance(op, Mapping)
                   else "it has no op")
            return [], _refusal(field, i, why)
        if not _op_name(flat.get("op")):
            return [], _refusal(field, i, f"{json.dumps(flat.get('op'))} is not a command's op")
        flat, wrong = _fixed_types(flat)
        if wrong:
            return [], _refusal(field, i, wrong, str(flat.get("op")))
        out.append(flat)
    return out, ""


KEPT = "kept_from_the_user"
FLOW_FIRST = ("nobody has set {what} yet, and every build needs it: set it for the plan first (set_ground, set_flow), from the user's "
              "words or the pictures of the part with your reason. Every build then has it")


def for_builds(session: Any, lists: list[list[dict[str, Any]]]) -> tuple[list[list[dict[str, Any]]], dict[str, Any]]:
    """Each build's commands with what the user set in the plan and they leave out (engineer/controls.with_the_users), and
    what the tool's answer says of it. A build that reworks a mesh keeps that mesh's own."""
    from meshpipeline.engineer.controls import with_the_users
    plan = (getattr(session, "s", None) or {}).get("controls")
    out, kept = [], {}
    for commands in lists:
        if not any(c.get("op") == "rework" for c in commands):
            commands, mine = with_the_users(plan, commands)
            kept.update({str(c.get("id")): c for c in mine})
        out.append(commands)
    return out, {KEPT: {"commands": list(kept.values()), "means": "The user set these and your commands left them out, so the "
                        "builds have them, and the card says so. If the user took one back, take it out with remove_commands "
                        "and propose again."}} if kept else {}


def flow_open(session: Any, lists: list[list[dict[str, Any]]]) -> str:
    """The refusal when a build round the part would start with up, the direction or the ground unset; "" when none would."""
    from meshpipeline.engineer import flow_setup as FS
    for commands in lists:
        if not any(c.get("op") == "rework" for c in commands) and (open_ := FS.open_of(session, commands)):
            return FLOW_FIRST.format(what=open_)
    return ""


__all__ = ["KEPT", "flow_open", "for_builds", "read"]
