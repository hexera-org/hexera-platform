# Responsibility: A STORED CARD AS TODAY'S (22 Dec: every external project's card from before the far field's "Below" row
#   went answered 500): whatever an older version wrote - a row since removed or renamed, one with a field missing, a length
#   in another unit, a shape nobody writes now - is read as today's card, with every value that still means something.
# Owns: which row says today what an older one said, and what a card that cannot be read at all comes to.
# Boundaries: it reads and never writes; application/card_rule.front is the one place that calls it, so the page, a Save, the
#   press and Opus see one card. Today's own card comes out as it went in. What is no longer used is said on the card
#   (card_form's `left_out`), never dropped unsaid. Never raises.
# Collaborates with: application/card_form.py (today's rows), application/card_rule.py, contracts/workspace.py (the shape
#   the page is sent).
from __future__ import annotations

import logging
from typing import Any

from meshpipeline.application import card_details as DETAILS
from meshpipeline.application import card_form as CF
from meshpipeline.engineer import mesh_as as MA

logger = logging.getLogger(__name__)

#: a row's key once -> the row that says it now
ROWS_WERE = {"domain.bottom": "domain.top"}
#: a mesher that is a setting now -> the mesher, and what the part is meshed as with it (engineer/mesh_as)
MESHERS_WERE = {"shell": ("gmsh", MA.SHEET)}
#: a card's plan is from an older version and cannot be read: it starts nothing until there is a new one
UNREAD = "unread"
#: millimetres in one of a length's other units
_IN_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4}
_LENGTHS = {"lengths": "body lengths", "body lengths": "body lengths"}


def card(row: dict[str, Any]) -> dict[str, Any] | None:
    """The stored card `row` as today's; None for a kind of card there is no more. A plan's form that cannot be read is
    None, with UNREAD set: the card still opens, and Opus plans again."""
    from meshpipeline.application import card_rule as CR
    kind = row.get("kind")
    if kind not in CR.KIND_WORDS:
        logger.warning("card older: a card of kind %r is not one there is now", kind)
        return None
    out = {**row, "id": str(row.get("id")), "revision": max(1, int(CF._num(row.get("revision")) or 1))}
    if row.get("state") not in (CR.WAITING, CR.STARTING, CR.APPROVED, CR.WITHDRAWN):
        out["state"] = CR.WITHDRAWN          # (nothing says it may start)
    out["rows"] = [[str(x) for x in r[:2]] for r in _list(row.get("rows")) if isinstance(r, list | tuple) and len(r) >= 2]
    out["title"] = str(row.get("title") or CR.title(kind))
    for key in ("at", "pressed_at", "approved_at"):
        if key in row or key == "at":
            out[key] = CF._num(row.get(key)) or 0.0
    for key in ("data", "started", "repair", "part"):
        if row.get(key) is not None and not isinstance(row[key], dict):
            out[key] = None
    for key in ("job_id", "study_id"):
        if (out.get("started") or {}).get(key) is not None:
            out["started"] = {**out["started"], key: str(out["started"][key])}
    if not isinstance(row.get("ref"), int | str | None):
        out["ref"] = str(row["ref"])
    if row.get("form") is not None:
        out["form"] = form(row["form"], kind)
        if out["form"] is None and row["form"] and kind == "plan":
            out[UNREAD] = True
    return out


def form(was: Any, kind: str) -> dict[str, Any] | None:
    """The stored form as today's, None when there is none or it cannot be read."""
    if not was:
        return None
    try:
        got = _plan(was) if kind == "plan" else _other(was)
        from meshpipeline.contracts.workspace import CardForm
        CardForm.model_validate({**CF.page_form(got), "revision": 1})
        return got
    except Exception:  # noqa: BLE001 - the card opens without it
        logger.warning("card older: a %s card's form was not read", kind, exc_info=True)
        return None


# ------------------------------------------------------------------------------------------------- a plan's form
def _plan(was: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.engineer import catalog as CAT
    rows = [r for r in _dicts(was.get("settings")) if isinstance(r.get("key"), str)]
    engine = next((r.get("value") for r in rows if r["key"] == "mesher"), None)
    if isinstance(engine, str) and engine in MESHERS_WERE:
        engine, kind = MESHERS_WERE[engine]
        rows = [{"key": "mesher", "value": engine}, {"key": "mesh_as", "value": kind, "where": ["all"]},
                *(r for r in rows if r["key"] not in ("mesher", "mesh_as"))]
    goal = _goal(was.get("goal"))
    purposes = (CAT.ENGINES.get(engine) or {}).get("purposes") or [] if isinstance(engine, str) else []
    if goal.get("analysis") not in purposes and len(purposes) == 1:
        goal["analysis"] = purposes[0]
    if engine not in [o["value"] for o in CF.options("mesher", str(goal.get("analysis") or ""), str(goal.get("flow") or ""))]:
        raise ValueError(f"no mesher there is now makes this plan's mesh ({engine!r})")
    said = [str(x) for x in _list(was.get("earlier"))]
    settings, limits = _rows(rows, goal, said), _limits(was.get("limits"), said)
    other = _dict(was.get("other"))
    aside: list[str] = []                    # (kept aside: it was not on the card)
    got = {**{k: was[k] for k in ("version", "add_local_size") if k in was}, "version": 1, "goal": goal,
           "settings": settings, "limits": limits, "variables": [],
           "places": {**{CF._where_key(r["where"]): r.get("place") or "" for r in settings if r.get("where")},
                      **{str(k): str(v) for k, v in _dict(was.get("places")).items()}},
           # (None: from before the card held them. They are taken from the plan's record as the card is read, card_press)
           "commands": None if was.get("commands") is None else DETAILS.read(was["commands"]), "about": _about(was.get("about")),
           "order": [str(x) for x in _list(was.get("order"))], "outputs": _outputs(engine, was.get("outputs")),
           "other": {"settings": _rows([r for r in _dicts(other.get("settings")) if isinstance(r.get("key"), str)], goal,
                                       aside), "limits": _limits(other.get("limits"), aside)}}
    if said:
        got["earlier"] = list(dict.fromkeys(said))
    return CF._fit(got)


def _about(was: Any) -> dict[str, Any]:
    was = _dict(was)
    narrow = was.get("narrow_mm")
    return {**({"narrow_mm": float(narrow)} if isinstance(narrow, int | float) and narrow > 0 else {}),
            **{k: {str(a): str(b) for a, b in _dict(was.get(k)).items()} for k in ("parts", "names")},
            "meets": [[str(x) for x in p] for p in _list(was.get("meets")) if isinstance(p, list) and len(p) == 2]}


def _rows(was: list[dict[str, Any]], goal: dict[str, Any], said: list[str]) -> list[dict[str, Any]]:
    """Today's rows of these, one of each; what has no row now, or no value, is said."""
    out: dict[str, dict[str, Any]] = {}
    under = any(ROWS_WERE.get(r["key"]) == "domain.top" for r in was)
    for r in sorted(was, key=lambda r: r["key"] in ROWS_WERE):        # (today's own first)
        key = ROWS_WERE.get(r["key"], r["key"])
        if key.startswith("part."):
            continue                         # (read from the part as the card is drawn)
        row = _row(r, key, goal)
        if row is None:
            said.append(_words(r))
            continue
        if key == "domain.top" and r.get("label") == CF.ABOVE and not under:
            row["label"] = CF.ABOVE
        at = CF.setting_id(key, row.get("where"))
        if r["key"] in ROWS_WERE and at in out:
            # (two rows that are one now: the one with today's key is what is built)
            if (row["value"], row["unit"]) != (out[at]["value"], out[at]["unit"]):
                said.append(_words(r))
            continue
        out[at] = row
    return list(out.values())


def _row(r: dict[str, Any], key: str, goal: dict[str, Any]) -> dict[str, Any] | None:
    if key not in CF.SETTINGS:
        return None
    rng, unit = CF.SETTINGS[key][5], CF.SETTINGS[key][4]
    placed, where = key in CF._PLACED, None
    if placed:
        where = [w for w in (r["where"] if isinstance(r.get("where"), list) else [r.get("where")])
                 if isinstance(w, str | dict) and w] or ["all"]
    # (a flow mesh's cell shapes come with its mesher: said, not chosen)
    editable = bool(r.get("editable", not (key == "elements.kind" and goal.get("analysis") == "cfd")))
    if rng is None:
        options = CF.options(key, str(goal.get("analysis") or "fea"), str(goal.get("flow") or ""))
        value = next((o["value"] for o in options if o["value"] == r.get("value") or str(o["value"]) == str(r.get("value"))),
                     None)
        if value is None and editable:
            return None
        value = r.get("value") if value is None else value
        if not isinstance(value, bool | int | float | str):
            return None
    else:
        options, n = [], CF._num(r.get("value"))
        if n is None or (n <= 0 and rng.get("gt") == 0):
            return None
        own = str(r.get("unit") or unit)
        if key.startswith("domain.") and own in _LENGTHS:
            unit = _LENGTHS[own]
        elif own != unit:
            if unit != "mm" or own not in _IN_MM:
                return None
            n = float(f"{n * _IN_MM[own]:.9g}")
        value = int(n) if rng.get("whole") else n
    row = CF._setting(key, value, editable=editable, allowed=options if rng is None and editable else None, where=where,
                      place=(str(r.get("place") or "") or CF.place_words(where)) if placed else "",
                      removable=key == "size.local" and bool(r.get("removable", True)), unit=unit)
    one = {k: CF._num(v) for k, v in _dict(r.get("lengths_mm")).items() if k in ("x", "y", "z") and CF._num(v)}
    if key == CF.BASE:
        row["label"] = CF.base_label({"goal": goal})
    why = str(r.get("why") or "")              # (Opus's own reason beside a row, and that it is not sure of it)
    return {**row, **({"why": why} if why else {}), **({"check": True} if r.get("check") is True else {}),
            **({"lengths_mm": one} if one and unit != "mm" else {}), **{k: r[k] for k in CF.ROW_KEPT if k in r}}


def _limits(was: Any, said: list[str]) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in _dicts(was):
        metric, n = str(r.get("metric") or ""), CF._num(r.get("value"))
        if metric in CF.LIMITS and n is not None:
            out[metric] = CF._limit(metric, int(n) if CF.LIMITS[metric][3].get("whole") else n,
                                    removable=bool(r.get("removable", True)))
        elif metric:
            said.append(_words({**r, "key": metric}))
    return list(out.values())


def _outputs(engine: str, was: Any) -> list[dict[str, Any]]:
    """The files the mesher writes, each ticked as it was."""
    ticked = {str(o.get("format")): o["ticked"] for o in _dicts(was) if isinstance(o.get("ticked"), bool)}
    return [{**o, "ticked": ticked.get(o["format"], o["ticked"]) if o["editable"] else o["ticked"]}
            for o in CF._outputs(engine, [])]


def _words(r: dict[str, Any]) -> str:
    """What an older row said, in its own words."""
    label = str(r.get("label") or "") or str(r["key"]).replace(".", " ").replace("_", " ").capitalize()
    value = r.get("value")
    return f"{label} {CF._said_value(value, str(r.get('unit') or ''))}" if isinstance(value, bool | int | float | str) \
        else label


# ------------------------------------------------------------------------------------------ a study's or a family's
def _other(was: dict[str, Any]) -> dict[str, Any]:
    """A study's or a family's form: shown, and changed only through Opus."""
    from typing import get_args

    from meshpipeline.contracts.workspace import FormDetails, FormOp, FormSetting
    limits, variables = [], []
    for r in _dicts(was.get("limits")):
        n = CF._num(r.get("value"))
        if r.get("metric") and n is not None and r.get("op") in get_args(FormOp):
            limits.append(CF._limit(str(r["metric"]), n, label=str(r.get("label") or r["metric"]), op=str(r["op"]),
                                    unit=str(r.get("unit") or ""), removable=bool(r.get("removable", False))))
    for v in _dicts(was.get("variables")):
        lo, hi, n = (CF._num(v.get(k)) for k in ("from", "to", "count"))
        if v.get("name") and lo is not None and hi is not None:
            variables.append({"name": str(v["name"]), "label": str(v.get("label") or v["name"]), "from": CF._clean(lo),
                              "to": CF._clean(hi), "count": int(n) if n else None, "unit": str(v.get("unit") or ""),
                              "editable": bool(v.get("editable", False))})
    outputs = [{"format": str(o["format"]), "label": str(o.get("label") or o["format"]), "ticked": bool(o.get("ticked")),
                "editable": bool(o.get("editable", False))} for o in _dicts(was.get("outputs")) if o.get("format")]
    # (what its builds use, where the card holds it: application/card_builds)
    return CF.finish({"version": 1, "goal": _goal(was.get("goal")), "settings": _readable(FormSetting, was.get("settings")),
                      "limits": limits, "limit_choices": [], "add_local_size": False, "variables": variables, "outputs": outputs,
                      **({"details": _readable(FormDetails, was["details"])} if was.get("details") else {}),
                      **({"varies": [str(x) for x in _list(was["varies"])]} if "varies" in was else {}),
                      **({"left_out": str(was["left_out"])} if was.get("left_out") else {})})


def _readable(shape: Any, items: Any) -> list[dict[str, Any]]:
    """The rows or lines that read as today's `shape`; one that does not is left out (logged)."""
    out = []
    for r in _dicts(items):
        try:
            shape.model_validate(r)
            out.append(r)
        except ValueError:
            logger.warning("card older: a row of a study's or family's card was not read: %s", str(r)[:160])
    return out


def _goal(was: Any) -> dict[str, Any]:
    from meshpipeline.contracts.workspace import FormGoal
    was = _dict(was)
    out: dict[str, Any] = {**({"analysis": was["analysis"]} if was.get("analysis") in ("fea", "cfd") else {}),
                           "text": str(was.get("text") or ""),
                           **({"flow": was["flow"]} if was.get("flow") in ("external", "internal") else {})}
    if isinstance(was.get("aim"), dict):
        try:
            FormGoal.model_validate({"aim": was["aim"]})
            out["aim"] = was["aim"]
        except ValueError:
            logger.info("card older: a study's aim was not read: %r", was["aim"])
    return out


def _dict(v: Any) -> dict[Any, Any]:
    return v if isinstance(v, dict) else {}


def _list(v: Any) -> list[Any]:
    return list(v) if isinstance(v, list | tuple) else []


def _dicts(v: Any) -> list[dict[str, Any]]:
    return [r for r in _list(v) if isinstance(r, dict)]


__all__ = ["ROWS_WERE", "UNREAD", "card", "form"]
