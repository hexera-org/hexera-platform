# Responsibility: WHAT EVERY BUILD OF A STUDY OR A FAMILY USES IS ON ITS CARD (22 Dec: only the card counts, and those cards
#   said only what changes from mesh to mesh). In closed lines, opened on a click: what all of them have (the mesher, the
#   flow, the far field, layers, contacts, fine zones ...), and what each has of its own.
# Owns: with_builds (the lines' rows, from the builds' own commands), page (them as the page draws them, with the part's
#   rows and the flow's defaults read live).
# Boundaries: a build's rows are the plan card's own (card_form.plan_form), never worked out again here, so a command that
#   shows on a plan shows here. Read only: a change of a study or family is Opus's to plan again, in the chat.
# Collaborates with: application/card_form.py (study_form, family_form), application/card_press.py (the card in front),
#   engineer/ws_tools/study_lead.py and versions.py (plan_of: the record the tools hold).
from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from meshpipeline.application import card_details as DETAILS

#: the two lines, by id
ALL, EACH = "every", "each"
ALL_SAYS, EACH_SAYS = "Every mesh", "Each mesh"
#: how many names a closed line says before it says how many there are
_NAMED = 4


def plan_of(session: Any) -> dict[str, Any]:
    """The plan's record a study or family is proposed from, as its card needs it: {"s", "purpose", "facts", "flow"}."""
    from meshpipeline.application.engineer_chat import _scene_facts
    s = getattr(session, "s", None) or {}
    return {"s": s, "purpose": str(getattr(session, "purpose", "") or s.get("purpose") or "fea"),
            "facts": _scene_facts(session), "flow": str(s.get("flow") or "")}


def _form_of(commands: Iterable[Any], of: Mapping[str, Any]) -> dict[str, Any]:
    """One build's plan as a form, from the commands it is given: its own mesher when they name one, else the plan's."""
    from meshpipeline.application import card_form as CF
    s = of["s"]
    mine = [c for c in commands or [] if isinstance(c, Mapping) and not c.get("level_scale")]     # (a level's sizes are its own rows)
    engine = next((str(c["engine"]) for c in reversed(mine) if c.get("op") == "engine" and c.get("engine")), s.get("engine"))
    return CF.plan_form({"engine": engine, "controls": mine, "names": CF.group_names(s.get("controls"))},
                        purpose=of["purpose"], facts=of["facts"], flow=of["flow"])


def _mark(what: Any) -> str:
    return json.dumps(what, sort_keys=True, default=str)


def _in_all(lists: Sequence[Sequence[Any]], mark: Any) -> tuple[list[Any], list[list[Any]]]:
    """(what is the same in every list, what each has beside it)."""
    marks = [{mark(x) for x in rows} for rows in lists]
    same = set.intersection(*marks) if marks else set()
    return [x for x in lists[0] if mark(x) in same], [[x for x in rows if mark(x) not in same] for rows in lists]


def _row_mark(r: Mapping[str, Any]) -> str:
    return _mark([r["id"], r.get("value"), r.get("unit")])


def _named(*words: Any) -> str:
    from meshpipeline.application.card_form import WHOLE
    return " \u00b7 ".join(str(w) for w in words if w and w != WHOLE)


def _read_only(r: Mapping[str, Any], at: str, label: str) -> dict[str, Any]:
    return {**{k: v for k, v in r.items() if k not in ("range", "removable", "place", "where", "lengths_mm")},
            "id": f"{at}.{r['id']}", "label": label, "editable": False}


def _own_rows(at: str, settings: list[dict], limits: list[dict], items: list[tuple[str, dict]]) -> list[dict[str, Any]]:
    """What one build has of its own, each row named with where it goes."""
    from meshpipeline.application.card_form import _said_value

    def of_item(kind: str, i: dict[str, Any]) -> list[dict[str, Any]]:
        rows = [_read_only(r, at, _named(kind, i["place"], r["label"])) for r in i["rows"] if r.get("value") not in (None, "")]
        # (a command that is only where it goes)
        return rows or [{"id": f"{at}.{i['id']}", "stage": kind, "key": i["id"].split(":")[0], "label": kind,
                         "value": i["place"] or "Whole part", "editable": False}]
    return [*(_read_only(r, at, _named(r["label"], r.get("place"))) for r in settings),
            *({"id": f"{at}.{lim['id']}", "stage": "Limits", "key": f"limit.{lim['metric']}", "label": lim["label"],
               "value": f"{lim['op']} {_said_value(lim['value'], lim.get('unit') or '')}", "editable": False} for lim in limits),
            *(r for kind, i in items for r in of_item(kind, i))]


def with_builds(form: dict[str, Any], builds: Sequence[tuple[str, Iterable[Any]]], of: Mapping[str, Any] | None) -> dict[str, Any]:
    """The study's or family's form with what its builds use: `settings` and `details` what all of them have, and one line
    for what each has of its own. `builds`: each one's name and the commands it is given; `of`: plan_of."""
    from meshpipeline.application import card_form as CF
    if of is None or not builds:
        return form
    own = [_form_of(commands, of) for _name, commands in builds]
    settings, rest = _in_all([f["settings"] for f in own], _row_mark)
    limits, more = _in_all([f["limits"] for f in own], lambda x: _mark([x["id"], x["value"]]))
    kinds = {d["id"]: d["label"] for f in own for d in f["details"]}
    items, others = _in_all([[(d["id"], i) for d in f["details"] for i in d["items"]] for f in own],
                            lambda x: _mark([x[1]["id"], [_row_mark(r) for r in x[1]["rows"]]]))
    details = [{"id": op, "label": label, "says": DETAILS.line_words(op, mine), "others": [], "add": "", "items": [
        {**i, "removable": False, "rows": [{**r, "editable": False} for r in i["rows"]]} for i in mine]}
        for op, label in kinds.items() if (mine := [i for o, i in items if o == op])]
    each = [{"id": f"{EACH}.{n}", "place": name, "where": [], "removable": False,
             "rows": _own_rows(f"{EACH}.{n}", rest[n], more[n], [(kinds[o], i) for o, i in others[n]])}
            for n, (name, _c) in enumerate(builds)]
    each = [i for i in each if i["rows"]]
    if each:
        names = [str(i["place"]) for i in each]
        details.append({"id": EACH, "label": EACH_SAYS, "items": each, "others": [], "add": "",
                        "says": ", ".join(names) if len(names) <= _NAMED else f"{len(names)} meshes"})
    aimed = {lim["metric"] for lim in form["limits"]}
    unused = " ".join(dict.fromkeys(f["left_out"] for f in own if f.get("left_out")))
    return CF.finish({**form, "settings": [{**r, "editable": False, "removable": False} for r in settings], "details": details,
                      "limits": [*form["limits"], *({**lim, "removable": False} for lim in limits if lim["metric"] not in aimed)],
                      "varies": sorted({r["key"] for rows in rest for r in rows}),
                      **({"left_out": unused} if unused else {})})


def page(form: dict[str, Any], live: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The form as its card is drawn: what every mesh has in one closed line - the part's rows and the flow's defaults read
    now (`live`: card_part.live_rows) among them, except where the builds differ - above the lines with_builds made."""
    from meshpipeline.application import card_form as CF
    if not form.get("settings"):
        return form
    differ = set(form.get("varies") or ())
    whole = CF.with_live(copy.deepcopy(form), [dict(r) for r in live if r["key"] not in differ])
    way = next((str(r.get("value")) for r in [*whole["settings"], *live] if r["key"] == "flow.direction"), "")[-1:]
    rows = []
    for r in whole["settings"]:
        mm = (r.get("lengths_mm") or {}).get(way)
        said = _read_only(r, ALL, _named(r["label"], r.get("place")))
        if mm and isinstance(r.get("value"), int | float):
            length = float(f"{float(r['value']) * mm:.4g}")
            said["unit"] = f"{said.get('unit') or ''} = {length:g} mm".strip()
        rows.append(said)
    line = {"id": ALL, "label": ALL_SAYS, "says": ", ".join(x for x in map(DETAILS.row_words, rows) if x), "others": [], "add": "",
            "items": [{"id": ALL, "place": "", "where": [], "removable": False, "rows": rows}]}
    return CF.finish({**whole, "settings": [], "details": [line, *(form.get("details") or [])]})


__all__ = ["ALL", "EACH", "page", "plan_of", "with_builds"]
