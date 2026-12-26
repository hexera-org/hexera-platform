# Responsibility: Serve the geometry a request needs synchronously to the Rust backend (rust/DECISIONS.md
#                 ADR-012): the worker image's own functions, one versioned endpoint each, JSON in and out.
# Boundaries: transport only. It authenticates the caller with a shared token (GEOMETRY_SERVICE_TOKEN), decodes the
#             arguments, calls the application function the Python API route calls, and returns its value as JSON;
#             it reads no tenant data the caller did not name and decides nothing about ownership (the backend has
#             checked the session belongs to the caller before it asks).
# Collaborates with: rust/app/src/geometry.rs (the client); application/face_pick.py, application/wall_map.py,
#                    api/v1/upload_direct.py (the direct upload's read-back and checks), application/geometry_check.py,
#                    application/chat_attachments.py (an attached file's read: PIL, pypdf, zipfile, email).
#
# Run: python -m meshpipeline.runtime.geometry_service   (binds GEOMETRY_SERVICE_HOST:GEOMETRY_SERVICE_PORT,
#      default 127.0.0.1:8090; refuses to start without GEOMETRY_SERVICE_TOKEN).
from __future__ import annotations

import asyncio
import hmac
import json
import logging
from pathlib import Path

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
    """`api/v1/geometry.get_check_plan_sizes`, for the caller the backend resolved and found owns the session: the route's
    own body, called with its arguments; a refusal of it is {"refused": its words} (always a 404)."""
    import uuid

    from fastapi import HTTPException

    from meshpipeline.api.v1.geometry import get_check_plan_sizes
    try:
        return await get_check_plan_sizes(uuid.UUID(str(args["session_id"])), str(args["owner_id"]),
                                          str(args["organization_id"]))
    except HTTPException as refused:
        if refused.status_code != 404:
            raise
        return {"refused": str(refused.detail)}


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


async def _view_grid(args: dict) -> str | None:
    """A build's light grid (`application/build_mesh.astored_grid`), made from its stored view and kept beside it, as
    JSON text (a stored view may hold what strict JSON cannot). Asked only for a view past the grid's size."""
    from meshpipeline.application import build_mesh as BM
    m = BM.BuildMesh(number=int(args["number"]), job_id=str(args.get("job_id") or ""),
                     study_id=str(args.get("study_id") or ""), status=BM.WITH_MESH[0])
    grid = await BM.astored_grid(m)
    return None if grid is None else json.dumps(grid)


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


async def _upload_evidence(args: dict):
    """`api/v1/upload_direct.finalize_direct_upload` step 3, for an upload the backend found to be the caller's,
    still pending, and stored at `size` bytes within the limit: the object read back into this process's own staging
    (it shares no disk with the backend), then the multipart upload's checks in the route's order - `checked_upload`
    and `named_as_read`, `sha256_of` against the size, `_declared_unit_evidence` - one large object staged at a time
    (`_large_slot`), the staging removed before the slot is handed on.

    Answers the route's refusal as {"refused": {"status", "detail", "discard"}} (`discard`: the route's words for
    the `_discard` it makes before refusing, None when it keeps the object), else {"suffix", "filename", "digest",
    "counted", "evidence": {"resolved", "unit", "detail"} or None}."""
    import shutil
    import tempfile
    from pathlib import Path

    from fastapi import HTTPException

    from meshpipeline.api.v1 import upload as _multipart
    from meshpipeline.api.v1 import upload_direct as _direct
    from meshpipeline.contracts.geometry_source import sha256_of
    from meshpipeline.contracts.intake_formats import staged_name_for
    from meshpipeline.contracts.object_storage import ObjectNotFound, get_object_store

    object_key, suffix, filename = str(args["object_key"]), str(args["suffix"]), str(args["filename"])
    size, source_id = int(args["size"]), str(args.get("source_id") or "")

    def refused(status: int, detail, discard: str | None) -> dict:
        return {"refused": {"status": status, "detail": detail, "discard": discard}}

    try:
        store = get_object_store()
    except Exception:  # noqa: BLE001 - the route's 503 for a store it cannot reach
        return refused(503, _direct._STORE_DOWN, None)
    slot = _direct._large_slot if size > _direct._LARGE_BYTES else None
    if slot is not None:
        await slot.acquire()
    try:
        staging = Path(tempfile.mkdtemp(prefix="direct-", dir=_multipart._JOBS_DIR))
        try:
            dest = staging / staged_name_for(suffix)
            try:
                await asyncio.to_thread(store.download_file, object_key=object_key, destination=dest)
            except ObjectNotFound:
                return refused(409, _direct._NOT_ARRIVED, None)
            except Exception as exc:  # noqa: BLE001 - the route's 503
                logger.error("upload_evidence: read-back failed for %s: %s", source_id, exc)
                return refused(503, _direct._STORE_DOWN, None)
            try:
                asked = suffix
                dest, suffix = await asyncio.to_thread(_multipart.checked_upload, dest, suffix)
                filename = _multipart.named_as_read(filename, asked, suffix)
            except HTTPException as exc:
                return refused(exc.status_code, exc.detail, "the uploaded object is not geometry this product reads")
            digest, counted = await asyncio.to_thread(sha256_of, dest)
            if counted != size:
                # a second PUT to the same link landed between the size check and the read
                return refused(409, "The file changed while it was being checked. Upload it again.",
                               "the uploaded object changed while it was checked")
            evidence = await asyncio.to_thread(_multipart._declared_unit_evidence, dest)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    finally:
        if slot is not None:
            slot.release()
    return {"suffix": suffix, "filename": filename, "digest": digest, "counted": counted,
            "evidence": None if evidence is None else {
                "resolved": bool(evidence.resolved),
                "unit": evidence.unit.value if evidence.unit is not None else None,
                "detail": evidence.detail}}


def _start_scout(args: dict):
    """`api/v1/upload._enqueue_geometry_check` as the upload calls it once the source is committed: whose part it is from
    the upload on, then `geometry_check.start_scout` (the pending marker, then the queued scout; never raises)."""
    from meshpipeline.api.v1 import upload as _multipart
    _multipart._enqueue_geometry_check(str(args["session_id"]), str(args["owner_id"]), source_payload=args["source"],
                                       interpretation_payload=args.get("interpretation"))


def _retry_decision(args: dict):
    """`api/v1/geometry.retry_check`'s reads and decision, for a session the backend found to be the caller's and not
    dispatched, in the route's order: the stored check (`geometry_check.read_check`), its naming's marker
    (`naming_requested`, None when it cannot be read), the worker's record (`geometry_progress.read_progress`), then
    `check_retry.retry_decision` over them with the step the body named (`asked`, None for none). {"missing": true}
    when no check was started (the route's 404), else {"step": ...} or {"refused": the 409's detail}."""
    from meshpipeline.application import geometry_check as gc
    from meshpipeline.application.check_retry import retry_decision
    from meshpipeline.application.geometry_progress import read_progress

    sid = str(args["session_id"])
    stored = gc.read_check(sid)
    if stored is None:
        return {"missing": True}
    try:
        requested = gc.naming_requested(sid)
    except Exception:  # noqa: BLE001 - as the route treats it: not asked yet
        requested = None
    return retry_decision(stored, requested, read_progress(sid), args.get("asked"))


def _retry_scout(args: dict):
    """`api/v1/geometry.retry_check`'s scout run again, for a retry the backend decided and an upload it read: the words
    handed to an earlier naming withdrawn (`geometry_check.clear_naming_request`), then `start_scout` from the retry
    (never raises past what the route's own call raises)."""
    from meshpipeline.application import geometry_check as gc

    sid = str(args["session_id"])
    gc.clear_naming_request(sid)
    gc.start_scout(sid, str(args["owner_id"]), source=args["source"], interpretation=args.get("interpretation"),
                   where="retry")


def _restart_naming(args: dict) -> bool:
    """`api/v1/geometry.retry_check`'s naming run again, for a retry the backend decided with the words it chose
    (`check_retry.naming_purpose`): `geometry_check.restart_naming`'s answer (False: the route's 409)."""
    from meshpipeline.application import geometry_check as gc

    return bool(gc.restart_naming(str(args["session_id"]), str(args["owner_id"]),
                                  purpose_text=str(args["purpose_text"]), interpretation=args.get("interpretation")))


def _run_again(args: dict) -> bool:
    """`geometry_hold.run_check_again`'s run, for the part check's bookkeeping the backend decided (a check whose worker
    went away run again by itself, `auto`; or Opus's reopen_part_check) with the upload, the unit and the words it read
    and chose (`check_retry.again_purpose`): `geometry_check.run_again`'s answer (False: it could not be queued)."""
    from meshpipeline.application import geometry_check as gc

    ran = gc.run_again(str(args["session_id"]), str(args["owner_id"]), str(args["step"]), source=args.get("source"),
                       interpretation=args.get("interpretation"), purpose_text=str(args["purpose_text"]),
                       auto=bool(args.get("auto")))
    logger.info("geometry check: the %s %s %s - session_id=%s", args["step"],
                "runs again by itself (its worker went away)" if args.get("auto") else "runs again",
                "" if ran else "could NOT be queued", args["session_id"])
    return bool(ran)


def _queue_naming(args: dict) -> bool:
    """`geometry_hold.queue_naming` for the part check's bookkeeping on Opus's part the backend decided (the route set,
    the unit known or the stage settling it), with the words it chose (`check_retry.again_purpose`) and the unit it
    read: the naming's words, the queued naming and its marker (False: nothing is configured to run it)."""
    from meshpipeline.application import geometry_hold as gh

    return bool(gh.queue_naming(str(args["session_id"]), str(args["owner_id"]), str(args["purpose_text"]),
                                args.get("interpretation")))


def _stage_of(args: dict) -> str:
    """`card_part.stage_of` for a card the backend reads on Opus's part, when the part check would be drawn again to read
    it (`stage_inputs._stage`: `geometry_check.restage`, else the preview drawn for Opus's part): the part as measured,
    for the flow that is set, {} on any failure (never raises) - as the JSON text `card_part.part_of` makes of it
    (`json.dumps(..., default=str)`), so a NaN or half of a surrogate pair in it reaches the backend as Python wrote it."""
    import json

    from meshpipeline.application import card_part

    return json.dumps(card_part.stage_of(str(args["session_id"])), default=str)


def _draw(args: dict) -> bool:
    """`plan_record.draw` after the backend kept the plan's record (`card_part.settle_record`): the part check's proposal
    drawn again with what is set (`geometry_check.restage`); False when nothing was drawn (never raises)."""
    from meshpipeline.application import plan_record

    return bool(plan_record.draw(str(args["session_id"])))


def _user_openings(args: dict) -> dict:
    """`api/v1/geometry.confirm_check`'s changes on Opus's flow part, for a confirm the backend checked and whose unit
    it recorded: `stage_inputs.user_openings` with the edits as `OpeningEdit.model_dump(exclude_none=True)` gives them
    and the form's scale (the plan's record kept, the stage drawn again). {"kept": true}, or {"not_kept": true} for
    its RuntimeError (the route's 503); anything else it raises is the route's 500."""
    from meshpipeline.engineer.ws_tools.stage_inputs import user_openings

    try:
        user_openings(str(args["session_id"]), list(args["edits"]), args.get("scale_to_m"))
    except RuntimeError:
        return {"not_kept": True}
    return {"kept": True}


def _served_proposal(args: dict) -> str:
    """`api/v1/geometry.confirm_check`'s read of what the stage showed on Opus's part, for a confirm the backend checked
    whose stored check is not named yet: `geometry_check.served_for_opus(session_id, record)["proposal"]` (the proposal
    drawn again from its facts with what Opus set; never raises, nothing stored), with `record` the stored check the
    backend read, as its JSON text. Returned as `json.dumps` text, so a NaN or half of a surrogate pair reaches the
    backend as Python holds it; a value JSON cannot hold raises (the backend leaves the confirm to Python)."""
    import json

    from meshpipeline.application.geometry_check import served_for_opus

    return json.dumps(served_for_opus(str(args["session_id"]), json.loads(args["record"])).get("proposal"))


async def _upload_check(args: dict, body: Path):
    """`api/v1/upload.upload_step_file`'s checks of the uploaded file, for a form the backend read and a session it
    opened: the bytes (the request's body, staged here under the format's staged name, as the route stages them)
    through `checked_upload` and `named_as_read`, then `sha256_of` and `_declared_unit_evidence`, in the route's order.

    Answers the route's refusal as {"refused": {"status", "detail"}} (the session stays, nothing is stored), else
    {"suffix", "filename", "digest", "counted", "evidence": {"resolved", "unit", "detail"} or None}."""
    from fastapi import HTTPException

    from meshpipeline.api.v1 import upload as _multipart
    from meshpipeline.contracts.geometry_source import sha256_of
    from meshpipeline.contracts.intake_formats import staged_name_for

    suffix, filename = str(args["suffix"]), str(args["filename"])
    dest = body.with_name(staged_name_for(suffix))
    body.replace(dest)
    try:
        asked = suffix
        dest, suffix = await asyncio.to_thread(_multipart.checked_upload, dest, suffix)
        filename = _multipart.named_as_read(filename, asked, suffix)
    except HTTPException as exc:
        return {"refused": {"status": exc.status_code, "detail": exc.detail}}
    digest, counted = await asyncio.to_thread(sha256_of, dest)
    evidence = await asyncio.to_thread(_multipart._declared_unit_evidence, dest)
    return {"suffix": suffix, "filename": filename, "digest": digest, "counted": counted,
            "evidence": None if evidence is None else {
                "resolved": bool(evidence.resolved),
                "unit": evidence.unit.value if evidence.unit is not None else None,
                "detail": evidence.detail}}


async def _attachment_read(args: dict, body: Path):
    """`api/v1/chat.chat_attachment`'s read of an attached file (`chat_attachments.read`: the bytes checked, a picture
    decoded and re-encoded with PIL, a PDF's text with pypdf, a Word file's from its archive, a saved email's with the
    email parser, a text file's), for a form, a caller and a session the backend read and checked: the body is what the
    route reads of the file (`file.read(TEXT_MAX_BYTES + 1)`). Nothing is stored here.

    Answers the refusal as {"refused": {"status", "line"}}, else the Read: {"kind", "mime", "pages", "cut", "width",
    "height", "chars": len(text), "text": its UTF-8 as base64 (what the route stores as text.txt), "data": the kept
    bytes as base64 when they are not the bytes sent (a picture's re-encoding), else None}. {"python": why} when the
    text cannot be stored as UTF-8 (the route then fails after storing the file): the backend leaves that file to the
    Python API."""
    import base64

    from meshpipeline.application import chat_attachments as ca

    data = body.read_bytes()
    try:
        got = await asyncio.to_thread(ca.read, data)
    except ca.Refused as refused:
        return {"refused": {"status": refused.status, "line": refused.line}}
    try:
        text = got.text.encode("utf-8")
    except UnicodeEncodeError:
        return {"python": "the read text holds a lone surrogate"}
    return {"kind": got.kind, "mime": got.mime, "pages": got.pages, "cut": got.cut, "width": got.width,
            "height": got.height, "chars": len(got.text), "text": base64.b64encode(text).decode("ascii"),
            "data": None if got.data is data else base64.b64encode(got.data).decode("ascii")}


#: The functions that read bytes the request carries: POST /v1/<function> with an `application/octet-stream` body
#: (streamed to this process's staging, removed after the call) and the arguments as percent-encoded JSON in the
#: `X-Geometry-Args` header. Each takes (args, the staged body's path).
RAW_FUNCTIONS = {"upload_check": _upload_check, "attachment_read": _attachment_read}


#: The functions served, by name: each takes the decoded arguments and returns a JSON-able value (None included).
#: An async one is awaited; a plain one runs in a thread, as the API route runs it.
FUNCTIONS = {"face_at": _face_at, "face_among": _face_among, "wall_map": _wall_map, "plan_sizes": _plan_sizes,
             "finished_face": _finished_face, "view_grid": _view_grid,
             "stage_check": _stage_check, "standard_reading": _standard_reading, "standard_lines": _standard_lines,
             "upload_evidence": _upload_evidence, "start_scout": _start_scout,
             "retry_decision": _retry_decision, "retry_scout": _retry_scout, "restart_naming": _restart_naming,
             "run_again": _run_again, "queue_naming": _queue_naming, "stage_of": _stage_of, "draw": _draw,
             "user_openings": _user_openings, "served_proposal": _served_proposal}


def _token() -> str:
    from meshpipeline.settings.geometry_check import GEOMETRY_SERVICE_TOKEN
    return GEOMETRY_SERVICE_TOKEN


async def app(scope, receive, send) -> None:
    """A bare ASGI app: POST /v1/<function> with a JSON object body. 200 {"result": value}; 401 without the token;
    404 for an unknown function; 400 for a body that is not a JSON object; 500 {"error": {"type", "message"}} when
    the function raised (the backend answers that as the route's blameless 500). A `RAW_FUNCTIONS` function takes
    its bytes as the body instead (`_raw`)."""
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

    if scope.get("method") == "POST" and scope.get("path", "")[len(f"/{VERSION}/"):] in RAW_FUNCTIONS:
        await _raw(scope, receive, answer)
        return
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


async def _raw(scope, receive, answer) -> None:
    """One call of a `RAW_FUNCTIONS` function: the token first, then the arguments, then the body streamed to a
    staging folder of its own under JOBS_DIR, removed when the call is over."""
    import shutil
    import tempfile
    from urllib.parse import unquote

    headers = dict(scope.get("headers") or [])
    given = headers.get(b"x-geometry-token", b"")
    expected = _token().encode()
    if not expected or not hmac.compare_digest(given, expected):
        await answer(401, {"error": {"type": "Unauthorized", "message": "missing or wrong X-Geometry-Token"}})
        return
    path = scope.get("path", "")
    name = path[len(f"/{VERSION}/"):]
    try:
        args = json.loads(unquote(headers.get(b"x-geometry-args", b"").decode("ascii")) or "null")
    except ValueError:
        args = None
    if not isinstance(args, dict) or headers.get(b"content-type", b"") != b"application/octet-stream":
        await answer(400, {"error": {"type": "BadRequest",
                                     "message": "the body must be application/octet-stream and the arguments a "
                                                "JSON object in X-Geometry-Args"}})
        return
    from meshpipeline.settings.runtime import JOBS_DIR
    root = Path(JOBS_DIR)
    root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="raw-", dir=root))
    try:
        body = staging / "body"
        with open(body, "wb") as fh:
            while True:
                message = await receive()
                if message.get("type") == "http.disconnect":
                    return
                fh.write(message.get("body", b""))
                if not message.get("more_body"):
                    break
        try:
            result = await RAW_FUNCTIONS[name](args, body)
        except Exception as exc:  # noqa: BLE001 - the caller answers it as its route's blameless 500
            logger.exception("geometry service: %s raised", name)
            await answer(500, {"error": {"type": type(exc).__name__, "message": str(exc)[:500]}})
            return
        await answer(200, {"result": result})
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def main() -> None:
    if not _token():
        raise SystemExit("GEOMETRY_SERVICE_TOKEN is not set: the geometry service refuses to start without it")
    from meshpipeline.runtime.composition import install_adapters
    install_adapters()
    import uvicorn

    from meshpipeline.settings.geometry_check import GEOMETRY_SERVICE_HOST, GEOMETRY_SERVICE_PORT
    uvicorn.run(app, host=GEOMETRY_SERVICE_HOST, port=GEOMETRY_SERVICE_PORT, workers=1, log_level="info")


if __name__ == "__main__":
    main()
