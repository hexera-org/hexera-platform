# Responsibility: The part a chat turn's engineer reads (17 Dec, Areen: "it needs to work for every file"): the session's upload, the geometry check's facts and stored skin, and what the check's pictures showed, gathered for engineer/part_input.ensure_scene - and the route for the job's purpose made from what it reads.
# Owns: TalkPart (the route, its name, the final check and the upload), the check's skin written back as an STL, and reading_stands (the step the part's reading is at, since when, and what the file holds).
# Boundaries: gathers and hands over; the reading ladder and its plain lines are engineer/part_input's. Never raises: a part that cannot be read, or is not read yet, leaves the turn answering from the facts there are.
# Read at upload: queue_preread (the upload, and the check's end) and preread (the worker's step) read the part into a scene kept beside the record; a talk turn takes it (chat_part, take_reading) or answers from the facts so far - it never waits.
# Collaborates with: application/engineer_chat (_talk, wake_reading), application/study_workers (talk_part), application/geometry_check (start_scout and the scout's end queue the reading; read_check), application/geometry_reuse (the same file again), application/geometry_materializer (session_upload_path), application/part_seen (load).
from __future__ import annotations

import base64
import contextlib
import functools
import hashlib
import json
import logging
import re
import shutil
import tarfile
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: the chat's status line while the part is read (never silence)
LOOKING = "Looking at the part…"
_SCENE_MEMBER = re.compile(r"^scene/[A-Za-z0-9_.-]+\.(json|npz)$")


@dataclass
class TalkPart:
    route: Any
    name: str
    check: Any
    upload: str
    #: where the part's reading stands: {"state": "done" | "running" | "failed", "why"}
    reading: dict[str, Any] = field(default_factory=lambda: {"state": "done"})


def check_facts(session_id: str) -> tuple[dict | None, dict[str, Any]]:
    """The stored check, and its facts as it measured them, with its guess of the unit of a file that states none ({}
    while it has none)."""
    stored = _stored_check(session_id)
    facts = dict(stored.get("facts") or {}) if stored else {}
    # (the check's unit guess for a file that states none rides with its facts: part_input.unit_reading)
    guess = ((stored or {}).get("proposal") or {}).get("unit_inference")
    if guess and "unit_inference" not in facts:
        facts["unit_inference"] = guess
    return stored, facts


def _facts_now(session_id: str) -> tuple[dict | None, dict[str, Any]]:
    """The stored check, and its facts read in the unit in force now ({} while it has none)."""
    from meshpipeline.engineer import part_input as PI

    stored, facts = check_facts(session_id)
    # THE UNIT IN FORCE NOW: the one bound to the session (the user's, once set in the chat), never only the check's
    return stored, PI.in_unit(facts, bound_unit(session_id))


def _route_for(here: Path, session_id: str, owner_id: str, source: dict | None, purpose: str,
               flow: dict | None = None, engine: str | None = None) -> tuple[Any, str, Any]:
    """(the maker of the purpose's route from a PartInput, the route's name, its final check). `flow`: a CFD session's
    flow through a part (engineer_chat.flow_of) - the hex core inside a part, with the openings the user approved.
    `engine`: a CFD study worker's engine (its record's) - the route a single run builds that engine on
    (engines/cfd_engineer.job_for, wave 3 decision 5), the hex core when that engine cannot mesh this flow."""
    kw: dict[str, Any] = {}
    cls: Any
    if purpose == "cfd" and engine is not None:
        from meshpipeline.engines import cfd_engineer as CE
        inside = CE.internal_flow(flow)
        job = CE.job_for({"purpose": "internal_cfd" if inside else "external_cfd", **dict(flow or {}),
                          "engine": str(engine or CE.ROUTE_ENGINE)})
        # (no staged run here: an inside route finds the fluid itself under the worker's folder)
        cls = partial(job.route, ws="", state=dict(flow) if flow else None, job_id="")
        name, check = job.route_name, CE.final_check
    elif purpose == "cfd":
        # (the talk builds nothing: the run plans each hex core case from the run's staged body and state)
        from meshpipeline.engines import cfd_engineer as CE
        if CE.internal_flow(flow):
            from meshpipeline.engineer.routes.hexcore_internal import HexCoreInternal
            cls = HexCoreInternal
            kw = {"state": dict(flow or {})}
        else:
            from meshpipeline.engineer.routes.hexcore import HexCore
            cls = HexCore
        name, check = "bodyfit", CE.final_check
    else:
        from meshpipeline.engineer.routes.gmsh_fea import GmshFea
        from meshpipeline.engines import fea_engineer as FE
        cls, name, check = GmshFea, "gmsh", FE.final_check

    def make_route(part: Any) -> Any:
        route = cls(part.path, part.unit_to_mm, **kw)
        route.part = part.job()
        # (set_unit: the user's unit, recorded where the check, the scene, a proposed run and the run all read it)
        route.unit_change = unit_changer(Path(here), session_id, source, purpose, owner_id=owner_id, flow=flow)
        return route
    return make_route, name, check


def talk_part(here: Path, session_id: str, source: dict | None, purpose: str = "fea",
              doing: Callable[[str], None] | None = None, *, fresh: bool = False, owner_id: str = "",
              flow: dict | None = None, engine: str | None = None) -> TalkPart:
    """THE PART READ HERE AND NOW (the reading at upload, a study worker's build - never a chat turn, which uses
    chat_part): its scene read into `here` the best way that works (part_input.ensure_scene: the check's canonical
    file, else the next best reading, at last the check's facts alone), or taken from the finished reading of the
    upload unless `fresh`. `doing` gets the status line while the part is read. `engine`: a CFD study worker's
    engine, built on the route a single run builds it on (_route_for). Never raises."""
    from meshpipeline.engineer import part_input as PI

    scene = Path(here) / "scene" / "scene.json"
    if fresh:
        shutil.rmtree(scene.parent, ignore_errors=True)
    upload = _upload(session_id, source)
    stored, facts = _facts_now(session_id)
    if not fresh and not scene.exists():
        if take_done(Path(here), session_id, source, facts.get("scale_to_m")):
            PI.with_check(scene, facts)
        elif doing is not None:
            doing(LOOKING)
    make_route, name, check = _route_for(here, session_id, owner_id, source, purpose, flow, engine)
    route, _part = PI.ensure_scene(here, upload, facts, make_route,
                                   check_skin=lambda folder: _check_skin(stored, folder),
                                   understanding=_understanding(session_id))
    return TalkPart(route=route, name=name, check=check, upload=upload)


def chat_part(here: Path, session_id: str, owner_id: str, source: dict | None, purpose: str = "fea",
              doing: Callable[[str], None] | None = None, *, flow: dict | None = None) -> TalkPart:
    """THE PART A CHAT TURN ANSWERS FROM, AT ONCE (18 Dec, Areen: "until its read, the agent answers whatever it can"):
    the conversation's own scene, else the reading made since the upload (take_reading). While that reading runs, or
    when it failed, a scene of the facts there are so far: the file, the check's measurements, what the pictures showed
    - `reading` says which. The turn never reads the part and never waits for it; only when nobody else can (no
    worker is configured to) is it read here. Never raises."""
    from meshpipeline.engineer import part_input as PI

    here = Path(here)
    scene = here / "scene" / "scene.json"
    _stored, facts = _facts_now(session_id)
    kept = _loaded(scene)
    if kept.get("read_as") == "facts" or kept.get("waiting") or _other_unit(kept.get("scale_to_m"), facts.get("scale_to_m")):
        # (a stand-in, the part's basics with the rest perhaps measured since, or a unit that is no longer the file's)
        shutil.rmtree(here / "scene", ignore_errors=True)
    reading: dict[str, Any] = {"state": "done"}
    if not scene.exists():
        reading = take_reading(here, session_id, owner_id, source, facts.get("scale_to_m"))
        if reading["state"] == "here":
            return talk_part(here, session_id, source, purpose, doing, owner_id=owner_id, flow=flow)
    make_route, name, check = _route_for(here, session_id, owner_id, source, purpose, flow)
    if reading["state"] == "running":
        reading["stands"] = reading_stands(session_id, source)
    if reading["state"] == "done" or reading.get("basics"):
        PI.with_check(scene, facts)
        upload = _upload(session_id, source)
        route, _part = PI.ensure_scene(here, upload, facts, make_route)
        return TalkPart(route=route, name=name, check=check, upload=upload,
                        **({"reading": reading} if reading.get("basics") else {}))
    PI.facts_scene(here, facts, str(reading.get("why") or "still being read"), understanding=_understanding(session_id),
                   file=_file_facts(source, facts), still_reading=reading["state"] == "running")
    route = make_route(PI.PartInput("", PI.FACTS, 1.0, check_box_mm=PI.check_box_mm(facts)))
    return TalkPart(route=route, name=name, check=check, upload="", reading=reading)


def _file_facts(source: dict | None, facts: dict[str, Any]) -> dict[str, Any]:
    """What the upload itself says of the file: its name, its size, and its unit once one is in force."""
    src, out = dict(source or {}), {}
    if src.get("original_filename"):
        out["name"] = str(src["original_filename"])
    if src.get("size_bytes"):
        out["size_kb"] = round(int(src["size_bytes"]) / 1024.0, 1)
    if facts.get("scale_to_m"):
        from meshpipeline.contracts.geometry_units import SCALE_TO_METRES
        scale = float(facts["scale_to_m"])
        out["unit"] = min(SCALE_TO_METRES, key=lambda u: abs(SCALE_TO_METRES[u] / scale - 1.0)).value
    return out


def _loaded(scene: Path) -> dict[str, Any]:
    try:
        return dict(json.loads(Path(scene).read_text(encoding="utf-8")).get("loaded") or {})
    except (OSError, ValueError):
        return {}


def _other_unit(then: Any, now: Any) -> bool:
    """Whether a reading made at `then` metres per file unit (none: millimetres, the readers' own assumption) is not the
    one in force `now` (none: nobody has said)."""
    return bool(now) and abs(float(now) / (float(then) if then else 1e-3) - 1.0) > 1e-9


# ------------------------------------------------------------------------------------------ the unit in force
#: the most a talk turn waits on the database for the session's unit
UNIT_DB_S = 20.0


#: each opens a database connection of its own for one short question, and a chat worker runs a hundred turns at once
_DB_AT_ONCE = threading.BoundedSemaphore(8)


def _in_own_loop(make: Callable[[], Any], timeout: float = UNIT_DB_S) -> Any:
    """Run a coroutine on an event loop of its own, in a thread of its own (a talk turn's reading runs in a thread;
    the pre-read in a worker): the database engine is made and closed on that loop, a few at a time (_DB_AT_ONCE)."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    with _DB_AT_ONCE, ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(make())).result(timeout=timeout)


def bound_unit(session_id: str) -> dict | None:
    """The unit the session's file is read in now, as the run reads it - {unit, scale_to_metres, basis} of the
    interpretation bound to the session (the user's once confirmed or changed: application/unit_change) - or None when
    none is bound or it cannot be read (logged: the check's own unit stands)."""
    async def read() -> dict | None:
        from meshpipeline.application.engineer_followup import _own_db
        from meshpipeline.persistence.repositories.geometry_interpretation_repository import (
            GeometryInterpretationRepository,
        )
        from meshpipeline.persistence.repositories.session_repository import SessionRepository

        async with _own_db() as db:
            row = await SessionRepository().get_internal(db, uuid.UUID(str(session_id)))
            iid = getattr(row, "geometry_interpretation_id", None) if row is not None else None
            if row is None or not iid:
                return None
            org = getattr(row, "organization_id", None)
            got = await GeometryInterpretationRepository().get_for_owner(
                db, iid, str(row.owner_id), organization_id=str(org) if org else "")
            if got is None:
                return None
            return {"unit": getattr(got.unit, "value", str(got.unit)), "scale_to_metres": float(got.scale_to_metres),
                    "basis": getattr(got.basis, "value", str(got.basis))}
    try:
        return _in_own_loop(read)
    except Exception:  # noqa: BLE001 - the check's unit stands
        logger.info("engineer part: the session's unit was not read - the check's stands - session=%s", session_id,
                    exc_info=True)
        return None


async def _change_unit(session_id: str, unit: Any) -> dict[str, Any]:
    """Record `unit` as the user's for the session's file: the intake authority's own unit change
    (agents/intake/message.engineer_unit_change - the session's row lock, application/unit_change.change_unit, a run
    proposed in the old unit withdrawn), on a database engine of this loop's own. What happened, for Opus to say."""
    from meshpipeline.agents.intake.message import engineer_unit_change
    from meshpipeline.application.engineer_followup import _own_db
    from meshpipeline.persistence.repositories.session_repository import SessionRepository

    got = await engineer_unit_change(uuid.UUID(str(session_id)), unit, session_repo=SessionRepository(),
                                     db_factory=_own_db)
    if "refused" in got:
        return got
    change = got.get("change")
    if change is None:
        return {"changed": False, "unit": unit.value,
                "says": f"the file was read in {unit.value} already; it is now recorded as the user's unit"}
    out: dict[str, Any] = {"changed": True, "from": change.old_unit, "to": change.new_unit, "says": change.facts()}
    if change.longest_new_m:
        out["longest_now_mm"] = round(change.longest_new_m * 1000.0, 4)
    if change.approval_withdrawn:
        out["proposed_run_withdrawn"] = True
    if change.file_unit_overridden:
        # (application R12: the file's own unit was replaced on Opus's reading of the user's words - Opus says so)
        out["file_stated"] = change.file_unit_overridden
        out["says"] += (f" The file itself states {change.file_unit_overridden}; it is now read in {change.new_unit} "
                        "as the user said.")
    return out


def unit_changer(here: Path, session_id: str, source: dict | None, purpose: str, *,
                 owner_id: str = "", flow: dict | None = None) -> Callable[[str], dict[str, Any]]:
    """What the engineer's set_unit calls: the unit recorded as the user's (_change_unit), then the part as it stands in
    the new unit (chat_part: it is read again in the background) - the result says what changed and carries the new
    route as "route" and where the reading stands as "part_reading". Never raises."""
    def change(unit: str) -> dict[str, Any]:
        from meshpipeline.contracts.geometry_units import LengthUnit
        try:
            want = LengthUnit(str(unit or "").strip())
        except ValueError:
            return {"refused": f"'{unit}' is not a unit the file can be read in (mm, cm, m or in)"}
        try:
            got = _in_own_loop(lambda: _change_unit(session_id, want))
        except Exception as exc:  # noqa: BLE001 - nothing changed; said
            logger.warning("engineer part: the unit was not changed - session=%s", session_id, exc_info=True)
            return {"refused": f"the unit could not be recorded just now ({type(exc).__name__}): nothing changed"}
        if got.get("changed"):
            shutil.rmtree(Path(here) / "scene", ignore_errors=True)
            part = chat_part(Path(here), session_id, owner_id, source, purpose, flow=flow)
            got["route"], got["part_reading"] = part.route, part.reading
            logger.info("engineer part: the unit changed %s -> %s, the part's reading in it: %s - session=%s",
                        got.get("from"), got.get("to"), part.reading["state"], session_id)
        return got
    return change


# ------------------------------------------------------------------------------------------ read at upload
# THE MARKER beside the record (preread.json: the file's sha, the state, when it began, its beat, the unit it was read
# in) says where the one reading of an upload stands: queued -> reading -> done | failed, or waits_check (nothing could
# be read yet and the check, whose stored skin is the next best reading, has not finished).
#: a reading says it is alive this often; one silent this long (its worker went away) is started again
BEAT_S = 20.0
BEAT_LOST_S = 90.0
#: one waiting in the queue this long was lost with its broker or worker, and is queued again
QUEUED_LOST_S = 900.0
#: a reading whose worker went away this many times in a row is said to have failed: the same file ends the next worker too
LOST_MOST = 3
LOST_WHY = "the program reading the part ended without an answer, {n} times"
#: what a marker keeps for whoever starts its reading again
_ASKED_BY = ("owner_id", "source", "lost")
#: ...and what stands of the part once its basics are read, whatever becomes of the rest: that they are there, what is not
#: measured yet, the unit and the code they were read with
_BASICS = ("basics", "waiting", "scale_to_m", "reader", "read_as")
#: the reading's first step, before its own program says one (gmsh_facts.say_step)
OPENING = "opening the file"
#: how often the reading's folder is looked at for its basics and its step
LOOK_S = 0.5


#: what a reading says while it waits for the memory other readings hold (runtime/reading_child)
FOR_ROOM = "waiting for the parts read before it: this machine's memory is full"


# WHERE A PART IS READ. The chat's worker reads it, so that it never stands behind a check or a naming; a hundred conversations share
# that one process, so it sets a reader that reads in a program of its own (runtime/reading_child). Any other host reads in place.
_read: Callable[..., dict] | None = None
_end: Callable[[str], int] | None = None


def set_reader(read: Callable[..., dict] | None, end: Callable[[str], int] | None) -> None:
    global _read, _end
    _read, _end = read, end


def read_part(**asked: Any) -> dict:
    """The worker's step queued at the upload (preread), where this host reads parts."""
    return preread(**asked) if _read is None else _read(**asked)


def end_reading(session_id: str) -> int:
    """The readings of this conversation at work here ended, with every program they started: how many."""
    return 0 if _end is None else _end(str(session_id))


def _preread_keys(session_id: str) -> tuple[str, str]:
    from meshpipeline.artifact_keys import engineer_chat_key
    return engineer_chat_key(str(session_id), "preread.json"), engineer_chat_key(str(session_id), "preread.tar.gz")


def _asked_key(session_id: str) -> str:
    from meshpipeline.artifact_keys import engineer_chat_key
    return engineer_chat_key(str(session_id), "preread-asked.json")


def _sha(source: dict | None) -> str:
    try:
        from meshpipeline.contracts.geometry_source import GeometrySourceRef
        return str(GeometrySourceRef.from_payload(source).sha256) if source else ""
    except Exception:  # noqa: BLE001 - no file to tie a reading to
        return ""


def _put_json(store: Any, key: str, data: dict) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "x.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        store.upload_file(local_path=p, object_key=key, content_type="application/json")


def _get_json(store: Any, key: str) -> dict | None:
    if not store.exists(object_key=key):
        return None
    got = json.loads(store.get_bytes(object_key=key))
    return got if isinstance(got, dict) else None


def _put_marker(store: Any, session_id: str, marker: dict) -> None:
    _put_json(store, _preread_keys(session_id)[0], marker)


def _marker(store: Any, session_id: str) -> dict | None:
    return _get_json(store, _preread_keys(session_id)[0])


def _going(m: dict) -> bool:
    """Whether the marked reading is on its way: in the queue, waiting for the check, or being read by a live worker."""
    now, since = time.time(), float(m.get("since") or 0.0)
    if m.get("state") == "reading":
        return now - float(m.get("beat") or since) < BEAT_LOST_S
    return m.get("state") in ("queued", "waits_check") and now - since < QUEUED_LOST_S


def _right(m: dict, scale: float | None) -> bool:
    """Whether the marked reading is finished, in the unit in force."""
    return m.get("state") == "done" and not _other_unit(m.get("scale_to_m"), scale)


def _basics_of(m: dict, scale: float | None) -> dict[str, Any]:
    """The part's basics as marked (_BASICS), when they are read and in the unit in force; {} else."""
    if not m.get("basics") or m.get("reader") != _reader() or _other_unit(m.get("scale_to_m"), scale):
        return {}
    return {k: m[k] for k in _BASICS if k in m}


def _scale_now(session_id: str) -> float | None:
    """Metres per file unit in force now: the session's bound unit, else the check's, None while nobody has said."""
    scale = (bound_unit(session_id) or {}).get("scale_to_metres")
    return scale or ((_stored_check(session_id) or {}).get("facts") or {}).get("scale_to_m")


@functools.lru_cache(maxsize=1)
def _reader() -> str:
    """WHICH CODE READS PARTS: a digest of the packages a part is read with (engineer/, cad/). A reading made by other
    code is not taken over: its faults may be fixed since, and its face numbers may not be the ones a build sees."""
    import meshpipeline
    root, h = Path(meshpipeline.__file__).parent, hashlib.sha256()
    for f in sorted(f for sub in ("engineer", "cad") for f in (root / sub).rglob("*.py")):
        h.update(f.relative_to(root).as_posix().encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:16]


def _reused_scene(store: Any, session_id: str, owner_id: str, sha: str, scale: float | None) -> bool:
    """THE SAME FILE AGAIN (18 Dec: a re-uploaded file paid its first reading, two minutes, inside the first chat
    turn): the scene an earlier session of the SAME OWNER read from the same bytes in the same unit
    (geometry_reuse.known_scene), copied beside this record and marked done. False when there is none, when other code
    read it (_reader), or when it was a step down from the file itself (21 Dec, dev-areen: a failed reading of an
    assembly came back on every upload of it, so Opus planned on triangles a part the build opened exactly)."""
    from meshpipeline.application import geometry_reuse as GR
    from meshpipeline.engineer import part_input as PI

    earlier = GR.known_scene(owner_id, sha, scale)
    if not earlier or earlier == str(session_id):
        return False
    was = _marker(store, earlier) or {}
    if was.get("reader") != _reader() or was.get("read_as") not in PI.AS_DRAWN:
        logger.info("engineer part: the earlier reading is not used again (read as %s by %s) - session=%s from=%s",
                    was.get("read_as"), "this code" if was.get("reader") == _reader() else "other code", session_id, earlier)
        return False
    with tempfile.TemporaryDirectory() as tmp:
        tgz = Path(tmp) / "preread.tar.gz"
        try:
            store.download_file(object_key=_preread_keys(earlier)[1], destination=tgz)
        except Exception as exc:  # noqa: BLE001 - that session is gone: read afresh
            logger.info("engineer part: the earlier reading is gone (%s) - session=%s", type(exc).__name__, session_id)
            return False
        store.upload_file(local_path=tgz, object_key=_preread_keys(session_id)[1], content_type="application/gzip")
    _put_marker(store, session_id, {"sha": sha, "state": "done", "since": time.time(), "scale_to_m": scale,
                                    "reused_from": earlier, "reader": _reader(), "read_as": was["read_as"]})
    logger.info("engineer part: the reading of the same file is used again - session=%s from=%s", session_id, earlier)
    return True


def queue_preread(session_id: str, owner_id: str, source: dict | None, scale: float | None = None) -> bool:
    """THE PART READ FROM THE UPLOAD ON (Areen, 18 Dec: "when u upload the file should automatically be in the process
    of getting read"): called the moment the upload lands, beside the check, and again when the check ends - this
    owner's earlier reading of the same file taken over, else the reading queued on the worker. One that is done in
    the unit in force, or on its way, is left alone. `scale`: metres per file unit, when the caller knows it. False
    when nobody will read the part. Never raises."""
    sha = _sha(source)
    if not sha:
        return False
    try:
        from meshpipeline.contracts.geometry_check import enqueue_engineer_preread
        from meshpipeline.contracts.object_storage import get_object_store

        store = get_object_store()
        scale = scale or _scale_now(session_id)
        m = _marker(store, session_id) or {}
        m = m if m.get("sha") == sha else {}
        if _right(m, scale):
            return True
        if m.get("state") == "reading" and _going(m):
            return True                    # (its end reads the unit in force again)
        if _reused_scene(store, session_id, owner_id, sha, scale):
            _wake(store, session_id, sha, "done")
            return True
        if m.get("state") == "queued" and _going(m):
            return True
        if m.get("stopped"):
            from meshpipeline.application.reading_stop import clear
            clear(session_id)              # (the user stopped it, and now asks about the part again)
        lost = int(m.get("lost") or 0) + 1 if m.get("state") == "reading" else int(m.get("lost") or 0) if m.get("state") == "queued" else 0
        if lost:
            logger.warning("engineer part: the worker reading the part went away (%d of %d) - session=%s", lost, LOST_MOST, session_id)
        if lost >= LOST_MOST:
            _put_marker(store, session_id, {**_basics_of(m, scale), "sha": sha, "state": "failed",
                                            "since": float(m.get("since") or time.time()), "why": LOST_WHY.format(n=lost)})
            _wake(store, session_id, sha, "failed")
            return True
        _put_marker(store, session_id, {**_basics_of(m, scale), "sha": sha, "state": "queued", "since": time.time(),
                                        "owner_id": str(owner_id or ""), "source": source, "lost": lost})
        if enqueue_engineer_preread(session_id=str(session_id), owner_id=str(owner_id or ""), source=source,
                                    sha=sha):
            return True
        _put_marker(store, session_id, {"sha": sha, "state": "off", "since": time.time()})
    except Exception:  # noqa: BLE001 - the first talk turn asks again
        logger.warning("engineer part: the part's reading was not queued - session=%s", session_id, exc_info=True)
    return False


def read_again_if_lost(session_id: str, m: dict) -> dict:
    """NOTHING IS "BEING READ" WITH NOBODY READING IT: the marker of a reading as it stands, after one whose worker went away
    was started again. The page asks this every few seconds; before, only the next message in the chat did, and until then
    the part was "being read" for ever. Never raises."""
    if m.get("state") not in ("queued", "reading", "waits_check") or _going(m) or not m.get("source"):
        return m
    if m["state"] == "waits_check" and _check_running(session_id):
        return m
    from meshpipeline.contracts.object_storage import get_object_store
    if not queue_preread(session_id, str(m.get("owner_id") or ""), m["source"]):
        return m
    try:
        return _marker(get_object_store(), session_id) or m
    except Exception:  # noqa: BLE001 - the page asks again
        logger.info("engineer part: the reading begun again was not looked up - session=%s", session_id, exc_info=True)
        return m


def lost(session_id: str, owner_id: str | None = "", source: dict | None = None, *, here: bool = False) -> None:
    """THE PROGRAM, OR THE MACHINE, READING THE PART WENT AWAY: its mark gives no sign of life from now on, and the part is read again
    (queue_preread, which counts how often in a row). `here`: it ran on this worker, so one marked as still in the queue is this
    one, which ended before it marked anything. Never raises."""
    try:
        from meshpipeline.contracts.object_storage import get_object_store
        store = get_object_store()
        m = _marker(store, session_id) or {}
        if m.get("state") in (("reading", "queued") if here else ("reading",)) and m.get("sha") == _sha(source):
            _put_marker(store, session_id, {**m, "state": "reading", "beat": 1.0})      # (0 is "never marked")
            queue_preread(session_id, str(owner_id or ""), source)
    except Exception:  # noqa: BLE001 - a mark with no beat is taken as lost, and read again when it is next asked for
        logger.warning("engineer part: a lost reading was not asked for again - session=%s", session_id, exc_info=True)


def waits_for_room(session_id: str, sha: str) -> None:
    """The reading is alive and waits for memory (FOR_ROOM). Never raises."""
    try:
        from meshpipeline.contracts.object_storage import get_object_store
        store = get_object_store()
        m = _marker(store, session_id) or {}
        if m.get("state") == "reading" and m.get("sha") == sha:
            now = time.time()
            _put_marker(store, session_id, {**m, "step": FOR_ROOM, "beat": now,
                                            "step_at": m.get("step_at", now) if m.get("step") == FOR_ROOM else now})
    except Exception:  # noqa: BLE001 - said again at the next look
        logger.info("engineer part: a reading that waits for room was not marked - session=%s", session_id, exc_info=True)


def preread(*, session_id: str, owner_id: str = "", source: dict | None = None, sha: str = "", folder: str = "") -> dict:
    """THE WORKER'S STEP queued at the upload: the part read (talk_part) in the unit in force, again if that changed
    while it was read, and its scene kept beside the record, marked done - or failed, said to whoever asked meanwhile.
    THE BASICS FIRST (Areen, 23 Dec: the card must not wait for what takes long on a big part): what the CAD itself says is
    kept and marked as soon as it is read, with what is not measured yet, and stays whatever becomes of the rest. A chat that
    was answered without them goes on by itself then, and once more at the end (_wake). `folder`: where it is read; what an earlier
    go at the same reading left there, whose program had to end, is not measured again. Never raises."""
    import meshpipeline.settings.runtime as rtcfg
    from meshpipeline.contracts.object_storage import get_object_store

    sha = sha or _sha(source)
    started, end = time.time(), {"state": "failed", "why": "the reading stopped"}
    waited = 0.0
    loaded: dict[str, Any] = {}
    kept: dict[str, Any] = {"owner_id": owner_id, "source": source}
    over, one = threading.Event(), threading.Lock()
    beat: threading.Thread | None = None
    try:
        store = get_object_store()
        was = _marker(store, session_id) or {}
        if was.get("sha") == sha and _right(was, _scale_now(session_id)):
            return {"state": "done"}       # (an earlier upload's reading was taken over while this waited)
        if was.get("state") == "queued":
            waited = round(started - float(was.get("since") or started), 1)
        elif was.get("state") == "reading" and was.get("sha") == sha and folder and any(Path(folder).iterdir()):
            started = float(was.get("since") or started)       # (it goes on)
        if was.get("sha") == sha:
            kept.update({k: was[k] for k in _ASKED_BY if k in was}, **_basics_of(was, _scale_now(session_id)))

        def mark(**more: Any) -> None:
            with one:
                kept.update(more)
                _put_marker(store, session_id, {**kept, "sha": sha, "state": "reading", "since": started,
                                                "beat": time.time()})

        def say_alive() -> None:
            while not over.wait(BEAT_S):
                with contextlib.suppress(Exception):       # (said again at the next beat)
                    mark()

        def basics(folder: Path, read: dict) -> None:
            waiting = list(read.get("waiting") or [])
            if kept.get("basics") and set(kept.get("waiting") or ()) <= set(waiting):
                return                          # (read before this program began: whoever waits for them has them)
            _keep_scene(store, session_id, folder)
            mark(basics=True, waiting=waiting, scale_to_m=read.get("scale_to_m"), reader=_reader(),
                 read_as=read.get("read_as"))
            logger.info("engineer part: the part's basics are read after %.1fs - session=%s", time.time() - started, session_id)
            _wake(store, session_id, sha, "basics")
        mark(step=OPENING, step_at=started)
        beat = threading.Thread(target=say_alive, name="engineer-preread-beat", daemon=True)
        beat.start()
        with contextlib.ExitStack() as own:
            if not folder:
                root = Path(rtcfg.JOBS_DIR) / str(session_id)
                root.mkdir(parents=True, exist_ok=True)
                folder = own.enter_context(tempfile.TemporaryDirectory(prefix="engineer-preread-", dir=root, ignore_cleanup_errors=True))
            end, loaded = _read_and_keep(store, session_id, owner_id, source, Path(folder), basics=basics,
                                         step=lambda words: mark(step=words, step_at=time.time()))
    except Exception as exc:  # noqa: BLE001 - said to the chat as a part that could not be read
        logger.warning("engineer part: the part was not read at upload - session=%s", session_id, exc_info=True)
        end = {"state": "failed", "why": type(exc).__name__}
    finally:
        over.set()
        if beat is not None:
            beat.join(timeout=30)
    try:
        store = get_object_store()
        for k in ("step", "step_at"):
            kept.pop(k, None)
        _put_marker(store, session_id, {**(kept if end["state"] == "waits_check" else _basics_of(kept, _scale_now(session_id))),
                                        "sha": sha, "since": started, "queued_s": waited,
                                        "seconds": round(time.time() - started, 1), **end})
        if end["state"] == "done":
            from meshpipeline.application.geometry_reuse import remember_scene
            remember_scene(owner_id, sha, str(session_id), {"loaded": loaded})
        if end["state"] == "waits_check":
            if not _check_running(session_id):      # (it ended while this was being marked: its skin is there now)
                queue_preread(session_id, owner_id, source)
        else:
            _wake(store, session_id, sha, end["state"])
    except Exception:  # noqa: BLE001 - a mark with no beat is taken as lost and the part read again
        logger.warning("engineer part: the reading's end was not marked - session=%s", session_id, exc_info=True)
    logger.info("engineer part: read at upload %s in %.1fs - session=%s", end["state"], time.time() - started, session_id)
    return {"state": end["state"]}


def _read_and_keep(store: Any, session_id: str, owner_id: str, source: dict | None, here: Path, *,
                   basics: Callable[[Path, dict], None], step: Callable[[str], None]) -> tuple[dict, dict]:
    """(how the reading ended, what it read): the part read in the folder `here` and its scene put beside the record.
    `basics`: given the folder of its basics and what was read, once, as soon as they lie there; `step`: what it is doing now,
    whenever that changes."""
    from meshpipeline.engineer import part_input as PI
    from meshpipeline.engineer.gmsh_facts import BASICS, READ_BEFORE

    scene = here / "scene"
    if (scene / BASICS).exists():          # (an earlier go had read these: they are not measured again)
        shutil.rmtree(here / READ_BEFORE, ignore_errors=True)
        (scene / BASICS).rename(here / READ_BEFORE)
    for _ in range(3):
        with _looked_at(scene, session_id, basics, step):
            talk_part(here, str(session_id), source, "fea", fresh=True, owner_id=owner_id)
        loaded = _loaded(scene / "scene.json")
        if not _other_unit(loaded.get("scale_to_m"), _scale_now(session_id)):
            break                      # (else the check, or the user, gave another unit meanwhile)
    if loaded.get("read_as") == "facts":
        # (no reading worked: the check's own skin may yet, once it is there)
        return ({"state": "waits_check"} if _check_running(session_id)
                else {"state": "failed", "why": str(loaded.get("why") or "")}), loaded
    if not (scene / "scene.json").exists():
        return {"state": "failed", "why": "nothing was read"}, loaded
    _keep_scene(store, session_id, scene)
    waiting = [str(w) for w in loaded.get("waiting") or []]
    as_read = {"scale_to_m": loaded.get("scale_to_m"), "reader": _reader(), "read_as": loaded.get("read_as") or PI.CAD,
               "basics": True, "waiting": waiting}
    if waiting:
        # (the program that measured the rest ended: the basics are the part, and the build measures what it needs)
        return {"state": "failed", "why": f"{PI.listed(waiting)} could not be measured", **as_read}, loaded
    return {"state": "done", **as_read}, loaded


def _keep_scene(store: Any, session_id: str, scene: Path) -> None:
    """A read scene (its .json and .npz) put beside the record."""
    with tempfile.TemporaryDirectory() as tmp:
        tgz = Path(tmp) / "preread.tar.gz"
        with tarfile.open(tgz, "w:gz") as tar:
            for p in sorted(scene.iterdir()):
                if p.is_file() and p.suffix in (".json", ".npz"):
                    tar.add(p, arcname=f"scene/{p.name}")
        store.upload_file(local_path=tgz, object_key=_preread_keys(session_id)[1], content_type="application/gzip")


@contextlib.contextmanager
def _looked_at(scene: Path, session_id: str, basics: Callable[[Path, dict], None], step: Callable[[str], None]) -> Iterator[None]:
    """While a scene is read by a program of its own: its step told as it changes, and its basics given as soon as they are there
    (and again when more of them is: a triangle file's faces after its size), in the unit in force (gmsh_facts.BASICS, STEP)."""
    from meshpipeline.engineer.gmsh_facts import BASICS, STEP
    over, given, said = threading.Event(), 0, ""

    def look() -> None:
        nonlocal given, said
        ended = False
        while not ended:
            ended = over.wait(LOOK_S)
            try:
                there = scene / BASICS / "scene.json"
                at = there.stat().st_mtime_ns if there.exists() and not ended else 0
                if at and at != given and (read := _loaded(there)):
                    given = at
                    if not _other_unit(read.get("scale_to_m"), _scale_now(session_id)):
                        basics(scene / BASICS, read)
                now = (scene / STEP).read_text(encoding="utf-8") if (scene / STEP).exists() else ""
                if now != said and not ended:
                    said = now
                    step(now)
            except Exception:  # noqa: BLE001 - the whole reading follows
                logger.warning("engineer part: the part's basics were not kept - session=%s", session_id, exc_info=True)
    watch = threading.Thread(target=look, name="engineer-preread-basics", daemon=True)
    watch.start()
    try:
        yield
    finally:
        over.set()
        watch.join(timeout=60)


def _check_running(session_id: str) -> bool:
    try:
        from meshpipeline.application.geometry_check import scout_still_running
        return scout_still_running(str(session_id))
    except Exception:  # noqa: BLE001 - not known: nothing to wait for
        return False


def _wake(store: Any, session_id: str, sha: str, state: str) -> None:
    """THE CHAT GOES ON BY ITSELF as the part's reading moves on ("basics", "done", "failed"): Opus is given the part when a
    message was answered without it, and what was measured since when a card waits (engineer_chat.wake_reading, which starts at
    most one turn). Never raises."""
    try:
        asked = _get_json(store, _asked_key(session_id)) or {}
        if asked.get("sha") == sha and not asked.get("woken") and state != "basics":
            _put_json(store, _asked_key(session_id), {**asked, "woken": time.time()})
        from meshpipeline.application.engineer_chat import wake_reading
        wake_reading(session_id, state)
    except Exception:  # noqa: BLE001 - the next message finds the part read
        logger.warning("engineer part: the chat was not woken for the part - session=%s", session_id, exc_info=True)


def take_reading(here: Path, session_id: str, owner_id: str, source: dict | None, scale: float | None = None) -> dict:
    """WHERE THE PART'S READING STANDS, for a chat turn: {"state": "done"} with its scene put into `here`/scene,
    "running" (begun now when nobody had), "failed" with "why", or "here" when nobody else can read it. Running or failed with
    its basics read: "basics" True and "waiting", what is not measured, with the scene of its basics put there. Looks and
    goes on: it never waits. Never raises."""
    sha = _sha(source)
    if not sha:
        return {"state": "here"}
    try:
        from meshpipeline.contracts.object_storage import get_object_store

        store = get_object_store()

        def mine() -> dict:
            got = _marker(store, session_id) or {}
            return got if got.get("sha") == sha else {}
        m = mine()
        if not (m.get("state") == "failed" or _going(m) or _right(m, scale)):
            if not queue_preread(session_id, owner_id, source, scale):
                return {"state": "here"}
            m = mine()
        if not _right(m, scale) and m.get("state") != "failed":
            # (marked before the last look: a reading that ends from here on wakes the chat - _wake_if_asked)
            _put_json(store, _asked_key(session_id), {"sha": sha, "at": time.time()})
            m = mine()
        if m.get("state") == "failed" or not _right(m, scale):
            stands = {"state": "failed", "why": str(m.get("why") or "")} if m.get("state") == "failed" else {"state": "running"}
            if not _basics_of(m, scale) or not _fetch_scene(store, session_id, Path(here)):
                return stands
            waiting = list(_loaded(Path(here) / "scene" / "scene.json").get("waiting") or [])
            # (nothing waiting: the rest landed between the two looks)
            return {**stands, "basics": True, "waiting": waiting} if waiting else {"state": "done"}
        if _fetch_scene(store, session_id, Path(here)):
            # (how long it took a worker, after how long in its queue, or whose reading was used again: the timings say)
            return {"state": "done", **{k: m[k] for k in ("seconds", "queued_s", "reused_from") if k in m}}
        _put_marker(store, session_id, {"sha": sha, "state": "lost", "since": time.time()})
        _put_json(store, _asked_key(session_id), {"sha": sha, "at": time.time()})
        return {"state": "running" if queue_preread(session_id, owner_id, source, scale) else "here"}
    except Exception:  # noqa: BLE001 - the store is out: this turn reads what it can
        logger.warning("engineer part: the part's reading was not looked up - session=%s", session_id, exc_info=True)
        return {"state": "here"}


def take_done(here: Path, session_id: str, source: dict | None, scale: float | None = None) -> bool:
    """The finished reading of this upload, in the unit in force, put into `here`/scene - False when there is none."""
    sha = _sha(source)
    if not sha:
        return False
    try:
        from meshpipeline.contracts.object_storage import get_object_store

        store = get_object_store()
        m = _marker(store, session_id) or {}
        return m.get("sha") == sha and _right(m, scale) and _fetch_scene(store, session_id, Path(here))
    except Exception:  # noqa: BLE001 - the part is read instead
        logger.info("engineer part: no finished reading was looked up - session=%s", session_id, exc_info=True)
        return False


# ------------------------------------------------------------------------------- where the reading stands
# WHAT OPUS SAYS WHILE THE PART IS STILL BEING READ: what is measured on this part - the step, since when, what the file holds. No time
# that is left: one made from the file's size, or from how long other parts took, was wrong by minutes (23 Dec: "roughly 3 minutes",
# and the card was up 70 s later). No guess is better than a wrong one.
#: the reading's step in plain words, where it does not say its own
STATE_WORDS = {"queued": "waiting for a free worker", "reading": "reading the part's bodies and faces",
               "waits_check": "waiting on the geometry check"}


def _step_words(state: str, progress: dict | None, step: str = "") -> str:
    """Where the reading is, in plain words: its own step when it says one, else its state, and the geometry check's step when it
    waits on it."""
    from meshpipeline.application import geometry_progress as GP
    if state == "reading" and step:
        return step
    said = STATE_WORDS.get(state, "starting")
    cur = ((progress or {}).get("scout") or {}).get("current")
    if state == "waits_check" and cur in GP.SCOUT_STEPS:
        said += f" ({GP._words(cur, False)[0].rstrip('…').lower()})"
    return said


def _holds(session_id: str, source: dict | None) -> list[str]:
    """What the file holds, as far as anything has measured it (its bytes, and the check's clean check), in plain words."""
    from meshpipeline.application.geometry_check import checked_size_bytes
    stored = _stored_check(session_id) or {}
    facts = dict(stored.get("facts") or {})
    validity: dict = facts["validity"] if isinstance(facts.get("validity"), dict) else {}
    n: dict = validity["measured"] if isinstance(validity.get("measured"), dict) else {}
    size = (source or {}).get("size_bytes") or checked_size_bytes(stored)
    said = ((facts.get("solids"), "body", "bodies", ""), (n.get("faces"), "face", "faces", ""),
            (n.get("open_edges"), "open edge", "open edges", " (its surface is not closed: it is sewn before it can be read)"),
            (n.get("faces_outside_shells"), "face", "faces", " joined to no shell"))
    return [f"{int(k)} {one if k == 1 else many}{more}" for k, one, many, more in said if isinstance(k, int | float) and k > 0] + \
        ([f"{float(size) / 1e6:.1f} MB"] if size else [])


def reading_stands(session_id: str, source: dict | None = None, *, now: float | None = None) -> dict[str, Any]:
    """WHERE THE PART'S READING STANDS, for Opus to say while the part is read: {"state": queued | reading | waits_check | done | failed |
    none, "step": in plain words, "elapsed_s": since it began, "step_s": since that step began, "holds": what the file holds}. Never
    raises."""
    at = time.time() if now is None else float(now)
    out: dict[str, Any] = {"state": "none", "step": "", "elapsed_s": None, "step_s": None, "holds": []}
    try:
        from meshpipeline.application.geometry_progress import read_progress
        from meshpipeline.contracts.object_storage import get_object_store

        sha, m = _sha(source), _marker(get_object_store(), session_id) or {}
        if sha and m.get("sha") and m.get("sha") != sha:
            m = {}
        out["state"] = state = str(m.get("state") or "none")
        if m.get("since"):
            out["elapsed_s"] = round(max(0.0, at - float(m["since"])), 1)
        if state in ("done", "failed"):
            return out
        out["step"] = _step_words(state, read_progress(str(session_id)), str(m.get("step") or ""))
        if state == "reading" and m.get("step_at"):
            out["step_s"] = round(max(0.0, at - float(m["step_at"])), 1)
        out["holds"] = _holds(session_id, source)
    except Exception:  # noqa: BLE001 - what is known so far
        logger.info("engineer part: where the reading stands was not looked up - session=%s", session_id, exc_info=True)
    return out


def _fetch_scene(store: Any, session_id: str, here: Path) -> bool:
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tgz = Path(tmp) / "preread.tar.gz"
            store.download_file(object_key=_preread_keys(session_id)[1], destination=tgz)
            with tarfile.open(tgz, "r:gz") as tar:
                members = [mem for mem in tar.getmembers() if mem.isfile() and _SCENE_MEMBER.match(mem.name)]
                (here / "scene").mkdir(parents=True, exist_ok=True)
                for mem in members:
                    data = tar.extractfile(mem)
                    if data is not None:
                        (here / mem.name).write_bytes(data.read())
        return (here / "scene" / "scene.json").exists()
    except Exception:  # noqa: BLE001 - read again
        logger.warning("engineer part: the kept reading was not taken - session=%s", session_id, exc_info=True)
        shutil.rmtree(here / "scene", ignore_errors=True)
        return False


def _upload(session_id: str, source: dict | None) -> str:
    if not source:
        return ""
    try:
        from meshpipeline.application.geometry_materializer import session_upload_path
        from meshpipeline.contracts.geometry_source import GeometrySourceRef
        return str(session_upload_path(session_id, GeometrySourceRef.from_payload(source)) or "")
    except Exception:  # noqa: BLE001 - no file: the check's own reading stands in
        logger.warning("engineer part: the upload was not fetched - session=%s", session_id, exc_info=True)
        return ""


def _stored_check(session_id: str) -> dict | None:
    try:
        from meshpipeline.application.geometry_check import read_check
        got = read_check(str(session_id))
        return got if isinstance(got, dict) else None
    except Exception:  # noqa: BLE001 - no check facts: the part's own reading stands
        logger.info("engineer part: the check was not read - session=%s", session_id, exc_info=True)
        return None


def _understanding(session_id: str) -> dict | None:
    try:
        from meshpipeline.application import part_seen
        return part_seen.load(str(session_id))
    except Exception:  # noqa: BLE001
        return None


def _check_skin(stored: dict | None, folder: Path) -> Path | None:
    """The check's stored skin of the part (skin.json, metres: render/skin_mesh.skin_payload) as a binary STL in
    `folder`, or None when the check stored none."""
    key = str((stored or {}).get("skin_key") or "")
    if not key:
        return None
    from meshpipeline.cad.stl_io import write_stl_binary
    from meshpipeline.contracts.object_storage import get_object_store

    payload = json.loads(get_object_store().get_bytes(object_key=key))
    tris = []
    for patch in payload.get("patches") or []:
        pts = np.frombuffer(base64.b64decode(patch["points_b64"]), dtype=np.float32).reshape(-1, 3).astype(float)
        polys = np.frombuffer(base64.b64decode(patch["polys_b64"]), dtype=np.uint32).reshape(-1, 4)
        if len(polys) and np.all(polys[:, 0] == 3):
            tris.append(pts[polys[:, 1:].astype(np.int64)])
    if not tris:
        return None
    out = Path(folder) / "check_skin.stl"
    write_stl_binary(out, np.concatenate(tris))
    return out


__all__ = ["LOOKING", "TalkPart", "bound_unit", "chat_part", "end_reading", "lost", "preread", "queue_preread", "read_again_if_lost",
           "read_part", "reading_stands", "set_reader", "take_done", "take_reading", "talk_part", "unit_changer", "waits_for_room"]
