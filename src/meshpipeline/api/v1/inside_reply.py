# Responsibility: THE INSIDE OF A BUILD'S MESH AS A REPLY, for the viewer's Section: a solid's section file
#   (engines/fea_section) whole, a flow mesh's (engines/flow_section) by its head and then piece by piece, or in plain words
#   that it is being made, could not be made this time, or is not to be had.
# Owns: the statuses the page goes by: 200 the file, 202 being made (ask again in a moment), 503 not this time, 404 none,
#   416 a piece that is not in the file.
# Boundaries: who may ask is the route's to check first; where the file is and the making of it are
#   application/build_inside's. Passed on from the store a piece at a time, gzipped as stored (the browser unpacks it).
# Collaborates with: api/v1/simulation.py and api/v1/workspace/surface.py (the routes), application/build_inside.py.
from __future__ import annotations

import asyncio
import logging
import struct

from fastapi import HTTPException
from fastapi.responses import JSONResponse, StreamingResponse

from meshpipeline.application.build_mesh import BuildMesh

logger = logging.getLogger(__name__)

BEING_MADE = "The view of the inside is being made from the stored mesh."
NOT_THERE = "The inside of this mesh is not stored."
NOT_NOW = "The server could not read it just now."
#: the head of a flow mesh's file may be another build's one day; a piece asked for by it is this file's for good
AN_HOUR, FOR_GOOD = "private, max-age=3600", "private, max-age=31536000, immutable"
#: where the head of a flow mesh's file begins: after its four letters and its length
HEAD_AT = 8


async def inside_reply(m: BuildMesh, at: int | None = None, size: int | None = None):
    """The inside of the build's mesh; with `at` and `size`, those bytes of a flow mesh's file."""
    from meshpipeline.application.build_inside import InsideBeingMade, InsideNotMade, NoInside, ainside_key
    from meshpipeline.contracts.object_storage import ObjectNotFound, OutsideObject, get_object_store
    from meshpipeline.engines.flow_section import INSIDE_FILE
    if (at is None) != (size is None):
        raise HTTPException(422, "Ask for a piece by where it starts (at) and how long it is (bytes).")
    try:
        if at is not None:
            stored = await asyncio.to_thread(
                lambda: get_object_store().open_pieces(object_key=m.key(INSIDE_FILE), start=at, size=size))
        else:
            key = await ainside_key(m)
            stored = await asyncio.to_thread(_head if key == m.key(INSIDE_FILE) else _whole, get_object_store(), key)
    except OutsideObject as exc:
        raise HTTPException(416, "That piece is not in the file.") from exc
    except InsideBeingMade:
        return JSONResponse({"detail": BEING_MADE}, status_code=202)
    except InsideNotMade as exc:
        raise HTTPException(503, str(exc)) from exc
    except NoInside as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - the object store is a dependency, not the caller
        if at is not None and isinstance(exc, ObjectNotFound):
            raise HTTPException(404, NOT_THERE) from exc
        logger.warning("section view unreadable for %s: %s", m.label, type(exc).__name__)
        raise HTTPException(503, NOT_NOW) from exc
    return StreamingResponse(stored, media_type="application/octet-stream",
                             headers={"Content-Encoding": "gzip", "Cache-Control": AN_HOUR if at is None else FOR_GOOD,
                                      "X-Content-Type-Options": "nosniff"})


def _whole(store, key: str):
    return store.open_pieces(object_key=key)


def _head(store, key: str):
    (length,) = struct.unpack_from("<I", b"".join(store.open_pieces(object_key=key, start=0, size=HEAD_AT)), HEAD_AT - 4)
    return store.open_pieces(object_key=key, start=HEAD_AT, size=length)


__all__ = ["inside_reply"]
