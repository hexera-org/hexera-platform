# Responsibility: Serve the geometry a request needs synchronously to the Rust backend (rust/DECISIONS.md
#                 ADR-012): the worker image's own functions, one versioned endpoint each, JSON in and out.
# Boundaries: transport only. It authenticates the caller with a shared token (GEOMETRY_SERVICE_TOKEN), decodes the
#             arguments, calls the application function the Python API route calls, and returns its value as JSON;
#             it reads no tenant data the caller did not name and decides nothing about ownership (the backend has
#             checked the session belongs to the caller before it asks).
# Collaborates with: rust/app/src/geometry.rs (the client); application/face_pick.py, application/wall_map.py.
#
# Run: python -m meshpipeline.runtime.geometry_service   (binds GEOMETRY_SERVICE_HOST:GEOMETRY_SERVICE_PORT,
#      default 127.0.0.1:8090; refuses to start without GEOMETRY_SERVICE_TOKEN).
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os

logger = logging.getLogger(__name__)

#: The contract version every path carries: a change to any function's arguments or answer is a new version.
VERSION = "v1"


def _face_at(args: dict):
    from meshpipeline.application import face_pick
    return face_pick.face_at(str(args["session_id"]), args["point_m"], args.get("normal"))


def _face_among(args: dict):
    from meshpipeline.application import face_pick
    return face_pick.face_among(str(args["session_id"]), args["point_m"], args.get("names") or [])


def _wall_map(args: dict):
    from meshpipeline.application import wall_map
    return wall_map.payload(str(args["session_id"]))


async def _plan_sizes(args: dict):
    """`plan_sizes.next_payload(session_id, session)` as the route calls it, with the session read by id: the backend
    has checked it is the caller's (`_owned_session`) before it asks."""
    import uuid

    from meshpipeline.application import plan_sizes
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    from meshpipeline.persistence.session import get_db
    sid = str(args["session_id"])
    async with get_db() as db:
        session = await SessionRepository().get_internal(db, uuid.UUID(sid))
    return await plan_sizes.next_payload(sid, session)


#: job -> its mid-faces, read once per delivered run, as api/v1/simulation.py keeps them (the viewer payload is large)
_MIDS_SEEN: dict = {}


async def _mid_faces(job_id: str) -> dict:
    """`api/v1/simulation._mid_faces`: a delivered shell's mid-faces as its place index holds them, or {}."""
    from meshpipeline.application import mesh_lookup, run_context
    if job_id in _MIDS_SEEN:
        return _MIDS_SEEN[job_id]
    try:
        _job, viewer = await run_context._read(job_id)
    except Exception:  # noqa: BLE001 - no index: the click is resolved as any other
        return {}
    index = mesh_lookup.index_of(viewer) or {}
    mids = index.get("mid_faces")
    got = dict(mids) if isinstance(mids, dict) else {}
    if len(_MIDS_SEEN) >= 64:
        _MIDS_SEEN.pop(next(iter(_MIDS_SEEN)))
    _MIDS_SEEN[job_id] = got
    return got


async def _finished_face(args: dict):
    """`api/v1/simulation.finished_face_at` after the backend has checked the run is the caller's and found its part's
    session: a click on a drawn mid-surface is that mid-face (face_among), else the face under it (face_at); the
    plain words beside the chip's label. None when the part kept no face map."""
    import re

    from meshpipeline.application import face_pick
    from meshpipeline.cad.face_map import plain_label
    sid, job_id, point, normal = str(args["session_id"]), str(args["job_id"]), args["point_m"], args.get("normal")
    got = None
    patch = str(args.get("patch") or "")
    if re.compile(r"^Mid_\d+$").match(patch):
        mids = await _mid_faces(job_id)
        if (mids.get(patch) or {}).get("faces"):
            got = await asyncio.to_thread(face_pick.face_among, sid, point, mids[patch]["faces"])
            if got is not None and got.get("id"):
                got = {**got, "patch": patch}
    if got is None or not got.get("id"):
        got = await asyncio.to_thread(face_pick.face_at, sid, point, normal)
    if got is None:
        return None
    if got.get("label"):
        got = {**got, "plain": plain_label(str(got["label"]))}
    return got


async def _model_panel(args: dict):
    """`api/v1/geometry.get_check_model` after the backend checked the session is the caller's: the "Your model" panel
    (`model_spec.view`), without the word reader's verdicts on the AI mesh engineer's FEA solid (`_panel_for`)."""
    import uuid

    from meshpipeline.application import engineer_chat as EC
    from meshpipeline.application import model_spec as SPEC
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    from meshpipeline.persistence.session import get_db
    async with get_db() as db:
        session = await SessionRepository().get_internal(db, uuid.UUID(str(args["session_id"])))
    got = await asyncio.to_thread(SPEC.view, session)
    if isinstance(got, dict) and await asyncio.to_thread(EC.solid_path, session):
        return SPEC.without_verdicts(got)
    return got


async def _stage_check(args: dict):
    """`api/v1/geometry.get_check`, the stage's main read, for the caller the backend resolved and found owns the
    session: the route's own body, called with its arguments (one definition of the check as served)."""
    import uuid

    from meshpipeline.api.v1.geometry import get_check
    return await get_check(uuid.UUID(str(args["session_id"])), str(args["owner_id"]), str(args["organization_id"]))


async def _standard_reading(args: dict):
    """`meshing_standard_service.save`'s reading of the words, for a save the backend checked: the reading kept with
    the stored row when it answers these same words (`MS.kept_reading`), else the builder model's, read now
    (`MS.read_at_save`: None when it gave no usable answer in time). `row_text`/`row_reading`: the stored row's,
    None without one."""
    from meshpipeline.engines import meshing_standard as MS
    t, row_text, row_reading = str(args["text"]), args.get("row_text"), args.get("row_reading")
    same = row_text is not None and row_text == t and MS.kept_reading({"text": t, "reading": row_reading}) is not None
    kept = dict(row_reading) if same and row_reading else None
    return kept if kept is not None else (await MS.read_at_save(t, user_id=str(args.get("user_id") or "")) if t else None)


def _standard_lines(args: dict):
    """The settings page's lines for a read standard (`meshing_standard_service.view_of`: `MS.understood`)."""
    from meshpipeline.engines import meshing_standard as MS
    return MS.understood(str(args["text"]), args.get("reading"))


#: The functions served, by name: each takes the decoded arguments and returns a JSON-able value (None included).
#: An async one is awaited; a plain one runs in a thread, as the API route runs it.
FUNCTIONS = {"face_at": _face_at, "face_among": _face_among, "wall_map": _wall_map, "plan_sizes": _plan_sizes,
             "finished_face": _finished_face, "model_panel": _model_panel,
             "stage_check": _stage_check, "standard_reading": _standard_reading, "standard_lines": _standard_lines}


def _token() -> str:
    from meshpipeline.settings.geometry_check import GEOMETRY_SERVICE_TOKEN
    return GEOMETRY_SERVICE_TOKEN


async def app(scope, receive, send) -> None:
    """A bare ASGI app: POST /v1/<function> with a JSON object body. 200 {"result": value}; 401 without the token;
    404 for an unknown function; 400 for a body that is not a JSON object; 500 {"error": {"type", "message"}} when
    the function raised (the backend answers that as the route's blameless 500)."""
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
    if scope["type"] != "http":
        return

    async def answer(status: int, body: dict) -> None:
        raw = json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())]})
        await send({"type": "http.response.body", "body": raw})

    chunks = []
    while True:
        message = await receive()
        chunks.append(message.get("body", b""))
        if not message.get("more_body"):
            break
    headers = dict(scope.get("headers") or [])
    given = headers.get(b"x-geometry-token", b"")
    expected = _token().encode()
    if not expected or not hmac.compare_digest(given, expected):
        await answer(401, {"error": {"type": "Unauthorized", "message": "missing or wrong X-Geometry-Token"}})
        return
    path = scope.get("path", "")
    prefix = f"/{VERSION}/"
    name = path[len(prefix):] if scope.get("method") == "POST" and path.startswith(prefix) else ""
    fn = FUNCTIONS.get(name)
    if fn is None:
        await answer(404, {"error": {"type": "NotFound", "message": f"no function {path!r}"}})
        return
    try:
        args = json.loads(b"".join(chunks) or b"null")
    except ValueError:
        args = None
    if not isinstance(args, dict):
        await answer(400, {"error": {"type": "BadRequest", "message": "the body must be a JSON object"}})
        return
    try:
        result = await fn(args) if asyncio.iscoroutinefunction(fn) else await asyncio.to_thread(fn, args)
    except Exception as exc:  # noqa: BLE001 - the caller answers it as its route's blameless 500
        logger.exception("geometry service: %s raised", name)
        await answer(500, {"error": {"type": type(exc).__name__, "message": str(exc)[:500]}})
        return
    await answer(200, {"result": result})


def main() -> None:
    if not _token():
        raise SystemExit("GEOMETRY_SERVICE_TOKEN is not set: the geometry service refuses to start without it")
    from meshpipeline.runtime.composition import install_adapters
    install_adapters()
    import uvicorn
    uvicorn.run(app, host=os.environ.get("GEOMETRY_SERVICE_HOST", "127.0.0.1"),
                port=int(os.environ.get("GEOMETRY_SERVICE_PORT", "8090")), workers=1, log_level="info")


if __name__ == "__main__":
    main()
