# Responsibility: A SOLID'S INSIDE FOR A BUILD THAT KEPT NONE (22 Dec: a solid over 2 M elements built before that day, and
#   every study or family build, showed a hollow part and asked for a rebuild): the first time Section is asked for, a
#   worker makes the section file from the mesh the build stored, and keeps it beside the mesh for good.
# Owns: where a build's section file is (ainside_key), asking for it once, what is said while it is made or cannot be,
#   and the making (make_inside).
# Boundaries: it reads the build's own stored mesh and view and changes neither. The API only asks: reading a mesh of
#   millions of elements is a worker's. The file is engines/fea_section's, the mesh reading engines/gmsh/msh_file's, the
#   figures engines/fea_view_quality's. A flow mesh's inside is made with its delivery (application/flow_inside); here it
#   is made from the stored case only when that one was lost with its worker.
# Collaborates with: application/build_mesh.py (where a build's files are, and the marks), api/v1/mesh_reply.py (serves),
#   adapters/pipeline_execution/celery.py (the task), runtime/composition.py (installs it).
from __future__ import annotations

import asyncio
import base64
import logging
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.application import build_mesh as BM
from meshpipeline.application import flow_inside, inside_on_machine
from meshpipeline.application.build_mesh import BuildMesh
from meshpipeline.contracts import mesh_execution
from meshpipeline.engines.fea_section import SECTION_FILE
from meshpipeline.engines.flow_section import INSIDE_FILE
from meshpipeline.persistence.models import ArtifactType

logger = logging.getLogger(__name__)

#: the file made here (never the delivered one's name: an attempt that delivered nothing can have left one of those)
MADE_FILE = "viewer_section.made.bin.gz"
#: the mark of an ask: its time, and what came of it when no file did
ASKED = "viewer_section.asked.json"
#: an ask that nothing came of is made again after this long (the worker went away with it)
ASK_AGAIN_S = 15 * 60
#: ...and one that failed as soon as someone could have read why
FAILED_AGAIN_S = 30

NO_MESH = "This build kept no mesh to look inside of."
STORED_WITHOUT = "This mesh was stored without its inside. A new build has it."
NOT_TETS = "Only a mesh of tetrahedra can be shown from the inside so far."
NO_ROOM = "The server has no memory free for a mesh of this size right now."
NOT_READ = "Its stored mesh could not be read."
NOT_ASKED = "The server could not be asked to make it."

#: what packing a solid holds in memory, for each of its elements and points (measured on a 1,547,437-element one)
_PACK_BYTES = 170


class InsideBeingMade(Exception):
    """A worker is making the file; ask again in a moment."""


class InsideNotMade(Exception):
    """It could not be made this time; the message is why, in plain words."""


class NoInside(Exception):
    """This build has none, and never will; the message is why, in plain words."""


Maker = Callable[..., Any]
"""maker(*, job_id, study_id, build) -> queues make_inside on a worker."""

_maker: Maker | None = None


def use_maker(maker: Maker | None) -> Maker | None:
    """Install how a section file is asked for (runtime/composition: the build_inside task). Returns the old one."""
    global _maker
    old, _maker = _maker, maker
    return old


async def ainside_key(m: BuildMesh) -> str:
    """The build's section file in the store: the one delivered with it, else the one made since, else asked for now
    (InsideBeingMade, InsideNotMade, NoInside). A flow mesh has the one made as it was delivered (application/
    flow_inside); one lost with its worker is made from the case it stored, and a mesh from before has none."""
    flow = False
    if m.job_id:
        import uuid

        from meshpipeline.engines.fea_section import SECTION_LOGICAL_KEY
        from meshpipeline.persistence.repositories.artifact_repository import ArtifactRepository
        from meshpipeline.persistence.session import get_db
        async with get_db() as db:
            rows, job = ArtifactRepository(), uuid.UUID(m.job_id)
            row = await rows.get_by_logical_key(db, job, SECTION_LOGICAL_KEY)
            bundle = await rows.get_by_logical_key(db, job, ArtifactType.mesh_bundle.value) if row is None else None
        if row is not None:
            return str(row.storage_key)
        flow = bundle is not None and Path(str(bundle.storage_key)).name in _flow_bundles()
    return await asyncio.to_thread(_made_or_asked, m, flow)


def _flow_bundles() -> set[str]:
    """The case archives the flow meshers deliver: what tells a flow mesh's build in the store."""
    from meshpipeline.engines.cfd_exports import ENGINES
    from meshpipeline.engines.registry import get_spec
    return {d.bundle for d in (get_spec(e).deliverable for e in ENGINES) if d is not None}


def _of_flow(m: BuildMesh) -> bool:
    from meshpipeline.application.study_workers import study_outputs
    from meshpipeline.engines.cfd_exports import ENGINES
    return study_outputs(m.study_id, m.number)[0] in ENGINES


def _of_flow_mesh(m: BuildMesh, flow: bool) -> bool:
    """Whether a flow mesh's file is to be asked for: it was begun as its mesh was delivered, and lost with its worker.
    False for a solid's. Raises for one that is on its way, cannot be made, or was never begun."""
    begun = BM.mark_of(m, flow_inside.MARK)
    if begun.get("none"):
        raise NoInside(str(begun["none"]))
    if begun and flow_inside.at_work(begun):
        raise InsideBeingMade(m.label)
    if not begun and (flow or (m.study_id and _of_flow(m))):
        raise NoInside(STORED_WITHOUT)
    return bool(begun)


def _made_or_asked(m: BuildMesh, flow: bool = False) -> str:
    for name in (INSIDE_FILE, MADE_FILE) if m.job_id else (INSIDE_FILE, SECTION_FILE, MADE_FILE):
        if BM._store().exists(object_key=m.key(name)):
            return m.key(name)
    flow = _of_flow_mesh(m, flow)
    mark = BM.mark_of(m, ASKED)
    if mark.get("no_tets"):
        raise NoInside(NOT_TETS)
    age = time.time() - float(mark.get("at") or 0)
    if mark.get("failed") and age < FAILED_AGAIN_S:
        raise InsideNotMade(str(mark["failed"]))
    if mark.get("failed") or age >= ASK_AGAIN_S:
        if _maker is None or not (case_key(m) if flow else _mesh_key(m)):
            raise NoInside(flow_inside.NOT_MADE if flow else NO_MESH)
        _put_mark(m, {})
        try:
            _maker(job_id=m.job_id, study_id=m.study_id, build=int(m.number))
        except Exception as exc:  # noqa: BLE001 - the queue is a dependency: the page says it and offers another go
            logger.warning("build inside: the inside of %s could not be asked for", m.label, exc_info=True)
            not_made(m, NOT_ASKED)
            raise InsideNotMade(NOT_ASKED) from exc
        logger.info("build inside: the inside of %s was asked to be made from its stored mesh", m.label)
    raise InsideBeingMade(m.label)


def _put_mark(m: BuildMesh, body: Mapping[str, Any]) -> None:
    from meshpipeline.render.grid_payload import put_json_at
    put_json_at(m.key(ASKED), {"at": time.time(), **body})


def not_made(m: BuildMesh, why: str) -> None:
    """What was asked for did not come of it; `why` is for the page, which may ask again (FAILED_AGAIN_S)."""
    _put_mark(m, {"failed": why})


def _mesh_key(m: BuildMesh) -> str:
    """The mesh the build delivered, the one its view was drawn from ('' when none was kept)."""
    if m.job_id:
        from meshpipeline.artifact_keys import mesh_artifact_key
        key = mesh_artifact_key(m.job_id)
    else:
        from meshpipeline.application.study_workers import study_outputs
        key = next((k for _type, _name, k, _size in study_outputs(m.study_id, m.number)[1] if k.endswith("/mesh.msh")), "")
    return key if key and BM._store().exists(object_key=key) else ""


def case_key(m: BuildMesh) -> str:
    """The case archive a flow mesh's build delivered ('' for any other build)."""
    folder = "" if m.job_id else "outputs/"
    return next((key for key in (m.key(folder + name) for name in sorted(_flow_bundles()))
                 if BM._store().exists(object_key=key)), "")


# ================================================================================================== on the worker
def make_inside(*, job_id: str = "", study_id: str = "", build: int = 0) -> dict[str, Any]:
    """Make the build's section file from its stored mesh and keep it. Never raises: {"status": "made" | "kept already"
    | "asked of a machine" | "no tets" | "failed", "reason"}, the last two marked for the page to say."""
    m = BuildMesh(number=int(build), job_id=str(job_id or ""), study_id=str(study_id or ""), status=BM.WITH_MESH[0])
    store = BM._store()
    try:
        case = case_key(m)
        key = m.key(INSIDE_FILE if case else MADE_FILE)
        if store.exists(object_key=key):
            return {"status": "kept already"}
        if case:
            return _of_case(m, case)
        import meshpipeline.settings.runtime as rtcfg
        root = Path(rtcfg.JOBS_DIR)
        with tempfile.TemporaryDirectory(prefix="inside_", dir=str(root) if root.is_dir() else None) as tmp:
            here = Path(tmp)
            blob = _packed(m, here)
            if blob is None:
                _put_mark(m, {"no_tets": True})
                return {"status": "no tets", "reason": NOT_TETS}
            out = here / SECTION_FILE
            out.write_bytes(blob)
            del blob
            store.upload_file(local_path=out, object_key=key, content_type="application/gzip")
        logger.info("build inside: %s made from its stored mesh", m.label)
        return {"status": "made"}
    except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the page says it, the surface is still cut
        logger.warning("build inside: %s was not made", m.label, exc_info=True)
        reason = NO_ROOM if isinstance(exc, MemoryError) else NOT_READ
        try:
            not_made(m, reason)
        except Exception:  # noqa: BLE001
            logger.info("build inside: the failure was not marked", exc_info=True)
        return {"status": "failed", "reason": reason}


def _of_case(m: BuildMesh, case: str) -> dict[str, Any]:
    """A flow mesh's file made from the case its build stored, as its delivery makes it: here, where the memory is to
    spare, else on a mesh machine."""
    size = BM.mark_of(m, flow_inside.MARK).get("large")
    large = isinstance(size, Mapping)           # (then there is nothing to unpack here)
    if not large:
        with flow_inside.folder() as here:
            ws, out = _unpacked(case, here), here / INSIDE_FILE
            large = flow_inside.too_large(ws)
            if not large and flow_inside.room_for(ws, here):
                if not flow_inside.made(ws, out):
                    flow_inside.mark(m, {"none": flow_inside.NOT_MADE})
                    return {"status": "failed", "reason": flow_inside.NOT_MADE}
                flow_inside.keep(m, out)
                logger.info("build inside: %s made from its stored case", m.label)
                return {"status": "made"}
            size = flow_inside.size_of(ws)
    if mesh_execution.has_machines():
        inside_on_machine.begin(m, size or {})
        return {"status": "asked of a machine"}
    if not large:
        raise MemoryError
    flow_inside.mark(m, {"none": flow_inside.TOO_LARGE})
    return {"status": "failed", "reason": flow_inside.TOO_LARGE}


def _unpacked(case: str, here: Path) -> Path:
    """The stored case unpacked under `here`: the folder that has the mesh."""
    from meshpipeline.engines.inside_job import unpack
    packed = here / "case.tar.gz"
    BM._store().download_file(object_key=case, destination=packed)
    with open(packed, "rb") as fh:
        ws = unpack(fh, here / "case")
    packed.unlink()
    return ws


def _packed(m: BuildMesh, here: Path) -> bytes | None:
    """The section file of the stored mesh, or None when it has no tetrahedra."""
    from meshpipeline.cad.fork_map import limits
    from meshpipeline.engines import fea_section
    from meshpipeline.engines.fea_view_quality import element_figures
    from meshpipeline.engines.gmsh.msh_file import solid_of
    mesh = here / "mesh.msh"
    BM._store().download_file(object_key=_mesh_key(m), destination=mesh)
    solid = solid_of(mesh)
    if not len(solid.tets):
        return None
    if (len(solid.tets) + len(solid.points)) * _PACK_BYTES > limits()["free_mb"] * 1e6:
        raise MemoryError                       # (said, where running out would end every task on this machine)
    view = _view(m)
    return fea_section.pack(solid.points, solid.tets, as_drawn(solid, view.get("surface") or {}),
                            element_figures(solid.points, solid.tets, view.get("quality")))


def _view(m: BuildMesh) -> dict:
    """The build's stored view; {} when it cannot be read: the inside is then drawn in one colour."""
    from meshpipeline.application.viewer_payload import VIEWER_LOGICAL_KEY
    try:
        return BM._read_json(m.key(f"{VIEWER_LOGICAL_KEY}.json")) or {}
    except Exception:  # noqa: BLE001
        logger.info("build inside: the view of %s was not read", m.label, exc_info=True)
        return {}


def as_drawn(solid: Any, surface: Mapping[str, Any]) -> list[tuple[str, np.ndarray]]:
    """The solid's boundary triangles by the drawn patch each lies on. The view names its patches its own way (a part's
    faces, an assembly's), so each CAD face of the mesh takes the patch that has the most of its nodes: the view draws
    the mesh's own nodes, all of them or (a big mesh) some of each face's."""
    from scipy.sparse import csr_matrix
    patches = [p for p in surface.get("patches") or () if isinstance(p, Mapping)]
    faces = [t for t in solid.faces.values() if len(t)]
    if not patches or not faces:
        return []
    row = np.dtype((np.void, 12))

    def rows(a) -> np.ndarray:
        return np.ascontiguousarray(np.asarray(a, dtype="<f4").reshape(-1, 3) + 0.0).view(row).reshape(-1)
    on_skin = np.unique(np.concatenate([t.reshape(-1) for t in faces]))
    known, of = np.unique(rows(solid.points[on_skin]), return_inverse=True)      # (nodes at one place are one)
    place = np.full(len(solid.points), -1, dtype=np.int64)
    place[on_skin] = of.reshape(-1)

    def table(lists: list[np.ndarray]) -> Any:
        """Which nodes each list has, a row a list."""
        at = np.concatenate([[0], np.cumsum([len(x) for x in lists])])
        return csr_matrix((np.ones(at[-1], dtype=np.int32), np.concatenate(lists), at), shape=(len(lists), len(known)))
    drawn = []
    for p in patches:
        pts = np.unique(rows(np.frombuffer(base64.b64decode(p.get("points_b64") or p.get("positions_b64") or ""), "<f4")))
        at = np.minimum(np.searchsorted(known, pts), len(known) - 1)
        drawn.append(at[known[at] == pts])
    has = (table([np.unique(place[t]) for t in faces]) @ table(drawn).T).tocsr()
    size = np.array([len(d) for d in drawn])
    out: list[list[np.ndarray]] = [[np.empty((0, 3), dtype=np.int32)] for _p in patches]
    for i, tri in enumerate(faces):
        k, n = has.indices[has.indptr[i]:has.indptr[i + 1]], has.data[has.indptr[i]:has.indptr[i + 1]]
        if len(k):                              # (a face whose nodes are all on the edge of another is the smaller's)
            out[k[np.lexsort((size[k], -n))[0]]].append(tri)
    return [(str(p.get("name") or ""), np.concatenate(t)) for p, t in zip(patches, out, strict=True)]


__all__ = ["InsideBeingMade", "InsideNotMade", "NoInside", "ainside_key", "as_drawn", "case_key", "make_inside", "not_made",
           "use_maker"]
