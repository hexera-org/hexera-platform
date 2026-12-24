# Responsibility: EVERY COMMAND A PLAN HOLDS IS ON ITS CARD (22 Dec: contact pairs and fine zones were in the run and not on
#   the card, and only the card counts). What the card's own rows, limits and files do not show of a command is here: one
#   closed line for each kind (what it is, what it says), opened to its rows, each changed like any other row.
# Owns: the lines and what an edit of one does to the commands - ONE function (`change`) for the card and for the record a
#   run builds from, so the two cannot differ.
# Boundaries: the kinds, their fields, choices and units are the engineer's own tools' (engineer/tools.COMMAND_TOOLS), never
#   listed again here: a new command is on the card the day it is a tool, and one from no tool is a line that can be taken
#   off. Which a mesher carries out is engineer/settable's. The words are the few below; without one, the field's own name.
# Collaborates with: application/card_form.py (the form and its Save), engineer/controls.py (which command replaces which).
from __future__ import annotations

import copy
import logging
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from meshpipeline.engineer import bodies as BODIES
from meshpipeline.engineer.controls import aimed

logger = logging.getLogger(__name__)

#: a tool's field that is not a setting: where a number came from, and why
REASONS = ("sources", "why", "even_so")
#: the fields that say where a command goes
PLACES = ("where", "from", "within", "faces", "parts", "pairs")
#: commands shown whole by the card's limits, files and mesher row
ELSEWHERE = ("quality_limits", "count_target", "exports", "engine")
#: a field said with another row: the far field's unit is its rows' own, it reaches the same way above and below, and the
#: ground lies under the part, whichever way is up in it
SAID_WITH = {("domain", "unit"): "domain.upstream", ("domain", "bottom"): "domain.top", ("ground", "up"): "part.up"}
#: "not set": the mesher's own answer
AUTO = {"value": "", "label": "Automatic"}
YES_NO = [{"value": True, "label": "Yes"}, {"value": False, "label": "No"}]
KIND_WORDS = {
    "graded_size": "Fine zones", "expression_size": "Size formula", "small_features": "Tiny features",
    "structured": "Structured mesh", "group": "Named groups", "optimise": "Shape pass", "auto_refinement": "Refinement",
    "domain": "Cells in the air", "fix_spot": "Spot fixes", "fix_split": "Split fixes", "fix_curving": "Curving fixes", "fix_wall": "Wall fixes", "rework": "Local changes",
    "script": "Opus's own script"}
FIELD_WORDS = {
    "near_mm": "Size there", "far_mm": "Size away", "over_mm": "Reach", "expression": "Size in mm", "how": "Joined",
    "gap_mm": "Gap closed", "far_cell_mm": "Cell size far out", "wake_cell_mm": "Cell size behind the part", "split_box": "Own inlet and outlet", "size": "Own size",
    "builder": "Method", "merge": "Merge", "width_mm": "Narrower than", "what": "Covers", "code": "Script",
    "folded": "Elements that fold on a curve"}
VALUE_WORDS = {"auto": AUTO["label"], "tie": "Tied", "curvature": "Curved faces", "thin": "Thin walls",
               "straight": "Straight edges", "stop": "Stop the build"}
#: "+ ..." under a line whose other places can each be set on their own
ADD_WORDS = {"joints": "One pair"}
#: how parts that touch are joined with no command (engines/fea_engineer_joints.kind_of)
JOINED = "bonded"
_LONG = 60


def _tools() -> Mapping[str, Any]:
    from meshpipeline.engineer.tools import COMMAND_TOOLS
    return COMMAND_TOOLS


def _schema(op: str) -> tuple[dict[str, Any], list[str]]:
    p = (_tools().get(op) or {}).get("function", {}).get("parameters") or {}
    return dict(p.get("properties") or {}), list(p.get("required") or [])


def rowed(op: str, field: str) -> bool:
    """Whether the card's own rows, limits or files say this field of the command."""
    from meshpipeline.application.card_form import SETTINGS
    return op in ELSEWHERE or (op, field) in SAID_WITH or any(v[2] == op and v[3] == field for v in SETTINGS.values())


def fields(op: str) -> list[str]:
    """The settings of this kind of command that are shown here."""
    return [f for f in _schema(op)[0] if f not in REASONS and f not in PLACES and not rowed(op, f)]


def required(op: str) -> list[str]:
    """The fields the mesher has no answer of its own for."""
    return _schema(op)[1]


def member(row: Mapping[str, Any]) -> bool:
    """Whether the row is one of the things a setting covers (its choices are a list), not the setting."""
    op, field = str(row["key"]).split(".", 1)
    return bool(((_schema(op)[0].get(field) or {}).get("items") or {}).get("enum"))


def _own_rows(op: str) -> bool:
    from meshpipeline.application.card_form import SETTINGS
    return any(v[2] == op for v in SETTINGS.values())


def shown(c: Mapping[str, Any]) -> bool:
    """Whether a command has something to say here: every kind with no row of its own, and what is left of one."""
    op = str(c.get("op") or "")
    return bool(op) and op not in ELSEWHERE and (not _own_rows(op) or any(c.get(f) is not None for f in fields(op)))


def used(table: Any, op: str) -> list[str] | None:
    """The fields of this command the mesher carries out; None when it does nothing with it."""
    if op not in _tools():
        return []                            # (a fix of a built mesh: the mesher it was made with)
    if table is None:
        return None
    mine = [f for f in fields(op) if op in table.details or f"{op}.{f}" in table.details | table.stays]
    return mine if mine or op in table.details else None


def _row_used(table: Any, op: str) -> bool:
    """Whether the mesher carries out any of the card's own rows of this kind."""
    from meshpipeline.application.card_form import SETTINGS
    return table is not None and any(v[2] == op and k in table.rows for k, v in SETTINGS.items())


# ------------------------------------------------------------------------------------------------------ the words
def _human(name: str) -> str:
    return name.removesuffix("_mm").replace("_", " ").strip().capitalize()


def kind_words(op: str) -> str:
    return KIND_WORDS.get(op) or _human(op)


def _value_words(v: Any) -> str:
    if isinstance(v, str) and v[:1] in "+-" and v[1:].isalpha():
        return v.replace("-", "\u2212")
    return VALUE_WORDS.get(str(v)) or _human(str(v))


def _names(c: Mapping[str, Any], about: Mapping[str, Any]) -> tuple[list[Any], str]:
    """(the places a command goes, those in the user's words: a part's own name, a group's, else the ids)."""
    from meshpipeline.application.card_form import _where_key, place_words
    parts, names = about.get("parts") or {}, about.get("names") or {}

    def said(places: Any) -> str:
        if c.get("op") == "rework":
            return ""
        items = places if isinstance(places, list) else [places]
        named = names.get(_where_key(sorted(items))) if all(isinstance(w, str) for w in items) and c.get("op") != "group" else ""
        return named or place_words([parts.get(w, w) if isinstance(w, str) else w for w in items])
    first = [c[k] for k in PLACES if k not in ("within", "pairs") and c.get(k)]
    flat = [w for p in first for w in (p if isinstance(p, list) else [p])]
    inside = said(c["within"]) if c.get("within") else ""
    out = ", ".join(x for x in (said(p) for p in first) if x)
    return flat or list(c.get("within") or []), f"{out} in {inside}" if out and inside else out or inside


# ------------------------------------------------------------------------------------------------------- the rows
def _row(at: str, op: str, field: str, value: Any, *, label: str = "", required: bool = False, member: str = "") -> dict[str, Any]:
    from meshpipeline.application.card_form import _clean
    spec = _schema(op)[0].get(field) or {}
    kind, enum = spec.get("type"), spec.get("enum")
    out: dict[str, Any] = {"id": f"{at}.{field}{'.' + member if member else ''}", "stage": kind_words(op), "key": f"{op}.{field}",
                           "label": label or FIELD_WORDS.get(field) or _human(field), "editable": True, "unit": ""}
    if member:
        return {**out, "label": f"{out['label']} {_value_words(member).lower()}", "value": value, "allowed": copy.deepcopy(YES_NO)}
    if enum or kind == "boolean":
        choices = [{"value": v, "label": _value_words(v)} for v in enum or ()] or copy.deepcopy(YES_NO)
        own = next((c["value"] for c in choices if c["label"] == AUTO["label"]), None)
        return {**out, "value": (own or "") if value is None else value,
                "allowed": [*([] if required or own else [dict(AUTO)]), *choices]}
    if kind in ("number", "integer"):
        return {**out, "value": None if value is None else _clean(value), "unit": "mm" if field.endswith("_mm") else "",
                "range": {"min": 1, "whole": True} if kind == "integer" else {"gt": 0}}
    return {**out, "value": None if value is None else str(value)}


def _rows(at: str, c: Mapping[str, Any], only: Sequence[str]) -> list[dict[str, Any]]:
    op = str(c["op"])
    props, needed = _schema(op)[0], required(op)
    out: list[dict[str, Any]] = []
    for f in only:
        members = ((props[f].get("items") or {}).get("enum") if props[f].get("type") == "array" else None) or ()
        if members:
            have = members if c.get(f) is None else list(c[f])
            out += [_row(at, op, f, m in have, member=str(m)) for m in members]
        else:
            out.append(_row(at, op, f, c.get(f), required=f in needed))
    return out


def _untooled(at: str, c: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A command no setting tool makes (a fix of a built mesh): what it says, read only; it can be taken off."""
    out = []
    for f, v in c.items():
        if f in ("op", "id", "note", "warnings", *REASONS, *PLACES) or isinstance(v, dict | list) or v in (None, ""):
            continue
        txt = f"{len(str(v).splitlines())} lines" if f == "code" else str(v)
        out.append({"id": f"{at}.{f}", "stage": kind_words(str(c["op"])), "key": f"{c['op']}.{f}", "label": FIELD_WORDS.get(f) or _human(f),
                    "value": txt if len(txt) <= _LONG else txt[:_LONG - 1].rstrip() + "\u2026", "unit": "mm" if f.endswith("_mm") else "",
                    "editable": False})
    return out


def row_words(row: Mapping[str, Any]) -> str:
    """A row in a closed line; "" for one that is not set."""
    from meshpipeline.application.card_form import _said_value
    v = row.get("value")
    if v in (None, ""):
        return ""
    for a in row.get("allowed") or []:
        if a["value"] == v and type(a["value"]) is type(v):
            said = str(a["label"]) if isinstance(v, str) else f"{row['label'].lower()} {str(a['label']).lower()}"
            break
    else:
        said = f"{row['label'].lower()} {_said_value(v, row.get('unit') or '')}" if not isinstance(v, str) else v
    return f"{said} ({row['assumed']})" if row.get("assumed") else said


def _item(c: Mapping[str, Any], about: Mapping[str, Any], only: Sequence[str]) -> dict[str, Any]:
    op, at, (where, place) = str(c["op"]), _id(c), _names(c, about)
    return {"id": at, "place": place, "where": where, "rows": _rows(at, c, only) if op in _tools() else _untooled(at, c),
            "removable": not _own_rows(op)}


def lines(commands: Sequence[Mapping[str, Any]], about: Mapping[str, Any] | None, table: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """(the card's closed lines with what is in each, what is set that this mesher does nothing with - in words)."""
    from meshpipeline.application.card_form import WHOLE
    about, out, unused = about or {}, [], []
    order = [*_tools(), *(str(c.get("op")) for c in commands)]
    for op in dict.fromkeys(order):
        mine = [c for c in _last_of_each(commands) if c.get("op") == op and shown(c)]
        only = used(table, op)
        if not mine and only and table is not None and op in table.own:
            # (the mesher does this by itself: said, and set from here)
            mine = [next((c for c in _last_of_each(commands) if c.get("op") == op), {"op": op})]
        for c in mine if op in _tools() else []:
            place, kind = str(c.get("name") or "") or _names(c, about)[1], kind_words(op)
            rest = [f for f in fields(op) if c.get(f) is not None and f not in (only or [])]
            if _own_rows(op) and (only is not None or _row_used(table, op)):
                words = [f"{kind} {(FIELD_WORDS.get(f) or _human(f)).lower()}" for f in rest]
            else:
                # (none of it is used: its rows are named by the form, when it has one)
                words = [kind] if only is None and not any(c.get(f) is not None for f in c if rowed(op, f)) else []
            unused += [w + (f" on {place}" if place and place != WHOLE else "") for w in words]
        if only is None:
            continue
        items: list[dict[str, Any]] = []
        others: list[dict[str, Any]] = []
        if _pairs(op):
            items, others = _joined(op, mine, about, only)
        else:
            items = [i for i in (_item(c, about, only) for c in mine) if i["rows"] or i["removable"]]
        if items:
            out.append({"id": op, "label": kind_words(op), "says": line_words(op, items) or AUTO["label"], "items": items, "others": others,
                        "add": ADD_WORDS.get(op, "One more") if others else ""})
    return out, unused


def line_words(op: str, items: list[dict[str, Any]]) -> str:
    if _pairs(op):
        rows = [r for i in items for r in i["rows"] if r["key"] == f"{op}.how"]
        rest = rows[0]
        count: dict[str, int] = {}
        for r in (r for r in rows[1:] if r["value"] != rest["value"]):
            count[row_words(r)] = count.get(row_words(r), 0) + 1
        return ", ".join([*(f"{k} on {n} {'pair' if n == 1 else 'pairs'}" for k, n in count.items()),
                          f"{row_words(rest)}{' elsewhere' if count else ' where parts meet'}"])
    if len(items) == 1:
        said = ", ".join(x for x in map(row_words, items[0]["rows"]) if x)
        place = items[0]["place"]
        return " \u00b7 ".join(x for x in ((said, place) if "name" in fields(op) else (place, said)) if x)
    named = [next((str(r["value"]) for r in i["rows"] if r["key"] == f"{op}.name"), "") or i["place"]
             or ", ".join(x for x in map(row_words, i["rows"]) if x) for i in items]
    return ", ".join(x for x in named if x)


# ---------------------------------------------------------------------------------------- a command on pairs of parts
def _pairs(op: str) -> bool:
    return ((_schema(op)[0].get("pairs") or {}).get("items") or {}).get("type") == "array"


def _pair(p: Any) -> tuple[str, str]:
    a, b = sorted((str(p[0]), str(p[1])), key=lambda x: (len(x), x))
    return a, b


def _in_force(commands: Iterable[Mapping[str, Any]]) -> tuple[Mapping[str, Any] | None, dict[tuple[str, str], Mapping[str, Any]]]:
    """(the command on every other pair, each named pair -> its command): the last one that covers a pair is the one
    built (engines/fea_engineer_joints.kind_of)."""
    rest: Mapping[str, Any] | None = None
    own: dict[tuple[str, str], Mapping[str, Any]] = {}
    for c in commands:
        if not c.get("pairs"):
            rest, own = c, {}
        for p in c.get("pairs") or []:
            own[_pair(p)] = c
    return rest, own


def _joined(op: str, mine: list[Mapping[str, Any]], about: Mapping[str, Any],
            only: Sequence[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """How the parts are joined: (one row for every pair that meets, then a row for each pair with its own; the pairs
    that have none, each as it would be). An assembly with no command is joined all the same, and says so."""
    rest, own = _in_force(mine)
    meets = [_pair(p) for p in about.get("meets") or []]
    if not mine and not meets:
        return [], []
    names, more = about.get("parts") or {}, [f for f in only if f != "how"]
    base = dict(rest or {"op": op, "how": JOINED})

    def item(p: tuple[str, str] | None, c: Mapping[str, Any], label: str) -> dict[str, Any]:
        at = f"{op}:{'+'.join(p) if p else '*'}"
        return {"id": at, "place": "", "where": list(p or ()), "removable": p in own, "rows": [
            _row(at, op, "how", c.get("how"), label=label, required=True), *(_row(at, op, f, c.get(f)) for f in more)]}

    def pair(p: tuple[str, str]) -> str:
        return " + ".join(str(names.get(x) or x) for x in p)
    return ([item(None, base, "Every other pair" if own else "Every pair that meets"),
             *(item(p, c, pair(p)) for p, c in own.items())],
            [item(p, base, pair(p)) for p in dict.fromkeys(meets) if p not in own])


# ------------------------------------------------------------------------------------------------------- an edit
def _id(c: Mapping[str, Any]) -> str:
    return f"{c.get('op')}:{aimed(c)}"


def _last_of_each(commands: Iterable[Mapping[str, Any]]) -> Sequence[Mapping[str, Any]]:
    from meshpipeline.application.card_form import effective
    return effective(list(commands))


def target(form: Mapping[str, Any], row_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None] | None:
    """(the line, the item, the row or None for the item itself) with this id on the form."""
    for d in form.get("details") or []:
        for i in [*d["items"], *(d.get("others") or [])]:
            if i["id"] == row_id:
                return d, i, None
            for r in i["rows"]:
                if r["id"] == row_id:
                    return d, i, r
    return None


def named(form: Mapping[str, Any], item: Mapping[str, Any], op: str) -> dict[str, Any]:
    """What an edit of this item names, for the Save log: the command by what it is and where it goes - never by an id,
    which another Save may have changed by the time a run takes this one."""
    if _pairs(op):
        return {"op": op, **({"pairs": [list(item["where"])]} if item["where"] else {})}
    # (`now`: what an edit before this one in the same Save made of it)
    c = next((c for c in _last_of_each(form.get("commands") or []) if _id(c) == item.get("now", item["id"])), {"op": op})
    return {k: copy.deepcopy(v) for k, v in c.items() if k not in ("id", "sources", "note", "warnings")}


def moved(item: dict[str, Any], op: str, come: Sequence[Mapping[str, Any]]) -> None:
    """The item's command as an edit left it, for the next edit of the same Save."""
    if come and not _pairs(op):
        item["now"] = _id(come[-1])


def change(controls: Sequence[Mapping[str, Any]], edit: Mapping[str, Any], src: Mapping[str, Any]) -> tuple[list[Any], list[dict]]:
    """ONE EDIT OF A LINE ON THE COMMANDS: (the commands that go, the ones that come). `edit`: {"op": "set_detail", "of":
    named(), "field", "value", "member"} or {"op": "remove_detail", "of"}. Nothing when the command is gone meanwhile."""
    of, field, value = dict(edit.get("of") or {}), str(edit.get("field") or ""), edit.get("value")
    op = str(of.get("op") or "")
    same = [c for c in controls if c.get("op") == op]
    if _pairs(op):
        return _change_pairs(op, same, of, None if edit.get("op") == "remove_detail" else (field, value), src)
    if edit.get("op") == "remove_detail":
        return [c for c in same if aimed(c) == aimed(of)], []
    was = [c for c in same if aimed(c) == aimed(of)]
    if not was:
        # (nothing set yet of what the mesher does by itself: this edit is the command)
        return [], [_set(of, field, value, src)] if set(of) == {"op"} and value not in (None, "", []) else []
    if edit.get("member"):
        members = _schema(op)[0][field]["items"]["enum"]
        value = [m for m in members if (value if m == edit["member"] else m in (was[-1].get(field) or members))]
    new = _set(was[-1], field, value, src)
    return was, [new] if set(new) - {"op", "sources", "unit"} else []


def _set(c: Mapping[str, Any], field: str, value: Any, src: Mapping[str, Any]) -> dict[str, Any]:
    new = {k: copy.deepcopy(v) for k, v in c.items() if k not in ("id", "note", "warnings")}
    sources = dict(new.get("sources") or {})
    if value in (None, "", []):
        new.pop(field, None)
        sources.pop(field, None)
    else:
        new[field] = value
        if field in (_schema(str(c["op"]))[0].get("sources") or {}).get("properties", {}):
            sources[field] = dict(src)
    new.pop("sources", None)
    return {**new, **({"sources": sources} if sources else {})}


def _change_pairs(op: str, same: list[Mapping[str, Any]], of: Mapping[str, Any], to: tuple[str, Any] | None,
                  src: Mapping[str, Any]) -> tuple[list[Any], list[dict]]:
    """`to`: (the field, its value); None: the pair is joined as every other is."""
    rest, own = _in_force(same)
    base = rest or {"op": op, "how": JOINED}
    if of.get("pairs"):
        p = _pair(of["pairs"][0])
        new = [_set({**(own.get(p) or base), "pairs": [list(p)]}, *to, src)] if to else []
        # (it leaves the command it was in: each pair is in one)
        gone, kept = [c for c in same if any(_pair(q) == p for q in c.get("pairs") or [])], []
        for c in gone:
            left = [q for q in c["pairs"] if _pair(q) != p]
            if left:
                kept.append({**{k: copy.deepcopy(v) for k, v in c.items() if k not in ("id", "note", "warnings")}, "pairs": left})
        return gone, [*kept, *new]
    if to is None:
        return [], []
    # (the pairs named on their own stay theirs: set after the one on every pair)
    mine = [c for c in _last_of_each(same) if c.get("pairs") and any(own.get(_pair(q)) is c for q in c["pairs"])]
    return list(same), [_set(base, *to, src),
                        *({k: copy.deepcopy(v) for k, v in c.items() if k not in ("id", "note", "warnings")} for c in mine)]


def about(facts: Any, names: Mapping[str, str]) -> dict[str, Any]:
    """What the card needs of the part beside its commands: the parts' own names (before an assembly is joined, every body in the
    user's words: the ids it has then are Opus's), which of them meet (they share a face), and
    the narrowest width measured at upload (mm; the mesher's own wall cell follows it: card_part.own_rows)."""
    facts = facts if isinstance(facts, dict) else {}
    parts = {str(p["id"]): str(p["name"]).rsplit("/", 1)[-1] for p in facts.get("parts") or []
             if isinstance(p, dict) and p.get("id") and p.get("name")}
    many = Counter(parts.values())
    once = BODIES.said_all(facts["parts"]) if BODIES.as_drawn(facts) else {k: v for k, v in parts.items() if many[v] == 1}
    meets = dict.fromkeys(_pair(f["parts"]) for f in facts.get("faces") or [] if isinstance(f, dict) and len(f.get("parts") or []) == 2)
    narrow = facts.get("narrow_width_mm")
    return {**({"narrow_mm": float(narrow)} if isinstance(narrow, int | float) and narrow > 0 else {}), "parts": once, "names": dict(names), "meets": [list(p) for p in sorted(meets, key=lambda p: [(len(x), x) for x in p])]}


def in_words(op: Mapping[str, Any]) -> bool:
    """Whether a saved edit (application/card_form's log) is one the plan's own sentence can speak of without a number: a
    choice, an opening, something taken off. No code reads that sentence, so after one of these it is not shown."""
    name = op.get("op")
    return name in ("remove_detail", "remove_local_size", "remove_limit") or name in ("set", "set_detail") and (
        isinstance(op.get("value"), str | bool) or str(op.get("key") or "").startswith("part."))


def rows(form: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every row inside the form's closed lines, the ones offered under them too."""
    return [r for d in form.get("details") or [] for i in [*d["items"], *(d.get("others") or [])] for r in i["rows"]]


def read(was: Any) -> list[dict[str, Any]]:
    """A stored card's commands that still read as commands (application/card_older)."""
    from meshpipeline.contracts.workspace import FormDetailItem
    out = []
    for c in was if isinstance(was, list) else []:
        try:
            FormDetailItem.model_validate(_item(c, {}, fields(c["op"])))
            lines([c], {}, None)
            out.append(c)
        except Exception:  # noqa: BLE001 - one command nothing today reads: the card opens with the others
            logger.warning("card details: a stored command was not read (%s)", str(c)[:120], exc_info=True)
    return out


__all__ = ["ELSEWHERE", "PLACES", "REASONS", "SAID_WITH", "about", "change", "fields", "in_words", "kind_words", "line_words", "lines", "member", "moved",
           "named", "read", "required", "row_words", "rowed", "rows", "shown", "target", "used"]
