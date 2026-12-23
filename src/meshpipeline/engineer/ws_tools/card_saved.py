# Responsibility: THE USER'S SAVES ON THE CARD, AS OPUS'S NEXT-TURN CONTEXT (Areen, 21 Dec: "Save, then Proceed"): what
#   the user changed on the card and saved since Opus's last turn, said once at the start of its next turn.
# Owns: the turn_context hook that carries those lines; the reply_check hook that keeps the plan's line on the card and
#   the commands saying the same (a card said 5 layers in its line and 7 in its row).
# Boundaries: no turn is started for a Save and nothing is written in the chat; the lines were made when the Save was
#   taken into the record (application/card_form.take) and are cleared once said. A hook that fails is logged by the
#   registry and skipped.
# Collaborates with: engineer/ws_registry.py (loaded by load_all), application/card_form.py.
from __future__ import annotations

from typing import Any

from meshpipeline.engineer import ws_registry as REG


@REG.hook("turn_context")
def card_saved(session) -> str | None:
    from meshpipeline.application import card_form as CF
    return CF.next_turn_words(session) or None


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
    line that still says more is left off the card, whose rows are the plan (t["plan_line_off"]: session._send_reply)."""
    from meshpipeline.application import card_form as CF
    s, t = session.s, session.t
    scene = getattr(session, "scene", None)
    form = CF.plan_form(s, purpose=str(getattr(session, "purpose", "") or s.get("purpose") or "fea"),
                        facts=getattr(scene, "facts", None), flow=str(s.get("flow") or ""))
    more = CF.numbers_not_set(plan, form, part)
    if not more:
        return None
    if t.get("plan_line_sent_back"):
        t["plan_line_off"] = True
        t.setdefault("unchecked_plan_lines", []).append({"plan": plan, "not_set": more})
        return None
    t["plan_line_sent_back"] = True
    return {"refused": f"`plan` says {', '.join(more)}, and no command sets that: it is on no row of the card and the run would "
                       "not build it. Set it with its tool and reply again, or leave it out of `plan` and never say it as "
                       "something the mesh will have (a speed, a y+ or a size you only expect goes in the message, as that)."}
