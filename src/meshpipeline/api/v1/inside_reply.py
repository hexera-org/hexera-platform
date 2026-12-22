# Responsibility: THE INSIDE OF A BUILD'S SOLID AS A REPLY: the section file (engines/fea_section) for the viewer's Section,
#   or in plain words that it is being made, could not be made this time, or is not to be had.
# Owns: the statuses the page goes by: 200 the file, 202 being made (ask again in a moment), 503 not this time, 404 none.
# Boundaries: who may ask is the route's to check first; where the file is and the making of it are
#   application/build_inside's. Passed on from the store a piece at a time, gzipped as stored (the browser unpacks it).
# Collaborates with: api/v1/simulation.py and api/v1/workspace/surface.py (the routes), application/build_inside.py.
from __future__ import annotations

import asyncio
import logging

from fastapi import HTTPException
from fastapi.responses import JSONResponse, StreamingResponse

from meshpipeline.application.build_mesh import BuildMesh

logger = logging.getLogger(__name__)

BEING_MADE = "The view of the inside is being made from the stored mesh."
NOT_NOW = "The server could not read it just now."


async def inside_reply(m: BuildMesh):
    from meshpipeline.application.build_inside import InsideBeingMade, InsideNotMade, NoInside, ainside_key
    from meshpipeline.contracts.object_storage import get_object_store
    try:
        key = await ainside_key(m)
        stored = await asyncio.to_thread(lambda: get_object_store().open_pieces(object_key=key))
    except InsideBeingMade:
        return JSONResponse({"detail": BEING_MADE}, status_code=202)
    except InsideNotMade as exc:
        raise HTTPException(503, str(exc)) from exc
    except NoInside as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - the object store is a dependency, not the caller
        logger.warning("section view unreadable for %s: %s", m.label, type(exc).__name__)
        raise HTTPException(503, NOT_NOW) from exc
    return StreamingResponse(stored, media_type="application/octet-stream",
                             headers={"Content-Encoding": "gzip", "Cache-Control": "private, max-age=3600",
                                      "X-Content-Type-Options": "nosniff"})


__all__ = ["inside_reply"]
