# Responsibility: HOW A FLOW ROUND THE PART MEETS IT IS SET IN ONE PLACE (Areen, 23 Dec: an F1 wing drawn with y up, and "literally
#   everything about it was wrong"): the plan's three commands flow (its direction), ground (which way is up, and whether the
#   part stands on the ground) and domain (the air round it). Opus sets them from the pictures of the part, what was measured and
#   the user's words; the card shows them, the box and the arrow are drawn from them and the build is made from them.
# Owns: a setting over what stands (the rest of it stays), what the user holds (their words, a Save, a row changed on the card and
#   not saved yet: never written over without new words of theirs), and what a tool says back: what the card holds, read from
#   the card's own rows.
# Boundaries: no geometry, no model, no proposal of code's. The commands are checked by engineer/controls and kept by the
#   session; the card's rows are application/card_form's and card_part's.
# Collaborates with: engineer/session.py (_t_set_flow, _t_set_ground, _t_set_domain), application/card_form.py (held_rows,
#   untaken), application/card_part.py (live_rows).
from __future__ import annotations

import copy
import logging
from types import SimpleNamespace
from typing import Any

from meshpipeline.engineer import controls as CTL

logger = logging.getLogger(__name__)

#: a command's field -> the card's row that shows it
ROWS = {("flow", "direction"): "flow.direction", ("ground", "up"): "part.up", ("ground", "on"): "ground",
        **{("domain", k): f"domain.{'top' if k == 'bottom' else k}" for k in CTL.DOMAIN_SIDES}}
STAYS = ("{name}: the user {how}, and it stays. Only words of theirs that ask for another change it (from user, with the quote). "
         "In your reply say that it is as they set it; never that you changed it.")
IN_HAND = "has it at {value} on the card right now, not saved yet"
OTHER_UNIT = ("the distances set before are in {had}: give yours in {had} too, or all four sides in {now}")
INTO_GROUND = ("the flow would run along {letter}, which is up, into the ground the part stands on: no box can be laid. Look at the "
               "pictures again: one of the three (direction, up, ground) is not so")


def last(controls: Any, op: str) -> dict[str, Any]:
    """The command of this kind that stands, else {}."""
    return next((c for c in reversed(list(controls or [])) if isinstance(c, dict) and c.get("op") == op), {})


def ground_on(c: dict[str, Any]) -> bool | None:
    """Whether the part stands on the ground: None while only which way is up was set."""
    return c.get("on", True) if c else None


def put(session: Any, op: str, fields: dict[str, Any], sources: Any, *, unit: str = "") -> dict[str, Any]:
    """Set `fields` of one of the three commands over what stands of it: what is not named stays, and so does what the user
    holds. What the tool answers: what was refused, what stays theirs, and the card's rows as they are now (docs/RULES.md FLOW-12)."""
    sources = {k: v for k, v in sources.items() if isinstance(v, dict)} if isinstance(sources, dict) else {}
    s = session.s
    was = last(s.get("controls"), op)
    fields = {k: v for k, v in fields.items() if v is not None}
    theirs: list[str] = []
    for name in list(fields):
        if why := held(session, op, name, fields[name], sources.get(name)):
            theirs.append(why)
            del fields[name]
    if not fields:
        return {"refused": theirs or [f"nothing to set: give a value ({op})"], **shows(session)}
    c = {k: copy.deepcopy(v) for k, v in was.items() if k not in ("id", "warnings", "note")}
    c.update(op=op)
    if op == "ground" and "on" not in fields:
        c.setdefault("on", None)               # (which way is up alone: what it stands on is not said with it)
    if op == "domain":
        sides = [k for k in CTL.DOMAIN_SIDES if c.get(k) is not None and k not in fields]
        had, now = str(c.get("unit") or "mm"), unit or str(c.get("unit") or "mm")
        if sides and had != now and any(k in fields for k in CTL.DOMAIN_SIDES):
            return {"refused": [OTHER_UNIT.format(had=had, now=now)]}
        c["unit"] = now if any(k in fields for k in CTL.DOMAIN_SIDES) or not sides else had
        if "top" in fields:                    # (one distance above and below: the one set now)
            c.pop("bottom", None)
    kept = {k: v for k, v in (c.get("sources") or {}).items() if k not in fields}
    c.update(fields)
    c["sources"] = {**kept, **{k: sources[k] for k in fields if k in sources}}
    if why := into_ground([*(s.get("controls") or []), c]):
        return {"refused": [why], **shows(session)}
    got = session._add(c)
    if got.get("refused"):
        return got
    return {**got, **({"theirs": theirs} if theirs else {}), **shows(session, {ROWS[(op, k)]: v for k, v in fields.items()
                                                                               if (op, k) in ROWS})}


def into_ground(controls: Any) -> str:
    """Why no box can be laid with what is set: the flow runs into the ground; else ""."""
    way, g = str(last(controls, "flow").get("direction") or ""), last(controls, "ground")
    up = str(g.get("up") or "")
    return INTO_GROUND.format(letter=up[1]) if g and ground_on(g) and way and up and way[1:] == up[1:] else ""


def open_in(controls: Any, stage: dict[str, Any] | None = None) -> list[str]:
    """What is not set of how a flow round the part meets it, in plain words (`stage`: the part's record, where an older plan has
    the user's words kept)."""
    from meshpipeline.application import card_part as CARD
    stage, g = stage or {}, last(controls, "ground")
    ground = ground_on(g) if g else stage.get("grounded")
    return [CARD.FLOW_WORDS[row] for row, ok in (("part.up", g.get("up") or stage.get("up_axis")),
                                                 ("flow.direction", last(controls, "flow").get("direction") or CARD.flow_direction(stage)),
                                                 ("ground", isinstance(ground, bool)),
                                                 ("domain", not CTL.box_open(controls))) if not ok]


def open_of(session: Any, controls: Any = None) -> str:
    """The same for this part's plan (or for `controls`, a study's build): "" when all is set, or no flow goes round the part."""
    from meshpipeline.application import card_part as CARD
    sid, s = str(getattr(session, "session_id", "") or ""), getattr(session, "s", None) or {}
    if str(getattr(session, "purpose", "") or s.get("purpose") or "") != "cfd":
        return ""
    try:
        stage = (CARD.part_of(sid) or {}).get("stage") or {}
    except Exception:  # noqa: BLE001 - a part nothing is kept of: the plan's own flow says what it is
        logger.warning("flow setup: the part's record was not read - session=%s", sid, exc_info=True)
        stage = {}
    if (stage.get("flow") or s.get("flow")) != "external":
        return ""
    return CARD.and_words(open_in(s.get("controls") if controls is None else controls, stage))


def held(session: Any, op: str, name: str, value: Any, source: Any) -> str:
    """Why the user's own value stays, in words for Opus; "" when it may be set. New words of the user's (`source`: a quote)
    stand over what they set before; a quote from before their Save, or from another turn than the one they have the row in hand
    in, does not."""
    from meshpipeline.application.card_form import SETTINGS, same
    key = ROWS.get((op, name))
    if key is None:
        return ""
    s, quote = session.s, str(source.get("quote") or "") if isinstance(source, dict) and source.get("from") == "user" else ""
    label = SETTINGS[key][1]
    hand = next((r for r in in_hand(session) if r.get("key") == key), None)
    if hand is not None and not same(hand.get("value"), value) \
            and not CTL.quote_found(quote, [str((session.t or {}).get("words") or "")]):
        return STAYS.format(name=label, how=IN_HAND.format(value=hand.get("value")))
    was = last(s.get("controls"), op)
    src = (was.get("sources") or {}).get(name) or {}
    if was.get(name) is None or was.get(name) == value or src.get("from") not in ("user", CTL.FROM_CARD):
        return ""
    if src.get("from") == "user":
        return "" if quote else STAYS.format(name=label, how=f"said {was[name]} (“{src.get('quote')}”)")
    since = int(((s.get("card_changes") or {}).get(str(src.get("change"))) or {}).get("words") or 0)
    return "" if CTL.quote_found(quote, list(s.get("said") or [])[since:]) else \
        STAYS.format(name=label, how=f"set {was[name]} on the card")


def in_their_hand(session: Any, command: dict[str, Any]) -> list[str]:
    """The same for every other command: why each row the user is changing on the card right now stays theirs ([] when it sets
    none of them, or their words of this message ask for it)."""
    from meshpipeline.application import card_form as CF
    told = [str((session.t or {}).get("words") or "")]
    given = command.get("sources")
    said, sources = [], given if isinstance(given, dict) else {}
    for r in in_hand(session):
        _stage, label, op, name = CF.SETTINGS.get(str(r.get("key")), ("", "", "", ""))[:4]
        if op != command.get("op") or op in CTL.FLOW_SETUP or command.get(name) is None or CF.same(command[name], r.get("value")) \
                or CF._where_key(r.get("where") or ["all"]) != CF._where_key(command.get("where") or ["all"]):
            continue
        src = sources.get(name)
        if not (isinstance(src, dict) and src.get("from") == "user" and CTL.quote_found(str(src.get("quote") or ""), told)):
            said.append(STAYS.format(name=str(r.get("label") or label), how=IN_HAND.format(value=r.get("value"))))
    return said


def mesher_in_hand(session: Any, name: str, as_asked: bool) -> str:
    """The same for the mesher (`as_asked`: the user's own words of this message chose it)."""
    row = next((r for r in in_hand(session) if r.get("key") == "mesher"), None)
    return "" if row is None or as_asked or row.get("value") == name else \
        STAYS.format(name=str(row.get("label") or "Mesher"), how=IN_HAND.format(value=row.get("value")))


def in_hand(session: Any) -> list[dict[str, Any]]:
    """The card's rows the user has changed on the page and not saved ([{"key", "label", "value"}])."""
    from meshpipeline.application import card_form as CF
    try:
        return CF.in_hand(str(getattr(session, "session_id", "") or ""))
    except Exception:  # noqa: BLE001 - what the page did not say holds nothing
        logger.warning("flow setup: the rows in the user's hand were not read", exc_info=True)
        return []


#: where what was set stands, said with the rows themselves
IN_PLAN = "in your plan; the card shows these rows when your reply with the plan is there"
NOT_YET = ("in your plan, but the user saved the card after this turn began: the card stays as they saved it, and your next turn "
           "reads what they changed. Do not say that the card changed")


def shows(session: Any, asked: dict[str, Any] | None = None) -> dict[str, Any]:
    """WHAT THE CARD HOLDS OF THE FLOW, READ BACK FROM THE CARD'S OWN ROWS (Areen's wing: "it is on the card now", and the card had
    the old direction): {"card": {row: value}, "where"}, and `not_so`: what was `asked` and the card shows otherwise."""
    if str((getattr(session, "t", None) or {}).get("mode") or "talk") != "talk":
        return {}
    from meshpipeline.application import card_form as CF
    from meshpipeline.application import card_part as CARD
    sid, s = str(getattr(session, "session_id", "") or ""), getattr(session, "s", None) or {}
    try:
        scene = getattr(session, "scene", None)
        form = CF.plan_form(s, purpose="cfd", facts=getattr(scene, "facts", None), flow="external")
        part = CARD.part_of(sid) if sid else {"stage": {"flow": "external"}}
        form = CF.with_live(form, CARD.live_rows(SimpleNamespace(job_id=None, id=sid), form, part))
        rows = {r["key"]: r for r in form["settings"] if r["key"] in ROWS.values() and not r.get("where")}
    except Exception:  # noqa: BLE001 - what was set stands; nothing is said of the card
        logger.warning("flow setup: the card's rows were not read back - session=%s", sid, exc_info=True)
        return {"where": "in your plan; the card could not be read back, so say nothing of what it shows"}
    say = {CF.said_label(r): CF.said_value(r) for r in rows.values()}
    tight = CARD.tight(form, part.get("stage") or {})
    off = {CF.said_label(rows[k]): CF.said_value(rows[k]) for k, v in (asked or {}).items()
           if k in rows and not CF.same(rows[k].get("value"), v)}
    return {"card": say, "where": NOT_YET if sid and CF.untaken(sid, s) else IN_PLAN, **({"tight": tight} if tight else {}),
            **({"not_so": {**off, "means": "the card shows these otherwise than you set them: do not say it has yours"}} if off else {})}


__all__ = ["FLOW_ROWS", "ROWS", "ground_on", "held", "in_hand", "in_their_hand", "into_ground", "last", "mesher_in_hand", "open_in", "open_of", "put", "shows"]

#: the rows of the card this module's commands are
FLOW_ROWS = tuple(dict.fromkeys(ROWS.values()))
