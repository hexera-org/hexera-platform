# Responsibility: OPUS CHECKS ITS PLAN AGAINST THE PART BEFORE THE CARD'S PROCEED (the pipeline's step 3, 22 Dec: a
#   propeller's 15 layers came to 48 mm on a blade 4 mm thick, and Opus found it only after the build had stopped): the
#   part's narrow places are said as soon as the part is read, and what the plan comes to at them after every change of a
#   command, by Opus or the user, on every kind of mesh and every mesher.
# Owns: the turn_facts hook with those two items, the reply_check hook that lets no plan go out whose numbers Opus has not
#   been shown, and the words that ask Opus to compare them.
# Boundaries: nothing is measured here and nothing is judged: no limit, no refusal over a value, no value changed. Opus
#   decides. A reply goes back at most once a turn, and only because the facts were not said yet. Never raises out.
# Collaborates with: engineer/plan_facts.py (the facts as text), engineer/session.py (_part_news says each item when it is
#   new or changed), engineer/ws_tools/stage_inputs.py (the openings and what the file is).
from __future__ import annotations

import asyncio
import logging
from typing import Any

from meshpipeline.engineer import plan_facts as PF
from meshpipeline.engineer import ws_registry as REG

logger = logging.getLogger(__name__)

PART, PLAN = "part_narrow", "plan_check"
SEEN = "plan_facts"


def _stage(session: Any) -> tuple[bool, float | None]:
    """(whether the file is the fluid itself, the narrowest inlet across in mm) as the part check has them now."""
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    p, _why = SI._stage(str(getattr(session, "session_id", "") or ""))
    p = p or {}
    across = [v for o in p.get("openings") or [] if isinstance(o, dict) and o.get("role") == "inlet"
              and (v := o.get("diameter_mm") or min((o[k] for k in ("width_mm", "height_mm") if o.get(k)), default=None))]
    return p.get("input_kind") == "fluid-domain", float(min(across)) if across else None


def _plan(session: Any) -> str:
    fluid, bore = session.t.get(SEEN) or (False, None)
    return PF.plan_text(session.scene, mesher=str(session.s.get("engine") or ""), purpose=str(session.purpose or ""),
                        inside=str(session.s.get("flow") or "") == "internal", fluid=fluid, bore_mm=bore,
                        controls=[c for c in session.s.get("controls") or [] if isinstance(c, dict)])


def _planning(session: Any) -> bool:
    """Before Proceed, with the part read, its faces too: the time a plan is made."""
    t, scene = getattr(session, "t", None) or {}, getattr(session, "scene", None)
    loaded = (getattr(scene, "facts", None) or {}).get("loaded") or {}
    return t.get("mode") == "talk" and not t.get("running") and scene is not None and loaded.get("read_as") != "facts" and \
        not loaded.get("whole")


@REG.hook("turn_facts")
async def plan_against_part(session: Any) -> list[dict[str, Any]]:
    """Hook turn_facts: the part's narrow places, and what the plan as it is set comes to at them."""
    if not _planning(session):
        return []
    if session.purpose == "cfd":
        try:
            session.t[SEEN] = await asyncio.to_thread(_stage, session)
        except Exception:  # noqa: BLE001 - the openings are said by their own item; these facts go without them
            logger.info("plan check: the openings were not read - session=%s", session.session_id, exc_info=True)
    fluid = bool((session.t.get(SEEN) or (False,))[0])
    items = []
    for key, text in ((PART, lambda: PF.part_text(session.scene, fluid=fluid)), (PLAN, lambda: _plan(session))):
        try:
            items.append({"key": key, "text": text()})
        except Exception:  # noqa: BLE001 - a fact that cannot be worked out is not said; the plan goes on
            logger.warning("plan check: %s was not worked out - session=%s", key, session.session_id, exc_info=True)
    return [i for i in items if i["text"]]


@REG.hook("reply_check")
def facts_before_the_card(session: Any, message: str) -> dict[str, Any] | None:
    """A plan set and handed over in one go has not been compared with the part yet: its facts go back with it, once."""
    del message
    t = session.t
    if not t.get("reply_plan") or t.get("plan_facts_sent_back") or not _planning(session):
        return None
    try:
        text = _plan(session)
    except Exception:  # noqa: BLE001 - the plan goes as Opus wrote it
        logger.warning("plan check: the plan's facts were not worked out - session=%s", session.session_id, exc_info=True)
        return None
    if not text or not session.fact_is_new(PLAN, text):
        return None
    t["plan_facts_sent_back"] = True
    return {"refused": f"the plan was not compared with the part yet, these are its numbers. {text} Compare them, set again "
                       "what you want otherwise, and give the reply (the same one when it all stands)."}


def facts_now(session: Any) -> str:
    """The part's narrow places and what the plan as it is set comes to on them, in words; "" when there is no telling."""
    if not _planning(session):
        return ""
    try:
        return PF.part_text(session.scene, fluid=bool((session.t.get(SEEN) or (False,))[0])) + " " + _plan(session)
    except Exception:  # noqa: BLE001 - a fact that cannot be worked out is not said
        logger.warning("plan check: the facts were not worked out - session=%s", session.session_id, exc_info=True)
        return ""


async def changed(session: Any) -> bool:
    """Whether what the plan comes to on the part, or its openings and flow, reads otherwise than Opus was last told."""
    from meshpipeline.engineer.ws_tools import stage_inputs as SI
    session.t = {"mode": "talk", "running": False, **(getattr(session, "t", None) or {})}
    session._ensure_scene()
    items = [i for i in await plan_against_part(session) if i["key"] == PLAN] + await SI.stage_facts(session)
    return any(session.fact_is_new(str(i["key"]), str(i["text"]), keep=False) for i in items)


REG.prompt(
    "CHECK THE PLAN AGAINST THE PART before you hand the card over, whatever the mesh is for. THE PART'S NARROW PLACES are "
    "given as soon as the part is read: use them when you choose the first numbers. THE PLAN AGAINST THE PART is given "
    "after the commands change: what the sizes and layers come to, the numbers the mesher would choose by itself included, "
    "beside what was measured at that wall. Read it before you reply, and judge whether this plan can be built and gives "
    "what the user asked for: the whole height of the layers against the solid they grow round and the space they grow "
    "into, the cell or element size against the thinnest wall, the narrowest gap and the smallest feature, the elements "
    "through a wall, a count against a size, the openings, the flow and the ground. These numbers are facts, not verdicts: "
    "you decide which of them matter, and a tiny place the mesh can pass over needs no word. What does not fit and is your "
    "own number or the mesher's, set to one that does, and say in a few plain words what you chose and why: a number of your "
    "own that you would have to warn about is one to set again, not one to hand over with a warning. What does not "
    "fit and is the USER'S number stays as they gave it: tell them what will happen and where, and offer the value you "
    "would take (it is set nowhere: put it in `worked_out`, with the recorded number you took it from). When all fits, say "
    "nothing of the check.")
__all__ = ["PART", "PLAN", "changed", "facts_before_the_card", "facts_now", "plan_against_part"]
