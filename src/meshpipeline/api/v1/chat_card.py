# Responsibility: Serve the part's one live card over HTTP: read it at any moment, set its repair choice, save its
#   form (the user's edits, as the same card's next revision), and press its Proceed.
# Boundaries: transport only; what the card says, what it lacks and what a press starts are application/card_press.py's.
#   The press is the only request of the chat that starts a mesh, a study, a family or a version.
from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from meshpipeline.api.security import org_dep, owner_dep, plan_dep
from meshpipeline.contracts.mesh_execution import user_at_work
from meshpipeline.contracts.workspace import LiveCard
from meshpipeline.persistence.session import get_db

router = APIRouter()


class PartReading(BaseModel):
    """Where the part's reading stands: it begins at the upload. Proceed waits for the basics alone (size, unit, bodies,
    faces, their kinds, the smallest radii); what is measured after them holds nothing back."""
    state: Literal["running", "done", "failed"]
    why: str = ""
    seconds: float | None = None   # since it began while it runs; how long it took once done
    basics: bool = False           # the basics are read, whatever becomes of the rest
    waiting: list[str] = []        # what is not measured yet, in plain words
    step: str = ""                 # what is being done now, in plain words ("joining the parts"); empty when not known
    # the engineer_reply key of Opus's turn the reading woke, with its basics or at its end: kept after
    reply_key: str | None = None


class CardOut(BaseModel):
    card: LiveCard | None = None
    part_reading: PartReading | None = None


async def _out(session_id: uuid.UUID, card: Any) -> CardOut:
    import asyncio

    from meshpipeline.application import card_press as CP
    return CardOut(card=card, part_reading=await asyncio.to_thread(CP.part_reading, str(session_id)))


class PressIn(BaseModel):
    """The card the user saw when they pressed: its id and its revision."""
    id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=1)
    noted: bool = False            # the card's note was on screen


class ChangeIn(BaseModel):
    """The started card to change for the next run: its id and its revision."""
    id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=1)


class RepairIn(BaseModel):
    """The card's repair choice, on the card and revision the user saw."""
    id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=1)
    choice: Literal["direct", "repair"]


class SaveIn(BaseModel):
    """The card's Save: the user's edits as ops against the card and revision they saw (application/card_form: set,
    add_limit, remove_limit, add_local_size, remove_local_size, set_detail, remove_detail, tick_output)."""
    id: str = Field(min_length=1, max_length=64)
    revision: int = Field(ge=1)
    ops: list[dict[str, Any]] = Field(min_length=1, max_length=40)


class WorkingIn(BaseModel):
    """The rows the user has changed on the card and not saved, as the page has them now ([{"key", "label", "value"}])."""
    rows: list[dict[str, Any]] | None = Field(default=None, max_length=40)


class PressOut(BaseModel):
    card: LiveCard | None = None
    reply: str = ""
    job_id: uuid.UUID | None = None
    study_id: str | None = None
    #: the finished run a change was started on, for the page to hold that mesh as "being changed"
    change_of: uuid.UUID | None = None


async def _pressed_change(job_id: uuid.UUID, body: dict[str, Any], **who: Any) -> Any:
    from meshpipeline.api.schemas.job import DisputeIn
    from meshpipeline.api.v1 import simulation as SIM
    return await SIM.send_change(job_id, DisputeIn.model_validate(body), pressed=True, **who)


@router.get("/card/{session_id}", response_model=CardOut,
            description="The part's one live card: what will be built, its revision, whether it can be approved now "
                        "and, if not, the one thing missing. null with no card.")
async def read_card(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                    organization_id: str = Depends(org_dep)) -> CardOut:
    from meshpipeline.application import card_press as CP
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    async with get_db() as db:
        session = await SessionRepository().get_for_owner(db, session_id, owner_id, organization_id=organization_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    return await _out(session_id, await CP.current(session, db_factory=get_db))


@router.post("/card/{session_id}/approve", response_model=PressOut,
             description="The card's Proceed, with the id and revision the user saw. Starts exactly what the card says, "
                         "once. 409 with the reason and the card as it is now when nothing was started.")
async def approve_card(session_id: uuid.UUID, body: PressIn, owner_id: str = Depends(owner_dep),
                       organization_id: str = Depends(org_dep), plan: str = Depends(plan_dep)) -> PressOut:
    from meshpipeline.application import card_press as CP
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    got = await CP.press(session_id, owner_id, body.id, body.revision, organization_id=organization_id,
                         plan=plan if isinstance(plan, str) else "", noted=body.noted,
                         session_repo=SessionRepository(),
                         db_factory=get_db, send_change=_pressed_change)
    if not got.found:
        raise HTTPException(404, "Session not found")
    if not got.ok:
        raise HTTPException(409, {"message": got.reply, "card": got.card})
    return PressOut(card=got.card, reply=got.reply, job_id=got.job_id, study_id=got.study_id, change_of=got.change_of)


@router.post("/card/{session_id}/change", response_model=CardOut,
             description="A started card's Change, once its run is over: the same plan waits again as a new card, to be "
                         "changed on the card and on the part for the next run. Starts nothing. 409 with the reason and "
                         "the card as it is now while the run is going or when the card is no longer the one in front.")
async def change_card(session_id: uuid.UUID, body: ChangeIn, owner_id: str = Depends(owner_dep),
                      organization_id: str = Depends(org_dep)) -> CardOut:
    from meshpipeline.application import card_press as CP
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    got = await CP.change_again(session_id, owner_id, body.id, body.revision, organization_id=organization_id,
                                session_repo=SessionRepository(), db_factory=get_db)
    if not got.found:
        raise HTTPException(404, "Session not found")
    if not got.ok:
        raise HTTPException(409, {"message": got.reply, "card": got.card})
    user_at_work(session_id)
    return await _out(session_id, got.card)


@router.post("/card/{session_id}/repair", response_model=CardOut,
             description="The card's repair choice: mesh the CAD as it is (direct) or repair it first. Taken at once as "
                         "the card's next revision; its Proceed sends it. 409 with the reason and the card as it is "
                         "now when it was not taken.")
async def choose_repair(session_id: uuid.UUID, body: RepairIn, owner_id: str = Depends(owner_dep),
                        organization_id: str = Depends(org_dep)) -> CardOut:
    from meshpipeline.application import card_press as CP
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    got = await CP.choose_repair(session_id, owner_id, body.id, body.revision, body.choice,
                                 organization_id=organization_id, session_repo=SessionRepository(), db_factory=get_db)
    if not got.found:
        raise HTTPException(404, "Session not found")
    if not got.ok:
        raise HTTPException(409, {"message": got.reply, "card": got.card})
    user_at_work(session_id)
    return await _out(session_id, got.card)


@router.post("/card/{session_id}/save", response_model=CardOut,
             description="The card's Save: the user's edits on its form, on the card and revision they saw, written as "
                         "the same card at its next revision. Adds nothing to the chat and starts nothing: Opus reads "
                         "what changed on its next turn, and Proceed builds the latest saved revision. 422 with the "
                         "rows whose values can't work (each with a few words) and the card as it is; 409 with the "
                         "reason and the card as it is when it was not taken.")
async def save_card(session_id: uuid.UUID, body: SaveIn, owner_id: str = Depends(owner_dep),
                    organization_id: str = Depends(org_dep)) -> CardOut:
    from meshpipeline.application import card_press as CP
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    got = await CP.save_card(session_id, owner_id, body.id, body.revision, body.ops, organization_id=organization_id,
                             session_repo=SessionRepository(), db_factory=get_db)
    if not got.found:
        raise HTTPException(404, "Session not found")
    if not got.ok:
        if got.rows:
            raise HTTPException(422, {"message": got.reply, "rows": got.rows, "card": got.card})
        raise HTTPException(409, {"message": got.reply, "card": got.card})
    user_at_work(session_id)
    return await _out(session_id, got.card)


@router.post("/card/{session_id}/working", status_code=204, response_class=Response,
             description="The user is changing the card and has not saved yet: the page says so, with the rows they have changed, so "
                         "Opus leaves those alone and the machine their mesh runs on stays ready. Changes nothing on the card.")
async def working_on_card(session_id: uuid.UUID, body: WorkingIn | None = None, owner_id: str = Depends(owner_dep),
                          organization_id: str = Depends(org_dep)) -> Response:
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    async with get_db() as db:
        session = await SessionRepository().get_for_owner(db, session_id, owner_id, organization_id=organization_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    if body is not None and body.rows is not None:
        import asyncio

        from meshpipeline.application.card_form import hold_in_hand
        await asyncio.to_thread(hold_in_hand, str(session_id), body.rows)
    user_at_work(session_id)
    return Response(status_code=204)
