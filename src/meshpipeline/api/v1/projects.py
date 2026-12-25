# Responsibility: THE PROJECTS ROUTES: the caller's projects (one row per part's conversation, its runs inside), one
#   project's name for the top bar, and a rename that persists.
# Boundaries: transport over application/projects.py; tenant-scoped through it. A part that is not the caller's and
#   a missing one answer the same 404.
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel

from meshpipeline.api.security import org_dep, owner_dep
from meshpipeline.api.v1.simulation import mesh_kind_of
from meshpipeline.application import projects as P
from meshpipeline.persistence.session import get_db

router = APIRouter()

NOT_FOUND = "This project was not found."


class RenameIn(BaseModel):
    #: the new name; empty puts the file's name back
    name: str = ""


def _stamp(etag: str | None) -> str:
    """The stamp inside an ETag of ours, as a browser sends it back (weak: the body is compressed on the way)."""
    return (etag or "").strip().removeprefix("W/").strip('"')


@router.get("", response_model=None)
async def list_projects(response: Response, limit: int = P.PROJECTS_MAX, before: str = "", q: str = "",
                        if_none_match: str | None = Header(default=None), owner_id: str = Depends(owner_dep),
                        organization_id: str = Depends(org_dep)) -> dict | Response:
    """The caller's newest projects: `limit` of them, those after `before`, those a search for `q` finds. A caller that
    sends the last answer's ETag is told 304 when nothing it shows has changed."""
    try:
        after = P.cursor_of(before) if before else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="This list has no such place to go on from.") from exc
    async with get_db() as db:
        got = await P.list_projects(db, owner_id, organization_id=organization_id, limit=limit, after=after, q=q,
                                    known=_stamp(if_none_match), kind_of=mesh_kind_of)
    headers = {"ETag": f'W/"{got.pop("stamp")}"', "Cache-Control": "private, no-store"}
    if got["items"] is None:
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return got


@router.get("/{session_id}")
async def get_project(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                      organization_id: str = Depends(org_dep)) -> dict:
    async with get_db() as db:
        got = await P.read_project(db, session_id, owner_id, organization_id=organization_id)
    if got is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return got


@router.patch("/{session_id}")
async def rename_project(session_id: uuid.UUID, body: RenameIn, owner_id: str = Depends(owner_dep),
                         organization_id: str = Depends(org_dep)) -> dict:
    async with get_db() as db:
        got = await P.rename_project(db, session_id, owner_id, body.name, organization_id=organization_id)
    if got is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return got
