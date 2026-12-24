# Responsibility: THE USER'S SAVES ON THE CARD, AS OPUS'S NEXT-TURN CONTEXT (Areen, 21 Dec: "Save, then Proceed"): what
#   the user changed on the card and saved since Opus's last turn, said once at the start of its next turn.
# Owns: the turn_context hook that carries those lines; the turn_facts hook that says what they are changing and have not saved; the reply_check hook that keeps the plan's line on the card and
#   the commands saying the same (a card said 5 layers in its line and 7 in its row).
# Boundaries: no turn is started for a Save and nothing is written in the chat; the lines were made when the Save was
#   taken into the record (application/card_form.take) and are cleared once said. A hook that fails is logged by the
#   registry and skipped.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), application/card_form.py.
from __future__ import annotations

from typing import Any

from meshpipeline.engineer import numbers as NUM
from meshpipeline.engineer import ws_registry as REG

#: the looks that measure the part itself (never a mesh or a size to take)
PART_LOOKS = ("look_parts", "look_faces_edges", "look_openings", "test_openings")


@REG.hook("turn_context")
def card_saved(session) -> str | None:
    from meshpipeline.application import card_form as CF
    return CF.next_turn_words(session) or None


HAND = ("ON THE CARD RIGHT NOW the user has changed {rows}, and has not saved it. These are theirs: leave them as they are, count with "
        "them, and never say that you changed them. Proceed opens when they press Save.")
NONE_IN_HAND = "The user has no unsaved change on the card any more."


@REG.hook("turn_facts")
async def rows_in_hand(session: Any) -> list[dict[str, Any]]:
    """Hook turn_facts: the rows the user is changing on the page; that there are none any more, once some were said."""
    if (getattr(session, "t", None) or {}).get("mode") != "talk" or getattr(session, "role", "lead") != "lead":
        return []
    import asyncio

    from meshpipeline.engineer import flow_setup as FS
    rows = await asyncio.to_thread(FS.in_hand, session)
    if rows:
        said = ", ".join(f"{r.get('label') or r['key']} to {r.get('value')}" for r in rows)
        return [{"key": "in_hand", "text": HAND.format(rows=said)}]
    return [{"key": "in_hand", "text": NONE_IN_HAND}] if "in_hand" in (session.s.get("facts_said") or {}) else []


@REG.hook("reply_check")
def plan_line_agrees(session: Any, message: str) -> dict[str, Any] | None:
    """The reply goes back once when it leaves a line on the card that its commands have changed under: Opus writes the
    line again, or sets the commands it meant. Said twice, the card shows its rows alone (card_form.plan_line)."""
    from meshpipeline.application import card_form as CF
    from meshpipeline.application import card_part as CARD
    s, t, part = session.s, session.t, _part(session)
    t["part_said"] = CARD.part_said(part) if part else None                 # (kept with a line given now: session._send_reply)
    if t.get("reply_plan") and not t.get("running"):
        return _only_what_is_set(session, str(t["reply_plan"]), part)
    if part and (moved := CARD.part_moved(s.get("card_plan_part"), t["part_said"])):
        s["card_plan_since"], s["card_plan_part"] = [*(s.get("card_plan_since") or []), *moved], t["part_said"]
    if t.get("running") or t.get("plan_line_sent_back") or not s.get("plan_to_build"):
        return None
    off = CF.plan_line_off(s.get("card_plan"), s.get("controls"), s.get("card_plan_controls"), s.get("card_plan_since"))
    if not off:
        return None
    t["plan_line_sent_back"] = True
    return {"refused": f"the plan's line on the card and what is set say different things: {off}. Give `plan` again as "
                       "the card and the commands are now, or set the commands you meant first."}


def _part(session: Any) -> dict[str, Any] | None:
    from meshpipeline.application import card_part as CARD
    try:
        return CARD.part_of(str(getattr(session, "session_id", "") or ""))
    except Exception:  # noqa: BLE001 - a part nothing is kept of: the plan's own rows are its card
        return None


def _only_what_is_set(session: Any, plan: str, part: dict[str, Any] | None) -> dict[str, Any] | None:
    """A LINE GIVEN WITH THIS REPLY PROMISES ONLY WHAT IS SET (card_form.numbers_not_set): the reply goes back once, and a
    line that still says more is left off the card, whose rows are the plan (t["plan_line_off"]: session._send_reply). A
    number that is no setting (_no_setting) promises nothing and stays: nine real plans out of nine were sent back for a y+,
    a speed or a measured thickness (22 Dec), a round of Opus each while the user waited for the card."""
    from meshpipeline.application import card_form as CF
    s, t = session.s, session.t
    scene = getattr(session, "scene", None)
    form = CF.plan_form(s, purpose=str(getattr(session, "purpose", "") or s.get("purpose") or "fea"),
                        facts=getattr(scene, "facts", None), flow=str(s.get("flow") or ""))
    if more := CF.numbers_not_set(plan, form, part):
        untold = set(NUM.unknown(plan, _no_setting(session)))
        more = [n for n in more if n in untold]
    if not more:
        return None
    if t.get("plan_line_sent_back"):
        t["plan_line_off"] = True
        t.setdefault("unchecked_plan_lines", []).append({"plan": plan, "not_set": more})
        return None
    t["plan_line_sent_back"] = True
    return {"refused": f"`plan` says {', '.join(more)}, and no command sets that: it is on no row of the card and the run would "
                       "not build it. Set it with its tool and reply again, or leave it out of `plan` and never say it as "
                       "something the mesh will have."}


def _no_setting(session: Any) -> list[float]:
    """THE NUMBERS A PLAN'S LINE MAY SAY THAT NO ROW HAS: what was measured on the part (and what Opus read of it with
    PART_LOOKS: a wall's thickness, a hole), what the plan as it is set comes to on
    it (a height in all, cells across: ws_tools/plan_check), and what Opus assumed for a y+ estimate (its speed and y+; never
    the layer it gave, which is a setting)."""
    from meshpipeline.engineer.ws_tools import plan_check as PC
    looks = [x.get("args") for x in (session.s.get("looks") or {}).values() if x.get("tool") == "look_y_plus"]
    read = [m.get("content") for m in getattr(session, "live", None) or [] if m.get("role") == "tool" and m.get("name") in PART_LOOKS]
    return [*NUM.values(getattr(getattr(session, "scene", None), "facts", None)), *NUM.values(looks), *NUM.values(read),
            *NUM.values(PC.facts_now(session))]
