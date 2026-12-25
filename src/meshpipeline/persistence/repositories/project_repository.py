# Responsibility: Read the rows the Projects list is built from, and write a project's name.
# Owns: which columns those reads select. A run carries two big records (its dispatch payload and its final record), each
#       unpacked whole for every key read from it, so that is what a list costs: `parts` and `places` cover the tenant's
#       whole history and open neither, `runs` opens both, for the runs of the projects that are shown and no others.
# Boundaries: rows only; grouping, titles and wording are application/projects.py's. Every read is tenant-scoped.
from __future__ import annotations

import uuid

from sqlalchemy import Text, any_, bindparam, case, cast, column, func, or_, select, true, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from meshpipeline.persistence.models import ChatSession, GeometrySource, PartBuild, SimulationJob
from meshpipeline.persistence.repositories import tenant_scope

#: The keys of a job's final record the list's words are read from (final_result.review_outcome_of and
#: api/v1/simulation.mesh_kind_of). Only these leave the database.
FINAL_KEYS = ("status", "reviewer_verdict", "requirement_caveats", "failure_category", "purpose", "mesh_size")


def _keys(record, name: str, **kinds):
    """The named keys of a run's record as columns. The record is unpacked for its kind and once for all of the keys; a
    key read on its own (`->`) unpacks it again each time. A record that is no object (a purged payload is a JSON null)
    has none of them."""
    whole = case((func.jsonb_typeof(record) == "object", record), else_=None)
    return (func.jsonb_to_record(whole).table_valued(*(column(k, t) for k, t in kinds.items()), name=name)
            .render_derived(with_types=True).lateral())


def _session_of_run(named):
    """The chat session a run belongs to: the one its dispatch payload names (`named`). The build ledger has it beside the
    run, so the payload is opened only for a run the ledger does not know."""
    return func.coalesce(cast(PartBuild.session_id, Text), named)


def _build_k():
    """THE PICKER'S BUILD NUMBER of a run's build ("Build k", application/build_slots.picker_names; the console's
    workspace/builds/picker.js groupBuilds): the part's builds grouped the way they were made, a single mesh one group
    and a family or study one group placed by its first row, numbered in that order. A run is a job, so its build is a
    single mesh (a family's or study's mesh has no job): k = the part's single builds up to it + the families and
    studies started before it. NULL for a run with no build, or a build inside a study (not named here)."""
    other = aliased(PartBuild)
    singles = (select(func.count()).where(other.session_id == PartBuild.session_id, other.study_id.is_(None),
                                          other.number <= PartBuild.number).scalar_subquery())
    groups = (select(func.count(func.distinct(other.study_id)))
              .where(other.session_id == PartBuild.session_id, other.study_id.is_not(None),
                     other.number < PartBuild.number).scalar_subquery())
    return case((PartBuild.number.is_not(None) & PartBuild.study_id.is_(None), singles + groups), else_=None)


class ProjectRepository:
    async def runs(self, db: AsyncSession, owner_id: str, ids: list[uuid.UUID], *,
                   organization_id: str = "") -> list:
        """The tenant's runs among `ids`, newest first, one lean row each: what a run's line in the list says."""
        payload = _keys(SimulationJob.dispatch_payload, "payload", session_id=Text(), purpose=Text(), domain=Text())
        final = _keys(SimulationJob.final_result, "final", **{key: JSONB() for key in FINAL_KEYS})
        statement = (
            select(SimulationJob.id, SimulationJob.status, SimulationJob.created_at, SimulationJob.ended_at,
                   SimulationJob.current_attempt, SimulationJob.failed_reason,
                   SimulationJob.dispute_operation_key.is_not(None).label("is_rerun"),
                   _session_of_run(payload.c.session_id).label("session_id"), payload.c.purpose,
                   func.jsonb_build_object(*(x for key in FINAL_KEYS for x in (key, final.c[key]))).label("final"),
                   GeometrySource.original_filename.label("file"),
                   func.coalesce(ChatSession.domain, func.nullif(payload.c.domain, "")).label("label"),
                   PartBuild.number.label("build_number"),
                   _build_k().label("build_k"))
            .outerjoin(GeometrySource, GeometrySource.id == SimulationJob.geometry_source_id)
            .outerjoin(ChatSession, ChatSession.job_id == SimulationJob.id)
            .outerjoin(PartBuild, PartBuild.job_id == SimulationJob.id)
            .outerjoin(payload, true()).outerjoin(final, true())
            .where(SimulationJob.id == any_(bindparam("ids", ids, type_=ARRAY(UUID(as_uuid=True)))),
                   tenant_scope.scope(SimulationJob, owner_id=owner_id, organization_id=organization_id))
            .order_by(SimulationJob.created_at.desc(), SimulationJob.id.desc()))
        return list((await db.execute(statement)).all())

    async def places(self, db: AsyncSession, owner_id: str, *, organization_id: str = "") -> list:
        """Every run of the tenant, newest first, as small as it goes: the chat session it belongs to, its file, and what
        changes when the run does."""
        session = _session_of_run(SimulationJob.dispatch_payload["session_id"].astext)
        statement = (
            select(SimulationJob.id, SimulationJob.created_at, session.label("session_id"),
                   GeometrySource.original_filename.label("file"), SimulationJob.status, SimulationJob.ended_at,
                   SimulationJob.current_attempt, SimulationJob.updated_at, PartBuild.number.label("build_number"))
            .outerjoin(PartBuild, PartBuild.job_id == SimulationJob.id)
            .outerjoin(GeometrySource, GeometrySource.id == SimulationJob.geometry_source_id)
            .where(tenant_scope.scope(SimulationJob, owner_id=owner_id, organization_id=organization_id))
            .order_by(SimulationJob.created_at.desc(), SimulationJob.id.desc()))
        return list((await db.execute(statement)).all())

    async def parts(self, db: AsyncSession, owner_id: str, *, organization_id: str = "") -> list:
        """The tenant's parts (a conversation with a part in it, or one the user named)."""
        statement = (
            select(ChatSession.id, ChatSession.name, ChatSession.domain, ChatSession.created_at,
                   ChatSession.updated_at, GeometrySource.original_filename.label("file"))
            .outerjoin(GeometrySource, GeometrySource.id == ChatSession.geometry_source_id)
            .where(tenant_scope.scope(ChatSession, owner_id=owner_id, organization_id=organization_id),
                   or_(ChatSession.geometry_source_id.is_not(None), ChatSession.name.is_not(None))))
        return list((await db.execute(statement)).all())

    async def part(self, db: AsyncSession, session_id: uuid.UUID, owner_id: str, *,
                   organization_id: str = ""):
        """One part's row, as `parts` reads it, when it is the caller's; else None."""
        statement = (
            select(ChatSession.id, ChatSession.name, ChatSession.domain, ChatSession.created_at,
                   ChatSession.updated_at, GeometrySource.original_filename.label("file"))
            .outerjoin(GeometrySource, GeometrySource.id == ChatSession.geometry_source_id)
            .where(ChatSession.id == session_id,
                   tenant_scope.scope(ChatSession, owner_id=owner_id, organization_id=organization_id)))
        return (await db.execute(statement)).first()

    async def rename(self, db: AsyncSession, session_id: uuid.UUID, owner_id: str, *, organization_id: str = "",
                     name: str | None) -> bool:
        """Set the part's name (None = called after its file again). False when the part is not the caller's.
        The part keeps its place in the list: a rename is not activity (updated_at is written back as it was)."""
        result = await db.execute(
            update(ChatSession)
            .where(ChatSession.id == session_id,
                   tenant_scope.scope(ChatSession, owner_id=owner_id, organization_id=organization_id))
            .values(name=name, updated_at=ChatSession.updated_at)
            .execution_options(synchronize_session=False))
        return bool(result.rowcount)


__all__ = ["FINAL_KEYS", "ProjectRepository"]
