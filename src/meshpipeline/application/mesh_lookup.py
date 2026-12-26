"""CHAT-llm13: WHAT THE MESH IS AT A PLACE, for the chat - looked up in the delivered mesh's place index.

The index is built once where the mesh is (engines/place_index) and comes home inside the viewer payload the chat
already reads (application/run_context). A lookup is a dictionary read: it answers in no time on any mesh size.

- `built_at(index, picks)`: the faces the user picked (their chips: Face_k, Part_k_Face_j, or a body Part_k), each
  with its measured numbers; a pick the index does not hold is said as not held, with the nearest face it does hold.
- `overview(index)`: with no pick, the places a question about the mesh usually means - the thinnest walls with their
  counts through them, and the worst faces by each quality measure.
- `planned_at(plan, picks, rows)`: before a run, what the plan holds for the picked faces (the check's plan, made
  before the user's requirements, and the card's rows that name those faces) - said as PLANNED, never as built.

Every number is the index's own (no rounding beyond it, nothing estimated): the chat's number for a place is the
lookup's. Pure functions over plain dicts; never raise.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from meshpipeline.application.mesh_look import (  # noqa: F401 - moved there unchanged; read here as before
    _NUM,
    BUILT_NOTE,
    MATCHED,
    MEANS,
    NO_INDEX,
    NO_PLACE,
    NOT_HELD,
    POLY_KINDS,
    SIG_REACH,
    WALL_HELD_BUILT_NOTE,
    WALL_NOT_PLACED,
    _at_sig,
    _box_gap,
    _nearest_name,
    _sig_mm,
    _together,
    _wall_words,
    built_at,
    by_kind,
    held_said,
    index_of,
    look,
    near_point,
    overview,
    worst_by,
)
from meshpipeline.application.mesh_plan_reads import (  # noqa: F401 - part of this module's names
    _WALL_PLAN_KEYS,
    NOTES_CURRENT,
    NOTES_NONE,
    NOTES_NOT_COSTED,
    NOTES_PENDING,
    NOTES_TYPED,
    NOTES_UNKNOWN,
    NOTES_UNREAD,
    PLAN_PENDING,
    PLAN_WALL_HELD_NOTE,
    PLAN_WALL_NOTE,
    _zone_row,
    _zone_size,
    full_plan_of,
    held_of,
    notes_plan_of,
    planned_thinnest_wall,
    reading_state,
    wall_while_pending,
)
from meshpipeline.application.plan_look import (  # noqa: F401 - moved there unchanged; read here as before
    BEFORE_NOTES,
    MAX_PICKS,
    NO_NOTES,
    NO_PLAN,
    OVERVIEW_N,
    PLANNED_LOOK_NOTE,
    PLANNED_NOTE,
    WITH_NOTES,
    _kind_word,
    _label,
    _plan_basis,
    pick_ids,
    picked_named,
    planned_at,
    planned_look,
)

RULE = "CHAT-llm13"

#: CHAT-F4: the plan with the user's notes, kept beside the check by the worker's costing (application/plan_cost)
NOTES_PLAN_FILE = "fea_plan_with_notes.json"


def notes_plan(session_id: str) -> dict:
    """CHAT-F4: the plan the run would make with the user's notes as they stand (application/plan_cost, kept when the
    latest reading of the notes was costed), marked `with_your_notes`; {} when none is kept for the latest reading
    (a newer reading not costed yet, or none). Never raises."""
    try:
        import json

        from meshpipeline.application import part_matches as PM
        from meshpipeline.application.geometry_check import check_object_key
        from meshpipeline.contracts.object_storage import get_object_store
        got = json.loads(get_object_store().get_bytes(object_key=check_object_key(session_id, NOTES_PLAN_FILE)))
        reading = PM._read(session_id, PM.MATCHES) or {}
        return notes_plan_of(got, reading)
    except Exception:  # noqa: BLE001 - none kept
        return {}


def kept_plan(session_id: str) -> dict:
    """The plan for the next run: the one made with the user's notes (CHAT-F4, `notes_plan`) when the latest reading
    of them is costed, else the check's sizing's full plan (made before the notes,
    application/fea_check): {} when none is kept. Never raises."""
    with_notes = notes_plan(str(session_id))
    if with_notes:
        return with_notes
    try:
        from meshpipeline.application import fea_check as FC
        return full_plan_of(FC._kept_plans(session_id))
    except Exception:  # noqa: BLE001 - nothing planned is said as nothing held
        return {}


#: CHAT-N5 (dev, 12 Dec, exercise_jion, "2 mm on the whole part": "what will the size be here?" at Face 13 got
#: 0.4418 mm "set by the curved blend zone" and four more zones - the check's sizing BEFORE the typed 2 mm, read because
#: the plan with the notes had not landed yet (the check took 6 s, the question came straight after); the mesh holds
#: the typed 2 mm and goes finer only where it must to build valid, 1.18 mm there). EVERY PLAN-STEP LOOKUP BY PLACE
#: READS THE PLAN AS IT WILL BE MESHED WITH THE USER'S NOTES: waited for while their reading or its costing is under
#: way, then said plainly as not worked out yet - never the check's earlier numbers as the plan.
#: how long a lookup waits for the plan with the notes, and how often it looks
PLAN_WAIT_S = 20.0
PLAN_POLL_S = 1.0
#: notes no reading is under way for are waited for this long only (for a reading to start), never PLAN_WAIT_S
UNREAD_GRACE_S = 3.0


def notes_state(session_id: str, session: Any = None) -> str:
    """CHAT-N5: where the plan with the user's notes stands. With `session`: NOTES_NONE (no notes: the check's plan is
    the plan), NOTES_UNREAD (notes the latest reading is not of - a reading is started for them), NOTES_PENDING (being
    read, or costed), NOTES_CURRENT (the reading of the notes as they stand is costed), NOTES_NOT_COSTED (read, and no
    cost could be worked out). Without one, the same from the latest reading alone (NOTES_UNKNOWN with none). Never
    raises (NOTES_UNKNOWN)."""
    try:
        from meshpipeline.application import part_matches as PM
        sid = str(session_id)
        stored = PM._read(sid, PM.MATCHES) or {}
        if session is not None:
            notes = PM.notes_of(getattr(session, "user_notes", None), getattr(session, "request_txt", None))
            if not notes.strip():
                # CHAT-N8: words typed before the plan was made are not notes yet - they are not in any plan's sizes
                return NOTES_TYPED if typed_not_taken(session) else NOTES_NONE
            from meshpipeline.application.geometry_check import read_check
            seen = PM.parts_seen(read_check(sid)) or PM.NOTES_ONLY
            if stored.get("key") != PM.key_of(notes, seen["table"]):
                return NOTES_UNREAD
        elif not stored:
            return NOTES_UNKNOWN
        # CHAT-N8: read while the part was still being sized - costed again when the sizing lands, never "not costed"
        return reading_state(stored) or (NOTES_PENDING if PM.waits_for_sizing(stored, sid) else NOTES_NOT_COSTED)
    except Exception:  # noqa: BLE001 - not known: the kept plan as before
        return NOTES_UNKNOWN


def typed_not_taken(session: Any) -> bool:
    """CHAT-N8: whether the user typed words that ask something of the mesh (a size, a count, finer here...) on a part
    whose check is stored, before the intake made the plan from them - the request not submitted yet (and no run
    dispatched), so none of them is a note the plan holds. A plan shown now is the check's own, made without them.
    CHAT-N10: that holds from the upload until the intake submits - confirming the check writes no notes
    (application/geometry_confirmation): the intake's turn after it keeps them, so between the confirm and that
    turn the words are still only typed. Never raises."""
    try:
        if getattr(session, "request_txt", None) or getattr(session, "job_id", None) is not None:
            return False
        from meshpipeline.application.geometry_check import read_check
        if not isinstance(read_check(str(getattr(session, "id", "") or "")), Mapping):
            return False
        from meshpipeline.agents.intake.flow import route_answer_asks_more
        from meshpipeline.contracts.user_notes import _ASKS_SIZE, system_written
        for m in getattr(session, "messages", None) or ():
            if not isinstance(m, Mapping) or m.get("role") != "user" or m.get("_synthetic"):
                continue
            text = str(m.get("content") or "")
            if system_written(text):
                continue
            if _ASKS_SIZE.search(text) or route_answer_asks_more(text):
                return True
        return False
    except Exception:  # noqa: BLE001 - not known: nothing typed
        return False


async def next_run_plan(session_id: str, *, session: Any = None, wait_s: float | None = None) -> dict:
    """CHAT-N5: THE PLAN AS THE NEXT RUN WILL MESH IT. The plan with the user's notes when it is there; the check's own
    when they typed nothing (marked `no_notes`), or when their reading has no cost (said as made before the notes,
    as kept_plan marks it); while the notes are being read or costed, waited for up to `wait_s` (PLAN_WAIT_S) and then
    {"pending": NOTES_PENDING} - never the check's earlier plan said as this one. Never raises."""
    import asyncio
    import time
    wait = PLAN_WAIT_S if wait_s is None else float(wait_s)
    t0 = time.monotonic()
    under_way = False
    while True:
        state = await asyncio.to_thread(notes_state, session_id, session)
        under_way = under_way or state == NOTES_PENDING
        if state == NOTES_TYPED:
            # CHAT-N8: nothing works them out until the check is confirmed: never waited for
            return {"pending": NOTES_TYPED}
        if state == NOTES_NONE:
            plan = await asyncio.to_thread(kept_plan, session_id)
            return {**plan, "no_notes": True} if plan else {}
        if state in (NOTES_NOT_COSTED, NOTES_UNKNOWN):
            return await asyncio.to_thread(kept_plan, session_id)
        if state == NOTES_CURRENT:
            # the costing keeps the plan with the notes BEFORE it marks the reading costed (application/plan_cost): a
            # costed reading with none kept has none to come (a shell's count) - the kept plan, marked as before them
            plan = await asyncio.to_thread(notes_plan, session_id)
            return plan or await asyncio.to_thread(kept_plan, session_id)
        if time.monotonic() - t0 >= (wait if under_way else min(wait, UNREAD_GRACE_S)):
            return {"pending": state}
        await asyncio.sleep(PLAN_POLL_S)


async def delivered_index(job_id: str, *, reader=None) -> dict | None:
    """The place index of a job's delivered mesh, or None. `reader` (tests): async job_id -> (job, viewer payload).
    Never raises."""
    if not job_id:
        return None
    try:
        if reader is None:
            from meshpipeline.application.run_context import _read as reader
        _job, viewer = await reader(str(job_id))
        return index_of(viewer)
    except Exception:  # noqa: BLE001 - no index: nothing built is said
        return None


async def at_plan_step(session_id: str, picks: Iterable[Any] | None, rows: Iterable[Mapping] = (), *,
                       job_id: str = "", reader=None, session: Any = None, plan: Mapping | None = None) -> dict:
    """The facts for a pick at the plan step: what is PLANNED there and, when a run has delivered a mesh already, what
    that mesh IS there. `session` (CHAT-N5): the plan is the one with the user's notes as they stand, waited for while
    it is worked out (next_run_plan); `plan`: that plan, already had. {} with no pick. Never raises."""
    if not pick_ids(picks):
        return {}
    import asyncio
    out: dict[str, Any] = {}
    if plan is None and session_id:
        plan = (await next_run_plan(session_id, session=session) if session is not None
                else await asyncio.to_thread(kept_plan, session_id))
    if isinstance(plan, Mapping) and plan.get("pending"):
        planned: dict = {"not_held": PLAN_PENDING, "picked": picked_named(picks)}
    else:
        planned = planned_at(plan, picks, rows) if plan else {}
    if planned:
        out["planned_for_the_next_run"] = planned
    built = built_at(await delivered_index(job_id, reader=reader), picks) if job_id else {}
    if built:
        out["in_the_mesh_delivered_last"] = built
    return out




def costed_held_walls(session_id: str) -> dict | None:
    """PLAN-fea-45: the walls the latest costed reading of the notes holds under 2 through (the plan facts' own
    `thin_walls_held`, application/plan_cost.plan_facts); None with none. Never raises."""
    try:
        from meshpipeline.application import part_matches as PM
        return held_of(PM._read(str(session_id), PM.MATCHES) or {})
    except Exception:  # noqa: BLE001 - none said
        return None


async def plan_step_look(session_id: str, where: Mapping | None, *, rows: Iterable[Mapping] = (),
                         names: Mapping[str, str] | None = None, session: Any = None) -> dict:
    """`planned_look` on the plan for the next run - with the user's notes as they stand (CHAT-N5, next_run_plan:
    waited for while it is worked out, said as not held yet after that) - a point placed by the part's own face map.
    Never raises."""
    import asyncio

    def face_at_mm(at: Sequence[float]) -> str | None:
        from meshpipeline.application import face_pick
        got = face_pick.face_at(str(session_id), [v / 1e3 for v in at])
        return str(got["id"]) if isinstance(got, Mapping) and got.get("id") else None
    try:
        plan = await next_run_plan(str(session_id), session=session) if session_id else {}
        if plan.get("pending"):
            return {"not_held": PLAN_PENDING}
        return await asyncio.to_thread(planned_look, plan, where, rows=rows, names=names, face_at_mm=face_at_mm)
    except Exception as exc:  # noqa: BLE001 - a lookup that fails is said, never a guess
        return {"not_held": f"the lookup failed ({type(exc).__name__})"}



def at_mark(index: Mapping | None, mark: Mapping | None) -> dict:
    """A mark on the delivered mesh (contracts/user_notes VER-mark1: centre and radius in the mesh's metres): the faces
    there with their numbers. {} with no mark or index."""
    if not isinstance(mark, Mapping) or not mark.get("center_m"):
        return {}
    try:
        at = [float(v) * 1e3 for v in list(mark["center_m"])[:3]]
        got = near_point(index, at, max(float(mark.get("radius_m") or 0.0) * 1e3, 0.5))
    except (TypeError, ValueError):
        return {}
    if got and mark.get("ordinal"):
        got["mark"] = int(mark["ordinal"])
    return got


__all__ = ["BUILT_NOTE", "MAX_PICKS", "MEANS", "NOT_HELD", "PLANNED_NOTE", "RULE", "built_at", "index_of",
           "overview", "pick_ids", "planned_at", "kept_plan", "delivered_index", "at_plan_step", "NO_INDEX",
           "at_mark", "by_kind", "look", "near_point", "worst_by", "NO_PLACE", "picked_named", "planned_look", "plan_step_look",
           "PLANNED_LOOK_NOTE", "NO_PLAN"]
