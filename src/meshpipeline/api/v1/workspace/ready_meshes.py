# Responsibility: TAKE A MESH OF A RUN THAT GOES ON (the page's "Use this mesh"): the meshes of it that are ready now, and the
#   press that has the run stop building and hand one over.
# Boundaries: transport only - application/take_mesh says what is ready and writes the mark; this file checks the part is the
#   caller's (deps.part_session) and that the build is one of it. A press too late is answered, never refused; only a build
#   that is no ready mesh of the run is.
# Collaborates with: api/v1/workspace/deps.py (the seam), api/v1/workspace/builds.py (the part's builds), application/take_mesh.py.
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from meshpipeline.api.security import owner_dep
from meshpipeline.api.v1.workspace.deps import Part, part_session
from meshpipeline.application import take_mesh as TM

router = APIRouter(tags=["workspace"])

#: what the caller reads when the build named is not (or no longer) a ready mesh of the run
NOT_READY = "That mesh is not ready to use."


class TakeIn(BaseModel):
    """`build`: a build of the run (an id the list gives); left out, the run's own best."""

    build: str = Field(default="", max_length=40)


async def _run(part: Part, which: str) -> TM.Run | None:
    """The run behind `which`, the build's number on this part or its job's id."""
    from meshpipeline.api.v1.workspace.builds import _builds
    row = next((b for b in await _builds(part) if which in (str(b.get("number")), str(b.get("job_id") or ""))), None)
    if row is None:
        raise HTTPException(status_code=404, detail="This part has no such build.")
    return await TM.run_of(row, str(part.session_id))


@router.get("/parts/{sid}/builds/{which}/ready")
async def ready_meshes(which: str, part: Part = Depends(part_session)) -> dict:
    """{"meshes": [{build, name, best, count, worst, misses, meets_all}], "over": bool, "says"?}: the run's best
    first; [] while none is ready. "over": no build runs in it any more (one was taken, or Opus chose), as "says" tells."""
    run = await _run(part, which)
    return await TM.offered(run) if run else {"meshes": [], "over": False}


@router.post("/parts/{sid}/builds/{which}/ready")
async def take_mesh(which: str, body: TakeIn | None = None, part: Part = Depends(part_session),
                    _owner: str = Depends(owner_dep)) -> dict:
    """The user takes one: {"over": true, "build", "says"}; the same for a second press; no "build" when Opus chose or the
    run ended first (nothing changed). `_owner`: named here so every POST route states its auth; part_session checks it."""
    run = await _run(part, which)
    if run is None:
        return {"meshes": [], "over": False}
    try:
        return await TM.take(run, (body.build if body else "") or "")
    except TM.NotReady as exc:
        raise HTTPException(status_code=409, detail=NOT_READY) from exc


__all__ = ["NOT_READY", "router"]
