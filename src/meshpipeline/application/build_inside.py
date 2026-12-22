# Responsibility: A SOLID'S INSIDE FOR A BUILD THAT KEPT NONE (22 Dec: a solid over 2 M elements built before that day, and
#   every study or family build, showed a hollow part and asked for a rebuild): the first time Section is asked for, a
#   worker makes the section file from the mesh the build stored, and keeps it beside the mesh for good.
# Owns: where a build's section file is (ainside_key), asking for it once, what is said while it is made or cannot be,
#   and the making (make_inside).
# Boundaries: it reads the build's own stored mesh and view and changes neither. The API only asks: reading a mesh of
#   millions of elements is a worker's. The file is engines/fea_section's, the mesh reading engines/gmsh/msh_file's, the
#   figures engines/fea_view_quality's.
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
from meshpipeline.application.build_mesh import BuildMesh
from meshpipeline.engines.fea_section import SECTION_FILE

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
    (InsideBeingMade, InsideNotMade, NoInside)."""
    if m.job_id:
        import uuid

        from meshpipeline.engines.fea_section import SECTION_LOGICAL_KEY
        from meshpipeline.persistence.repositories.artifact_repository import ArtifactRepository
        from meshpipeline.persistence.session import get_db
        async with get_db() as db:
            row = await ArtifactRepository().get_by_logical_key(db, uuid.UUID(m.job_id), SECTION_LOGICAL_KEY)
        if row is not None:
            return str(row.storage_key)
    return await asyncio.to_thread(_made_or_asked, m)


def _made_or_asked(m: BuildMesh) -> str:
    for name in (MADE_FILE,) if m.job_id else (SECTION_FILE, MADE_FILE):
        if BM._store().exists(object_key=m.key(name)):
            return m.key(name)
    mark = BM.mark_of(m, ASKED)
    if mark.get("no_tets"):
        raise NoInside(NOT_TETS)
    age = time.time() - float(mark.get("at") or 0)
    if mark.get("failed") and age < FAILED_AGAIN_S:
        raise InsideNotMade(str(mark["failed"]))
    if mark.get("failed") or age >= ASK_AGAIN_S:
        if _maker is None or not _mesh_key(m):
            raise NoInside(NO_MESH)
        _put_mark(m, {})
        try:
            _maker(job_id=m.job_id, study_id=m.study_id, build=int(m.number))
        except Exception as exc:  # noqa: BLE001 - the queue is a dependency: the page says it and offers another go
            logger.warning("build inside: the inside of %s could not be asked for", m.label, exc_info=True)
            _put_mark(m, {"failed": NOT_ASKED})
            raise InsideNotMade(NOT_ASKED) from exc
        logger.info("build inside: the inside of %s was asked to be made from its stored mesh", m.label)
    raise InsideBeingMade(m.label)


def _put_mark(m: BuildMesh, body: Mapping[str, Any]) -> None:
    from meshpipeline.render.grid_payload import put_json_at
    put_json_at(m.key(ASKED), {"at": time.time(), **body})


def _mesh_key(m: BuildMesh) -> str:
    """The mesh the build delivered, the one its view was drawn from ('' when none was kept)."""
    if m.job_id:
        from meshpipeline.artifact_keys import mesh_artifact_key
        key = mesh_artifact_key(m.job_id)
    else:
        from meshpipeline.application.study_workers import study_outputs
        key = next((k for _type, _name, k, _size in study_outputs(m.study_id, m.number)[1] if k.endswith("/mesh.msh")), "")
    return key if key and BM._store().exists(object_key=key) else ""


# ================================================================================================== on the worker
def make_inside(*, job_id: str = "", study_id: str = "", build: int = 0) -> dict[str, Any]:
    """Make the build's section file from its stored mesh and keep it. Never raises: {"status": "made" | "kept already"
    | "no tets" | "failed", "reason"}, the last two marked for the page to say."""
    m = BuildMesh(number=int(build), job_id=str(job_id or ""), study_id=str(study_id or ""), status=BM.WITH_MESH[0])
    key, store = m.key(MADE_FILE), BM._store()
    try:
        if store.exists(object_key=key):
            return {"status": "kept already"}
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
            _put_mark(m, {"failed": reason})
        except Exception:  # noqa: BLE001
            logger.info("build inside: the failure was not marked", exc_info=True)
        return {"status": "failed", "reason": reason}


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


__all__ = ["InsideBeingMade", "InsideNotMade", "NoInside", "ainside_key", "as_drawn", "make_inside", "use_maker"]
