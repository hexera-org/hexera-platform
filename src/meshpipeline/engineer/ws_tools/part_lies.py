# Responsibility: OPUS SEES THE PART BEFORE IT SAYS HOW A FLOW MEETS IT (Areen, 23 Dec: "Opus would sort of take a picture of it, and
#   based off of that, it would set everything appropriately"): on a CFD plan, one sheet of the whole part and what was measured of
#   how it lies, with the turn's facts, as soon as the quick skin is there; and a plan that leaves up, the direction, the ground or
#   the far field unset goes back once. A run that began with one of them unset (queued by an older release) gets it before it builds.
# Owns: when the sheet is drawn and given (once for each skin and unit), the words around it, and the reply check.
# Boundaries: the drawing and the measuring are engineer/part_seen's; it proposes nothing. The drawing never holds the turn longer
#   than HELD_S: past it Opus goes on, and gets the sheet with its next step's facts.
# Collaborates with: engineer/session.py (_part_news hands an item's pictures on), application/engineer_part.py (_check_skin),
#   engineer/flow_setup.py (what is set), application/plan_record.py (round the part, or through it).
from __future__ import annotations

import asyncio
import base64
import logging
import tempfile
import time
from pathlib import Path
from typing import Any

from meshpipeline.engineer import ws_registry as REG

logger = logging.getLogger(__name__)

KEY = "part_lies"
#: how long a turn waits for the drawing before Opus goes on without it (a part of a million triangles takes about 3 s)
HELD_S = 1.5
SHEET = ("HOW THE PART LIES IN THE FILE (the sheet: the whole part from its six sides and three corners, and cut open across its middle, "
         "the cut walls brown, the file's own axes in every picture). Measured, every end the same way, and nothing of it a proposal: "
         "{lines}. For a flow round the part, say to yourself what the part is and how it meets the fluid, then set which way is up and "
         "what it stands on (set_ground), the way the fluid travels (set_flow) and the room round it that this kind of flow needs "
         "(set_domain), each from the user's words where they say it, else from the pictures with what in them shows it.")
NO_SHEET = ("The pictures of the whole part could not be drawn just now. For a flow round the part, look at it with your own looks before "
            "you set up, the direction and the ground.")
NOT_SET = ("the plan does not say {what}: nothing is assumed in its place, the card shows it as not set, and Proceed stays closed. Set it "
           "now (set_ground: up and on; set_flow; set_domain: every side) from the user's words or the pictures of the part, with your "
           "reason; where the pictures leave it open, set the likelier one with sure false and say in one line what to check. What you "
           "cannot tell at all you leave open and ask the user for in one line. Then reply again.{sheet}")
SHEET_COMES = " The pictures of the part come with this answer."


def _drawn(sid: str, stored: dict[str, Any]) -> dict[str, Any]:
    """The sheet and its lines, from the check's stored skin: {"text", "pictures"}."""
    from meshpipeline.application.engineer_part import _check_skin
    from meshpipeline.cad.flow_reading import skin_triangles
    from meshpipeline.engineer import part_seen as PS
    began = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="part_lies_") as tmp:
        skin = _check_skin(stored, Path(tmp))
        if skin is None:
            return {}
        tris = skin_triangles(skin) * 1000.0
    facts = stored.get("facts") or {}
    png = PS.sheet(tris)
    text = SHEET.format(lines=PS.lines(tris, (facts.get("reading") or {}).get("symmetry")))
    logger.info("part lies: %d triangles drawn and measured in %.1f s - session=%s", len(tris), time.monotonic() - began, sid)
    return {"text": text, "pictures": ["data:image/png;base64," + base64.b64encode(png).decode()]}


@REG.hook("turn_facts")
async def how_it_lies(session: Any) -> list[dict[str, Any]]:
    """Hook turn_facts: the sheet of the part and its lines, once, on a CFD plan that is not for a flow through the part, and in a
    run that has the flow still to set: there it is waited for."""
    sid, t, s = str(getattr(session, "session_id", "") or ""), getattr(session, "t", None) or {}, getattr(session, "s", None) or {}
    if not sid or t.get("running") or getattr(session, "role", "lead") != "lead" or str(getattr(session, "purpose", "") or "") != "cfd":
        return []
    from meshpipeline.engineer import flow_setup as FS
    late = t.get("mode") != "talk"
    if late and (KEY in (s.get("facts_said") or {}) or not FS.open_in(s.get("controls") or [], {})
                 or not await asyncio.to_thread(FS.open_of, session)):
        return []
    from meshpipeline.application import geometry_check as GC
    from meshpipeline.application import plan_record as PLAN
    try:
        if PLAN.flow(await asyncio.to_thread(PLAN.read, sid)) == "internal":
            return []
        stored = await asyncio.to_thread(GC.read_check, sid) or {}
        of = [str(stored.get("skin_key") or ""), (stored.get("facts") or {}).get("scale_to_m"), (stored.get("facts") or {}).get("size_mm")]
        if not of[0] or (s.get("part_seen") == of and KEY in (s.get("facts_said") or {})):
            return [{"key": KEY, "text": NO_SHEET}] if late else []
        task = t.get("part_sheet")
        if task is None:
            task = t["part_sheet"] = asyncio.ensure_future(asyncio.to_thread(_drawn, sid, stored))
        await asyncio.wait({task}, timeout=None if late or t.get("part_sheet_due") else HELD_S)
        if not task.done():
            return []
        t["part_sheet"] = None
        got = task.result()
    except Exception:  # noqa: BLE001 - the turn goes on; Opus has its own looks
        logger.warning("part lies: the part was not drawn - session=%s", sid, exc_info=True)
        got = {}
    if not got:
        return [{"key": KEY, "text": NO_SHEET}]
    s["part_seen"] = of
    return [{"key": KEY, "text": got["text"], "pictures": got["pictures"]}]


@REG.hook("reply_check")
def flow_is_set(session: Any, message: str) -> dict[str, Any] | None:
    """A plan for a flow round the part goes back once when it leaves up, the direction, the ground or the far field unset."""
    t = session.t
    if not t.get("reply_plan") or t.get("running") or t.get("flow_sent_back"):
        return None
    from meshpipeline.engineer import flow_setup as FS
    if not (open_ := FS.open_of(session)):
        return None
    t["flow_sent_back"] = True
    due = t["part_sheet_due"] = t.get("part_sheet") is not None
    return {"refused": NOT_SET.format(what=open_, sheet=SHEET_COMES if due else "")}


__all__ = ["HELD_S", "KEY", "NOT_SET", "NO_SHEET", "SHEET", "flow_is_set", "how_it_lies"]
