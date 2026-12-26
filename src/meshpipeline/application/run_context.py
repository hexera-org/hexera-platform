# Responsibility: THE DELIVERED MESH, FOR THE CHAT (CHAT-llm10) - what a finished run actually delivered, gathered into
#       one bounded block the chat model gets on every turn after delivery: the numbers the run measured, what the
#       user asked and what each ask became, the AI reviewer's own notes, a revision's before and after, and the runs
#       before it in this session, summarised. Every part says where it came from.
# Owns: the block's shape and its budget, and the session's short log of its runs (sessions/<id>/chat_runs.json).
# Boundaries: reads the job's durable records only (the viewer payload jobs/<job>/viewer_data.json, the job row's
#       final_result); decides nothing, invents nothing - a missing piece is simply absent. Never raises.
# Collaborates with: agents/intake/agent.py (the turn after a run), agents/intake/change_reply.py (a mark + words),
#       application/chat_views.py (the pictures), application/run_facts.py (the same viewer payload).
from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# CHAT-llm13: what a pick or a mark on a mesh with no place index is said as
from meshpipeline.application.mesh_lookup import NO_INDEX
from meshpipeline.application.run_block import (  # noqa: F401 - moved there, text unchanged; part of this module's names
    _CUT,
    _REVIEW_LABEL,
    _TO_MM,
    DEPTH_MAX,
    EARLIER_MAX,
    FROM_ASKS,
    FROM_CHECKS,
    FROM_LEFT_OUT,
    FROM_LOG,
    FROM_MEASURED,
    FROM_NOT_REVIEWED,
    FROM_OLDER_REVIEWER,
    FROM_REVIEWER,
    FROM_REVISION,
    FROM_TOLD,
    LIST_MAX,
    TEXT_MAX,
    WORST_FACES,
    WORST_KEYS,
    WORST_MAX,
    _empty,
    _get,
    _map,
    _values,
    asks_of,
    build,
    compact,
    left_out_of,
    measured_of,
    not_reviewed_of,
    reviewed_by,
    reviewer_of,
    revision_of,
    summary_of,
    worst_faces,
    worst_places,
)

logger = logging.getLogger(__name__)

RUNS_LOG = "chat_runs.json"


def _runs_key(session_id: str) -> str:
    return f"sessions/{session_id}/{RUNS_LOG}"


def _log_runs(session_id: str, job_id: str, summary: Mapping) -> list[dict]:
    """Keep this run's summary in the session's log, and return the EARLIER runs (oldest first, at most EARLIER_MAX).
    Never raises."""
    try:
        from meshpipeline.contracts.object_storage import get_object_store
        store = get_object_store()
        try:
            log = json.loads(store.get_bytes(object_key=_runs_key(session_id)))
        except Exception:  # noqa: BLE001 - the first run of the session
            log = {}
        runs = [r for r in (log.get("runs") or []) if isinstance(r, Mapping)]
        earlier = [dict(r) for r in runs if r.get("job_id") != job_id]
        if not any(r.get("job_id") == job_id for r in runs):
            runs.append({"job_id": job_id, **summary})
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
                json.dump({"runs": runs[-12:]}, fh)
                tmp = Path(fh.name)
            try:
                store.upload_file(local_path=tmp, object_key=_runs_key(session_id), content_type="application/json")
            finally:
                tmp.unlink(missing_ok=True)
        for r in earlier:
            r.pop("job_id", None)                 # no ids in what the chat is told
        return earlier[-EARLIER_MAX:]
    except Exception as exc:  # noqa: BLE001 - no history: this run alone
        logger.info("run context: the runs log was not kept (%s)", type(exc).__name__)
        return []


async def _read(job_id: str) -> tuple[Any, Mapping | None]:
    """(the job, its viewer payload). A family's or study's build has no job: its ref is its place
    (build_mesh.BuildMesh.label, "study:<id>:b<n>") and its payload is read from there, with no job."""
    from meshpipeline.application import build_mesh as BM
    m = BM.of_label(str(job_id))
    if m is not None:
        return None, await BM.aviewer_payload(m)
    from meshpipeline.application.viewer_payload import VIEWER_LOGICAL_KEY
    from meshpipeline.contracts.object_storage import get_object_store
    from meshpipeline.persistence.repositories.artifact_repository import ArtifactRepository
    from meshpipeline.persistence.repositories.job_repository import JobRepository
    from meshpipeline.persistence.session import get_db
    async with get_db() as db:
        job = await JobRepository().get_internal(db, uuid.UUID(str(job_id)))
        row = await ArtifactRepository().get_by_logical_key(db, uuid.UUID(str(job_id)), VIEWER_LOGICAL_KEY)
    viewer = None
    if row is not None:
        raw = await asyncio.to_thread(lambda: get_object_store().get_bytes(object_key=row.storage_key))
        viewer = json.loads(raw)
    return job, viewer


FROM_NOTES = ("what the user asked in their own words before this run started (their notes) - compare it with "
              "asks, the run's own list of what it took: an ask here that asks does not hold was not in this run")


def asked_before(notes: Any, started: Any) -> list[str]:
    """CHAT-llm12: the user's own asks (contracts/user_notes, their words as typed) from before the run started -
    so the chat sees plainly an ask it acknowledged that the run never had ("2 mm on the whole part" said set, read
    after the run had started - dev, 11 Dec). All of them when the start is not known. Pure."""
    out = []
    when = str(started or "")[:19].replace(" ", "T")
    for n in notes or ():
        if not isinstance(n, Mapping) or not str(n.get("text") or "").strip():
            continue
        at = str(n.get("at") or "")[:19].replace(" ", "T")
        if when and at and at > when:
            continue
        out.append(" ".join(str(n["text"]).split())[:TEXT_MAX])
    return out[-LIST_MAX:]


async def for_chat(job_id: str, session_id: str = "", *, told: str = "", reader=None,
                   notes: Any = None, picked: Any = None, mark: Any = None, this_turn: bool = False,
                   earlier_job_id: str = "") -> dict:
    """CHAT-llm10: the delivered run's block for the chat, with the session's earlier runs summarised. {} when the job
    cannot be read. Never raises. `reader` (tests): async job_id -> (job, viewer payload). CHAT-llm13: `picked` (the
    faces or bodies on the user's message) adds that place's measured numbers from the mesh's place index; with or
    without a pick, the thinnest walls and worst faces place by place; `mark` (a mark on the delivered mesh the
    newest message was made at, VER-mark1) the faces at that mark with their numbers. `this_turn`: `picked` and
    `mark` are the newest message's own (the intake loop) - a message with neither is said to carry no place."""
    if not job_id:
        return {}
    try:
        job, viewer = await (reader or _read)(str(job_id))
        if job is None:
            return {}
        raw = getattr(job, "status", None)
        status = str(getattr(raw, "value", raw) or "")
        fr = getattr(job, "final_result", None) or {}
        from meshpipeline.application.run_facts import of_final_result
        engine = of_final_result(fr).get("engine", "")
        block = build(status=status, engine=engine, viewer=viewer, final_result=fr, told=told)
        before = asked_before(notes, getattr(job, "created_at", None)) if notes else []
        if before:
            block["asked_before_the_run"] = before
            block["where_each_part_came_from"] = {**(block.get("where_each_part_came_from") or {}),
                                                  "asked_before_the_run": FROM_NOTES}
        from meshpipeline.application import mesh_lookup
        index = mesh_lookup.index_of(viewer)
        has_mark = isinstance(mark, Mapping) and bool(mark.get("center_m"))
        if index:
            at = mesh_lookup.built_at(index, picked)
            if at:
                block["at_the_place_they_picked"] = at
                # CHAT-F1: "what changed there?" - the same place in the mesh the run before delivered (a change
                # run's: the mesh the change was asked on), so before and after are both measured, never guessed
                earlier = await _earlier_at(earlier_job_id, picked, reader)
                if earlier:
                    block["at_the_place_they_picked_in_the_run_before"] = earlier
            there = mesh_lookup.at_mark(index, mark)
            if there:
                block["at_the_mark_they_made"] = there
            seen = mesh_lookup.overview(index)
            if seen:
                block["place_by_place"] = seen
                place_wall_figures(block, seen)
        else:
            # NO INDEX (an older run, or a kind not indexed): the place asked about is named and the model told
            # plainly it holds no numbers for it - never the whole mesh's figures passed off as that place's
            if mesh_lookup.pick_ids(picked):
                block["at_the_place_they_picked"] = {"picked": mesh_lookup.picked_named(picked),
                                                     "not_held": NO_INDEX}
            if has_mark:
                block["at_the_mark_they_made"] = {"not_held": NO_INDEX}
            block["place_by_place"] = {"not_held": NO_INDEX}
        if this_turn and not mesh_lookup.pick_ids(picked) and not has_mark:
            # a turn with no pick says so: "here" with nothing picked has no place on the server
            block["place_on_this_message"] = mesh_lookup.NO_PLACE
        ended = getattr(job, "completed_at", None) or getattr(job, "updated_at", None)
        if ended is not None:
            block["ended_at"] = str(ended)[:16]
        if session_id:
            # (its own name: `earlier` above is one run's block, this is the list of them)
            earlier_runs = await asyncio.to_thread(_log_runs, str(session_id), str(job_id), summary_of(block))
            if earlier_runs:
                block["earlier_runs"] = earlier_runs
        return block
    except Exception as exc:  # noqa: BLE001 - context for the chat, never a gate
        logger.info("run context: none for %s (%s)", job_id, type(exc).__name__)
        return {}


#: CHAT-F2: the thinnest-wall place, as the chat is told it beside every copy of the figure
WALL_PLACE_NOTE = ("every figure for elements through the thinnest wall in this block (the checks' row, the result's "
                   "caveat, the message when it ended) is THIS place: say the figure with its face and the wall's own "
                   "thickness there, never as a figure with no place")
#: the copies of the thinnest-wall figure, by their label
_WALL_LABEL = "through the thinnest wall"


def place_wall_figures(block: dict, seen: Mapping) -> None:
    """CHAT-F2 (dev, 11 Dec, job afad3050, exercise_jion at 2 mm): the reply said "0.86 elements through the thinnest
    wall, versus 2 planned; target at least 1.8" - the checks' row and the result's caveat - with no place and no
    thickness, though the overview placed it (the 1.68 mm thin spot on Face_7). Those copies carry no place of their
    own, so the overview's place is put on each of them, and the payload's "Not measured on this mesh." beside a
    measured figure is dropped. Nothing when the overview did not place it. In place; never raises."""
    try:
        whole = seen.get("through_wall_whole_mesh") if isinstance(seen, Mapping) else None
        if not isinstance(whole, Mapping) or not (whole.get("face") or whole.get("faces")):
            return
        placed = {k: whole[k] for k in ("where", "face", "faces", "wall_mm", "size_mm", "at_mm", "min",
                                        "your_size_held")
                  if whole.get(k) not in (None, "", [], ())}
        block["thinnest_wall_is_at"] = {**placed, "what_this_is": WALL_PLACE_NOTE}
        for row in block.get("asks") or ():
            if isinstance(row, dict) and _WALL_LABEL in str(row.get("label") or row.get("words") or "").lower():
                row["where"] = placed["where"]
                row["wall_mm_there"] = placed.get("wall_mm")
                if placed.get("your_size_held"):
                    row["your_size_held"] = placed["your_size_held"]
        measured = _measured if isinstance(_measured := block.get("measured"), dict) else {}
        tw = measured.get("through_the_wall")
        if isinstance(tw, dict):
            if isinstance(tw.get("min"), (int, float)) and "not measured" in str(tw.get("words") or "").lower():
                tw.pop("words", None)
            tw["where"] = placed["where"]
            tw["wall_mm_there"] = placed.get("wall_mm")
            if placed.get("your_size_held"):
                # CHAT-N6: the plan's figure under `held` is said as planned; this run's is `min`
                tw["your_size_held"] = placed["your_size_held"]
                tw.pop("held", None)
    except Exception as exc:  # noqa: BLE001 - the overview's own row stands
        logger.info("run context: the thin wall was not placed on its copies (%s)", type(exc).__name__)


#: CHAT-F1: how the run before's numbers at a pick are told
FROM_RUN_BEFORE = ("the same picked place measured in the mesh the run before this one delivered (for a change run: the "
                   "mesh the change was asked on) - BEFORE; at_the_place_they_picked is this run's mesh - AFTER. Both "
                   "are the median surface edge (measured_size_mm): say one before and one after, never a third size")


async def _earlier_at(job_id: str, picked: Any, reader=None) -> dict:
    """The picked place in the run before's delivered mesh, labelled as before. {} with none. Never raises."""
    from meshpipeline.application import mesh_lookup
    if not job_id or not mesh_lookup.pick_ids(picked):
        return {}
    try:
        at = mesh_lookup.built_at(await mesh_lookup.delivered_index(job_id, reader=reader or _read), picked)
    except Exception:  # noqa: BLE001 - no before: this run alone
        return {}
    return {**at, "what_this_is": FROM_RUN_BEFORE} if at else {}


def block_text(block: Mapping) -> str:
    """The block as the intake loop's system text. "" when empty. Pure."""
    if not block:
        return ""
    return ("\n\n## THE DELIVERED MESH - what the last run actually delivered, as measured and as the reviewer saw it, "
            "with the runs before it (each part says where it came from; nothing here is a guess):\n"
            + json.dumps(dict(block), ensure_ascii=False, default=str) + "\n")


__all__ = ["EARLIER_MAX", "FROM_ASKS", "FROM_LOG", "FROM_MEASURED", "FROM_REVIEWER", "FROM_REVISION",
           "asks_of", "block_text", "build", "compact", "for_chat", "measured_of", "reviewer_of", "revision_of",
           "summary_of"]
