# Responsibility: Serve the geometry check to the console - what the scout proposed and the
# pictures it drew - and record what the user confirmed on it, in the session the intake reads.
# A check is served through the application's time box, so a step whose worker died reads as
# failed with a reason and a way on (a retry, or the chat), never as a spinner that never ends.
# Boundaries: transport. It reads and writes the check's stored objects and the session's declared
# fields; it judges nothing, draws nothing and calls no model itself (a requirement's reply that comes with the
# parts checklist's poll is the intake's own, agents/intake/plan_reply).
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator

from meshpipeline.api.security import org_dep, owner_dep

logger = logging.getLogger(__name__)
router = APIRouter()

STATUS_NONE = "none"
_PICTURE_URL_TTL = timedelta(hours=1)

# The declaration's words and the patch shape live with the application, where a unit changed in
# the chat re-reads them too.
from meshpipeline.application.geometry_confirmation import (  # noqa: E402
    confirmation_message,
    patches_from,
    with_declaration,
)


class ConfirmedOpening(BaseModel):
    id: int
    name: str = Field(min_length=1, max_length=40)
    role: Literal["inlet", "outlet", "not_an_opening"]
    centroid_mm: list[float] | None = None
    diameter_mm: float | None = None
    width_mm: float | None = None
    height_mm: float | None = None
    #: AN ANNULUS, as the check measured it (cad/scout): the diameter of the centre rod or hub
    #: standing in the bore, and the area the flow crosses between them. Sent back as the
    #: proposal carried them; anything that is no positive length or area is dropped.
    inner_diameter_mm: float | None = None
    flow_area_mm2: float | None = None
    #: Which way the mouth faces, out of the part: the check's own measurement, for an opening it
    #: proposed and for one the user added on an open end alike. Unit-free, so a change of unit
    #: leaves it as it is. Stored as a unit vector; three numbers that are no direction are dropped.
    normal: list[float] | None = None

    @field_validator("normal")
    @classmethod
    def _normal_is_a_direction(cls, v):
        import math
        if v is None or len(v) != 3 or not all(math.isfinite(x) for x in v):
            return None
        length = math.sqrt(sum(x * x for x in v))
        return [x / length for x in v] if length > 0 else None

    @field_validator("inner_diameter_mm", "flow_area_mm2")
    @classmethod
    def _a_positive_size(cls, v):
        import math
        return v if v is not None and math.isfinite(v) and v > 0 else None


class OpeningEdit(BaseModel):
    """One change the user made to an opening on the part itself (viewer/openings.js): its role or name set, taken away
    (`gone`: one that was added), or `add`ed - the hole or face it snapped to, as the check measured it."""
    id: int = Field(gt=0)
    name: str | None = Field(default=None, max_length=40)
    role: Literal["inlet", "outlet", "not_an_opening"] | None = None
    gone: bool = False
    add: dict | None = None

    @field_validator("add")
    @classmethod
    def _measured_only(cls, v):
        """The place as numbers and short words, nothing else; one with no centre is no place."""
        import math
        if v is None:
            return None
        fine = lambda x: isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)  # noqa: E731
        out = {k: str(v[k])[:20] for k in ("shape", "kind") if isinstance(v.get(k), str)}
        out |= {k: v[k] for k in ("diameter_mm", "width_mm", "height_mm", "inner_diameter_mm", "flow_area_mm2")
                if fine(v.get(k)) and v[k] > 0}
        out |= {k: [float(x) for x in v[k]] for k in ("centroid_m", "centroid_mm", "normal")
                if isinstance(v.get(k), list) and len(v[k]) == 3 and all(fine(x) for x in v[k])}
        if "centroid_mm" not in out:
            raise ValueError("an added opening needs its centre")
        return out


class ConfirmIn(BaseModel):
    #: the registry's kinds (contracts/geometry_fields INPUT_KIND_OPTIONS); a test holds them equal.
    #: Required, except for a whole thermal model, whose kind and flow the server sets.
    input_kind: Literal["body-surface", "fluid-domain", "solid-body", "solid-assembly"] | None = None
    flow: Literal["internal", "external"] | None = None
    #: THE DETAIL LEVEL the user picked on a thermal model's panel (Quick look, Standard, Fine), in
    #: the mesher's fidelity words: said in the declaration as the user's own choice.
    detail: Literal["draft", "standard", "max"] | None = None
    openings: list[ConfirmedOpening] = []
    #: ON OPUS'S PART: what the user changed on the part since the page last sent, each once. Kept beside the check, over
    #: its reading (engineer/ws_tools/stage_inputs.user_openings); the openings recorded are then the stage's own.
    opening_edits: list[OpeningEdit] = Field(default=[], max_length=200)
    seed_point_mm: list[float] | None = None
    size_mm: list[float] | None = None
    part: str = Field(default="", max_length=80)
    # a body in a flow: which way the fluid travels, how long the part is along it, how far the
    # far field reaches in those lengths, and whether the part stands on the ground
    flow_axis: Literal["+x", "-x", "+y", "-y", "+z", "-z", "unknown"] | None = None
    reference_length_mm: float | None = Field(default=None, gt=0)
    #: Whether the user typed the reference length themselves. Left false, a length that is the
    #: part's extent along another axis than the flow's - the check's guess, left behind when the
    #: axis was turned - is corrected to the length along the flow when the form is confirmed.
    reference_length_typed: bool = False
    extents: dict[str, float] | None = None
    grounded: bool = False
    #: AIR-tmp4: the user's answer to "This file looks like the air around a part, not the part itself: is that
    #: right?" - True keeps the check's reading (the part inside is meshed), False meshes the file as uploaded; left
    #: out, the check's reading stands (application/geometry_confirmation.confirmed_air_region).
    air_region: bool | None = None
    #: SET BY THE SERVER from the stored check, never taken from the form: which of the set-up the
    #: user's own words stated (the ground, the flow direction, a yaw angle) and the user kept on the
    #: form - said in the declaration as theirs (SETUP-1, geometry_confirmation.setup_said).
    setup_said: str = ""
    #: SET BY THE SERVER from the stored check: what the check told the user about the part that the
    #: plan must carry too - a doubt about what they called it, what a fitting's flow region leaves
    #: out (CHECK-1, CHECK-3; geometry_confirmation.check_said).
    check_said: str = ""
    #: WHICH WAY IS UP: the axis of the part that points to the sky, as the stage proposed it or
    #: the user turned it. It turns the views of the part and of its mesh, never the file; left
    #: out, the part is shown as drawn (+z).
    up_axis: Literal["+z", "-z", "+y", "-y", "+x", "-x"] | None = None
    #: THE SCALE THE NUMBERS WERE READ UNDER: metres per unit of the file, as the scout assumed
    #: it when the form was drawn (served on the proposal, sent back with it). A triangle file's
    #: numbers are read as millimetres until the unit is confirmed; when the confirmed unit
    #: differs, every length above is re-read in it before anything is declared.
    scale_to_m: float | None = Field(default=None, gt=0)
    #: THE UNIT THE USER SAYS THE FILE IS IN, from the unit box beside the sizes on the stage. One
    #: that differs from what the session holds (the file's own declaration, or an earlier
    #: answer) is recorded as the user's, exactly as a chat answer is.
    unit: Literal["mm", "cm", "m", "in"] | None = None
    #: SET BY THE SERVER, never taken from the form: the upload's converter fixed the unit (an
    #: ECXML model's geometry is millimetres), so the declaration tells the intake never to ask it.
    unit_fixed: bool = False
    #: SET BY THE SERVER with `unit_fixed`: why the converter's unit is the one (an ECXML model
    #: states its lengths in metres and was converted exactly into millimetres), said in the chat so
    #: a user who knows the source's unit reads that both are true instead of correcting it.
    unit_fixed_reason: str = ""
    #: AN ASSEMBLY'S REGIONS, as the check read them from the file (one per solid, and the fluid):
    #: filled by the server from the check when the form does not send them, and named in the
    #: declaration so the intake knows each part is its own region.
    regions: list[str] | None = None
    #: SET BY THE SERVER, never taken from the form: why the openings have the roles they have,
    #: when the uploaded file declares them (geometry_check.declared_openings_reason) and the user
    #: kept those roles - said in the declaration and carried into the brief.
    openings_reason: str = ""
    #: SET BY THE SERVER from the stored check, never taken from the form: "thermal" when the upload
    #: is a whole thermal model (contracts/intake_formats check_mode), whose air box's sides are the
    #: file's - so a confirmation with no openings declares none and asks nothing about them.
    check_mode: str = ""
    #: SET BY THE SERVER for an FEA part (check_mode "fea"), from the stored check, never the form:
    #: how many bodies the file has, and what the clean check found - said in the declaration.
    bodies: int | None = None
    clean_summary: str = ""
    #: SET BY THE SERVER for an FEA assembly, from the stored check: its parts, in plain words.
    parts_summary: str = ""
    #: SET BY THE SERVER for an FEA assembly: where its parts meet, in the stage's own words
    #: (application/fea_check.joints_words), so the chat counts the joints the stage counted.
    joints_summary: str = ""
    #: PLAN-fea-17: the stage measured the parts and none touches another (set by the server, never by the client)
    parts_apart: bool = False
    #: SET BY THE SERVER for an assembly the older route meshes (a shell or shell + solid): its parts are joined by
    #: that route's rule (bonded, small gaps joined: engines/fea_driver), said in the declaration. Never on Opus's
    #: solid: its joins are Opus's call (clean-out, 20 Dec: the form never sent a join, a pair or a size).
    joined_by_rule: bool = False
    #: SET BY THE SERVER with it, for an assembly with small-gap joints: where they are joined, in words.
    gap_summary: str = ""
    #: SHSTAGE-5: SET BY THE SERVER at Proceed (application/shell_check.settle): "shell" only when the user's words
    #: asked for one, else "solid" - whatever a client sends here is ignored (the stage has no pick). Said in the
    #: declaration and read into the run from the stored confirmation.
    fea_mesh_as: str = ""
    #: SET BY THE SERVER with the settled choice: "shell (words)" when a shell was asked for ("" otherwise), and
    #: the declaration line that says it.
    fea_mesh_as_picked: str = ""
    mesh_as_summary: str = ""
    #: CHAT-llm11: SET BY THE SERVER - each part's treatment when the user's model sets a mix ("Shell: 5 parts; solid:
    #: Block", application/model_spec.plan_mix), said in the declaration in place of one "meshed as" for every part
    fea_mix_summary: str = ""
    #: SURF-4: SET BY THE SERVER at Proceed for a file that is a surface: the wall thickness the user's words gave,
    #: in millimetres (None: none given - the run delivers the shell with its thickness not set). Whatever a client
    #: sends here is ignored. Read into the run from the stored confirmation (application/surface_check).
    fea_shell_thickness_mm: float | None = None
    #: INS-8: THE LEAK SIZE, in the reading's millimetres, when the check found leaks in the
    #: surface: every leak up to that wide is closed for the mesh (never in the file). Sent by the
    #: stage's switch and box; left out, the check's proposal; 0 switches it off. Checked by the
    #: server, said in the declaration and read into the run from the stored confirmation
    #: (application/geometry_confirmation.confirmed_leak_closing).
    close_leaks_mm: float | None = Field(default=None, ge=0)
    #: SET BY THE SERVER with `close_leaks_mm`: what the switch decided, in words.
    leaks_summary: str = ""
    #: CRS v5 beta, Decision 1: the form's three-way choice - "meshing" (Repair + mesh, the
    #: default), "standalone" (Repair CAD only: the run delivers a fixed STEP and meshes nothing) or
    #: "off" (Mesh only: no repair). Left out, the default. Read into the run's dispatch payload from
    #: the stored confirmation (application/geometry_confirmation.confirmed_repair_goal).
    #: "off" is the form's "Mesh my file as uploaded (skip CAD repair)" box.
    repair_goal: Literal["meshing", "standalone", "off"] | None = Field(
        default=None,
        description=(
            "What this run does with your CAD. \"meshing\" (the default when omitted): check and "
            "repair the CAD, then mesh the repaired part. \"standalone\": repair the CAD and return "
            "the repaired STEP; no mesh. \"off\": mesh your file exactly as uploaded - the CAD "
            "repair is skipped entirely (no repair check, no repair), and the run says \"Repair "
            "not used; meshing your file as uploaded\". Any other value is refused "
            "with 422."),
        examples=["off"])
    #: "Auto-accept repairs (skip review)": only when the organisation allows it (its owner's
    #: setting, application/repair_settings) - refused with 403 otherwise. Default False: changes
    #: past the auto-accept threshold wait for the review screen.
    repair_auto_accept: bool = False
    #: A CHANGE ON THE PICTURE AFTER IT WAS CONFIRMED (the stage's information tab, 11 Dec): the answer is replaced
    #: where it stands - the stored copy, the patches and the declaration in place - and no chat turn is run, so an
    #: edit never adds a message or moves the intake on. Refused like any confirm once the run has started.
    amend: bool = False

    @field_validator("extents")
    @classmethod
    def _extents_are_positive_lengths(cls, v):
        if v is None:
            return v
        import math
        allowed = {"upstream", "downstream", "lateral", "vertical"}
        bad = sorted(k for k in v if k not in allowed)
        if bad:
            raise ValueError(f"unknown far-field margin(s): {', '.join(bad)}")
        for k, x in v.items():
            if not (isinstance(x, (int, float)) and math.isfinite(x) and x > 0):
                raise ValueError(f"the {k} margin must be a positive number of body lengths")
        return {k: float(x) for k, x in v.items()}


# The hold's words live with the application.
from meshpipeline.application.geometry_hold import (  # noqa: E402
    CONTINUE_TEXT,
    purpose_from,
)


async def _owned_session(session_id: uuid.UUID, owner_id: str, organization_id: str):
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    from meshpipeline.persistence.session import get_db

    async with get_db() as db:
        session = await SessionRepository().get_for_owner(db, session_id, owner_id,
                                                          organization_id=organization_id)
    if session is None:
        raise HTTPException(404, "Session not found")
    return session


def _read_json(object_key: str) -> dict | None:
    from meshpipeline.contracts.object_storage import ObjectNotFound, get_object_store

    try:
        return json.loads(get_object_store().get_bytes(object_key=object_key))
    except ObjectNotFound:
        return None


def _stored_bytes(store, object_key: str) -> bytes | None:
    """The object's bytes as they stand, or None when there is none."""
    from meshpipeline.contracts.object_storage import ObjectNotFound

    try:
        return store.get_bytes(object_key=object_key)
    except ObjectNotFound:
        return None


def _put_bytes(store, object_key: str, data: bytes) -> None:
    import tempfile
    from pathlib import Path

    with tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False) as fh:
        fh.write(data)
        tmp = Path(fh.name)
    try:
        store.upload_file(local_path=tmp, object_key=object_key)
    finally:
        tmp.unlink(missing_ok=True)


def _take_back(store, object_key: str, *, ours: bytes, earlier: bytes | None, session_id: str) -> None:
    """Put the confirmed copy back as it stood before a confirmation that did not land: the copy
    an earlier confirmation stored, when there was one - the session still holds that one's
    declaration, and the hold and the read go by the copy - else none at all. A copy another
    confirmation has written since is that one's, and stays. Best effort: the store may be what
    broke, and the error the user sees is the confirmation's own."""
    try:
        if _stored_bytes(store, object_key) != ours:
            return
        if earlier is None:
            store.delete_object(object_key=object_key)
        else:
            _put_bytes(store, object_key, earlier)
    except Exception:  # noqa: BLE001
        logger.warning("geometry check: could not take back the stored confirmation - session_id=%s", session_id)


def _set_flow(session) -> str:
    """The flow Opus set for this part (engineer_chat.set_flow), "" when none."""
    from meshpipeline.application.engineer_chat import set_flow
    return set_flow(session)


async def _opus_reads(session) -> bool:
    """A PART OPUS OWNS (engineer_chat.owns, the one check, from the upload on; clean-out 20 Dec). Opus reads every word
    the user says and plans its own mesh, so on such a part the stage serves none of the older route's readings: no
    rule sizing or count on the card (_with_stand), no planned sizes (/check/plan-sizes),
    no parts checklist or its replies (/check/parts) and no fixed flow-kind question. (The "Your model" panel and its
    word-reader routes are gone from every part: chat flow, 20 Dec.) A shell, a
    2D part, an ECXML thermal model or a drawing keeps them. Never raises (owns does not)."""
    from meshpipeline.application import engineer_chat as EC
    return bool(await asyncio.to_thread(EC.owns, session))


async def _kept_wire(what: str, session) -> None:
    """pipeline/opus_run.never_on_opus at a kept branch of this module (after its `_opus_reads` guard read False):
    the older route's word reads and rule sizing below it are never reached on an Opus part."""
    from meshpipeline.pipeline import opus_run as _OR
    await asyncio.to_thread(_OR.never_on_opus, what, session)


async def _with_stand(session_id: str, facts, session, owner_id: str, organization_id: str):
    """NOTE-26: the check's facts with the stage card's count for nothing typed (application/plan_cost.stand) when it
    is kept for this sizing and this team standard; when it is not, it is asked for (once a while) and the facts are
    served as they are. Nothing on a part Opus owns (_opus_reads): no count is read or asked of the worker. Never
    raises."""
    from meshpipeline.application import fea_check
    got = (facts or {}).get(fea_check.PLAN_FACT_KEY) if isinstance(facts, dict) else None
    if not isinstance(got, dict) or not got.get("sized") or await _opus_reads(session):
        return facts
    try:
        from meshpipeline.application import part_matches as PM
        from meshpipeline.application import plan_cost
        # NOTE-61: ONE NUMBER FOR THE MESH - with a count in the notes (or a cost of them landed), the card shows the
        # count the run plans with them, never the count for nothing typed (the yacht, 11 Dec: the card said about
        # 632,262, the run planned about 422k for the 400k he typed)
        now = await asyncio.to_thread(PM.count_now, session) if session is not None else None
        if now:
            return {**facts, fea_check.PLAN_FACT_KEY: {**got, "stand": now}}
        standard = await _meshing_standard_of(organization_id)
        held = await asyncio.to_thread(plan_cost.stand_for, session_id, facts, standard)
        if held is None:
            await asyncio.to_thread(PM.enqueue_stand, session_id, facts, owner_id=owner_id,
                                    request_txt=str(getattr(session, "request_txt", "") or ""), standard=standard)
            return facts
        return {**facts, fea_check.PLAN_FACT_KEY: {**got, "stand": dict(held.get("row") or held["side"])}}
    except Exception as exc:  # noqa: BLE001 - the card shows the sizing's own count
        logger.warning("geometry check: the card's count was not read (%s) - session_id=%s", type(exc).__name__,
                       session_id)
        return facts


async def _meshing_standard_of(organization_id: str) -> dict | None:
    """SHSTAGE-8: the team's meshing standard, for where a shell's element choice starts (its kept reading only:
    no model is asked); None with none, or when it cannot be read (the control then starts on the notes or Quads)."""
    if not organization_id:
        return None
    try:
        from meshpipeline.application import meshing_standard_service
        from meshpipeline.persistence.session import get_db

        async with get_db() as db:
            return await meshing_standard_service.for_dispatch(db, organization_id=organization_id)
    except Exception as exc:  # noqa: BLE001 - a setting never breaks the stage
        logger.warning("geometry check: the meshing standard could not be read (%s)", type(exc).__name__)
        return None


@router.get("/{session_id}/check")
async def get_check(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                    organization_id: str = Depends(org_dep)) -> dict:
    """The check as it stands: `none` (not started), `pending`,
    `ready` (with the proposal and picture links), `unsupported` or `failed` (with a reason)."""
    session = await _owned_session(session_id, owner_id, organization_id)
    from meshpipeline.application import geometry_hold as gh
    from meshpipeline.application.geometry_check import (
        RETRY_NAMING,
        check_object_key,
        limits_of,
        naming_pending,
        naming_requested,
        retry_step,
        time_boxed,
    )
    from meshpipeline.application.geometry_progress import progress_view, read_progress
    from meshpipeline.contracts.object_storage import get_object_store
    from meshpipeline.persistence.session import get_db

    # EVERY STORE READ RUNS OFF THE EVENT LOOP: the stage polls this route every few seconds, and a
    # read that hangs on the event loop stalled the whole API for 87 s on 2026-10-22 (every other
    # request - job status, tickets, uploads - waited behind it)
    stored = await asyncio.to_thread(_read_json, check_object_key(str(session_id), "scout.json"))
    if stored is None:
        return {"status": STATUS_NONE}
    # OPUS'S PART (engineer_chat.owns): the marker the naming reads follows the session, and a flow stage drawn under
    # the other reading - the user's words read by rule, or what Opus set from them (engineer/ws_tools/stage_flow) - is
    # drawn again from the stored check (geometry_check.sync_opus_stage). Not once a run has started from it.
    _owned = await _opus_reads(session)
    if not _owned:
        # (every kept branch below - rule sizing, the shell words, the unit words, the flow-kind question)
        await _kept_wire("the older stage's readings and rule card (api/v1/geometry.get_check)", session)
    if session.job_id is None:
        from meshpipeline.application.geometry_check import sync_opus_stage
        if await asyncio.to_thread(sync_opus_stage, str(session_id), _owned, stored,
                                   _set_flow(session) if _owned else ""):
            stored = await asyncio.to_thread(_read_json, check_object_key(str(session_id), "scout.json")) or stored
    async with get_db() as db:
        interpretation = await gh.interpretation_payload(db, session, owner_id, organization_id)
        fixing = await gh.unit_fixing_format(db, session, owner_id, organization_id)
    from meshpipeline.application import geometry_check as gc
    if not _owned and session.job_id is None and gc.measured_for_opus_only(stored):
        # (a part Opus no longer owns: the FEA measurement its naming skipped for Opus is made now, for the older route)
        purpose = gh.purpose_from(session.messages)
        await asyncio.to_thread(gc.restart_naming, str(session_id), owner_id, purpose_text=purpose,
                                interpretation=interpretation)
    # the naming starts with the user's first answer: until then the stage must say it is
    # waiting for the chat, not that the model is working
    try:
        requested = await asyncio.to_thread(naming_requested, str(session_id))
    except Exception as exc:  # noqa: BLE001 - a marker we cannot read is "not asked yet", never a broken check
        logger.warning("geometry check: naming marker unreadable (%s) - session_id=%s", exc, session_id)
        requested = None
    # THE WORKER'S RECORD: the steps for the live line, and its heartbeat for the time box
    progress = await asyncio.to_thread(read_progress, str(session_id))
    # THE TIME BOX. A scout whose worker stopped beating, or one still queued past its own limit
    # (sized to the file), is served as failed with a plain reason and the step to run again; a
    # preview whose scout stopped is served as the check's result. The read path is the one place
    # that cannot be forgotten, and it stores nothing, so a worker that was merely slow still lands
    # its result - and one that is still beating is never called stuck, however big the file.
    payload = time_boxed(stored, requested, progress=progress) or stored
    # A STEP WHOSE WORKER WENT AWAY RUNS AGAIN BY ITSELF, ONCE (geometry_check.rerun_due), and is served as the
    # running check it now is, with its calm line - never as a failure the user has to act on
    from meshpipeline.application.geometry_check import rerun_due
    _again = rerun_due(payload, stored) if session.job_id is None else None
    if _again is not None:
        async with get_db() as db:
            _ran = await gh.run_check_again(db, session, str(session_id), owner_id, organization_id, _again, auto=True)
        if _ran:
            return await get_check(session_id, owner_id, organization_id)
    if _owned:
        # A CHECK NOT NAMED YET ON OPUS'S PART (the scout drew it with no owner known): drawn with what Opus set, so no
        # fixed question of the older route stands on the stage (geometry_check.served_for_opus)
        from meshpipeline.application.geometry_check import served_for_opus
        payload = await asyncio.to_thread(served_for_opus, str(session_id), payload)
    from meshpipeline.application import fea_check
    from meshpipeline.contracts.geometry_fields import form_spec
    from meshpipeline.contracts.intake_formats import THERMAL_CHECK
    # WHICH STAGE THE PART OPENS ON: "" until the purpose is settled, so an FEA part never sees the flow form first. On
    # Opus's part from the route the one ownership check stands on (fea_check.opus_stage: what Opus set wins), never
    # a second reading of the words; off it, from what the user said the mesh is for (application/purpose_map)
    _opus_route = await asyncio.to_thread(fea_check.opus_stage, session) if _owned else None
    payload["route"] = fea_check.stage_route(payload, getattr(session, "messages", None), opus=_opus_route)
    if payload["route"] == fea_check.STAGE_FEA:
        # the part, its unit and size (the proposal), its bodies and the clean check - no flow form
        # SURF-18: a file with no solid still being read as a surface waits while the check runs (`live`)
        _live = fea_check.check_live(payload)
        # THE AI MESH ENGINEER OWNS THE PART (engineer_chat.owns, from the upload on): no "Mesh size: about N elements,
        # up to about 1 minute" from the rules - Opus says its own plan, as targets, in the chat (live run 1, 15 Dec).
        # Nothing of the rule sizing is built for its card: no count asked of the worker, no size line
        _opus = _owned
        _facts = payload.get("facts")
        if _opus:
            if isinstance(_facts, dict):
                _facts = {k: v for k, v in _facts.items() if k != fea_check.PLAN_FACT_KEY}
        else:
            # NOTE-26: the card's count for "go now" is the count such a run plans (with the team's standard and the AI
            # step's decision): kept, it is shown; not yet, it is asked for on the geometry worker
            _facts = await _with_stand(str(session_id), _facts, session, owner_id, organization_id)
        # DECISION 1 (20 Dec): ON OPUS'S PART NO WORD RULE READS SHELL, A GAP'S WAY ON OR A THICKNESS - the file's shape
        # alone (a surface file is a shell by what it is); shell or solid is Opus's set_route, the thickness its plan
        _words = None if _owned else getattr(session, "messages", None)
        payload["fea"] = await asyncio.to_thread(fea_check.fea_view, _facts, _words, live=_live, opus=_owned)
        if _opus and isinstance(payload["fea"], dict):
            # null, not left out (live run 2, 15 Dec: the line drawn before the part was known to be an FEA solid stood
            # on - a poll without the key changes nothing): null takes the drawn line away (fea_form.dropPlan)
            payload["fea"]["plan"] = None
        # SHSTAGE-2: A SHELL ONLY WHEN THE USER'S WORDS ASKED FOR ONE - the shell check as it stands (started now when
        # it was asked for after the naming); nothing at all for a solid, the stage from before shell existed. NOT ON
        # OPUS'S PART: no word rule reads "shell" there - Opus reads the words, and a shell it does not mesh is its
        # set_route with opus_meshes false, after which the part is the older route's and this runs (clean-out, 20 Dec)
        from meshpipeline.application import shell_check
        _msgs = _words
        # SURF-6: A FILE THAT IS A SURFACE is a shell by what it is: its one line, and no mid-surface to extract
        from meshpipeline.application import surface_check
        _shell = surface_check.view(payload.get("facts"), _msgs, live=_live)
        if _shell is None and not _owned:
            try:
                await asyncio.to_thread(shell_check.start_if_asked, str(session_id), owner_id,
                                        facts=payload.get("facts"), messages=_msgs, interpretation=interpretation)
            except Exception as exc:  # noqa: BLE001 - not started: the run still makes a said shell
                logger.warning("geometry check: the shell check was not started (%s)", type(exc).__name__)
            _shell = await asyncio.to_thread(shell_check.view_for, str(session_id), payload.get("facts"), _msgs)
        if _shell is not None:
            # SHSTAGE-8: a shell's one element choice, Quads | Triangles, on its line (none for a solid)
            from meshpipeline.application import shell_elements
            if _shell.get("mesh_as") == "shell" and not _owned:
                # (api R1, wave 9: ON OPUS'S PART a surface file's fold is its one line only - no shell planner's
                # count and no elements control beside Opus's own plan, which stays null above)
                _std = await _meshing_standard_of(organization_id)
                _shell = {**_shell, "elements": shell_elements.view(_shell, _msgs, standard=_std)}
                # SHSTAGE-n (card size): a shell's card tells the shell plan's count (never the solid's) and what the shell
                # does at the hot spots - counted again with a size the user typed
                payload["fea"] = await asyncio.to_thread(shell_check.with_shell_card, payload["fea"], _shell,
                                                         str(session_id))
            payload["fea"]["shell"] = _shell
        # ...and NO OPENINGS: a solid part for structural analysis has no inlet or outlet, so the
        # scout's flow openings (read before the purpose was known) are not served on its check
        # (the dry run's stud punch carried 18, the knuckle 7). Stored as they were, for a user who
        # turns the part to CFD.
        if isinstance(payload.get("proposal"), dict):
            payload["proposal"] = fea_check.without_flow_openings(payload["proposal"])
    if payload.get("check_mode") != THERMAL_CHECK and payload["route"] != fea_check.STAGE_FEA:
        # the generic form's fields; a thermal model is served as its `thermal` view instead, an
        # FEA part as its `fea` view (no flow, far field or ground to fill in)
        payload["fields"] = form_spec()
    payload.setdefault("named", payload.get("status") == "ready")
    payload["naming_requested"] = naming_pending(requested)
    # a triangle file carries no unit: until the chat has settled it, the sizes on the stage are
    # in a unit nobody has named, and the stage says so instead of confirming them
    payload["unit_needed"] = unit_needed(session)
    if payload.get("status") == "failed":
        payload.setdefault("retry", retry_step(payload))
    # the check as reported, for the live line, before the stage's fields are added to it
    reported = {k: payload.get(k) for k in ("status", "written_at", "seconds", "naming_seconds", "check_mode",
                                            "source", "step", "retry", "reason", "timed_out", "preview")}
    # the facts the proposal was made from, kept for the flow kind below once they leave the payload
    facts_now: dict = payload["facts"] if isinstance(payload.get("facts"), dict) else {}
    if payload.get("status") in ("ready", "scouted") or payload.get("facts"):
        # the stage opens on a scouted check too, with the code's labels, and keeps them on a
        # naming that failed; the pictures are for the card, which only shows once the check
        # is ready
        if isinstance(payload.get("proposal"), dict):
            # the scale the proposal's numbers were read under, for the confirm to re-read them,
            # and the unit they are read in - on whose word - for the unit box beside the sizes
            if (payload.get("facts") or {}).get("scale_to_m"):
                payload["proposal"]["scale_to_m"] = float(payload["facts"]["scale_to_m"])
            # the file as it was uploaded, for the panel's header (the part's name is the model's reading of it)
            if (payload.get("facts") or {}).get("upload_name"):
                payload["proposal"]["file"] = str(payload["facts"]["upload_name"])
            payload["proposal"]["unit"], payload["proposal"]["unit_basis"] = unit_in_effect(interpretation)
            if fixing is not None:
                # THE CONVERTER FIXED IT (an ECXML model's millimetre geometry): the box shows the
                # unit and offers no other, and no other reading is suggested
                payload["proposal"]["unit"] = fixing.fixed_unit
                payload["proposal"]["unit_fixed"] = True
                payload["proposal"]["unit_fixed_reason"] = fixing.fixed_unit_reason
            # THE OTHER READING, when the part is implausible in the unit in effect - a "117 mm"
            # wind turbine blade, a 1 mm car from a triangle file: both lengths in plain words,
            # for the user to pick one before Proceed. Never once the user has named the unit,
            # and never for a unit the converter fixed.
            # On Opus's part the size is judged without the user's words (no table of named things read from them):
            # Opus reads them, and raises a doubtful unit in its own words (its set_unit settles it)
            from meshpipeline.application.geometry_check import unit_suggestion
            # (on Opus's part no regex reads the user's words for a unit: Opus's set_unit settles it - the part's own
            # measure and name may still suggest the other reading)
            suggestion = None if fixing is not None else unit_suggestion(
                payload["proposal"], interpretation,
                "" if _owned else purpose_from(getattr(session, "messages", None)))
            if suggestion is not None:
                payload["proposal"]["unit_suggestion"] = suggestion
        if payload.get("status") == "ready":
            store = get_object_store()
            snapshots = list(payload.get("snapshots", []))

            def _pictures() -> list[dict]:
                return [{"name": s["name"], "facing": s.get("facing", []),
                         "url": store.create_download_url(object_key=s["object_key"],
                                                          expires_in=_PICTURE_URL_TTL)}
                        for s in snapshots]
            payload["pictures"] = await asyncio.to_thread(_pictures)
        payload.pop("snapshots", None)
        payload.pop("upright_sheet", None)  # the six-way picture is the model's question, not the card's
        payload.pop("facts", None)         # the proposal is what the user acts on; facts are its source
        payload["skin"] = bool(payload.pop("skin_key", None))   # whether the 3D stage can open
    confirmed = await asyncio.to_thread(_read_json, check_object_key(str(session_id), "confirmed.json"))
    if confirmed is not None:
        payload["confirmed"] = confirmed
    elif (payload.get("route") == fea_check.STAGE_FLOW and isinstance(payload.get("proposal"), dict)
          and isinstance(facts_now.get("flow_kind"), dict) and not _owned):
        # THROUGH OR AROUND (FLOW-1, FLOW-4; agents/intake/flow), ON A PART NO OPUS PATH OWNS: a flow the user stated
        # in the chat is what the form shows - a reload keeps their answer - and, once the naming has landed, a part
        # the flow-kind authority still leaves undecided, with no words of the user's deciding it, gets the one fixed
        # question in the chat, once (the reply carries it, for the console to draw with its buttons). On Opus's part
        # neither runs: Opus reads the words and sets the stage's flow with its own tool (engineer/ws_tools/
        # stage_flow - the stored check already carries it), and asks what is still open in its own words
        from meshpipeline.agents.intake import flow as intake_flow
        from meshpipeline.pipeline import opus_run as _OR
        await asyncio.to_thread(_OR.never_on_opus, "the stated flow and flow-kind question (api/v1/geometry)", session)
        said = getattr(session, "messages", None) or []
        stated = intake_flow.stated_flow_kind(facts_now, said)
        if stated is not None:
            payload["proposal"].update(intake_flow.stage_flow(stated), flow_kind=stated)
        if (payload.get("status") == "ready" and payload.get("named")
                and intake_flow.flow_kind_question_due(said, stated or facts_now["flow_kind"])):
            from meshpipeline.agents.intake.message import ask_flow_kind
            from meshpipeline.application.purpose_map import choices_for
            from meshpipeline.persistence.repositories.session_repository import SessionRepository
            asked = await ask_flow_kind(session_id, owner_id, facts=facts_now, session_repo=SessionRepository(),
                                        db_factory=get_db, logger=logger)
            if asked:
                payload["ask"] = {"reply": asked, "choices": choices_for(asked)}
    if isinstance(payload.get("proposal"), dict) and "notes" in payload["proposal"]:
        # NOTE-shown: the screen gets the notes in plain words - the openings finder's own working and rule ids stay
        # in the stored proposal, for the model and the chat
        from meshpipeline.application.check_notes import shown as _shown_notes
        payload["proposal"] = {**payload["proposal"], "notes": _shown_notes(payload["proposal"]["notes"])}
    # THE LIVE LINE the chat shows while the part is checked: the step running now, the steps
    # done with their times, a note when one runs long, and the way on when one fails - held to
    # this check's own limits (sized to its file)
    # WHERE A WAITING CHECK STANDS (contracts/geometry_check.queue_state): "queued behind 2 other checks", or
    # checking once a worker has it - asked only while a task of this check may still be waiting
    queue = await asyncio.to_thread(_queue_of, str(session_id), reported, requested)
    payload["progress"] = progress_view(reported, requested, progress,
                                        scout_limit_s=limits_of(stored)[0],
                                        naming_limit_s=limits_of(requested, RETRY_NAMING)[0],
                                        confirmed=confirmed is not None,
                                        fea=payload.get("route") == fea_check.STAGE_FEA,
                                        queue=queue)
    # THE REPAIR CHOICE THE FORM SHOWS (CRS v5 beta, Decision 1): what was confirmed (the default,
    # "meshing", until then) and whether the organisation allows "auto-accept repairs"
    if isinstance(payload.get("proposal"), dict):
        from meshpipeline.application import repair_settings
        try:
            async with get_db() as db:
                allowed = await repair_settings.bypass_allowed(db, organization_id=organization_id)
        except Exception:  # noqa: BLE001 - unknown is "not allowed"
            allowed = False
        mine = confirmed if isinstance(confirmed, dict) else {}
        payload["proposal"].update(
            repair_goal=mine.get("repair_goal") or "meshing",
            repair_goal_source="form" if mine.get("repair_goal") else "default",
            repair_auto_accept=bool(mine.get("repair_auto_accept")) and allowed,
            repair_auto_accept_allowed=allowed)
    # OPUS OWNS THE PART (engineer_chat.owns, the one check): the console's panel is information only there, and what Opus
    # has a tool for (the flow's direction, the far field, the ground) is said in the chat, never taken on the panel
    from meshpipeline.application import engineer_chat as _owner
    payload["opus"] = bool(await asyncio.to_thread(_owner.owns, session))
    return payload


def _queue_of(session_id: str, reported: dict | None, requested: dict | None) -> dict:
    """The queue's word on this session's scout and naming tasks (their ids are the session's: runtime/
    composition), for the tasks that may still be waiting."""
    from meshpipeline.contracts.geometry_check import queue_state

    out: dict = {}
    status = str((reported or {}).get("status") or "")
    if status == "pending":
        out["scout"] = queue_state(f"geometry-check-{session_id}")
    if requested and not requested.get("withdrawn") and status in ("scouted", "pending"):
        out["naming"] = queue_state(f"geometry-naming-{session_id}")
    return {k: v for k, v in out.items() if v is not None}


def unit_needed(session) -> bool:
    """Whether the session's file still has no unit - none declared in it, none confirmed in the
    chat - so nothing measured on it can be confirmed yet."""
    return bool(getattr(session, "geometry_source_id", None)) and not getattr(session, "geometry_interpretation_id", None)


def unit_in_effect(interpretation: dict | None) -> tuple[str, str]:
    """The unit the file's numbers are read in, and on whose word: the interpretation the session
    holds (`file_declared` by the file, `user_confirmed` in the chat or on the stage), else the
    scout's assumption of millimetres - which the stage shows beside the part's size, so a 117 m
    blade read as 117 mm is corrected where the sizes are."""
    if interpretation:
        return str(interpretation["unit"]), str(interpretation["basis"])
    from meshpipeline.contracts.geometry_units import LengthUnit

    return LengthUnit.millimetre.value, "assumed"      # what both scouts assume when nothing says


def in_confirmed_unit(body: ConfirmIn, scale_to_metres: float | None) -> ConfirmIn:
    """The confirmation with every length re-read in the unit the chat confirmed. The numbers on
    the form are the file's own, read under the scale the scout assumed (`scale_to_m`, drawn
    with the form and sent back with it); when the unit confirmed since differs, a "466 mm"
    opening in a file drawn in metres is 466,000 mm, and the ports must be bound at that size.
    Untouched when the form carried no scale, or the two agree - the naming re-reads the facts
    the same way, and a form drawn from re-read facts carries the confirmed scale already."""
    if scale_to_metres is None or not body.scale_to_m:
        return body
    k = float(scale_to_metres) / float(body.scale_to_m)
    if abs(k - 1.0) <= 1e-9:
        return body
    from meshpipeline.application.geometry_check import rescaled_lengths

    plain = body.model_dump()
    plain.pop("scale_to_m")
    return ConfirmIn(**rescaled_lengths(plain, k), scale_to_m=float(scale_to_metres))


UNIT_FIRST = ("The file's unit is not settled yet: tell Hexera in the chat whether it is millimetres, centimetres, "
              "metres or inches. The sizes cannot be confirmed in a unit nobody has named.")


REPAIR_BYPASS_NOT_ALLOWED = ("Your organisation does not allow repairs to be accepted without "
                             "review. Its owner can allow it in the settings, or leave "
                             "\"auto-accept repairs\" off.")
UNIT_FIXED = ("This file's unit is fixed at {unit}: {reason}. The sizes are already right.")


STILL_RUNNING = ("This geometry check is still running. It can be run again once it reports failed - "
                 "which it does by itself when its time is up.")


@router.post("/{session_id}/check/stop")
async def stop_check(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                     organization_id: str = Depends(org_dep)) -> dict:
    """Stop reading the part: the check, the naming and Opus's reading end now, wherever they stand. {"ok": true} also
    when nothing was being read. A run is not stopped here (POST /simulation/{job_id}/cancel does that)."""
    session = await _owned_session(session_id, owner_id, organization_id)
    if session.job_id is not None:
        raise HTTPException(409, "This part is already being meshed. Stop the run instead")
    from meshpipeline.application import reading_stop
    try:
        ended = await asyncio.to_thread(reading_stop.stop, str(session_id))
    except Exception:  # noqa: BLE001 - said plainly: the user tries again
        logger.warning("reading stop: failed - session_id=%s", session_id, exc_info=True)
        raise HTTPException(503, "The reading could not be stopped just now. Please press Stop again.") from None
    return {"ok": True, "ended": ended}


class RetryIn(BaseModel):
    #: the step to run again, which must be the one the check reports for a retry; left out, that one
    step: Literal["scout", "naming"] | None = None


@router.post("/{session_id}/check/retry")
async def retry_check(session_id: uuid.UUID, body: RetryIn | None = None,
                      owner_id: str = Depends(owner_dep), organization_id: str = Depends(org_dep)) -> dict:
    """Run a step of the check again - the scout when the part was never measured, the naming
    when it was - and serve the check as it then stands. The way on from a drawing that took
    too long or a naming that never answered; the other way on is the chat, which asks what
    the picture would have settled."""
    session = await _owned_session(session_id, owner_id, organization_id)
    if session.job_id is not None:
        raise HTTPException(409, "This session has already been dispatched")
    from meshpipeline.application import geometry_check as gc
    from meshpipeline.application import geometry_hold as gh
    from meshpipeline.persistence.session import get_db

    sid = str(session_id)
    stored = gc.read_check(sid)
    if stored is None:
        raise HTTPException(404, "No geometry check has been started for this session")
    try:
        requested = gc.naming_requested(sid)
    except Exception:  # noqa: BLE001 - as the read treats it: not asked yet
        requested = None
    # ONLY A CHECK REPORTED FAILED IS RUN AGAIN, and only its own step: a scout or a naming still
    # within its time is a worker still at work, and a second one would race it for the record;
    # a ready check has nothing to run again. The time box is what turns a lost worker into a
    # failed check, so a retry is never refused for good.
    from meshpipeline.application.geometry_progress import read_progress
    progress = await asyncio.to_thread(read_progress, str(session_id))
    reported = gc.time_boxed(stored, requested, progress=progress) or stored
    step = gc.retry_step(reported) if reported.get("status") == gc.STATUS_FAILED else None
    if step is None:
        raise HTTPException(409, STILL_RUNNING if reported.get("status") in (gc.STATUS_PENDING, gc.STATUS_SCOUTED)
                            else "This geometry check has nothing to run again")
    asked = body.step if body is not None else None
    if asked and asked != step:
        raise HTTPException(409, f"The step to run again on this check is the {step}, not the {asked}")
    async with get_db() as db:
        interpretation = await gh.interpretation_payload(db, session, owner_id, organization_id)
        source = await _source_payload(db, session, owner_id, organization_id)
    if step == gc.RETRY_SCOUT:
        if source is None:
            raise HTTPException(409, "The uploaded file could not be found for this session")
        # the words handed to an earlier naming go back with the new scout's facts
        gc.clear_naming_request(sid)
        await asyncio.to_thread(gc.start_scout, sid, owner_id, source=source, interpretation=interpretation,
                                where="retry")
    else:
        # ON OPUS'S PART THE NAMING GETS NO WORDS (wave 4, decision 3): only the analysis Opus set (its line, which the
        # naming reads the route from: geometry_check._opus_route_said) - the picture models read the geometry alone
        if await _opus_reads(session):
            from meshpipeline.application.purpose_map import set_analysis_line
            purpose = set_analysis_line(session.messages, opus=True)
        else:
            await _kept_wire("the naming's words on a retry (api/v1/geometry.retry_check)", session)
            purpose = str((requested or {}).get("purpose_text") or gh.purpose_from(session.messages))
        if not gc.restart_naming(sid, owner_id, purpose_text=purpose, interpretation=interpretation):
            raise HTTPException(409, "The part has not been measured yet, so its openings cannot be "
                                     "named; run the scout again first")
    logger.info("geometry check %s retried - session_id=%s", step, session_id)
    return await get_check(session_id, owner_id, organization_id)


async def _source_payload(db, session, owner_id: str, organization_id: str) -> dict | None:
    """The uploaded file as the scout reads it, from the session's source row, or None."""
    source_id = getattr(session, "geometry_source_id", None)
    if not source_id:
        return None
    from meshpipeline.contracts.geometry_source import GeometrySourceRef
    from meshpipeline.persistence.repositories.geometry_source_repository import GeometrySourceRepository

    row = await GeometrySourceRepository().get_for_owner(db, source_id, owner_id, organization_id=organization_id)
    return GeometrySourceRef.from_row(row).to_payload() if row is not None else None


@router.get("/{session_id}/check/skin")
async def get_check_skin(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                         organization_id: str = Depends(org_dep)) -> Response:
    """The part's skin as the viewer draws it - the structure a delivered surface has - for the
    stage the user turns the part in. 404 when the check stored none.

    The stored bytes are handed through as they are: the worker already wrote the JSON the viewer
    reads, so decoding and re-encoding it here would only make copies. The skin is drawn at a
    picture's tessellation (a few thousand triangles, a few hundred kilobytes; the elbow is
    4,844 and 0.23 MB) and the app's gzip middleware compresses it on the way out."""
    await _owned_session(session_id, owner_id, organization_id)
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.contracts.object_storage import ObjectNotFound, get_object_store

    try:
        raw = await asyncio.to_thread(get_object_store().get_bytes,
                                      object_key=check_object_key(str(session_id), "skin.json"))
    except ObjectNotFound:
        raise HTTPException(404, "No skin has been stored for this session's geometry check") from None
    return Response(content=raw, media_type="application/json")


@router.get("/{session_id}/check/edge-health")
async def get_check_edge_health(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                                organization_id: str = Depends(org_dep)) -> Response:
    """VIEW-1: the part's edges by how many faces use each (open, branching), its loose faces and the clean
    check's places, as the scout stored them beside the skin (cad/edge_health) - for the stage's Health view. The
    stored bytes are handed through as they are; nothing about the CAD is read here (API-NO-CAD). 404 when the check
    stored none. ONE TRUTH (live 21 Dec): on an assembly, a payload stored before its places left out the parts
    passing into each other (application/fea_check.assembly_codes) has them left out here, so the legend never counts
    as a problem what the panel calls clean."""
    await _owned_session(session_id, owner_id, organization_id)
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.cad.edge_health import OBJECT_NAME
    from meshpipeline.contracts.object_storage import ObjectNotFound, get_object_store

    try:
        raw = await asyncio.to_thread(get_object_store().get_bytes,
                                      object_key=check_object_key(str(session_id), OBJECT_NAME))
    except ObjectNotFound:
        raise HTTPException(404, "No edge health has been stored for this session's geometry check") from None
    return Response(content=await asyncio.to_thread(_health_shown, str(session_id), raw), media_type="application/json")


def _health_shown(session_id: str, raw: bytes) -> bytes:
    """The stored Health payload with an assembly's own findings left out (cad/edge_health.without_codes); the bytes
    as they are for a single part, or when the check cannot be read. Never raises."""
    try:
        from meshpipeline.application.fea_check import assembly_codes
        from meshpipeline.application.geometry_check import read_check
        from meshpipeline.cad.edge_health import without_codes

        codes = assembly_codes(((read_check(session_id) or {}).get("facts")) or {})
        if not codes:
            return raw
        payload = json.loads(raw)
        return json.dumps(payload).encode() if isinstance(payload, dict) and without_codes(payload, codes) else raw
    except Exception:  # noqa: BLE001 - the payload as stored
        logger.info("edge health: the stored places were not filtered - session=%s", session_id, exc_info=True)
        return raw


@router.get("/{session_id}/check/plan-sizes")
async def get_check_plan_sizes(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                               organization_id: str = Depends(org_dep)) -> dict:
    """VIEW-2: the planned element size of every face, for the stage's Sizes view before Proceed - the face map
    the check kept, each face's size from the plan the NEXT RUN WILL MESH (with the user's notes as they stand,
    CHAT-N5) and why, in plain words (application/plan_sizes). {"pending": true} while those notes are being read or
    costed: the stage asks again. Read from what is stored; nothing about the CAD is measured here (API-NO-CAD). 404
    when the part has no plan face by face (a flow part, a check still sizing, a part Opus owns: Opus plans its own
    sizes and says them; the rule planner's sizes are never shown beside them)."""
    session = await _owned_session(session_id, owner_id, organization_id)
    if await _opus_reads(session):
        raise HTTPException(404, "No planned sizes for this part: the AI mesh engineer plans its sizes.")
    await _kept_wire("the rule planner's sizes (api/v1/geometry.get_check_plan_sizes)", session)
    from meshpipeline.application import plan_sizes
    got = await plan_sizes.next_payload(str(session_id), session)
    if got is None:
        raise HTTPException(404, "No planned sizes for this part yet.")
    return got


@router.get("/{session_id}/check/thickness")
async def get_check_thickness(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                              organization_id: str = Depends(org_dep)) -> dict:
    """VIEW-3: the wall the check measured under every face, for the stage's Thickness view - the face map the
    check kept, each face's wall from the stored FEA measurement (or none: not measured), and the thin spots
    (application/wall_map). Read from what is stored; nothing about the CAD is measured here (API-NO-CAD). 404 when
    the check measured no wall (a surface model, a flow part, a check not done)."""
    await _owned_session(session_id, owner_id, organization_id)
    from meshpipeline.application import wall_map
    got = await asyncio.to_thread(wall_map.payload, str(session_id))
    if got is None:
        raise HTTPException(404, "No wall thickness was measured for this part.")
    return got


@router.get("/{session_id}/check/parts")
async def get_check_parts(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                          organization_id: str = Depends(org_dep)) -> dict:
    """The parts checklist on the request card (NOTE-4 before approval): which parts the notes mean.
    {"status": "none"} when the notes name no part; "waiting" / "reading" while it is worked out; "done" with
    the rows, the parts and a link to the picture. NOTE-19: once the reading has landed, the reply still owed to the
    user's last requirement is written and kept, and handed back here as `reply` (the send did not wait for it).
    {"status": "none"} on a part Opus owns: Opus reads the notes itself, and no older reply is written here."""
    session = await _owned_session(session_id, owner_id, organization_id)
    if await _opus_reads(session):
        return {"status": "none"}
    await _kept_wire("the parts checklist and its replies (api/v1/geometry.get_check_parts)", session)
    from meshpipeline.application import part_matches as PM
    got = await asyncio.to_thread(lambda: PM.view(session, owner_id=owner_id))
    if isinstance(got, dict) and got.get("status") == "ready" and PM.kept_notes_due(session):
        # CHAT-N13: THE CARD'S OWN POLL READS KEPT NOTES IT FINDS UNREAD (the part measured after the confirm's turn
        # kept them): their reading starts here, so the card's numbers follow by themselves - never at the user's
        # next message. The poll keeps asking while it is read
        from meshpipeline.application import meshing_standard_service as MSS
        from meshpipeline.persistence.session import get_db as _get_db
        _standard = await MSS.for_reading(_get_db, organization_id=organization_id)
        got = await asyncio.to_thread(lambda: PM.read_kept(session, owner_id=owner_id, standard=_standard, shown=got))
    if not got or got.get("status") not in ("reading", "waiting"):
        from meshpipeline.agents.intake import plan_reply as PR
        from meshpipeline.persistence.repositories.session_repository import SessionRepository
        from meshpipeline.persistence.session import get_db
        reply = await PR.answer_owed(session, got, owner_id=owner_id, session_repo=SessionRepository(),
                                     db_factory=get_db, organization_id=organization_id)
        # NOTE-26: the count line, its own message after the reply, once the cost of the notes as they stand lands
        count = await PR.count_owed(session, owner_id=owner_id, session_repo=SessionRepository(),
                                    db_factory=get_db, organization_id=organization_id)
        if reply or count:
            from meshpipeline.contracts.engine_text import without_tool_names
            reply = without_tool_names(reply) if reply else reply          # WORD-tmp9, as every chat reply
            return {**(got or {"status": "none"}), **({"reply": reply} if reply else {}),
                    **({"count_line": count} if count else {})}
    return got or {"status": "none"}


@router.get("/{session_id}/check/parts/model")
async def get_check_parts_model(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                                organization_id: str = Depends(org_dep)) -> Response:
    """The checklist's model in 3D (render/part_model): the measured surface, simplified for the browser, each
    triangle's part or area, for the console to turn and pick parts on. The stored JSON is handed through as it is
    (the gzip middleware compresses it). 404 when there is none."""
    await _owned_session(session_id, owner_id, organization_id)
    from meshpipeline.application import part_matches as PM
    data = await asyncio.to_thread(PM.model_bytes, str(session_id))
    if data is None:
        raise HTTPException(404, "No parts model for this session")
    return Response(content=data, media_type="application/json", headers={"Cache-Control": "private, max-age=3600"})


class FaceAtIn(BaseModel):
    #: where the viewer's ray met the part's skin (metres, the skin's own coordinates), and the skin's normal there
    point_m: list[float] = Field(min_length=3, max_length=3)
    normal: list[float] | None = Field(default=None, min_length=3, max_length=3)

    @field_validator("point_m", "normal")
    @classmethod
    def _finite(cls, v):
        import math
        if v is not None and not all(math.isfinite(x) for x in v):
            raise ValueError("must be finite numbers")
        return v


@router.post("/{session_id}/check/faces/at")
async def check_face_at(session_id: uuid.UUID, body: FaceAtIn, owner_id: str = Depends(owner_dep),
                        organization_id: str = Depends(org_dep)) -> dict:
    """NOTE-17: the face under a click on the settled stage - its engine name (Face_k, Part_k_Face_j, Region_k), the
    chip's plain words ("Face 12 · round Ø20 mm"), its signature and its triangles to highlight; {"id": null} when the
    click is on no face. 404 when the check kept no face map; 409 once the run started."""
    session = await _owned_session(session_id, owner_id, organization_id)
    if session.job_id is not None:
        raise HTTPException(409, "The run has already started, so faces cannot be picked for it.")
    from meshpipeline.application import face_pick
    got = await asyncio.to_thread(face_pick.face_at, str(session_id), body.point_m, body.normal)
    if got is None:
        raise HTTPException(404, "Faces cannot be picked on this part.")
    return got


@router.get("/{session_id}/check/shell-surface")
async def get_check_shell_surface(session_id: uuid.UUID, owner_id: str = Depends(owner_dep),
                                  organization_id: str = Depends(org_dep)) -> Response:
    """SHSTAGE-4: an FEA part's mid-surface as the stage draws it over the part - triangles in the reading's
    millimetres, each with the wall it stands for, and the open edges (cad/shell_preview overlay.json).
    Fetched once, when the stage's "Mesh as" view says the shell check is ready. 404 until then."""
    await _owned_session(session_id, owner_id, organization_id)
    from meshpipeline.application.shell_check import OVERLAY_FILE, key
    from meshpipeline.contracts.object_storage import ObjectNotFound, get_object_store

    try:
        raw = await asyncio.to_thread(get_object_store().get_bytes, object_key=key(str(session_id), OVERLAY_FILE))
    except ObjectNotFound:
        raise HTTPException(404, "No mid-surface has been stored for this session's part") from None
    return Response(content=raw, media_type="application/json")


@router.post("/{session_id}/check/confirm")
async def confirm_check(session_id: uuid.UUID, body: ConfirmIn, owner_id: str = Depends(owner_dep),
                        organization_id: str = Depends(org_dep)) -> dict:
    """Record what the user confirmed: the session's declared input kind and patches, a message
    in the conversation the intake treats as declared, and a copy in the check's folder.

    `repair_goal: "off"` meshes the file exactly as uploaded: the run skips CAD repair entirely.
    On a route no Opus path owns one chat turn follows a confirm (not an amend), so the intake picks up.

    ON A PART OPUS OWNS (engineer_chat.owns; chat flow, 20 Dec: code never speaks or sends for the user) the
    confirmation is SILENT BOOKKEEPING: the stored copy, the input kind, the openings and the unit are recorded as
    always, but nothing joins the conversation - no declaration (the "✓ Confirmed" block), no unit question - the
    reply's `message` is "", and no turn runs. Opus reads the part itself; Proceed never waits on this confirmation
    (application/card_press.missing: only flow through a part needs its openings, which this records)."""
    session = await _owned_session(session_id, owner_id, organization_id)
    if session.job_id is not None:
        raise HTTPException(409, "This session has already been dispatched")
    silent = await _opus_reads(session)
    if not silent:
        # (the kept confirm below: the shell words, the stated flow, the flow-kind question, the intake's turn)
        await _kept_wire("the older confirm's word reads (api/v1/geometry.confirm_check)", session)
    # THE REVIEW BYPASS IS THE ORGANISATION'S TO ALLOW (CRS v5 beta): asked for without that
    # permission it is refused here, in the same request, rather than silently dropped later
    if body.repair_auto_accept and body.repair_goal != "off":
        from meshpipeline.application import repair_settings
        from meshpipeline.persistence.session import get_db as _get_db
        async with _get_db() as _db:
            allowed = await repair_settings.bypass_allowed(_db, organization_id=organization_id)
        if not allowed:
            raise HTTPException(403, REPAIR_BYPASS_NOT_ALLOWED)
    if body.repair_goal == "off" and body.repair_auto_accept:
        body = body.model_copy(update={"repair_auto_accept": False})   # nothing to accept
    # TWO OPENINGS WITH ONE NAME ARE NAMED APART, not refused: the check itself named five discarded
    # stickers "not_an_opening" and the stage then refused Proceed until the user renamed stickers
    # they were throwing away. Stickers marked not an opening never become patches, so their names
    # are not compared at all.
    from meshpipeline.application.geometry_confirmation import distinct_opening_names, renamed_openings_sentence

    # A BODY IN A FLOW HAS NO OPENINGS, whatever rows came with it: the check keeps the openings a part
    # read as a body would have if the fluid flowed through it (so a flip to "through" has some), and
    # a client that confirms "around" with them still in hand must not store them as the body's ports
    if silent and (flow := _set_flow(session)) and body.flow != flow:
        # (Opus's flow, never the page's: a page drawn before Opus set it still holds the check's guess)
        body = body.model_copy(update={"flow": flow})
    if silent and body.flow == "internal":
        # THE STAGE'S OPENINGS ARE THE ANSWER on Opus's part: the check's, the user's changes over them, Opus's later ones
        # over those - never a page's rows drawn before one of them landed
        from meshpipeline.engineer.ws_tools import stage_inputs as SI
        try:
            _stands = await asyncio.to_thread(SI.user_openings, str(session_id),
                                              [e.model_dump(exclude_none=True) for e in body.opening_edits], body.scale_to_m)
        except RuntimeError as exc:
            raise HTTPException(503, "The change did not reach the server. Try it again.") from exc
        if _stands is not None:
            body = body.model_copy(update={"openings": [ConfirmedOpening(**{k: v for k, v in o.items()
                                                                            if k in ConfirmedOpening.model_fields})
                                                        for o in ({**o, "name": o.get("name") or f"opening_{o.get('id')}",
                                                                   "role": o.get("role") or "not_an_opening"}
                                                                  for o in _stands)]})
    body = body.model_copy(update={"opening_edits": []})
    if body.flow == "external" and body.openings:
        body = body.model_copy(update={"openings": []})
    named_apart = distinct_opening_names(body.openings)
    renamed = renamed_openings_sentence(body.openings, named_apart)
    body = body.model_copy(update={"openings": named_apart})
    from meshpipeline.application import geometry_hold as gh
    from meshpipeline.application.geometry_check import check_object_key

    # THE UNIT, SETTLED BEFORE ANYTHING IS DECLARED. A unit corrected in the box beside the sizes
    # counts as the user's, exactly as a chat answer does - a STEP file that says millimetres for
    # a blade drawn in metres is caught here. A form drawn while the numbers were read under
    # another scale is re-read in the unit that stands, so a user who proceeds before the naming
    # has re-read the facts never declares a size at the wrong scale. The unit is RECORDED below,
    # in the same transaction as the rest of the confirmation and after the stored copy, so a
    # confirmation that fails changes nothing at all.
    from meshpipeline.contracts.geometry_units import LengthUnit, scale_to_metres
    from meshpipeline.contracts.object_storage import get_object_store
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    from meshpipeline.persistence.session import get_db

    async with get_db() as db:
        # A UNIT THE CONVERTER FIXED (an ECXML model's millimetre geometry) is in force whatever
        # the box says, and recorded as the file's when the upload could not record it
        fixing = await gh.unit_fixing_format(db, session, owner_id, organization_id)
        interpretation = None
        if fixing is not None:
            interpretation = await gh.ensure_fixed_unit(db, session, owner_id, organization_id)
            await db.commit()
        if interpretation is None:
            interpretation = await gh.interpretation_payload(db, session, owner_id, organization_id)
    if fixing is not None and body.unit and body.unit != fixing.fixed_unit:
        raise HTTPException(409, UNIT_FIXED.format(unit=fixing.fixed_unit, reason=fixing.fixed_unit_reason))
    body = body.model_copy(update={"unit_fixed": fixing is not None,
                                   "unit_fixed_reason": fixing.fixed_unit_reason if fixing else ""})
    # A WHOLE THERMAL MODEL is the stored check's to say, never the form's
    from meshpipeline.contracts.intake_formats import THERMAL_CHECK
    _stored_check = await asyncio.to_thread(_read_json, check_object_key(str(session_id), "scout.json")) or {}
    # VER-hold: THE PREVIEW IS NOBODY'S ANSWER - a Proceed on the stage's quick preview waits a little for the full
    # reading (re-read), and is held with one plain line while it is still to land (the stage holds it too)
    from meshpipeline.application import fea_check as _fc
    from meshpipeline.application.geometry_confirmation import preview_hold
    # OPUS'S PART (engineer_chat.owns): the stage is the route ownership stands on, no word rule reads shell, a flow
    # said in words or a missing inside here - Opus reads the words and asks itself (clean-out, 20 Dec)
    _owned = silent
    _opus_route = await asyncio.to_thread(_fc.opus_stage, session) if _owned else None
    _stage = _fc.stage_route(_stored_check, session.messages, opus=_opus_route)

    def _held_now() -> str:
        # CHAT-N8: the words for this route - an FEA part has walls to measure, no openings
        return preview_hold(_stored_check, time.time(), fea=_stage == _fc.STAGE_FEA)
    for _ in range(5):
        if not _held_now():
            break
        await asyncio.sleep(2.0)
        _stored_check = await asyncio.to_thread(_read_json, check_object_key(str(session_id), "scout.json")) or {}
    if (_held := _held_now()):
        raise HTTPException(409, _held)
    # AN FEA PART is the route's to say (Opus's on its part, the user's words otherwise), never the form's: the
    # part itself is meshed, so there is no fluid, no opening and no flow to confirm
    from meshpipeline.application import fea_check
    _fea = fea_check.stage_route(_stored_check, session.messages, opus=_opus_route) == fea_check.STAGE_FEA
    body = body.model_copy(update={
        "check_mode": THERMAL_CHECK if _stored_check.get("check_mode") == THERMAL_CHECK
        else fea_check.STAGE_FEA if _fea else ""})
    if body.check_mode == fea_check.STAGE_FEA:
        facts = _stored_check.get("facts") or {}
        _live = fea_check.check_live(_stored_check)
        # DECISION 1 (20 Dec): on Opus's part no word rule reads shell, a gap's way on or a thickness here - a 409 is the
        # file's shape alone, and fea_mesh_as is never settled "shell" from the words (that would hand the part away
        # from Opus by a word table: engineer_chat._stage_says_solid reads it)
        _words = None if _owned else session.messages
        blocked, _kind, way_out = fea_check.blocker(facts, _words, live=_live, opus=_owned)
        if blocked:
            # VERSION 1 MESHES ONE CLOSED SOLID AT A TIME: no guessing at how parts connect, and no
            # solid mesh of a surface - said with the way on, never a silent failure later
            raise HTTPException(409, f"{blocked} {way_out}".strip())
        # AN ASSEMBLY (several bodies): its parts and where they meet, as measured. HOW THEY ARE JOINED is not the
        # form's (the console sends no join, pair or size: clean-out, 20 Dec): on Opus's solid it is Opus's call
        # (its set_joints), and the older route (a shell or shell + solid, engines/fea_driver) joins by its own rule
        # when nothing is confirmed - bonded, small gaps joined, every pair by the rule (fea_check.confirmed_*)
        asm = fea_check.assembly_view(facts)
        body = body.model_copy(update={
            "parts_summary": (fea_check.parts_words(asm) or "several parts") if asm else "",
            "joints_summary": fea_check.joints_words(asm.get("interfaces")) if asm else "",
            # PLAN-fea-17: MEASURED and nothing touches - said on the card, never "bonded"
            "parts_apart": bool(asm and asm.get("measured") and asm.get("parts") and not asm.get("interfaces"))})
        # SHSTAGE-5: SHELL OR SOLID, SETTLED NOW - a shell only when the user's words asked for one (never the
        # form's: it has no pick), else a solid as before shell existed. The run never waits on the user after this.
        from meshpipeline.application import shell_check, surface_check
        # SURF-6: a surface file is a shell by what it is, at the thickness the user's words gave (None: not set)
        _view = surface_check.view(facts, _words, live=_live)
        if _view is None and not _owned:
            # (not on Opus's part: a shell Opus does not mesh is its set_route, and the part is then not its own)
            try:
                await asyncio.to_thread(shell_check.start_if_asked, str(session_id), owner_id, facts=facts,
                                        messages=session.messages, interpretation=interpretation)
            except Exception as exc:  # noqa: BLE001 - not started: the run still makes a said shell
                logger.warning("geometry confirm: the shell check was not started (%s)", type(exc).__name__)
            _view = await asyncio.to_thread(shell_check.view_for, str(session_id), facts, session.messages)
        _settled = shell_check.settle(_view)
        if _settled["mesh_as"] != "solid" and asm is not None:
            # the older route's joins, said as its rule makes them (nothing is written into the run for them)
            gaps = list(asm.get("gap_joins") or [])
            body = body.model_copy(update={
                "joined_by_rule": True,
                "gap_summary": ("Joined across small gaps: " + "; ".join(g["words"].split(" - ")[0] for g in gaps[:8])
                                + (f" and {len(gaps) - 8} more" if len(gaps) > 8 else "") + ".") if gaps else ""})
        if _settled["mesh_as"] == "solid":
            # BACKGROUND MID-SURFACE: settled solid - the mid-surface started when FEA was picked stops, quietly
            await asyncio.to_thread(shell_check.cancel_quietly, str(session_id))
        # SHSTAGE-8: the shell's elements - the form sends no pick: the notes and settings decide as the run reads
        # them; the declaration says which
        from meshpipeline.application import shell_elements
        _elements = {"words": ""}
        if _settled["mesh_as"] == "shell":
            _started = shell_elements.start(_words, standard=await _meshing_standard_of(organization_id))
            _elements = shell_elements.settle(_started)
        # CHAT-llm11: a model whose parts are set differently (this one solid, the rest shells) is said part by part -
        # never "one shell model" / "You asked for a shell mesh" over the user's own mix
        from meshpipeline.application import model_spec as _spec
        _mix = await asyncio.to_thread(_spec.plan_mix, session) if _settled["mesh_as"] != "solid" else ""
        body = body.model_copy(update={"fea_mesh_as": _settled["mesh_as"], "fea_mix_summary": _mix,
                                       "fea_shell_thickness_mm": (_view or {}).get("thickness_mm")
                                       if (_view or {}).get("surface") else None,
                                       "fea_mesh_as_picked": (f"{_settled['picked']} ({_settled['by']})"
                                                              if _settled["picked"] else ""),
                                       "mesh_as_summary": " ".join(w for w in (
                                           shell_check.mix_declaration_words(_mix) if _mix else
                                           shell_check.declaration_words(_settled), _elements["words"]) if w)})
        proposed = _stored_check.get("proposal") or {}
        body = body.model_copy(update={
            "input_kind": "solid-body", "flow": None, "openings": [], "seed_point_mm": None,
            "flow_axis": None, "extents": None, "grounded": False,
            "size_mm": body.size_mm or proposed.get("size_mm"),
            "scale_to_m": body.scale_to_m or proposed.get("scale_to_m") or facts.get("scale_to_m"),
            "bodies": fea_check.body_count(facts),
            "clean_summary": fea_check.declared_clean(facts, _words, opus=_owned)})
    elif body.check_mode == THERMAL_CHECK:
        # the panel sends only the detail level: a thermal model is always an assembly of solid
        # parts with the air among them, so its kind and flow are the server's to fill - and its
        # name and size are the file's, as the check read them
        proposed = _stored_check.get("proposal") or {}
        body = body.model_copy(update={
            "input_kind": "solid-assembly", "flow": "internal",
            "part": body.part or str(proposed.get("part") or "")[:80],
            "size_mm": body.size_mm or proposed.get("size_mm"),
            "scale_to_m": body.scale_to_m or proposed.get("scale_to_m")})
    elif body.input_kind is None or body.flow is None:
        raise HTTPException(422, "Say what the file is (input_kind) and whether the fluid flows "
                                 "through it or around it (flow).")
    if not body.check_mode and not _owned:
        # FLOW-said: a flow the user stated in words is never replaced by the preview's default, nor declared
        # through the part with its ends unknown - one plain line, the way on in it. Off Opus's part only: Opus
        # reads "through it" itself, sets the stage's flow (engineer/ws_tools/stage_flow) and asks for the ends
        from meshpipeline.application.geometry_confirmation import said_flow_held
        held = said_flow_held(body.flow, body.openings, _stored_check, session.messages)
        if held:
            raise HTTPException(409, held)
    if not body.check_mode and body.flow == "internal" and not _owned:
        # THE FLOW KIND BY RULE (INS-3): "through it" on a part with no inside to flow through, and
        # fewer than two openings on it, is asked about here - one plain question, with flowing
        # around it the one-click way out - never a job that can only fail. Off Opus's part only: there the
        # measured inside and openings are Opus's to read (the turn's part facts), and its card holds Proceed until
        # the inlet and outlet are known (card_press OPENINGS_FIRST) - no fixed question, no 409 dead end
        from meshpipeline.application.geometry_confirmation import flow_question
        _facts = _stored_check.get("facts") or {}
        question = flow_question(_facts.get("inside"), body.openings, _facts.get("surface"))
        if question:
            raise HTTPException(409, question)
    # THE LEAKS (INS-8): the check's proposal unless the user changed the size or switched it off;
    # nothing when the check found none, or the fluid flows around the part
    from meshpipeline.application.geometry_confirmation import leak_closing_answer
    _leaks = (_stored_check.get("facts") or {}).get("leaks") if body.flow == "internal" and not body.check_mode else None
    _size, _said = leak_closing_answer(_leaks, body.close_leaks_mm)
    body = body.model_copy(update={"close_leaks_mm": _size, "leaks_summary": _said})
    # WHAT THE USER'S OWN WORDS SET (SETUP-1): the ground, the direction, a yaw - said as theirs
    from meshpipeline.application.geometry_confirmation import check_said, setup_said
    # ON OPUS'S PART, WHAT THE STAGE SHOWED (api R1, wave 6): a check not named yet is served drawn again with what Opus
    # set (geometry_check.served_for_opus), so the scout's rule-written part doubt and fitting note never stood on the
    # stage - and the declaration Opus reads never says the check told the user lines it did not
    _shown = _stored_check
    if _owned:
        from meshpipeline.application.geometry_check import served_for_opus
        _shown = await asyncio.to_thread(served_for_opus, str(session_id), _stored_check)
    body = body.model_copy(update={"setup_said": setup_said(body, _shown.get("proposal")),
                                   "check_said": check_said(body, _shown.get("proposal"))})
    if body.input_kind == "solid-assembly" and not body.regions:
        # an assembly's regions are the file's, as the check read them: named in the declaration
        facts = (_read_json(check_object_key(str(session_id), "scout.json")) or {}).get("facts") or {}
        names = [str(n) for n in facts.get("source_regions") or [] if str(n).strip()]
        if names:
            body = body.model_copy(update={"regions": names})
    # WHY THE OPENINGS ARE WHAT THEY ARE, when the file declares them - said only while the user
    # kept the file's roles, so the declaration never claims the file said what the user changed
    from meshpipeline.application.geometry_confirmation import declared_reason_kept
    _scout = (_read_json(check_object_key(str(session_id), "scout.json")) or {}).get("facts") or {}
    _why = declared_reason_kept(_scout, body.openings)
    if _why:
        body = body.model_copy(update={"openings_reason": _why})
    current = str(interpretation.get("unit")) if interpretation else None
    corrected = body.unit if body.unit and body.unit != current else None
    if corrected is None and interpretation is None and silent:
        # (Opus asks for the unit in its own words and records it with its set_unit; the card holds Proceed meanwhile)
        raise HTTPException(409, UNIT_FIRST)
    if corrected is None and interpretation is None:
        # the numbers on the form are the file's own, read as millimetres until somebody says
        # otherwise; a declaration in a unit nobody named would bind the ports at the wrong scale
        # - and the chat asks for it, once, in the conversation itself: words typed next are read as its answer
        from meshpipeline.agents.intake import message as _msg
        try:
            _asked = await _msg.ask_unit_that_holds(session_id, owner_id, session_repo=SessionRepository(),
                                                    db_factory=get_db, logger=logger)
        except Exception:  # noqa: BLE001 - refused all the same, in the plain words
            logger.warning("geometry check: the unit question was not put in the chat - session=%s", session_id,
                           exc_info=True)
            _asked = ""
        raise HTTPException(409, _asked or UNIT_FIRST)
    scale = scale_to_metres(LengthUnit(corrected)) if corrected else float(interpretation["scale_to_metres"])  # type: ignore[index]
    body = in_confirmed_unit(body, scale)
    # the declaration says which unit the file is in, so the intake is told the scale in words
    in_force = corrected or (str(interpretation["unit"]) if interpretation else None)
    if in_force and body.unit != in_force:
        body = body.model_copy(update={"unit": in_force})
    if body.up_axis is None:
        # a form that did not say which way is up (a console from before the Up control) confirms
        # what the check proposed, so the declaration and the views go by the same axis
        from meshpipeline.application.geometry_check import stored_up_axis
        body = body.model_copy(update={"up_axis": stored_up_axis(str(session_id), confirmed=False)})
    # THE REFERENCE LENGTH FOLLOWS THE CONFIRMED AXIS. A form that turned the flow axis but kept
    # the length the check measured along its guessed axis (a console from before the box
    # followed the axis, or an API caller) would size the far field on the wrong length.
    # Only the check's own guess is changed: the stored check says what it proposed.
    from meshpipeline.application.geometry_confirmation import reference_length_along_the_flow, stored_lengths

    reference_note = ""
    if body.flow == "external" and not body.reference_length_typed:
        stored_size, proposed = stored_lengths(_read_json(check_object_key(str(session_id), "scout.json")), scale)
        body, reference_note = reference_length_along_the_flow(body, stored_size, proposed)
    message = confirmation_message(body)
    if renamed:
        message = f"{message} {renamed}"             # never silent: the chat shows it
    if reference_note:
        message = f"{message} {reference_note}"      # said in the declaration, never silent
    from meshpipeline.application.geometry_confirmation import repair_choice_sentence
    _repair_said = repair_choice_sentence(body.repair_goal, body.repair_auto_accept)
    if _repair_said:
        message = f"{message} {_repair_said}"        # the intake reads the form's repair choice
    patches = patches_from(body)

    # The stored copy goes first. If the store is down the user sees an error and nothing has
    # changed, so pressing the button again is safe; and a second press replaces, never repeats.
    # The copy an earlier confirmation stored is kept in hand, to be put back if this one fails.
    store = get_object_store()
    key = check_object_key(str(session_id), "confirmed.json")
    earlier = _stored_bytes(store, key)
    # the copy says the scale its sizes are in - the unit in force, which every length above was
    # re-read into - so a later change of unit re-reads it from that, never from a guess
    record = {"confirmed_at": time.time(), "owner_id": owner_id, "message": message,
              "patches": patches, **body.model_dump(), "scale_to_m": float(scale),
              "source_id": str(getattr(session, "geometry_source_id", "") or "")}
    ours = json.dumps(record).encode()
    _put_bytes(store, key, ours)

    try:
        async with get_db() as db:
            # the same tenant-scoped read every request-facing module uses; never the internal one
            session = await SessionRepository().get_for_owner(db, session_id, owner_id,
                                                              organization_id=organization_id)
            if session is None:
                raise HTTPException(404, "Session not found")
            if corrected:
                await gh.record_unit(db, session, owner_id, organization_id, corrected)
                logger.info("geometry check: the file's unit set to %s on the stage - session_id=%s",
                            corrected, session_id)
                # A run proposed under the old unit carried the old sizes: record_unit has the
                # intake authority withdraw it in this same transaction.
            session.input_kind = body.input_kind
            session.intake_patches = patches
            if not silent:
                # an amendment re-words the declaration where it stands; a confirm puts it last, as the newest answer
                from meshpipeline.application.geometry_confirmation import replace_declaration
                session.messages = (replace_declaration if body.amend else with_declaration)(session.messages,
                                                                                             message)
            await db.commit()
    except BaseException:
        # THE STORED COPY GOES BACK: the session never took the declaration (nor the unit), so a
        # copy that stayed would make the next read report a confirmation that did not land, and
        # the console would stop waiting for one.
        _take_back(store, key, ours=ours, earlier=earlier, session_id=str(session_id))
        raise
    logger.info("geometry check %s%s - session_id=%s openings=%d", "amended" if body.amend else "confirmed",
                " (silent: Opus's part)" if silent else "", session_id, len(body.openings))
    if silent:
        return {"ok": True, "message": "", "patches": patches, "next": None, **({"amended": True} if body.amend else {})}
    if body.amend:
        # A CHANGE AFTER THE CONFIRMATION moves nothing on: the intake already went on from the first one
        return {"ok": True, "message": message, "patches": patches, "amended": True, "next": None}
    # THE INTAKE PICKS UP FROM HERE. The hold left the conversation waiting on this button; one
    # ordinary chat turn, in the user's name, lets the intake ask what is still missing. A turn
    # that fails leaves the confirmation in place; the user's next message runs it again.
    from meshpipeline.pipeline import opus_run as _OR
    await asyncio.to_thread(_OR.never_on_opus, "the intake's turn after the confirm (api/v1/geometry CONTINUE_TEXT)",
                            session)
    nxt = None
    try:
        from meshpipeline.api.schemas.chat import ChatMessageIn
        from meshpipeline.api.v1.chat import chat_message
        turn = await chat_message(ChatMessageIn(session_id=session_id, content=CONTINUE_TEXT),
                                  owner_id=owner_id, organization_id=organization_id)
        nxt = turn.model_dump(mode="json")
    except Exception as exc:  # noqa: BLE001 - the confirmation stands; the next message resumes
        logger.warning("geometry check: the intake could not continue after confirm (%s: %s) - session_id=%s",
                       type(exc).__name__, exc, session_id)
    return {"ok": True, "message": message, "patches": patches, "continued_with": CONTINUE_TEXT, "next": nxt}
