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


#: The functions served, by name: each takes the decoded arguments and returns a JSON-able value (None included).
#: An async one is awaited; a plain one runs in a thread, as the API route runs it.
FUNCTIONS = {"face_at": _face_at, "face_among": _face_among, "wall_map": _wall_map, "plan_sizes": _plan_sizes}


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
