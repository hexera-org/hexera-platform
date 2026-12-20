# Responsibility: VER-mark21 - every "what changed" number a change on a delivered mesh reports is measured: on the mesh this run delivered, against the mesh the change was asked on.
# Boundaries: reads two gmsh meshes (this run's mesh.msh - or its surface-only stand-in when it stayed in the exchange bucket, RUN-7 - and the previous job's delivered mesh.msh from the object store at its own key) and says what the numbers show; it plans and meshes nothing.
# Collaborates with: engines/fea_driver.built_remark (restates the change lines and the marks' rows after meshing), engines/mesh_requirements.mark_rows (the rows it measures), artifact_keys.mesh_artifact_key (where the previous mesh is), contracts/object_storage.
"""A CHANGE IS SAID ONLY AS MEASURED (docs/RULES.md VER-mark21).

A person marks a spot (or picks a face) on a delivered mesh and asks for it finer or coarser. The plan aims at a size
there; the mesher may or may not build it (a neighbouring face's wall size can hold a face asked coarser where it
was). Before, the result said the PLAN's numbers ("the last mesh had about 18 mm there; this one has about 37 mm")
while the face measured 10.5 mm before and after (dev, 10 Dec, c3). Now:

- "before" is measured on the previous job's delivered mesh, "after" on this run's, on the same faces (inside the
  marked spot's ball for a spot), as the mean edge of the surface triangles there;
- the change counts only when the size moved by at least CHANGED_SHARE in the direction asked; otherwise the line
  says the size did not change there, with both numbers and the reason when one is known;
- when either mesh cannot be measured there, no number is said as a change: the line says what was built and that
  the change could not be confirmed.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from pathlib import Path

logger = logging.getLogger(__name__)

RULE = "VER-mark21"
#: the share a measured size must move by, in the direction asked, before a line may call it changed: under it the
#: mesh there is "not changed" (a size step the console can see is a half or a double; 15 % is well inside either and
#: well above the scatter of one mesher run against the next - the same plan, rebuilt, moved Face 2 by 0 %, c3)
CHANGED_SHARE = 0.15
#: where the previous job's delivered mesh is kept in the workspace while the run measures it
PREV_DIR = "previous_mesh"
MESH = "mesh.msh"


def previous_mesh(ws: Path, job_id: str) -> Path | None:
    """The directory holding the delivered mesh of the job the change was asked on (`job_id`), fetched once from the
    object store at the product's own key; None when it cannot be had (never raises)."""
    if not job_id:
        return None
    d = Path(ws) / PREV_DIR / str(job_id)[:64]
    if (d / MESH).exists() and (d / MESH).stat().st_size > 0:
        return d
    try:
        from meshpipeline.artifact_keys import mesh_artifact_key
        from meshpipeline.contracts.object_storage import get_object_store

        d.mkdir(parents=True, exist_ok=True)
        get_object_store().download_file(object_key=mesh_artifact_key(str(job_id)), destination=d / MESH)
        return d if (d / MESH).stat().st_size > 0 else None
    except Exception as exc:  # noqa: BLE001 - no previous mesh: nothing is said as changed
        logger.info("mark measure: the previous mesh of %s was not fetched (%s)", job_id, type(exc).__name__)
        return None


#: the previous job's plan, read from its delivered case bundle (engines/gmsh/spec: gmsh_case.tar.gz)
PLAN = "fea_plan.json"
BUNDLE = "gmsh_case.tar.gz"
#: the most of a bundle read to find the plan in it (compressed bytes; a bundle streamed in recipe order has the decks
#: first) and the largest bundle downloaded whole when it cannot be streamed
PLAN_READ_MAX = 768 * 1024 * 1024
PLAN_FILE_MAX = 32 * 1024 * 1024


def _plan_from_tar(fileobj) -> dict | None:
    import json
    import tarfile

    with tarfile.open(fileobj=fileobj, mode="r|gz") as tar:
        for m in tar:
            if m.isfile() and m.name.rsplit("/", 1)[-1] == PLAN and m.size <= PLAN_FILE_MAX:
                f = tar.extractfile(m)
                got = json.loads(f.read().decode("utf-8")) if f is not None else None
                return got if isinstance(got, dict) else None
    return None


class _Capped:
    """A stream that ends after `cap` bytes."""

    def __init__(self, raw, cap: int):
        self.raw, self.left = raw, int(cap)

    def read(self, n: int = -1) -> bytes:
        if self.left <= 0:
            return b""
        n = self.left if n is None or n < 0 else min(n, self.left)
        b = self.raw.read(n)
        self.left -= len(b)
        return b


def previous_plan(ws: Path, job_id: str) -> dict | None:
    """AI-fea-10: the fea_plan.json the job a change was asked on (`job_id`) was meshed from, read out of its delivered
    case bundle (streamed and left as soon as the plan is read; else downloaded whole when small enough) and kept beside
    its mesh in the workspace; None when it cannot be had (never raises)."""
    import json

    if not job_id:
        return None
    d = Path(ws) / PREV_DIR / str(job_id)[:64]
    if (d / PLAN).is_file():
        try:
            got = json.loads((d / PLAN).read_text())
            return got if isinstance(got, dict) else None
        except (OSError, ValueError):
            return None
    key = f"jobs/{job_id}/{BUNDLE}"
    got = None
    try:
        from meshpipeline.contracts.object_storage import get_object_store

        store = get_object_store()
        try:
            import urllib.request
            from datetime import timedelta

            url = store.create_download_url(object_key=key, expires_in=timedelta(minutes=15))
            with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 - the store's own signed URL
                got = _plan_from_tar(_Capped(resp, PLAN_READ_MAX))
        except Exception as exc:  # noqa: BLE001 - not streamable here: whole, when small enough
            logger.info("mark measure: the bundle of %s was not streamed (%s)", job_id, type(exc).__name__)
            if int(store.stat_object(object_key=key).size_bytes or 0) <= PLAN_READ_MAX:
                import tempfile

                with tempfile.TemporaryDirectory(prefix="prev_plan_") as tmp:
                    dest = Path(tmp) / BUNDLE
                    store.download_file(object_key=key, destination=dest)
                    with dest.open("rb") as fh:
                        got = _plan_from_tar(fh)
        if got is not None:
            d.mkdir(parents=True, exist_ok=True)
            (d / PLAN).write_text(json.dumps(got))
        return got
    except Exception as exc:  # noqa: BLE001 - no previous plan: the run's own choices stand, said
        logger.info("mark measure: the previous plan of %s was not read (%s)", job_id, type(exc).__name__)
        return None


def change_job_of(state: Mapping | None) -> str:
    """The job a change on this run was asked on, from the run's notes (application/change_request `change_of`); "".
    The latest such note: a change of a change carries the earlier change's notes first (change_payload merges)."""
    for n in reversed(list((state or {}).get("user_notes") or [])):
        if isinstance(n, Mapping) and n.get("change_of"):
            return str(n["change_of"])
    return ""


_CACHE: dict[str, dict] = {}


def skin_origin(ws: Path | str) -> list[int]:
    """MESH-8: the CAD face each face of an opened single part came from (skins.json beside the mesh), [] when the part
    was not opened (engines/gmsh/fea_adapter.single_skin_origin, read the same way)."""
    try:
        import json
        return [int(o) for o in json.loads((Path(ws) / "skins.json").read_text()).get("origin") or []]
    except (OSError, ValueError, TypeError, AttributeError):
        return []


def by_origin(faces: dict, origin: list[int]) -> dict:
    """The mesh's faces named for the CAD faces they came from: entity Face_k is Face_<origin[k-1]> (two entities from
    one CAD face are one face); as they were when there is no map. Pure."""
    if not origin:
        return faces
    import numpy as np
    out: dict = {}
    for name, rows in faces.items():
        k = int(str(name)[5:]) if str(name).startswith("Face_") and str(name)[5:].isdigit() else 0
        key = f"Face_{origin[k - 1]}" if 1 <= k <= len(origin) else name
        out[key] = np.concatenate([out[key], rows]) if key in out else rows
    return out


#: VER-mark36: AN ASSEMBLY'S FACES ARE MEASURED BY THEIR OWN NAMES. A face picked on an assembly is Part_k_Face_j (the
#: viewer's name, cad/fea_assembly's sidecar); the mesh's surfaces are gmsh's tags. The name -> tags map is, in order:
#: the mesh's own (its run's quality.json fea.assembly.face_tags, written by engines/gmsh/fea_adapter), else the
#: sidecar's faces tied to this mesh's own surfaces by area and centre (the same tie the adapter makes on the CAD - so a
#: delivered mesh fetched for a change, which has no quality.json beside it, is read too), else the workspace's map.
#: dev, 14 Dec: every mark on a 14-part assembly measured nothing before or after ("Face_<tag>" only), so a factor was
#: applied to the rules' plan size instead of the size the mesh had there
QUALITY = "quality.json"
SIDECAR = "assembly.json"
#: the most a meshed face may differ from its sidecar row and still be that face: area share + centre gap / diagonal
#: (a coarse mesh of a small round face has ~5-10 % less area than the CAD face; faces of one part lie apart)
NAME_TIE_GAP = 0.15


def _read_json(p: Path) -> dict:
    import json
    try:
        got = json.loads(p.read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _own_face_tags(d: Path | None) -> dict[str, list[int]]:
    """An assembly's face names -> mesh surface tags, as its run wrote them in quality.json; {} when none."""
    if d is None:
        return {}
    tags = ((_read_json(d / QUALITY).get("fea") or {}).get("assembly") or {}).get("face_tags") or {}
    out: dict[str, list[int]] = {}
    if isinstance(tags, Mapping):
        for name, ts in tags.items():
            try:
                out[str(name)] = [int(t) for t in ts or []]
            except (TypeError, ValueError):
                continue
    return out


def _workspace_of(d: Path) -> Path | None:
    """The run's workspace a previous job's mesh was fetched into (<ws>/PREV_DIR/<job>), else None."""
    return d.parent.parent if d.parent.name == PREV_DIR else None


def tie_names(rows: list, faces: Mapping, xyz) -> dict[str, list[int]]:
    """VER-mark36: the sidecar's faces (`rows`: {names, area_m2, centroid_m}) tied to a mesh's surfaces (`faces`:
    Face_<tag> -> triangle rows on `xyz`, metres) - name -> [tag]. gmsh numbers a B-rep's faces in the sidecar's order
    (row k is tag k+1, engines/gmsh/fea_adapter.staged_tags), checked by area and centre; should the order not hold,
    each row is tied to the closest surface by both, one to one. A row no surface is close to is left out (never
    guessed). Pure; never raises."""
    import numpy as np
    try:
        P = np.asarray(xyz, dtype=float)
        if not len(P) or not rows:
            return {}
        diag = float(np.linalg.norm(P.max(axis=0) - P.min(axis=0))) or 1.0
        have: dict[int, tuple[float, np.ndarray]] = {}
        for name, tri in faces.items():
            s = str(name)
            if not (s.startswith("Face_") and s[5:].isdigit()) or not len(tri):
                continue
            T = P[np.asarray(tri, dtype=np.int64)]
            a = 0.5 * np.linalg.norm(np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]), axis=1)
            area = float(a.sum())
            if area <= 0:
                continue
            have[int(s[5:])] = (area, (T.mean(axis=1) * a[:, None]).sum(axis=0) / area)

        def gap(t: int, row: Mapping) -> float:
            area, c = have[t]
            want = float(row.get("area_m2") or 0.0)
            cen = np.asarray(row.get("centroid_m") or [0.0, 0.0, 0.0], dtype=float).reshape(3)
            return abs(area - want) / max(abs(want), 1e-300) + float(np.linalg.norm(c - cen)) / diag

        rows = [r for r in rows if isinstance(r, Mapping)]
        tied: dict[int, int] = {}
        in_order = [(k, k + 1) for k in range(len(rows)) if k + 1 in have]
        if in_order and len(in_order) * 2 >= len(have) and all(gap(t, rows[k]) <= NAME_TIE_GAP for k, t in in_order):
            tied = dict(in_order)
        else:
            cands = sorted((gap(t, r), k, t) for k, r in enumerate(rows) for t in have)
            used: set[int] = set()
            for g, k, t in cands:
                if g > NAME_TIE_GAP:
                    break
                if k not in tied and t not in used:
                    tied[k] = t
                    used.add(t)
        out: dict[str, list[int]] = {}
        for k, t in tied.items():
            for nm in rows[k].get("names") or []:
                out.setdefault(str(nm), []).append(int(t))
        return out
    except Exception as exc:  # noqa: BLE001 - not tied: the faces are not measured, said as such
        logger.info("mark measure: the assembly's faces were not tied (%s)", type(exc).__name__)
        return {}


def face_names(d: Path, faces: Mapping, xyz) -> dict[str, list[str]]:
    """VER-mark36: an assembly's face names (Part_k_Face_j) -> this mesh's surface keys (Face_<tag>), by VER-mark36's
    order; {} for a single part (its faces are named by their tags already). Never raises."""
    tags = _own_face_tags(d)
    if not tags:
        ws = _workspace_of(d)
        side = _read_json(d / SIDECAR) or (_read_json(ws / SIDECAR) if ws is not None else {})
        if side.get("surfaces"):
            tags = tie_names(list(side.get("surfaces") or []), faces, xyz)
        if not tags and ws is not None:
            tags = _own_face_tags(ws)
    out: dict[str, list[str]] = {}
    for name, ts in tags.items():
        keys = [f"Face_{int(t)}" for t in ts if f"Face_{int(t)}" in faces]
        if keys:
            out[str(name)] = list(dict.fromkeys(keys))
    return out


def keys_of(s: Mapping | None, faces: Iterable[str]) -> list[str]:
    """The surface keys of `s` (surface()) that the face names `faces` stand for: a key as it is, an assembly's
    Part_k_Face_j through the mesh's name map (VER-mark36). Unknown names are left out."""
    own, names = (s or {}).get("faces") or {}, (s or {}).get("names") or {}
    out: list[str] = []
    for f in faces or ():
        for k in ([str(f)] if str(f) in own else names.get(str(f)) or []):
            if k not in out:
                out.append(k)
    return out


#: RUN-7 (engines/bucket_files): a big FEA mesh stays in the exchange bucket and only a surface-only copy of it comes
#: home to the worker (bucket_files.REVIEW_SURFACE_FILE). Every size a change is judged by is a SURFACE measure, so that
#: copy is measured in its place; the element count is then the run's own (quality.json "cells").
#: dev, 14 Dec (job 54df4b16, 1.58 M elements): the change's own mesh.msh (305 MB) stayed in the bucket, nothing was
#: measured "after", and every face row said "the size the last mesh had there is not known" while both meshes were
#: there to measure (0.084 -> 0.17 mm, twice as coarse, as asked)


def mesh_file(mesh_dir: Path | str) -> tuple[Path, bool]:
    """The gmsh mesh measured in `mesh_dir` and whether it is the surface-only stand-in of a mesh kept in the bucket
    (RUN-7): its mesh.msh when that is there, else the stand-in when that is, else mesh.msh (absent)."""
    from meshpipeline.engines.bucket_files import REVIEW_SURFACE_FILE
    d = Path(mesh_dir)
    msh, stand = d / MESH, d / REVIEW_SURFACE_FILE
    if msh.is_file() and msh.stat().st_size > 0:
        return msh, False
    if stand.is_file() and stand.stat().st_size > 0:
        return stand, True
    return msh, False


def _own_cells(d: Path) -> int:
    """The element count the run wrote in its quality.json ("cells"), 0 when it holds none."""
    try:
        return max(0, int(_read_json(d / QUALITY).get("cells") or 0))
    except (TypeError, ValueError):
        return 0


def surface(mesh_dir: Path | str | None) -> dict | None:
    """{"xyz": (P,3) metres, "faces": {Face_k: (T,3) corner node rows}, "names": {Part_k_Face_j: [Face_k]}} of a gmsh
    mesh's surface triangles (a quad is two), one entry per surface entity named as the FEA deck names a single part's
    faces; an assembly's face names map onto them (VER-mark36, face_names). A mesh kept in the bucket is read from its
    surface-only stand-in (RUN-7). None when it cannot be read."""
    if mesh_dir is None:
        return None
    path, stand_in = mesh_file(mesh_dir)
    q = path.parent / QUALITY
    key = (f"{path}:{path.stat().st_mtime_ns if path.exists() else 0}"
           f":{q.stat().st_mtime_ns if q.exists() else 0}")
    if key in _CACHE:
        return _CACHE[key]
    if not path.exists():
        return None
    import gmsh
    import numpy as np

    mine = not gmsh.isInitialized()
    if mine:
        gmsh.initialize(interruptible=False)
    out = None
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("mark_measure")
        gmsh.merge(str(path))
        tags, coords, _ = gmsh.model.mesh.getNodes()
        tags = np.asarray(tags, dtype=np.int64)
        index = np.full(int(tags.max()) + 1 if len(tags) else 1, -1, dtype=np.int64)
        index[tags] = np.arange(len(tags))
        faces: dict[str, np.ndarray] = {}
        for _d, ent in gmsh.model.getEntities(2):
            rows = []
            types, _e, nodes = gmsh.model.mesh.getElements(2, ent)
            for et, nd in zip(types, nodes):
                _n, _dim, _o, nn, _l, nprim = gmsh.model.mesh.getElementProperties(int(et))
                block = np.asarray(nd, dtype=np.int64).reshape(-1, int(nn))[:, :int(nprim)]
                if block.shape[1] == 3:
                    rows.append(index[block])
                elif block.shape[1] == 4:
                    q = index[block]
                    rows += [q[:, [0, 1, 2]], q[:, [0, 2, 3]]]
            if rows:
                faces[f"Face_{int(ent)}"] = np.concatenate(rows)
        xyz = np.asarray(coords, dtype=float).reshape(-1, 3)
        # VER-mark36: an assembly's face names (Part_k_Face_j) onto the mesh's own surfaces
        names = face_names(path.parent, faces, xyz)
        # MESH-8: an opened single part's entity k is CAD face origin[k-1] (as engines/gmsh/fea_adapter names it)
        faces = by_origin(faces, skin_origin(path.parent))
        # VER-mark23: the element count of the mesh (its volume elements; a shell mesh's surface elements) - for the
        # stand-in of a mesh kept in the bucket, the count its run wrote (it holds the surface only: RUN-7)
        cells = _own_cells(path.parent) if stand_in else 0
        for dim in (() if stand_in else (3, 2)):
            _t, etags, _n = gmsh.model.mesh.getElements(dim)
            cells = int(sum(len(t) for t in etags))
            if cells:
                break
        out = {"xyz": xyz, "faces": faces, "cells": cells, "names": names, "stand_in": stand_in}
        gmsh.model.remove()
    except Exception as exc:  # noqa: BLE001 - not measured is said as not measured
        logger.warning("mark measure: %s not read (%s)", path, type(exc).__name__)
        out = None
    finally:
        if mine:
            gmsh.finalize()
    if out is not None:
        # two meshes held: the one the change was asked on and this run's (each is measured many times)
        while len(_CACHE) >= 2:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = out
    return out


def size_at(mesh_dir: Path | str | None, faces: Iterable[str], spot=None) -> float | None:
    """The median distinct edge (mm) of the surface triangles on `faces` - only those whose centre is inside the spot's
    ball (`spot`: [x, y, z, radius] metres) for a spot marked by a click. None when nothing of them is there.
    CHAT-N3 (dev, 12 Dec, job 7208969d): the change's row said Face_31 "went from about 1.77 mm" (the MEAN of every
    triangle's edges) while the size-here answer said 1.8501 mm (the MEDIAN distinct edge, engines/place_index) - two
    measures of one face in one chat. A face's size is one measure: the median distinct edge, as the index takes it."""
    import numpy as np

    from meshpipeline.engines.place_index import edge_lengths

    s = surface(mesh_dir)
    if not s:
        return None
    tris = [s["faces"][f] for f in keys_of(s, faces)]
    if not tris:
        return None
    rows = np.concatenate(tris)
    if spot is not None and len(spot) >= 4:
        c, r = np.asarray([float(x) for x in spot[:3]]), float(spot[3])
        rows = rows[np.linalg.norm(s["xyz"][rows].mean(axis=1) - c, axis=1) <= r]
    if not len(rows):
        return None
    return float(np.median(edge_lengths(s["xyz"], rows))) * 1000.0


def judge(before: float | None, after: float | None, direction: str) -> str:
    """"changed" (moved by CHANGED_SHARE or more the way asked), "not_changed", "other_way" (moved by that much the
    other way), or "unknown" (a size not measured). `direction`: "finer" or "coarser"."""
    if not before or not after:
        return "unknown"
    r = float(after) / float(before)
    if direction == "coarser":
        return "changed" if r >= 1.0 + CHANGED_SHARE else ("other_way" if r <= 1.0 - CHANGED_SHARE else "not_changed")
    return "changed" if r <= 1.0 - CHANGED_SHARE else ("other_way" if r >= 1.0 + CHANGED_SHARE else "not_changed")


def _g(mm: float) -> str:
    return f"{float(mm):.2g}" if float(mm) < 10 else f"{float(mm):.0f}"


__all__ = ["CHANGED_SHARE", "PREV_DIR", "RULE", "by_origin", "change_job_of", "face_names", "judge", "keys_of",
           "mesh_file", "previous_mesh", "previous_plan", "size_at", "skin_origin", "surface", "tie_names"]
