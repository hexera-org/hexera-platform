# Responsibility: Serve a part's builds over HTTP (workspace A1, contract workspace-v1 8.1): the builds list and one build,
#   a build's downloads, the facts plots can use, a plot's points, how one mesh's elements are spread, and the build's
#   graph (what it really did, stage by stage: application/build_graph).
# Boundaries: transport only. Every read is the caller's own part (deps.part_session first). The ledger is
#   application/build_ledger's (its read runs the backfill, so every job of the part is a numbered build); the plot data
#   is application/build_ledger_data's. An empty part is {"builds": []} with a 200; a missing build is a 404 in words.
# Collaborates with: api/v1/workspace/deps.py, application/build_ledger.py, application/build_ledger_data.py,
#   api/v1/simulation.py (a job's artifacts and its viewer data), application/job_service.py (signed links).
from __future__ import annotations

import asyncio
import logging
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from meshpipeline.api.security import owner_dep
from meshpipeline.api.v1.workspace.deps import Part, part_session
from meshpipeline.application.run_facts import mesher_of_job
from meshpipeline.persistence.session import get_db

logger = logging.getLogger(__name__)
router = APIRouter()

#: the fields the list leaves out (contract 8.2)
_FULL_ONLY = ("steps", "tries", "pictures")


async def _builds(part: Part) -> list[dict]:
    from meshpipeline.application import build_ledger as BL
    from meshpipeline.application.build_slots import aplace
    got = await BL.alist_builds(str(part.session_id))
    # each family's or study's mesh with its slot and try (the console's build picker groups by them)
    return await aplace(str(part.session_id), [b.model_dump(mode="json", by_alias=True) for b in got])


async def _build(part: Part, n: int) -> dict:
    found = next((b for b in await _builds(part) if b["number"] == int(n)), None)
    if found is None:
        raise HTTPException(404, "This part has no such build.")
    return found


def _job_id(build: dict) -> uuid.UUID:
    if not build.get("job_id"):
        raise HTTPException(404, "This build has no mesh yet.")
    return uuid.UUID(build["job_id"])


def _prefetch(builds: list[dict]) -> None:
    """THE BACKFILL ON READ (19 Dec): a family or study build delivered before its worker kept its 3D view has it made
    from its kept mesh now, in the background, so it is there when it is opened (application/build_mesh)."""
    from meshpipeline.application.build_mesh import prefetch_soon
    try:
        prefetch_soon(builds)
    except Exception:  # noqa: BLE001 - the list is the answer; the backfill is asked again on the next read
        logger.info("builds list: the backfill was not started", exc_info=True)


@router.get("/parts/{sid}/builds")
async def list_builds(part: Part = Depends(part_session)):
    """The part's builds in number order, without steps, tries and pictures."""
    builds = await _builds(part)
    _prefetch(builds)
    return {"builds": [{k: v for k, v in b.items() if k not in _FULL_ONLY} for b in builds]}


@router.get("/parts/{sid}/builds/{n}")
async def get_build(n: int, part: Part = Depends(part_session)):
    return await _build(part, n)


@router.get("/parts/{sid}/builds/{n}/outputs")
async def build_outputs(n: int, part: Part = Depends(part_session)):
    """This build's downloads: the mesh files, the bundle, the reports, each with a fresh signed link."""
    outputs, _fr = await _outputs_and_result(part, await _build(part, n))
    return {"outputs": outputs}


async def _outputs_and_result(part: Part, build: dict) -> tuple[list[dict], dict | None]:
    """The build's offered downloads and its job's stored final result (None for a study build, which has no job)."""
    from meshpipeline.api.v1 import simulation as SIM
    from meshpipeline.application.job_service import JobService

    svc = JobService()
    if not build.get("job_id"):
        if not build.get("study_id"):
            return [], None
        # a study build's downloads, kept by its worker as a job's (application/study_workers.keep_outputs)
        from meshpipeline.application.study_workers import study_outputs
        engine, rows = await asyncio.to_thread(study_outputs, str(build["study_id"]), int(build["number"]))
        return await _outputs(svc, engine, rows), None
    async with get_db() as db:
        job = await svc.get_job(db, _job_id(build), part.owner_id, organization_id=part.organization_id)
        if job is None or SIM._is_cancelled(job):
            return [], None
        fr, engine = job.final_result if isinstance(job.final_result, dict) else {}, mesher_of_job(job)
        rows = [(a.artifact_type, str(getattr(a, "logical_key", "") or ""), a.storage_key, a.size_bytes)
                for a in sorted(job.artifacts or [], key=SIM._menu_rank)]
    return await _outputs(svc, engine, rows), fr


async def _outputs(svc, engine: str, rows) -> list[dict]:
    """The offered downloads among stored files, each with its label and a fresh signed link."""
    from meshpipeline.api.v1 import simulation as SIM
    from meshpipeline.application import build_ledger_data as WD
    outputs = []
    for t, key, storage_key, size in rows:
        kind = WD.output_kind(getattr(t, "value", str(t)), key)
        if kind is None:
            continue
        outputs.append({"kind": kind, "label": SIM._artifact_label(t, engine, key),
                        "name": str(storage_key or "").rsplit("/", 1)[-1] or None,
                        "bytes": int(size) if size is not None else None,
                        "url": await svc.signed_url(storage_key, size)})
    return outputs


def _labelled(engine: str, rows) -> list[dict]:
    """The offered downloads among stored files, each with its label and size (no link: the graph only names them)."""
    from meshpipeline.api.v1 import simulation as SIM
    from meshpipeline.application import build_ledger_data as WD
    out = []
    for t, key, storage_key, size in rows:
        kind = WD.output_kind(getattr(t, "value", str(t)), key)
        if kind is not None:
            out.append({"kind": kind, "label": SIM._artifact_label(t, engine, key),
                        **({"name": str(storage_key).rsplit("/", 1)[-1]} if storage_key else {}),
                        **({"bytes": int(size)} if size is not None else {})})
    return out


async def _job_records(part: Part, build: dict, *, links: bool = True) -> tuple[dict | None, list[dict], set[str]]:
    """(the job's repair section, its delivered files each with a fresh signed link, the logical keys of its stored
    files) for the graph: (None, [], set()) for a build with no job, a job not this part's or a stopped one."""
    from meshpipeline.api.v1 import simulation as SIM
    from meshpipeline.application.job_service import JobService
    svc = JobService()
    if not build.get("job_id"):
        if not build.get("study_id"):
            return None, [], set()
        from meshpipeline.application.study_workers import study_outputs
        engine, rows = await asyncio.to_thread(study_outputs, str(build["study_id"]), int(build["number"]))
        return None, (await _outputs(svc, engine, rows) if links else _labelled(engine, rows)), set()
    async with get_db() as db:
        job = await svc.get_job(db, _job_id(build), part.owner_id, organization_id=part.organization_id)
        if job is None:
            return None, [], set()
        fr = job.final_result if isinstance(job.final_result, dict) else {}
        repair = fr.get("repair") if isinstance(fr.get("repair"), dict) else None
        if SIM._is_cancelled(job):
            return repair, [], set()
        engine = mesher_of_job(job)
        rows = [(a.artifact_type, str(getattr(a, "logical_key", "") or ""), a.storage_key, a.size_bytes)
                for a in sorted(job.artifacts or [], key=SIM._menu_rank)]
    keys = {key for _t, key, _sk, _size in rows if key}
    # (no link while the build runs: its files are not final)
    if links and build.get("status") != "building":
        outputs = await _outputs(svc, engine, rows)
    else:
        outputs = _labelled(engine, rows)
    return repair, outputs, keys


def _stored_check_views(sid: str) -> set[str]:
    """Which of the part's check views the scout stored (skin, edge health): one existence call each."""
    from meshpipeline.application.geometry_check import check_object_key
    from meshpipeline.cad.edge_health import OBJECT_NAME
    from meshpipeline.contracts.object_storage import get_object_store
    out = set()
    try:
        store = get_object_store()
        for kind, name in (("cad_skin", "skin.json"), ("findings", OBJECT_NAME)):
            if store.exists(object_key=check_object_key(sid, name)):
                out.add(kind)
    except Exception:  # noqa: BLE001 - a view is a courtesy: the graph stands without it
        logger.info("build graph: the check views were not looked up", exc_info=True)
    return out


def view_refs(sid: str, build: dict, *, check_views: set[str], job_keys: set[str], outputs: list[dict],
              light: dict | None = None) -> dict:
    """The stored views of the part at each step, view kind -> url (application/build_graph_detail.VIEW_KINDS): the
    check's skin and its findings, the repair's before/after, and - once the build delivered a mesh - its surface,
    its section and its quality colours (the surface payload's per-face quality fields)."""
    from meshpipeline.application.repair_viewer import REPAIR_VIEWER_LOGICAL_KEY
    from meshpipeline.engines.fea_section import SECTION_LOGICAL_KEY
    refs = {}
    if "cad_pictures" in check_views:
        refs["cad_pictures"] = f"/api/v1/geometry/{sid}/check"       # its `pictures`: the part as read, signed
    if "cad_skin" in check_views:
        refs["cad_skin"] = f"/api/v1/geometry/{sid}/check/skin"
    if "findings" in check_views:
        refs["findings"] = f"/api/v1/geometry/{sid}/check/edge-health"
    job = str(build.get("job_id") or "")
    if job and REPAIR_VIEWER_LOGICAL_KEY in job_keys:
        refs["repair_surfaces"] = f"/api/v1/simulation/{job}/repair/surfaces"
    if build.get("status") != "building" and any(o.get("kind") == "mesh" for o in outputs):
        n = build.get("number")
        refs["surface_mesh"] = f"/api/v1/parts/{sid}/builds/{n}/surface"
        refs["quality_colours"] = f"/api/v1/parts/{sid}/builds/{n}/surface"
        if job and SECTION_LOGICAL_KEY in job_keys:
            refs["section"] = f"/api/v1/simulation/{job}/section.bin"
    if light:
        # THE LIGHT VIEWS of every build of the run, each stored as its step ended (render/stage_views; `light` its index {build: {file: bytes}}):
        # "<kind>@<build id>" -> its file's route, for each kind whose file that build kept
        from meshpipeline.application.build_graph_detail import LIGHT_KINDS
        n = build.get("number")
        for bid, files in light.items():
            for kind, (name, _owners) in LIGHT_KINDS.items():
                if name in files:
                    refs[f"{kind}@{bid}"] = f"/api/v1/parts/{sid}/builds/{n}/stage-views/{bid}/{name}?v={files[name]}"
    return refs


async def build_graph_of(part: Part, build: dict, *, check: dict | None = None, checked: bool = False,
                         check_views: set[str] | None = None, links: bool = True) -> dict:
    """THE BUILD GRAPH of one build (application/build_graph): its ledger row, its run's trace and event log, the part's
    geometry check, the job's repair section and files, and which views of the part are stored. `check`/`checked`: the
    part's check already read (a study's builds share it), `check_views` likewise; `links`: sign the files' links (a
    family's canvas names them only). Every record is optional: one not
    there is a smaller graph, never an error."""
    from datetime import UTC, datetime

    from meshpipeline.application import build_graph as BG
    job = str(build.get("job_id") or "")
    sid = str(part.session_id)
    if not checked:
        check = await asyncio.to_thread(BG.read_check, sid)
    if check_views is None:
        check_views = await asyncio.to_thread(_stored_check_views, sid)
    trace, events, (repair, outputs, keys) = await asyncio.gather(
        asyncio.to_thread(BG.read_trace, job) if job else asyncio.sleep(0, None),
        BG.aevents(job) if job else asyncio.sleep(0, []),
        _job_records(part, build, links=links))
    if (check or {}).get("snapshots"):
        check_views = {*check_views, "cad_pictures"}
    light = looks = None
    if job:
        from meshpipeline.render import stage_looks as SL
        from meshpipeline.render.stage_views import read_index
        light, looks = await asyncio.gather(asyncio.to_thread(read_index, job), asyncio.to_thread(SL.read, job))
    refs = view_refs(sid, build, check_views=check_views, job_keys=keys, outputs=outputs, light=light)
    return BG.graph_of(build, trace=trace, events=events, check=check, repair=repair, outputs=outputs,
                       now=datetime.now(UTC), views=refs, looks=looks)


@router.get("/parts/{sid}/builds/{n}/graph")
async def build_graph(n: int, part: Part = Depends(part_session)):
    """What this build really did, as the pipeline canvas draws it: its stages in order (tool and version, status,
    times, inputs, checks, outputs, the mesher's own steps, log lines, pictures) and the wires between them. While it
    runs, its running stage follows the run's own events: read again on the run's pushes."""
    return await build_graph_of(part, await _build(part, n))


@router.get("/parts/{sid}/builds/{n}/stage-views/{build_id}/{name}")
async def build_stage_view(n: int, build_id: str, name: str, part: Part = Depends(part_session)):
    """One step's light view of one round of this build (render/stage_views: its surface with quality, the mesh cut
    open, the far field, the layers), gzipped JSON as stored. Caller: the build graph's node views, drawn by
    js/workspace/pipeline/stage_views_light.js. Kept only as a
    step ends, so one of a running build is a finished step's, never a partial mesh."""
    from fastapi.responses import StreamingResponse

    from meshpipeline.artifact_keys import stage_view_key
    from meshpipeline.contracts.object_storage import get_object_store
    from meshpipeline.render.stage_views import BUILD_ID_RE, FILES
    if name not in FILES or not BUILD_ID_RE.match(build_id):
        raise HTTPException(404, "There is no such view of this build.")
    build = await _build(part, n)
    job = _job_id(build)
    try:
        data = await asyncio.to_thread(get_object_store().open_pieces,
                                       object_key=stage_view_key(str(job), build_id, name))
    except Exception as exc:  # noqa: BLE001 - not kept (an older run, a view that was not made)
        raise HTTPException(404, f"Build #{int(n)} kept no {name.replace('_', ' ')} view of that round.") from exc
    return StreamingResponse(data, media_type="application/json",
                             headers={"Content-Encoding": "gzip", "Cache-Control": "private, max-age=3600"})


@router.get("/parts/{sid}/fields")
async def part_fields(part: Part = Depends(part_session)):
    """The facts plots can use on this part: every key at least one build has."""
    from meshpipeline.application import build_ledger_data as WD
    return {"fields": WD.fields_of(await _builds(part))}


@router.post("/parts/{sid}/series")
async def part_series(spec: dict = Body(...), part: Part = Depends(part_session),
                      _owner: str = Depends(owner_dep)):
    """One plot's points (body: PlotSpec), from the builds' facts and checks. `_owner`: part_session checks the
    owner already (FastAPI runs owner_dep once per request); named here so every POST route states its auth."""
    from pydantic import ValidationError

    from meshpipeline.application import build_ledger_data as WD
    from meshpipeline.contracts.workspace import PlotSpec

    try:
        plot = PlotSpec.model_validate(spec).model_dump()
    except ValidationError as exc:
        raise HTTPException(422, "This is not a plot the workspace can draw: "
                            + "; ".join(str(e.get("msg", "")) for e in exc.errors()[:3])) from exc
    return WD.series_of(plot, await _builds(part))


async def _spreads(build: dict) -> dict:
    from meshpipeline.application.build_spreads import spreads_for
    try:
        return await spreads_for(build)
    except Exception as exc:  # noqa: BLE001 - the store is a dependency, never the caller's fault
        logger.warning("spreads unreadable for build %s: %s", build.get("number"), type(exc).__name__)
        raise HTTPException(503, "The mesh's numbers are not reachable right now. Try again in a moment.") from exc


@router.get("/parts/{sid}/builds/{n}/spreads")
async def build_spreads(n: int, part: Part = Depends(part_session)):
    """How this build's elements are spread over every number measured on them: counts only, however big the mesh."""
    return await _spreads(await _build(part, n))


@router.get("/parts/{sid}/builds/{n}/histogram")
async def build_histogram(n: int, measure: str = Query("scaled_jacobian", max_length=64),
                          part: Part = Depends(part_session)):
    """One measure's histogram from the delivered mesh's stored spread (the bars the viewer draws)."""
    from meshpipeline.api.v1 import simulation as SIM
    from meshpipeline.application import build_ledger_data as WD
    from meshpipeline.application import build_mesh as BM

    build = await _build(part, n)
    m = BM.mesh_of(build)
    kept = None if m is not None and m.job_id else await _spreads(build)
    data: dict = {}
    try:
        if m is not None and m.job_id:
            data = await SIM._viewer_data(_job_id(build), part.owner_id, organization_id=part.organization_id)
        elif m is not None:
            # a study build's own view, when kept; never waited for here (its kept spread answers meanwhile)
            data = await BM.aviewer_payload(m, wait_s=0) or {}
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
    except Exception:  # noqa: BLE001 - a study build's view not there or not readable: its kept spread answers
        logger.info("histogram: the view of build #%s was not read", int(n), exc_info=True)
    got = await asyncio.to_thread(WD.histogram_of, (data or {}).get("surface") or {}, measure)
    if got is None:
        # a number with no limit has no bars in the viewer, and a study build no viewer mesh: its own spread
        kept = kept or await _spreads(build)
        got = next((m for m in kept["measures"] if m["measure"] == measure), None)
    if got is None:
        raise HTTPException(404, f"This build has no measured spread of {measure.replace('_', ' ')}.")
    return got


def _numbers(raw: str | None, own: int) -> list[int]:
    out: list[int] = []
    for bit in str(raw or "").split(","):
        bit = bit.strip()
        if bit.isdigit() and int(bit) != own and int(bit) not in out:
            out.append(int(bit))
    return out


async def _metrics_of(part: Part, n: int) -> list[dict]:
    """Build #n's colour-by measures (render/quality_metrics.available: each one's range and which way is better), []
    when its view cannot be read now (the panel then shows the spreads without a worst value)."""
    from meshpipeline.api.v1.workspace import surface as SURF
    from meshpipeline.render import quality_metrics as QM
    try:
        m = await SURF._mesh_of(str(part.session_id), n)
        surface = await SURF._surface_of(m)
        return await asyncio.to_thread(QM.available, surface)
    except HTTPException:
        return []
    except Exception:  # noqa: BLE001 - one section of the panel is never worth the rest
        logger.info("details: the measures of build #%s were not read", n, exc_info=True)
        return []


@router.get("/parts/{sid}/builds/{n}/details")
async def build_details(n: int, vs: str | None = Query(None, max_length=4000), part: Part = Depends(part_session)):
    """WHAT THE COMPARE PANEL SAYS ABOUT ONE SELECTED MESH (application/build_details): elements and nodes, each
    measure's worst value, limit, share past it and a small histogram, sizes, time, mesher, the settings that differ
    from the builds in `vs` (comma-separated numbers: the others being compared), the verdict and the files. A section
    with no data is left out."""
    from meshpipeline.application.build_details import details_of

    builds = await _builds(part)
    build = next((b for b in builds if b["number"] == int(n)), None)
    if build is None:
        raise HTTPException(404, f"This part has no build #{int(n)}.")
    want = _numbers(vs, int(n))
    others = [b for b in builds if b["number"] in want]
    spreads = None
    if build.get("status") != "building":
        try:
            spreads = await _spreads(build)
        except HTTPException:
            spreads = None
    metrics = await _metrics_of(part, int(n)) if build.get("status") != "building" else []
    try:
        outputs, fr = await _outputs_and_result(part, build)
    except HTTPException:
        outputs, fr = [], None
    except Exception:  # noqa: BLE001 - the files are one section; the rest still answers
        logger.info("details: the files of build #%s were not read", int(n), exc_info=True)
        outputs, fr = [], None
    return details_of(build, others=others, spreads=spreads, metrics=metrics, outputs=outputs, final_result=fr)
