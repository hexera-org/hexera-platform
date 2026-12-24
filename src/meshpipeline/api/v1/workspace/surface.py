# Responsibility: A build's viewer payloads for the workspace (contract workspace-v1, 8.1): `GET /parts/{sid}/builds/{n}
#   /surface` (today's payload plus 8.6: the size-type measures and `regions`), `.../grid-surface` (the same shape
#   thinned to about 300 k faces for the Compare grid, made once and cached), `.../section.bin` (the inside of its
#   solid, for Section), `.../quality` (every measure the mesh
#   can be coloured by, and one measure's per-face values: render/quality_metrics); a comparison's picture of a build;
#   and the pictures Opus posted in the part's chat (.../pictures/{name}.png).
# Owns: those routes and their plain-word failures.
# Boundaries: it reads the build's stored viewer payload wherever its mesh is kept (application/build_mesh: under its
#   job, or under its study for a family or study build, which has no job); it measures nothing (the measures were
#   taken on the worker, render/surface_extras; the grid is render/grid_payload's). The caller's part is checked by
#   api/v1/workspace/deps.part_session, the same tenant rule as the chat.
# Collaborates with: application/build_mesh (the build and where its mesh is), render/grid_payload (stored payloads and
#   the grid), render/surface_extras (regions), api/v1/mesh_reply (how a payload is sent).
from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from meshpipeline.api.v1.workspace.deps import part_session

logger = logging.getLogger(__name__)

router = APIRouter(tags=["workspace"])

# (said in the window that shows the build, under its picker name: "this build", never the ledger "#n" - wave 10)
NO_BUILD = "There is no such build on this part."
BUILDING = "This build is still building: its mesh is shown when it ends."
NO_MESH = "This build delivered no mesh to show."
STORE_DOWN = "The mesh view is not reachable right now. Try again in a moment."
TOO_BIG = "The 3D view of this build is too big to show here; its downloads have the full mesh."
BEING_MADE = "The 3D view of this build is being made from its mesh. Try again in a minute."
NOT_MADE = "The 3D view of this build could not be made: {why}. Its downloads have the full mesh."


def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _sid_of(part) -> str:
    """The session id the dependency resolved (a session row, or its id)."""
    for key in ("session_id", "id"):
        v = _get(part, key)
        if v:
            return str(v)
    return str(part)


async def _mesh_of(sid: str, n: int):
    """Where build #n's mesh is (application/build_mesh), or the plain-word 404 of why it has none."""
    from meshpipeline.application.build_mesh import abuild_mesh
    b, m = await abuild_mesh(sid, int(n))
    if b is None:
        raise HTTPException(404, NO_BUILD)
    if m is None:
        if _get(b, "status") == "building":
            raise HTTPException(404, BUILDING)
        raise HTTPException(404, NO_MESH)
    return m


async def _read(m, read):
    """What `read(m)` reads of the build's mesh, or the plain-word reason it cannot be shown."""
    from meshpipeline.application.build_mesh import ViewBeingMade, ViewNotMade
    try:
        got = await read(m)
    except ViewBeingMade as exc:
        raise HTTPException(503, BEING_MADE) from exc
    except ViewNotMade as exc:
        from meshpipeline.application.build_slots import this_build
        raise HTTPException(404, NOT_MADE.format(why=this_build(exc))) from exc
    except MemoryError as exc:
        raise HTTPException(503, TOO_BIG) from exc
    except Exception as exc:  # noqa: BLE001 - the store is a dependency, never the caller's fault
        logger.warning("workspace mesh view unreadable for %s: %s", m.label, type(exc).__name__)
        raise HTTPException(503, STORE_DOWN) from exc
    if not got:
        raise HTTPException(404, NO_MESH)
    return got


async def _surface_of(m) -> dict:
    """The build's whole surface payload, its numbers read (the measures)."""
    from meshpipeline.application.build_mesh import asurface
    return await _read(m, asurface)


def _sent(request: Request, held, m, n: int, surface, **more):
    """The build's payload as the workspace serves it, sent in pieces from the stored bytes."""
    from meshpipeline.api.v1.mesh_reply import mesh_reply
    from meshpipeline.render.surface_extras import with_regions
    if not surface:
        raise HTTPException(404, NO_MESH)
    # (the place index is the chat's own)
    out = {"job_id": m.job_id, "build": int(n), **{k: v for k, v in surface.items() if k != "place_index"}, **more}
    return mesh_reply(request, held, with_regions(out))


@router.get("/parts/{sid}/builds/{n}/surface")
async def build_surface(request: Request, n: int, part=Depends(part_session)):
    """Today's viewer payload of the build's job, plus the size-type measures it was measured with and `regions`."""
    from meshpipeline.application.build_mesh import aheld
    sid = _sid_of(part)
    m = await _mesh_of(sid, n)
    held = await _read(m, aheld)
    up = await _up_axis(sid)
    return _sent(request, held, m, n, held.data.get("surface"), **({"up_axis": up} if up else {}))


@router.get("/parts/{sid}/builds/{n}/section.bin")
async def build_section(n: int, at: int | None = Query(None, ge=0), size: int | None = Query(None, alias="bytes", ge=1),
                        part=Depends(part_session)):
    """The inside of the build's mesh, for the viewer's Section (api/v1/inside_reply): a flow mesh's a piece at a time."""
    from meshpipeline.api.v1.inside_reply import inside_reply
    return await inside_reply(await _mesh_of(_sid_of(part), n), at, size)


async def _up_axis(sid: str) -> str | None:
    """Which way is up for the part, as today's /surface says it (the geometry check's). None when not known."""
    try:
        from meshpipeline.application.geometry_check import stored_up_axis
        return await asyncio.to_thread(stored_up_axis, sid)
    except Exception as exc:  # noqa: BLE001 - a view preference never costs the user their mesh
        logger.info("workspace surface: which way is up unavailable (%s)", type(exc).__name__)
        return None


@router.get("/parts/{sid}/builds/{n}/grid-surface")
async def build_grid_surface(request: Request, n: int, part=Depends(part_session)):
    """The same shape thinned to at most about 300 k faces, every measure carried (worst kept in sight)."""
    from meshpipeline.application.build_mesh import agrid_held
    m = await _mesh_of(_sid_of(part), n)
    held = await _read(m, agrid_held)
    return _sent(request, held, m, n, held.data)


NO_METRIC = "This build has no per-element {what} to colour its mesh by."


@router.get("/parts/{sid}/builds/{n}/quality")
async def build_quality(n: int, metric: str | None = Query(None, max_length=64), part=Depends(part_session)):
    """Every measure build #n's mesh can be coloured by (`metrics`: key, label, unit, better, limit, range, ...), and
    with `metric` that measure's per-face values in the heatmap's own layout (`field`: patches, hotspots, spread,
    counts). A measure the build has no per-face array of is not listed; asked for, it is a 404 in words."""
    from meshpipeline.render import quality_metrics as QM
    sid = _sid_of(part)
    m = await _mesh_of(sid, n)
    surface = await _surface_of(m)
    out: dict = {"job_id": m.job_id, "build": int(n), "metrics": await asyncio.to_thread(QM.available, surface)}
    if metric:
        got = await asyncio.to_thread(QM.field, surface, metric)
        if got is None:
            raise HTTPException(404, NO_METRIC.format(what=metric.replace("_", " ")))
        out["field"] = got
    return out


NO_PICTURE = "That comparison picture is not there any more. Ask Opus to compare again."


@router.get("/parts/{sid}/builds/{n}/compare/{name}.png")
async def build_compare_picture(n: int, name: str, part=Depends(part_session)):
    """A comparison's same-camera picture of the build (engineer/ws_tools/checks_compare), as its card links it."""
    from fastapi import Response

    from meshpipeline.application.build_mesh import get_compare_picture
    sid = _sid_of(part)
    m = await _mesh_of(sid, n)
    try:
        png = await asyncio.to_thread(get_compare_picture, m, name)
    except Exception as exc:  # noqa: BLE001
        logger.warning("compare picture unreadable for %s: %s", m.label, type(exc).__name__)
        raise HTTPException(503, STORE_DOWN) from exc
    if not png:
        raise HTTPException(404, NO_PICTURE)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


NO_PICTURE_OF_PART = "That picture is not there any more. Ask Opus to draw it again."


@router.get("/parts/{sid}/pictures/{name}.png")
async def part_picture(name: str, part=Depends(part_session)):
    """A picture Opus drew and posted in this part's chat (engineer/ws_tools/pictures, application/chat_pictures)."""
    from fastapi import Response

    from meshpipeline.application import chat_pictures
    sid = _sid_of(part)
    try:
        png = await asyncio.to_thread(chat_pictures.get, sid, name)
    except Exception as exc:  # noqa: BLE001
        logger.warning("chat picture unreadable for %s: %s", sid, type(exc).__name__)
        raise HTTPException(503, STORE_DOWN) from exc
    if not png:
        raise HTTPException(404, NO_PICTURE_OF_PART)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


__all__ = ["router"]
