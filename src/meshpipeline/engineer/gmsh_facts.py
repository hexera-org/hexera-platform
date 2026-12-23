# Responsibility: The gmsh side of LOOK: load a CAD file the same way every time (so numbered parts, faces and edges keep their numbers), measure each one, tessellate it for pictures, and measure the element sizes of a built mesh.
# Boundaries: runs only inside a gmsh child process (routes/*); facts only - it decides nothing. Lengths are millimetres.
# Collaborates with: engineer/scene.py and engineer/mesh_facts.py (read what this writes), engineer/routes/gmsh_fea.py, engineer/part_input.py (what is loaded).
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import tempfile
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts.quality_limits import FEA_SCALED_JACOBIAN_LIMIT
from meshpipeline.engineer import narrow_places as NARROW
from meshpipeline.engines import cad_shape as SHAPE
from meshpipeline.engines import cell_size

logger = logging.getLogger(__name__)

#: a fixed, deliberately skewed direction for the inside test (a ray along an axis would graze box edges)
_PARITY_DIR = np.array([0.5377, 0.7311, 0.4198]) / np.linalg.norm([0.5377, 0.7311, 0.4198])
#: the faces gmsh finds the nearest point on at once (a free-form one is searched)
_ROUND = ("Plane", "Cylinder", "Cone", "Sphere", "Torus")
#: thickness samples per face, and per part in all (the cost guard on a big assembly)
_SAMPLES_PER_FACE = 6
_SAMPLES_PER_PART = 1500
#: corner-node edges of the linear element shapes, by gmsh element type (corner count decides)
_EDGES = {
    4: [(0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3)],                     # tetrahedron
    8: [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)],  # hexahedron
    6: [(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3), (0, 3), (1, 4), (2, 5)],  # prism
    5: [(0, 1), (1, 2), (2, 3), (3, 0), (0, 4), (1, 4), (2, 4), (3, 4)],     # pyramid
}


def _how_read(reading: dict[str, Any] | None) -> dict[str, Any]:
    from meshpipeline.engineer.gmsh_prep import reading_of
    return reading_of(reading)


#: what a child imports as triangles (engineer/part_input: a mesh upload's canonical STL, or a CAD part's own surface)
SURFACE_SUFFIXES = (".stl",)
#: OpenCascade's STEP reader takes a target unit; its IGES and BREP readers do not (17 Dec, dev: every IGES chat turn
#: died on "Could not set OpenCASCADE target unit 'MM'" - the unit is defined only once a STEP reader has started)
_TARGET_UNIT_SUFFIXES = (".step", ".stp")


def load(gmsh, cad_path: str, unit_to_mm: float = 1.0, reading: dict[str, Any] | None = None, *,
         keep: Path | None = None, kept: Path | None = None) -> dict[str, Any]:
    """Import the part, scale it to millimetres, and make an assembly conformal (bonded parts share their faces), the
    same way in every child, so a number the engineer saw in the scene names the same entity in the build. A CAD file
    comes in as the product reads it (an IGES through cad/iges_read, the reader the staging and the check use); an
    STL (SURFACE_SUFFIXES) as a triangle surface split into faces at its folds (load_surface).
    `reading`: how Opus asked for it to be read (gmsh_prep.READING); none: as below.
    `keep`: the folder where the prepared part is kept for the builds after this one; `kept`: the folder a build takes
    it from (gmsh_prep.Prepared), instead of preparing the same part again."""
    how = _how_read(reading)
    said: list[str] = []            # (what the reading could not do as asked)
    gmsh.model.add("part")
    k = float(unit_to_mm or 1.0)
    if Path(str(cad_path)).suffix.lower() in SURFACE_SUFFIXES:
        return load_surface(gmsh, cad_path, k)
    from meshpipeline.cad.iges_read import gmsh_import_path
    from meshpipeline.engineer import gmsh_prep as PREP

    ready = PREP.Prepared(cad_path, k, how)

    def read() -> tuple[int, dict[str, Any] | None]:
        said.clear()
        got = ready.take(gmsh, kept)
        if got is not None:
            said.extend(got[1].pop("said", []) if got[1] else [])
            return got[0], got[1] or None
        ready.hold(keep)
        with gmsh_import_path(cad_path) as imported:
            unit = "MM" if Path(imported).suffix.lower() in _TARGET_UNIT_SUFFIXES else ""
            gmsh.option.setString("Geometry.OCCTargetUnit", unit)
            gmsh.model.occ.importShapes(str(imported))
            gmsh.model.occ.synchronize()
            closed = close_faces(gmsh, lambda: gmsh.model.occ.importShapes(str(imported)), Path(imported).name)
        # THE MESHER'S PREPARATION (ASM9, 21 Dec: a tube's vent holes on its seam left 6-micron edges that hung every
        # surface mesher, and skins over its boss holes made the fragment misread it): edges shorter than their own
        # tolerance dropped, zero-thickness skins left out of the mesh (engineer/gmsh_prep.prepare_solids)
        # in millimetres first, so every later step sees the same part whatever unit it was staged in
        if how["scaling"] == PREP.GMSH_SCALING:
            PREP.dilate(gmsh, k)
        else:
            said.append(PREP.to_mm(gmsh, k))
        if how["heal"]:
            said.append(PREP.heal(gmsh))
        dropped = PREP.prepare_solids(gmsh, said=said) if how["prepare"] and not ready.nothing_to_do(kept) else None
        ready.put(gmsh, keep, closed, {**(dropped or {}), **({"said": [w for w in said if w]} if any(said) else {})} or None)
        return closed, dropped

    def again() -> None:
        model = gmsh.model.getCurrent()
        gmsh.model.remove()
        gmsh.model.add(model)
        read()

    closed, dropped = read()
    # A CONFORMAL ASSEMBLY ONLY WHEN THE FRAGMENT IS RIGHT (ASM9, 21 Dec: bolts through a tube; OpenCascade gave the
    # tube the bolts, washers and a plate, and every build failed): a body the fragment gets wrong is told, and a build
    # stops there (gmsh_prep.stop_unjoined) until Opus has said how it is joined
    bonding = PREP.bond(gmsh, again, leave=[int(str(p).lstrip("P")) for p in how["apart"]],
                        within=float(how["join_within_mm"] or 0.0)) if how["bond"] else PREP.unbonded(gmsh)
    out: dict[str, Any] = {"volumes": len(gmsh.model.getEntities(3)), "bonded": bool(bonding.get("bonded")),
                           "unit_to_mm": k}
    if bonding.get("apart"):
        PREP.mark_apart(gmsh, list(bonding["apart"]))
        out["apart"] = list(bonding["apart"])
        out["bond_words"] = str(bonding.get("words") or "")
    if bonding.get("not_joined"):
        out["not_joined"] = bonding["not_joined"]
    if bonding.get("pieces"):
        out["pieces"] = {f"P{v}": [f"P{t}" for t in of] for v, of in bonding["pieces"].items()}
    if any(said):
        out["read_words"] = [w for w in said if w]
    if dropped:
        out["prepared"] = dropped
    if closed:
        out["solid_from_faces"] = closed
    return out


def close_faces(gmsh, reimport: Callable[[], None], name: str = "") -> int:
    """A FILE OF FACES THAT CLOSE (MESH-1, as the run's staging reads it: engines/fea_driver.solids_of_faces): a STEP or
    IGES of faces with no solid (most IGES writers write trimmed faces only) is read as the solids its faces bound,
    within the clean check's own tight tolerance (cad/validity_brep.SEW_TOLERANCE of the part's size), so the
    engineer's builds and the hex core fill the part the FEA run would fill. gmsh's own healing made one solid of one
    closed skin and nothing of two (22 Dec: six real IGES files whose every face closes read as no solid, among them a
    25-body blade), and filled a sealed cavity. A file with solids, or whose faces do not close, is read as it is.
    Returns how many solids it made."""
    if gmsh.model.getEntities(3) or not gmsh.model.getEntities(2):
        return 0
    import tempfile

    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape

    from meshpipeline.cad.validity_brep import SEW_TOLERANCE
    from meshpipeline.engines.fea_driver import solids_of_faces
    try:
        with tempfile.TemporaryDirectory(prefix="gmsh_faces_") as d:
            src, dst = Path(d) / "faces.brep", Path(d) / "solids.brep"
            gmsh.write(str(src))
            shape = TopoDS_Shape()
            if not BRepTools.Read_s(shape, str(src), BRep_Builder()):
                raise RuntimeError("the faces were not read back")
            solids = solids_of_faces(shape, float(SEW_TOLERANCE))
            if solids is None:
                return 0
            if not BRepTools.Write_s(solids, str(dst)):
                raise RuntimeError("the solids were not written")
            _replace_model(gmsh, dst)
        made = len(gmsh.model.getEntities(3))
    except Exception as exc:  # noqa: BLE001 - the faces as they are
        logger.warning("faces to solid: the faces of %s were not sewn (%s)", name, str(exc)[:200])
        made = 0
    if made:
        logger.info("faces to solid: %s holds faces only; %d solid(s) made from the faces that close", name, made)
        return made
    model = gmsh.model.getCurrent()
    gmsh.model.remove()
    gmsh.model.add(model)
    reimport()
    gmsh.model.occ.synchronize()
    return 0


def _replace_model(gmsh, brep: Path) -> None:
    """The model in hand replaced by `brep`, in the units it is written in."""
    model = gmsh.model.getCurrent()
    was = {"Geometry.OCCScaling": gmsh.option.getNumber("Geometry.OCCScaling")}
    unit = gmsh.option.getString("Geometry.OCCTargetUnit")
    gmsh.model.remove()
    gmsh.model.add(model)
    try:
        gmsh.option.setNumber("Geometry.OCCScaling", 1.0)
        gmsh.option.setString("Geometry.OCCTargetUnit", "")          # a BREP reader takes no unit
        gmsh.model.occ.importShapes(str(brep))
    finally:
        gmsh.option.setString("Geometry.OCCTargetUnit", unit)
        gmsh.option.setNumber("Geometry.OCCScaling", was["Geometry.OCCScaling"])
    gmsh.model.occ.synchronize()


#: a triangle surface is split into faces where it folds sharper than this (engines/gmsh/surface_volume's angle)
SURFACE_FOLD_DEG = 40.0


def surface_triangles(path: str | Path) -> np.ndarray:
    """An STL's triangles (n, 3, 3), binary or ASCII."""
    from meshpipeline.cad.stl_io import is_ascii_stl, read_binary_corners, read_stl_triangles
    path = Path(path)
    if is_ascii_stl(path):
        return np.asarray(read_stl_triangles(path), dtype=float).reshape(-1, 3, 3)
    return np.asarray(read_binary_corners(path), dtype=float).reshape(-1, 3, 3)


#: gmsh will not load a small binary STL whose 80-byte header is all zeros ("Error loading", a two-triangle sheet):
#: the surface it merges is written with a header that says what it is
_STL_HEADER = b"hexera engineer surface, millimetres"


def _write_stl(path: Path, tris: np.ndarray) -> None:
    rec = np.zeros(len(tris), dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rec["v"] = tris
    with open(path, "wb") as fh:
        fh.write(_STL_HEADER.ljust(80, b" "))
        fh.write(np.uint32(len(tris)).tobytes())
        fh.write(rec.tobytes())


def _corners(tris: np.ndarray) -> np.ndarray:
    """Which corner each triangle stands on, (n, 3): corners at exactly one place are one when the surface closes that
    way (a weld at any distance merges the corners of real small triangles: a staged part that closed exactly read as
    open, and got no volume), else corners a rounding apart."""
    pts = tris.reshape(-1, 3)
    span = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0))) or 1.0
    f = np.asarray(np.unique(pts, axis=0, return_inverse=True)[1]).reshape(-1, 3)
    if _all_shared(f):
        return f
    at = np.round(pts / (1e-7 * span)).astype(np.int64)
    return np.asarray(np.unique(at, axis=0, return_inverse=True)[1]).reshape(-1, 3)


def closed_surface(tris: np.ndarray) -> bool:
    """Whether a triangle surface closes on itself: every edge, its corners welded (_corners), is shared by exactly two
    triangles."""
    return bool(len(tris)) and _all_shared(_corners(tris))


def _all_shared(f: np.ndarray) -> bool:
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    e = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
    _e, counts = np.unique(e, axis=0, return_counts=True)
    return bool(len(counts)) and bool(np.all(counts == 2))


#: how long gmsh may take to split a triangle surface into faces, at the least and per triangle, before the part is
#: read as one face of its triangles instead (19 Dec, lab: a missile STL sent gmsh's face split into an endless loop and
#: the talk waited on it for good)
SPLIT_LIMIT_S = 120.0
SPLIT_S_PER_TRIANGLE = 5e-4
#: the note beside a triangle file whose split failed (_split_once)
SPLIT_NOTE = ".split.json"


def drop_back_to_back(tris: np.ndarray) -> tuple[np.ndarray, int]:
    """Triangles over the same three corners facing opposite ways enclose nothing, so they cancel in pairs (19 Dec: a
    pair left on its own is a closed sliver of no volume that gmsh's face split never finishes on); copies facing the
    same way are one triangle. Returns the triangles kept and how many were dropped."""
    if len(tris) < 2:
        return tris, 0
    f = _corners(tris)
    _k, group, counts = np.unique(np.sort(f, axis=1), axis=0, return_inverse=True, return_counts=True)
    if counts.max() < 2:
        return tris, 0
    group = group.reshape(-1)
    o = np.argsort(f, axis=1)
    # which way a triangle faces, against its corners in sorted order: the parity of the sorting permutation
    sign = np.where(((o[:, 0] > o[:, 1]).astype(int) + (o[:, 0] > o[:, 2]) + (o[:, 1] > o[:, 2])) % 2 == 0, 1, -1)
    keep = np.ones(len(tris), bool)
    for g in np.flatnonzero(counts > 1):
        rows = np.flatnonzero(group == g)
        net = int(sign[rows].sum())
        keep[rows] = False
        if net:
            keep[rows[sign[rows] == np.sign(net)][0]] = True
    return tris[keep], int((~keep).sum())


def split_reason(stl: Path, limit_s: float) -> str | None:
    """None when gmsh splits this triangle surface into faces within the limit, else why not, in words: tried in a
    child process of its own, which is stopped at the limit (a C loop inside gmsh cannot be stopped from here). (21 Dec,
    tri: a split that RAISED was said as "did not split within 120 s"; it is now said with gmsh's own error.)"""
    import hashlib
    import subprocess
    import sys

    # (the same triangles are read by the scene and by every build: gmsh is asked once - 22 Dec, 120 s each time)
    asked = Path(tempfile.gettempdir()) / f"engineer_split_{hashlib.sha256(Path(stl).read_bytes()).hexdigest()}_{limit_s:g}.txt"
    try:
        return asked.read_text(encoding="utf-8") or None
    except OSError:
        pass
    why = _split_tried(stl, limit_s, subprocess, sys)
    try:
        part = asked.with_suffix(f".{os.getpid()}")
        part.write_text(why or "", encoding="utf-8")
        part.replace(asked)
    except OSError:
        pass
    return why


def _split_tried(stl: Path, limit_s: float, subprocess: Any, sys: Any) -> str | None:
    try:
        rc = subprocess.run([sys.executable, "-m", "meshpipeline.engineer.gmsh_facts", "split", str(stl)],
                            capture_output=True, timeout=limit_s, check=False)
    except subprocess.TimeoutExpired:
        logger.warning("gmsh did not split %s into faces within %.0f s", stl, limit_s)
        return f"gmsh did not split the surface into faces within {limit_s:.0f} s"
    if rc.returncode == 0:
        return None
    text = (rc.stderr or b"").decode("utf-8", "replace") + (rc.stdout or b"").decode("utf-8", "replace")
    said = [ln.strip() for ln in text.splitlines() if ln.strip()]
    last = next((ln for ln in reversed(said) if "Error" in ln or "Exception" in ln), said[-1] if said else "")
    return f"gmsh's split into faces failed (exit {rc.returncode}): {last[:160]}".rstrip(": ")


def _split_once(source: Path, mm: Path, limit_s: float) -> str | None:
    """split_reason, TRIED ONCE PER FILE: a split that failed is noted beside the file with the file's own hash, and
    every later reader of it (the part's faces, each build, each picture is a process of its own) takes the note
    instead of waiting for the limit again (22 Dec: a pipe's run waited two minutes at every look at its mesh)."""
    note = source.with_name(source.name + SPLIT_NOTE)
    sha = hashlib.sha256(source.read_bytes()).hexdigest()
    try:
        seen = json.loads(note.read_text(encoding="utf-8"))
        if seen.get("sha256") == sha and seen.get("why"):
            return str(seen["why"])
    except (OSError, ValueError, AttributeError):
        pass
    why = split_reason(mm, limit_s)
    if why is not None:
        try:
            note.write_text(json.dumps({"sha256": sha, "why": why}), encoding="utf-8")
        except OSError:
            logger.info("the split's note was not written beside %s", source, exc_info=True)
    return why


def _split_only(stl: str) -> None:
    import gmsh
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        gmsh.merge(stl)
        gmsh.model.mesh.removeDuplicateNodes()
        gmsh.model.mesh.classifySurfaces(math.radians(SURFACE_FOLD_DEG), True, True, math.pi)
        gmsh.model.mesh.createGeometry()
    finally:
        gmsh.finalize()


#: on the model: the volume (mm3) the triangles read hold, for the mesh made on them to be held against
HOLDS = "meshpipeline.triangles_hold"


def _done_to(path: Path) -> list[str]:
    """What was done to a run's staged triangle file before it is read (cad/triangle_solid's record beside it: corners joined,
    or closed the way Opus chose, with where and how large), so every build of it says so. [] for any other file."""
    from meshpipeline.cad.triangle_solid import RECORD_FILE, SURFACE_FILE
    if path.name != SURFACE_FILE:
        return []
    try:
        return [str(w) for w in json.loads((path.parent / RECORD_FILE).read_text(encoding="utf-8")).get("words") or [] if w]
    except (OSError, ValueError, AttributeError):
        return []


def load_surface(gmsh, path: str | Path, unit_to_mm: float = 1.0) -> dict[str, Any]:
    """A triangle surface (STL) in millimetres: merged, split into faces where it folds sharper than SURFACE_FOLD_DEG
    and given geometry to mesh on - gmsh's own recipe for an STL (engines/gmsh/surface_volume) - and, when it closes,
    the volume inside it. A surface gmsh cannot give geometry to stays one face of its own triangles; an open one has
    no volume. Faces come from the triangles, so they carry no exact radius."""
    path = Path(str(path))
    k = float(unit_to_mm or 1.0)
    tris = surface_triangles(path)
    if not len(tris):
        raise RuntimeError(f"the surface {path.name} holds no triangles")
    tris, dropped = drop_back_to_back(tris * k)
    closed, where = closed_surface(tris), {}
    if not closed:
        # (corners a rounding apart are joined as the run's staging joins them, so the talk and the run read the same file:
        # cad/triangle_solid.weld_measured; what is open then is told, never closed here)
        from meshpipeline.cad import triangle_solid as TS
        xyz, f = TS.weld(tris)
        if len(f):
            tris, where = xyz[f], TS.open_facts(xyz, f, to_mm=1.0)
            closed = not where and closed_surface(tris)
    out: dict[str, Any] = {"surface": True, "closed": closed, "triangles": int(len(tris)), "unit_to_mm": k,
                           "bonded": False, **({"open_surface": where} if where else {})}
    if done := _done_to(path):
        out["read_words"] = done
    if dropped:
        out["doubled_triangles_dropped"] = dropped
    if closed:
        t = tris - tris.reshape(-1, 3).mean(axis=0)
        holds = float(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6.0)
        gmsh.model.setAttribute(HOLDS, [repr(holds)])
    limit = max(SPLIT_LIMIT_S, SPLIT_S_PER_TRIANGLE * len(tris))
    with tempfile.TemporaryDirectory(prefix="engineer_surface_") as tmp:
        mm = Path(tmp) / "surface_mm.stl"
        _write_stl(mm, tris)
        why = _split_once(path, mm, limit)
        gmsh.merge(str(mm))
    gmsh.model.mesh.removeDuplicateNodes()
    if why is not None:
        # LOCAL FIX, NEVER FATAL: the part is read as one face of its triangles rather than waited on; a closed one
        # still bounds its volume (21 Dec, tri: b002_054 got no volume at all, so every build made no elements)
        out["faces_from"] = "the triangle surface as one face (it could not be split into faces)"
        out["geometry_note"] = why
        if closed:
            try:
                bodies, cavities = surface_volumes(gmsh, tris)
                if bodies > 1 or cavities:
                    out["bodies"], out["sealed_cavities"] = bodies, cavities
            except Exception as exc:      # noqa: BLE001 - faces only, said
                out["volume_note"] = f"{type(exc).__name__}: {exc}"[:200]
        out["volumes"] = len(gmsh.model.getEntities(3))
        return out
    try:
        gmsh.model.mesh.classifySurfaces(math.radians(SURFACE_FOLD_DEG), True, True, math.pi)
        gmsh.model.mesh.createGeometry()
        gmsh.model.geo.synchronize()
        out["faces_from"] = f"the triangle surface, split where it folds sharper than {SURFACE_FOLD_DEG:g} degrees"
    except Exception as exc:      # noqa: BLE001 - LOCAL FIX, NEVER FATAL: one face of the triangles as they are
        out["faces_from"] = "the triangle surface as one face (it could not be split into faces)"
        out["geometry_note"] = f"{type(exc).__name__}: {exc}"[:200]
    if closed:
        try:
            bodies, cavities = surface_volumes(gmsh, tris)
            if bodies > 1 or cavities:
                out["bodies"], out["sealed_cavities"] = bodies, cavities
        except Exception as exc:      # noqa: BLE001 - faces only, said
            out["volume_note"] = f"{type(exc).__name__}: {exc}"[:200]
    else:
        out["volume_note"] = "the surface does not close, so there is no volume inside it to fill"
    out["volumes"] = len(gmsh.model.getEntities(3))
    return out


def surface_volumes(gmsh, tris: np.ndarray) -> tuple[int, int]:
    """The volumes a closed triangle surface's faces bound, one per BODY (18 Dec: every face went into one volume, so a
    file of two bodies, or one with a sealed cavity, was one volume bounded by all of them): the faces joined across
    their shared curves are one closed piece; a piece nested inside another (cad/triangle_solid.pieces, read on the
    triangles) is a sealed cavity of the smallest piece round it, a hole in that volume. Returns (bodies, cavities)."""
    from scipy.spatial import cKDTree

    from meshpipeline.cad import triangle_solid as TS

    surfs = [t for _d, t in gmsh.model.getEntities(2)]
    parent = {s: s for s in surfs}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    by_curve: dict[int, list[int]] = {}
    for s in surfs:
        for _d, c in gmsh.model.getBoundary([(2, s)], oriented=False):
            by_curve.setdefault(abs(int(c)), []).append(s)
    for group in by_curve.values():
        for s in group[1:]:
            parent[find(s)] = find(group[0])
    shells: dict[int, list[int]] = {}
    for s in surfs:
        shells.setdefault(find(s), []).append(s)
    groups = list(shells.values())
    if len(groups) == 1:
        gmsh.model.geo.addVolume([gmsh.model.geo.addSurfaceLoop(groups[0])])
        gmsh.model.geo.synchronize()
        return 1, 0
    # how deep each piece sits, read on the triangles; each shell is the piece its faces' nodes lie on
    xyz, f = TS.weld(tris)
    comp, _vol, depth = TS.pieces(xyz, f)
    vert_piece = np.zeros(len(xyz), dtype=np.int64)
    vert_piece[f.reshape(-1)] = np.repeat(comp, 3)
    tree = cKDTree(xyz)
    info = []
    for g in groups:
        pts = np.concatenate([np.asarray(gmsh.model.mesh.getNodes(2, s, includeBoundary=True)[1]).reshape(-1, 3)
                              for s in g])
        piece = int(np.bincount(vert_piece[tree.query(pts)[1]]).argmax())
        box = np.concatenate([pts.min(axis=0), pts.max(axis=0)])
        info.append({"surfs": g, "depth": int(depth[piece]), "box": box})
    outer = [i for i, d in enumerate(info) if d["depth"] % 2 == 0]
    holes: dict[int, list[int]] = {i: [] for i in outer}
    for j, d in enumerate(info):
        if d["depth"] % 2 == 0:
            continue
        holds = [i for i in outer if info[i]["depth"] == d["depth"] - 1
                 and np.all(info[i]["box"][:3] <= d["box"][:3]) and np.all(info[i]["box"][3:] >= d["box"][3:])]
        if holds:
            holes[min(holds, key=lambda i: float(np.prod(info[i]["box"][3:] - info[i]["box"][:3])))].append(j)
    for i in outer:
        loops = [gmsh.model.geo.addSurfaceLoop(info[i]["surfs"])]
        loops += [gmsh.model.geo.addSurfaceLoop(info[j]["surfs"]) for j in holes[i]]
        gmsh.model.geo.addVolume(loops)
    gmsh.model.geo.synchronize()
    return len(outer), sum(len(v) for v in holes.values())


def _tri_areas(X: np.ndarray, T: np.ndarray) -> np.ndarray:
    if not len(T):
        return np.zeros(0)
    return 0.5 * np.linalg.norm(np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]]), axis=1)


def _curve_chain(gmsh, c: int, tag_index: dict[int, int], X: np.ndarray) -> np.ndarray:
    """A curve's mesh nodes in order along it (its line elements chained end to end), mm; (0, 3) when it has none."""
    types, _et, nodes = gmsh.model.mesh.getElements(1, c)
    segs = [np.asarray(n, dtype=np.int64).reshape(-1, int(gmsh.model.mesh.getElementProperties(int(t))[3]))[:, :2]
            for t, n in zip(types, nodes, strict=True)]
    segs = [s for s in segs if len(s)]
    if not segs:
        return np.zeros((0, 3))
    S = np.vstack(segs)
    nxt: dict[int, list[int]] = {}
    for a, b in S:
        nxt.setdefault(int(a), []).append(int(b))
        nxt.setdefault(int(b), []).append(int(a))
    start = next((n for n, v in nxt.items() if len(v) == 1), int(S[0, 0]))
    order, seen, cur = [start], {start}, start
    while True:
        step = next((n for n in nxt.get(cur, []) if n not in seen), None)
        if step is None:
            break
        order.append(step)
        seen.add(step)
        cur = step
    rows = [tag_index[n] for n in order if n in tag_index]
    return X[rows] if rows else np.zeros((0, 3))


def _box(gmsh, dim: int, tag: int) -> list[float]:
    return [float(v) for v in gmsh.model.getBoundingBox(dim, tag)]


def _r(v: float, k: int = 4) -> float:
    if v == 0 or not math.isfinite(v):
        return float(v)
    return float(f"{v:.{k}g}")


def tessellate(gmsh, diag: float, *, keep: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A light surface tessellation for pictures, thickness rays and pick lookups: nodes (n,3) mm, triangles (m,3),
    the face tag of each triangle. `keep`: a triangle surface keeps its own triangles (they are the part)."""
    if not keep:
        gmsh.option.setNumber("Mesh.MeshSizeMax", diag / 30.0)
        gmsh.option.setNumber("Mesh.MeshSizeMin", diag / 3000.0)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 16)
        gmsh.option.setNumber("Mesh.Algorithm", 6)
        # NO FALL-BACK TO MESHADAPT (21 Dec, ASM9, a 9-body assembly): where Frontal-Delaunay fails on a face gmsh
        # switches to MeshAdapt, which looped on two of its cylinders for 30+ min ("Impossible case in triangle
        # search") while the plan card waited on this reading; without the switch the whole part took ~20 s. A face
        # left unmeshed is filled below (_faces_left_empty), never the end of the reading.
        gmsh.option.setNumber("Mesh.AlgorithmSwitchOnFailure", 0)
        try:
            gmsh.model.mesh.generate(2)
        except Exception as exc:  # noqa: BLE001 - the faces that did mesh stand
            logger.warning("tessellation: some faces were not meshed (%s)", exc)
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    index = np.full(int(tags.max()) + 1 if len(tags) else 1, -1, dtype=np.int64)
    index[tags.astype(np.int64)] = np.arange(len(tags))
    X = xyz.reshape(-1, 3)
    tris, owner = [], []
    for _d, s in gmsh.model.getEntities(2):
        types, _et, nodes = gmsh.model.mesh.getElements(2, s)
        for t, n in zip(types, nodes, strict=True):
            if t != 2:
                continue
            T = index[np.asarray(n, dtype=np.int64).reshape(-1, 3)]
            tris.append(T)
            owner.append(np.full(len(T), s, dtype=np.int64))
    if not keep:
        for s, P, t in _faces_left_empty(gmsh, {int(o[0]) for o in owner if len(o)}, diag):
            tris.append(t + len(X))
            owner.append(np.full(len(t), s, dtype=np.int64))
            X = np.vstack([X, P])
    T = np.vstack(tris) if tris else np.zeros((0, 3), dtype=np.int64)
    F = np.concatenate(owner) if owner else np.zeros(0, dtype=np.int64)
    return X, T, F


def _faces_left_empty(gmsh, done: set[int], diag: float, fine: tuple[float, float] = (1e-3, 0.3)) -> list[tuple[int, np.ndarray, np.ndarray]]:
    """The faces gmsh gave no triangles, in the CAD kernel's own triangles: (face tag, nodes, triangles).

    ONE BAD FACE EMPTIES EVERY FACE AFTER IT: gmsh stops at the first face it cannot mesh (22 Dec, a tube with a
    damaged tip: 4 of 9 faces had triangles, the 400 mm tube none, and the wrap called the file open surfaces). Trying
    the rest again in gmsh can hang; the CAD kernel triangulates each face on its own, in no time. A face is known
    again by its middle and area. Faces without area stay empty. Never raises: what cannot be filled is left out."""
    try:
        empty = {int(s): (np.array(gmsh.model.occ.getCenterOfMass(2, s)), float(gmsh.model.occ.getMass(2, s)))
                 for _d, s in gmsh.model.getEntities(2) if int(s) not in done}
        empty = {s: v for s, v in empty.items() if v[1] > (1e-6 * diag) ** 2}
        if not empty:
            return []
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "model.brep"
            gmsh.write(str(path))
            faces = _kernel_faces(path, diag, fine)
    except Exception as exc:  # noqa: BLE001 - the faces that did mesh stand
        logger.warning("tessellation: the faces left empty could not be filled (%s)", exc)
        return []
    out = []
    for s, (mid, area) in empty.items():
        near = [f for f in faces if abs(f[1] - area) <= 1e-3 * area
                and float(np.linalg.norm(f[0] - mid)) <= 1e-3 * math.sqrt(area) + 1e-6 * diag]
        if near:
            _m, _a, P, t = min(near, key=lambda f: float(np.linalg.norm(f[0] - mid)))
            out.append((s, P, t))
    logger.warning("tessellation: %d of %d faces gmsh left empty were filled by the CAD kernel", len(out), len(empty))
    return out


#: how far the kernel's triangles may stand off the faces (share of the part's diagonal) and turn from one to the next
#: (radians), tried in turn while a face comes without any: a curved strip 1.3% of an assembly across had none at every
#: finer setting and came at the last (mesh hunt, 22 Dec)
KERNEL_FINE = ((1e-3, 0.3), (2e-3, 0.3), (5e-3, 0.6))


def kernel_triangles(gmsh, diag: float, off: float | None = None
                     ) -> tuple[dict[int, tuple[np.ndarray, np.ndarray]], float]:
    """{face: (nodes, triangles)} of every face of the model with area, by the CAD kernel; faces it cannot are left out.
    And how far the triangles may stand off the faces: `off` (mm) when it is closer than the kernel's usual share of the
    part, on which a small hole of a large part would come out a triangle."""
    closer = min(1.0, off / (KERNEL_FINE[0][0] * diag)) if off else 1.0
    least = (1e-6 * diag) ** 2
    every = sum(float(gmsh.model.occ.getMass(2, s)) > least for _d, s in gmsh.model.getEntities(2))
    best: tuple[dict[int, tuple[np.ndarray, np.ndarray]], float] = ({}, 0.0)
    for share, turn in KERNEL_FINE:
        fine = (closer * share, turn)
        got = {s: (P, t) for s, P, t in _faces_left_empty(gmsh, set(), diag, fine)}
        if len(got) > len(best[0]):
            best = (got, fine[0] * diag)
        if len(got) >= every:
            break
    return best


def _kernel_faces(path: Path, diag: float, fine: tuple[float, float]
                  ) -> list[tuple[np.ndarray, float, np.ndarray, np.ndarray]]:
    """Every face of a BREP file as the CAD kernel triangulates it this `fine` (KERNEL_FINE), held to the face where the
    kernel did not keep to it (engines/true_drawing): (middle, area, nodes, triangles)."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepTools import BRepTools
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS, TopoDS_Shape
    from OCP.TopTools import TopTools_IndexedMapOfShape

    from meshpipeline.cad.occ_box import incremental_mesh
    from meshpipeline.engines import true_drawing

    shape = TopoDS_Shape()
    if not BRepTools.Read_s(shape, str(path), BRep_Builder()):
        raise RuntimeError("the CAD kernel could not read the model back")
    incremental_mesh(shape, fine[0] * diag, fine[1], parallel=False)
    found = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, found)
    out = []
    for i in range(1, found.Extent() + 1):
        face = TopoDS.Face_s(found.FindKey(i))
        drawn = true_drawing.of_face(face, fine[0] * diag)
        if drawn is None:
            continue
        P, t, _off = drawn
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        c = props.CentreOfMass()
        out.append((np.array([c.X(), c.Y(), c.Z()]), float(props.Mass()), P,
                    t[:, ::-1] if face.Orientation() == TopAbs_REVERSED else t))
    return out


def ray_hits(origins: np.ndarray, dirs: np.ndarray, A: np.ndarray, B: np.ndarray, C: np.ndarray,
             *, eps: float) -> tuple[np.ndarray, np.ndarray]:
    """Moller-Trumbore, batched: for each ray (unit directions) the nearest hit distance past eps (inf for none) and
    how many triangles it crosses past eps (for the inside test).

    BY BLOCKS OF NEIGHBOURS (18 Dec: 71 of the 99 s a 255-face part's first reading took were these rays, every ray
    tested against every triangle): the triangles go into small blocks of near ones, each with a ball round it, and a
    ray is tested only against the triangles of the blocks whose ball it passes through. The same hits."""
    k = len(origins)
    nearest = np.full(k, np.inf)
    count = np.zeros(k, dtype=np.int64)
    if k == 0 or len(A) == 0:
        return nearest, count
    order, centre, radius = _ray_blocks(A, B, C)
    e1, e2 = B - A, C - A
    for i0 in range(0, k, _RAYS_AT_ONCE):
        to = centre[None, :, :] - origins[i0:i0 + _RAYS_AT_ONCE, None, :]
        along = np.einsum("rbk,rk->rb", to, dirs[i0:i0 + _RAYS_AT_ONCE])
        # (room for rounding: the distance is a difference of squares)
        reach = radius + 1e-6 * (radius.max() + float(np.abs(to).max()))
        rays, blocks = np.nonzero((np.einsum("rbk,rbk->rb", to, to) - along ** 2 <= reach ** 2) & (along >= -reach))
        for j in range(0, len(rays), _PAIRS_AT_ONCE):
            at = blocks[j:j + _PAIRS_AT_ONCE, None] * _BLOCK + np.arange(_BLOCK)
            r, n = np.repeat(rays[j:j + _PAIRS_AT_ONCE], _BLOCK), at.reshape(-1)
            inside = n < len(order)
            r, tri = i0 + r[inside], order[n[inside]]
            d, b, c = dirs[r], e1[tri], e2[tri]
            p = np.cross(d, c)
            det = np.einsum("nk,nk->n", p, b)
            ok = np.abs(det) > 1e-14
            inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
            s = origins[r] - A[tri]
            u = np.einsum("nk,nk->n", s, p) * inv
            q = np.cross(s, b)
            v = np.einsum("nk,nk->n", d, q) * inv
            t = np.einsum("nk,nk->n", c, q) * inv
            hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > eps)
            np.minimum.at(nearest, r[hit], t[hit])
            np.add.at(count, r[hit], 1)
    return nearest, count


#: ray_hits: triangles in a block, rays tested against the blocks at once, (ray, block) pairs looked into at once
_BLOCK, _RAYS_AT_ONCE, _PAIRS_AT_ONCE = 16, 128, 20_000


def _ray_blocks(A: np.ndarray, B: np.ndarray, C: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The triangles in an order that keeps near ones together (their centres along a Z-order curve), and the centre
    and radius of a ball round each block of _BLOCK of them."""
    mid = (A + B + C) / 3.0
    lo = mid.min(axis=0)
    cell = ((mid - lo) / (float((mid - lo).max()) or 1.0) * 1023).astype(np.int64)
    code = np.zeros(len(mid), dtype=np.int64)
    for bit in range(10):
        for axis in range(3):
            code |= ((cell[:, axis] >> bit) & 1) << (3 * bit + axis)
    order = np.argsort(code, kind="stable")
    starts = np.arange(0, len(order), _BLOCK)
    low = np.minimum.reduceat(np.minimum(np.minimum(A, B), C)[order], starts, axis=0)
    high = np.maximum.reduceat(np.maximum(np.maximum(A, B), C)[order], starts, axis=0)
    return order, (low + high) / 2.0, np.linalg.norm(high - low, axis=1) / 2.0


def _normal_at(gmsh, face: int, place: Any, beside: np.ndarray) -> np.ndarray:
    """The CAD's own normal of a face at a place on its edge, turned as `beside` (the outward normal of a triangle next to
    it), which is used where the CAD gives none. A triangle's normal is off by half its turn on a round face."""
    try:
        n = np.asarray(gmsh.model.getNormal(face, gmsh.model.getParametrization(2, face, list(place))), dtype=float)
    except Exception:      # noqa: BLE001 - a face gmsh cannot take a normal on
        return beside
    long = float(np.linalg.norm(n))
    if not math.isfinite(long) or long <= 0:
        return beside      # (the tip of a cone)
    return n / long if float(np.dot(n, beside)) >= 0 else -n / long


def _wedge(beside: list[tuple[np.ndarray, int, np.ndarray]], eps: float) -> tuple[float | None, int, bool]:
    """(the angle at an edge, the part it is in, whether it is a groove) of (outward normal, part, place) beside it: between
    two faces of ONE part, the sharpest of the parts there. Where several parts meet, two faces of two parts say nothing of
    either (22 Dec: a corner piece that runs out to nothing under a round face was told as 180 degrees). A groove goes into
    its part, a slit being one of no width, and counts only where no part there has a corner."""
    found = []
    for v in dict.fromkeys(p for _n, p, _x in beside):
        own = [(n, x) for n, p, x in beside if p == v]
        for i, (n1, x1) in enumerate(own):
            for n2, x2 in own[i + 1:]:
                turn, out = max(-1.0, min(1.0, float(np.dot(n1, n2)))), float(np.dot(x2 - x1, n1))
                found.append((out > eps or (out >= -eps and turn < 0), 180.0 - math.degrees(math.acos(turn)), v))
    if not found:
        return None, 0, False
    groove, angle, v = min(found)
    return _r(angle, 3), v, groove


def _outward_and_thickness(X, T, part_tris: np.ndarray, samples: np.ndarray, eps: float):
    """For sample triangles of one part: their outward normals and the solid's thickness under each (inf where the
    ray found no far side)."""
    A, B, C = X[T[part_tris, 0]], X[T[part_tris, 1]], X[T[part_tris, 2]]
    sA, sB, sC = X[T[samples, 0]], X[T[samples, 1]], X[T[samples, 2]]
    q = (sA + sB + sC) / 3.0
    n = np.cross(sB - sA, sC - sA)
    norm = np.linalg.norm(n, axis=1)
    n = n / np.where(norm > 0, norm, 1.0)[:, None]
    probe = q + eps * n
    _, crossings = ray_hits(probe, np.repeat(_PARITY_DIR[None, :], len(q), axis=0), A, B, C, eps=0.0)
    inside = crossings % 2 == 1
    n = np.where(inside[:, None], -n, n)        # outward
    thick, _ = ray_hits(q, -n, A, B, C, eps=eps * 10)
    return q, n, thick


#: points taken on an edge for the size of what it bounds: a full circle's box is then right to 0.03%
RIM_POINTS = 129


def scene_facts(gmsh, unit_to_mm: float = 1.0, *, surface: bool = False) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """Every part, face and edge with what it is and how big, in mm: the LOOK tools read this. `surface`: the part
    was loaded as a triangle surface (load_surface) - measured on its own triangles, with no exact radii."""
    k = float(unit_to_mm)
    vols = [t for _d, t in gmsh.model.getEntities(3)]
    surfs = [t for _d, t in gmsh.model.getEntities(2)]
    curves = [t for _d, t in gmsh.model.getEntities(1)]
    boxes = [_box(gmsh, d, t) for d, t in gmsh.model.getEntities(3)] or [_box(gmsh, 2, s) for s in surfs]
    lo = np.min([b[:3] for b in boxes], axis=0)
    hi = np.max([b[3:] for b in boxes], axis=0)
    diag = float(np.linalg.norm(hi - lo)) or 1.0
    X, T, F = tessellate(gmsh, diag, keep=surface)
    if not surface and len(X):
        # THE PART'S REAL SIZE (17 Dec): the box of points on its faces, as the geometry check measures it -
        # OpenCascade's default envelope is loose (a B-spline part's by several per cent); kept inside that envelope
        # (gmsh's own tessellation bounds gave a box of nothing like the part on a solid staged in metres)
        on = X[np.unique(T)] if len(T) else X       # (a loose point in the file is no part of it)
        lo, hi = np.maximum(on.min(axis=0), lo), np.minimum(on.max(axis=0), hi)
        diag = float(np.linalg.norm(hi - lo)) or diag
    eps = diag * 1e-7
    areas = _tri_areas(X, T)

    def area_of(s: int) -> float:
        if not surface:
            return float(gmsh.model.occ.getMass(2, s))
        return float(areas[F == s].sum())

    def centre_of_face(s: int) -> list[float]:
        if not surface:
            return list(gmsh.model.occ.getCenterOfMass(2, s))
        own = F == s
        a = areas[own]
        if not len(a) or a.sum() <= 0:
            return [float(v) for v in np.add(_box(gmsh, 2, s)[:3], _box(gmsh, 2, s)[3:]) / 2]
        c = X[T[own]].mean(axis=1)
        return [float(v) for v in (c * a[:, None]).sum(axis=0) / a.sum()]

    face_parts: dict[int, list[int]] = {s: [] for s in surfs}
    part_faces: dict[int, list[int]] = {}
    for v in vols:
        _up, down = gmsh.model.getAdjacencies(3, v)
        part_faces[v] = [int(s) for s in down]
        for s in down:
            face_parts.setdefault(int(s), []).append(v)
    face_edges: dict[int, list[int]] = {}
    edge_faces: dict[int, list[int]] = {c: [] for c in curves}
    for s in surfs:
        _up, down = gmsh.model.getAdjacencies(2, s)
        face_edges[s] = [int(c) for c in down]
        for c in down:
            edge_faces.setdefault(int(c), []).append(s)

    # thickness: per part, rays from sample triangles of each face, through that part's own triangles only
    tri_of_face: dict[int, np.ndarray] = {s: np.nonzero(F == s)[0] for s in surfs}

    rims: dict[int, np.ndarray] = {}

    def rim(c: int) -> np.ndarray:
        """The two corners of the box of edge `c`, from points close together on it."""
        if c not in rims:
            t0, t1 = gmsh.model.getParametrizationBounds(1, c)
            got = np.asarray(gmsh.model.getValue(1, c, np.linspace(t0[0], t1[0], RIM_POINTS)), float).reshape(-1, 3)
            rims[c] = np.stack([got.min(axis=0), got.max(axis=0)])
        return rims[c]

    def real_box(dim: int, tag: int, on: list[int]) -> list[float]:
        """A part's or a face's own size (a rod with curved slots was given to Opus as a part a third longer than it is): the
        points on its faces `on` and on their edges, kept inside the envelope gmsh gives, which goes round a curve's control points."""
        box = _box(gmsh, dim, tag)
        rows = np.concatenate([tri_of_face[s] for s in on if s in tri_of_face] or [np.zeros(0, dtype=np.int64)])
        if surface or not len(rows):
            return box
        P = np.concatenate([X[T[rows]].reshape(-1, 3), *(rim(c) for c in {c for s in on for c in face_edges.get(s, [])})])
        return [*np.maximum(P.min(axis=0), box[:3]).tolist(), *np.minimum(P.max(axis=0), box[3:]).tolist()]
    face_thick: dict[int, list[float]] = {s: [] for s in surfs}
    face_out_normal: dict[int, list[float]] = {}
    #: per edge, one place beside it on each face of each part there: (outward normal, thickness, part, place, face)
    edge_samples: dict[int, list[tuple[np.ndarray, float, int, np.ndarray, int]]] = {c: [] for c in curves}
    edge_nodes: dict[int, set[int]] = {}
    tag_index = {}
    ntags, _x, _p = gmsh.model.mesh.getNodes()
    for i, t in enumerate(ntags):
        tag_index[int(t)] = i
    for c in curves:
        nt, _x, _p = gmsh.model.mesh.getNodes(1, c, includeBoundary=True)
        edge_nodes[c] = {tag_index[int(t)] for t in nt if int(t) in tag_index}
    chains = {c: _curve_chain(gmsh, c, tag_index, X) for c in curves} if surface else {}
    facing: dict[int, float] = {}       # (of each face: whether its triangles are drawn facing out of the solid)

    def length_of(c: int) -> float:
        if not surface:
            return float(gmsh.model.occ.getMass(1, c))
        p = chains.get(c)
        return float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum()) if p is not None and len(p) > 1 else 0.0

    def part_mass(v: int, own_faces: list[int]) -> tuple[float, list[float]]:
        if not surface:
            return float(gmsh.model.occ.getMass(3, v)), list(gmsh.model.occ.getCenterOfMass(3, v))
        rows = np.concatenate([np.nonzero(F == s)[0] for s in own_faces] or [np.zeros(0, dtype=np.int64)])
        if not len(rows):
            b = _box(gmsh, 3, v)
            return 0.0, [float(x) for x in np.add(b[:3], b[3:]) / 2]
        a, b, c = X[T[rows, 0]], X[T[rows, 1]], X[T[rows, 2]]
        six = np.einsum("ij,ij->i", a, np.cross(b, c))
        vol = float(six.sum()) / 6.0
        if abs(vol) <= 1e-30:
            return 0.0, [float(x) for x in X[T[rows]].reshape(-1, 3).mean(axis=0)]
        cen = ((a + b + c) * six[:, None]).sum(axis=0) / (4.0 * six.sum())
        return abs(vol), [float(x) for x in cen]
    for v in vols:
        own = np.concatenate([tri_of_face[s] for s in part_faces[v] if len(tri_of_face.get(s, ()))] or
                             [np.zeros(0, dtype=np.int64)])
        if not len(own):
            continue
        per = max(1, min(_SAMPLES_PER_FACE, _SAMPLES_PER_PART // max(len(part_faces[v]), 1)))
        picks, owners, near_edge = [], [], []
        rng = np.random.default_rng(int(v))
        for s in part_faces[v]:
            tri = tri_of_face.get(s, np.zeros(0, dtype=np.int64))
            if not len(tri):
                continue
            chosen = tri if len(tri) <= per else rng.choice(tri, per, replace=False)
            for t in chosen:
                picks.append(int(t))
                owners.append(s)
                near_edge.append(-1)
            # one sample beside each of the face's edges (thickness and outward normal NEXT TO the edge)
            for c in face_edges.get(s, []):
                nodes = edge_nodes.get(c) or set()
                if not nodes:
                    continue
                touching = [int(t) for t in tri if T[t, 0] in nodes or T[t, 1] in nodes or T[t, 2] in nodes]
                if touching:
                    picks.append(touching[len(touching) // 2])
                    owners.append(s)
                    near_edge.append(c)
        if not picks:
            continue
        q, n, thick = _outward_and_thickness(X, T, own, np.asarray(picks), eps)
        for i, s in enumerate(owners):
            if near_edge[i] >= 0:
                edge_samples[near_edge[i]].append((n[i], float(thick[i]), v, X[T[picks[i]]].mean(axis=0), s))
            else:
                if math.isfinite(thick[i]):
                    face_thick[s].append(float(thick[i]))
                face_out_normal.setdefault(s, [float(x) for x in n[i]])
        drawn = np.cross(X[T[picks, 1]] - X[T[picks, 0]], X[T[picks, 2]] - X[T[picks, 0]])
        for s, way in zip(owners, np.sign((drawn * n).sum(axis=1)), strict=True):
            facing[s] = facing.get(s, 0.0) + float(way)

    parts = []
    for v in vols:
        b = real_box(3, v, part_faces[v])
        mass, centre = part_mass(v, part_faces[v])
        parts.append({
            "id": f"P{v}", "tag": v, "name": gmsh.model.getEntityName(3, v) or "",
            "box_mm": [_r(x * k) for x in b],
            "centre_mm": [_r(x * k) for x in centre],
            "volume_mm3": _r(mass * k ** 3),
            "faces": [f"F{s}" for s in part_faces[v]],
            "touches": sorted({f"P{o}" for s in part_faces[v] for o in face_parts.get(s, []) if o != v}),
        })
    faces = []
    for s in surfs:
        kind = gmsh.model.getType(2, s)
        radius = None
        if not surface:      # (a face of triangles has no exact radius: none is said)
            try:
                lo_p, hi_p = gmsh.model.getParametrizationBounds(2, s)
                mid = [(a + b) / 2 for a, b in zip(lo_p, hi_p, strict=True)]
                kmax, kmin, _d1, _d2 = gmsh.model.getPrincipalCurvatures(s, mid)
                kk = max(abs(float(kmax[0])), abs(float(kmin[0])))
                if kk > 1e-9 and kind != "Plane":
                    radius = _r(1.0 / kk * k)
            except Exception:      # noqa: BLE001 - a surface type gmsh cannot take curvatures on: no radius
                radius = None
        area = area_of(s)
        perim = sum(length_of(c) for c in face_edges.get(s, []))
        th = sorted(face_thick.get(s) or [])
        nb = sorted({f"F{o}" for c in face_edges.get(s, []) for o in edge_faces.get(c, []) if o != s})
        faces.append({
            "id": f"F{s}", "tag": s, "kind": kind, "area_mm2": _r(area * k * k),
            "box_mm": [_r(x * k) for x in real_box(2, s, [s])],
            "centre_mm": [_r(x * k) for x in centre_of_face(s)],
            "radius_mm": radius,
            "outward_normal": [_r(x, 3) for x in face_out_normal[s]] if s in face_out_normal else None,
            "width_mm": _r(2.0 * area / perim * k) if perim > 0 else None,
            "thickness_mm": _r(th[len(th) // 2] * k) if th else None,
            "thinnest_mm": _r(th[0] * k) if th else None,
            "parts": [f"P{v}" for v in face_parts.get(s, [])],
            "edges": [f"E{c}" for c in face_edges.get(s, [])],
            "neighbours": nb,
        })
    edges = []
    for c in curves:
        kind = gmsh.model.getType(1, c)
        radius = None
        if surface:
            p = chains.get(c)
            mid = list(p[len(p) // 2]) if p is not None and len(p) else \
                [float(v) for v in np.add(_box(gmsh, 1, c)[:3], _box(gmsh, 1, c)[3:]) / 2]
        else:
            lo_p, hi_p = gmsh.model.getParametrizationBounds(1, c)
            tm = [(lo_p[0] + hi_p[0]) / 2]
            mid = gmsh.model.getValue(1, c, tm)
        if kind != "Line" and not surface:
            try:
                kk = abs(float(gmsh.model.getCurvature(1, c, tm)[0]))
                radius = _r(1.0 / kk * k) if kk > 1e-9 else None
            except Exception:      # noqa: BLE001
                radius = None
        smp = edge_samples.get(c) or []
        wedge, sharp, groove = _wedge([(n if surface else _normal_at(gmsh, s, mid, n), v, x) for n, _t, v, x, s in smp], eps)
        th = sorted(row[1] for row in smp if math.isfinite(row[1]))
        edges.append({
            "id": f"E{c}", "tag": c, "kind": kind, "length_mm": _r(length_of(c) * k),
            "box_mm": [_r(x * k) for x in _box(gmsh, 1, c)],
            "middle_mm": [_r(x * k) for x in mid],
            "radius_mm": radius,
            "wedge_deg": wedge, **({"groove": True} if groove else {}),
            **({"wedge_of": f"P{sharp}"} if len({row[2] for row in smp}) > 1 else {}),
            "thickness_beside_mm": _r(th[0] * k) if th else None,
            "faces": [f"F{s}" for s in edge_faces.get(c, [])],
            "parts": sorted({f"P{v}" for s in edge_faces.get(c, []) for v in face_parts.get(s, [])}),
        })
    # the polyline of each edge (pictures draw and label it)
    lines = []
    line_owner = []
    for c in curves:
        if surface:
            pts = chains.get(c)
            if pts is None or len(pts) < 2:
                continue
            pts = pts[np.unique(np.linspace(0, len(pts) - 1, min(len(pts), 48)).round().astype(int))]
        else:
            lo_p, hi_p = gmsh.model.getParametrizationBounds(1, c)
            ts = np.linspace(lo_p[0], hi_p[0], 24)
            pts = np.asarray(gmsh.model.getValue(1, c, list(ts))).reshape(-1, 3)
        lines.append(pts)
        line_owner.append(np.full(len(pts), c, dtype=np.int64))
    facts = {
        "unit_to_mm": k,
        "box_mm": [_r(x * k) for x in [*lo, *hi]],
        "diag_mm": _r(diag * k),
        "parts": parts, "faces": faces, "edges": edges,
    }
    arrays = {
        "X": X * k, "T": T, "F": F,
        "L": np.vstack(lines) * k if lines else np.zeros((0, 3)),
        "Lc": np.concatenate(line_owner) if line_owner else np.zeros(0, dtype=np.int64),
    }

    kinds = {s: gmsh.model.getType(2, s) for s in surfs}

    def closest(s: int, p: np.ndarray) -> np.ndarray:
        if kinds[s] == "Plane":
            return p
        return np.asarray(gmsh.model.getClosestPoint(2, s, p.reshape(-1).tolist())[0]).reshape(-1, 3)
    near = NARROW.measure(X, T, F, {s: (facing.get(s, 0.0), len(face_parts.get(s, ()))) for s in surfs},
                          None if surface else closest, slow=[s for s in surfs if kinds[s] not in _ROUND])
    if (narrow := NARROW.width(near)) is not None:
        facts["narrow_width_mm"] = _r(narrow * k)
    size = {"near_at": k, "near_area": k * k, "near_solid": k, "near_gap": k}
    arrays.update({name: a * size.get(name, 1) for name, a in near.items()})
    return facts, arrays


#: gmsh element types: corners of the linear shape each one starts with
_CORNERS = {1: 2, 8: 2, 2: 3, 9: 3, 3: 4, 10: 4, 16: 4, 4: 4, 11: 4, 5: 8, 12: 8, 17: 8, 6: 6, 13: 6, 18: 6,
            7: 5, 14: 5, 19: 5}
_KIND = {4: "tetrahedra", 11: "tetrahedra", 5: "hexahedra", 12: "hexahedra", 17: "hexahedra", 6: "prisms",
         13: "prisms", 18: "prisms", 7: "pyramids", 14: "pyramids", 19: "pyramids"}
#: the most element centroids kept for "what size is it here?" lookups after the build
SAMPLE_CAP = 300_000
#: a face or part of no more elements than this keeps them all
LEAST_KEPT = 200


#: THE FEA SHAPE LIMIT (#1130, 16 Dec): the scaled Jacobian of each tetrahedron's corners, the same number for 4- and
#: 10-node tets (contracts/quality_limits.FEA_SCALED_JACOBIAN_LIMIT). An element under it is "past the limit": counted,
#: listed and worked on, never a refusal; only an invalid element fails a mesh. The list names every element under it.
SHAPE_FLOOR = FEA_SCALED_JACOBIAN_LIMIT
#: what the shape figure is, by mesh
SJ_METRIC = ("scaled Jacobian of each tetrahedron's corners (1 is ideal; under 0 is inverted, or a 10-node tet that is "
             "invalid when curved)")
#: (FEA) hexahedra, prisms and pyramids: Verdict's scaled Jacobian at their corners (engines/solid_shape, the figure
#: the delivered mesh's measure reads for them, engines/fea_quality._measure_mixed); gmsh's corner order is Nastran's
_SOLID_CARD = {"hexahedra": "CHEXA", "prisms": "CPENTA", "pyramids": "CPYRAM"}
#: the worst elements always listed, and the most listed in all
WORST_LISTED = 20
WORST_CAP = 200
#: element faces by corner count (padded to 4 with -1), for neighbours across a shared face
_FACES = SHAPE.FACES


#: an element's volume as tetrahedra, by its corner count
_AS_TETS = {4: ((0, 1, 2, 3),), 5: ((0, 1, 2, 4), (0, 2, 3, 4)), 6: ((0, 1, 2, 5), (0, 1, 5, 4), (0, 4, 5, 3)),
            8: ((0, 1, 2, 6), (0, 2, 3, 6), (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6), (0, 5, 1, 6))}


def _amounts(X: np.ndarray, conn: np.ndarray, dim: int) -> np.ndarray:
    """How much of the mesh each element is: its volume (dim 3) or its area (a triangle, or a quadrangle as two)."""
    if dim == 2:
        halves = ((0, 1, 2), (0, 2, 3)) if conn.shape[1] == 4 else ((0, 1, 2),)
        return sum(0.5 * np.linalg.norm(np.cross(X[conn[:, b]] - X[conn[:, a]], X[conn[:, c]] - X[conn[:, a]]), axis=1)
                   for a, b, c in halves)
    return sum(np.abs(np.einsum("ij,ij->i", X[conn[:, b]] - X[conn[:, a]],
                                np.cross(X[conn[:, c]] - X[conn[:, a]], X[conn[:, d]] - X[conn[:, a]]))) / 6.0
               for a, b, c, d in _AS_TETS[conn.shape[1]])


def _sample(owner: np.ndarray, cap: int = SAMPLE_CAP) -> np.ndarray | slice:
    """The rows kept of a mesh too big to keep whole: an even draw, and a small place's own elements all the same."""
    if len(owner) <= cap:
        return slice(None)
    keep = np.zeros(len(owner), dtype=bool)
    keep[np.random.default_rng(0).choice(len(owner), cap, replace=False)] = True
    _t, inverse, count = np.unique(owner, return_inverse=True, return_counts=True)
    return keep | (count[inverse] <= LEAST_KEPT)


def _least(v: np.ndarray, n: int) -> np.ndarray:
    """The places of the n smallest values, smallest first, ties in the order they stand."""
    if n >= len(v):
        return np.argsort(v, kind="stable")
    at = np.flatnonzero(v <= np.partition(v, n - 1)[n - 1])
    return at[np.argsort(v[at], kind="stable")][:n]


def _node_places(gmsh, index: np.ndarray, n: int) -> tuple[np.ndarray, np.ndarray]:
    """For every node row: the dimension (0 corner, 1 edge, 2 face, 3 inside) and tag of the CAD entity it lies on."""
    dim = np.full(n, 3, dtype=np.int64)
    tag = np.zeros(n, dtype=np.int64)
    for d in (2, 1, 0):
        for _d, t in gmsh.model.getEntities(d):
            got = gmsh.model.mesh.getNodes(d, t, includeBoundary=False, returnParametricCoord=False)[0]
            if len(got):
                rows = index[np.asarray(got, dtype=np.int64)]
                rows = rows[rows >= 0]
                dim[rows], tag[rows] = d, t
    return dim, tag


def bad_elements(gmsh, index: np.ndarray, X: np.ndarray, blocks: list[dict[str, Any]],
                 floor: float = SHAPE_FLOOR, metric: str = SJ_METRIC, held: dict[str, np.ndarray] | None = None) -> dict[str, Any]:
    """The worst elements and every element under the floor (at most WORST_CAP): each one's shape value (`metric`:
    the corner scaled Jacobian on an FEA mesh, the same figure the quality block and the panel read), kind, size
    and shortest edge, where it is (coordinates, part, the CAD faces / edges / corners its nodes lie on, or the
    nearest face when it is inside), and the median size of the elements round it. `held` gets the
    centre, size, shape and part of every one under the floor (BC, BH, BQ_shape, BP: engineer/finished_spot)."""
    q = np.concatenate([b["q"] for b in blocks])
    C = np.vstack([b["c"] for b in blocks])
    H = np.concatenate([b["h"] for b in blocks])
    if held is not None:
        low = q < floor
        held.update(BC=C[low].astype(np.float32), BH=H[low].astype(np.float32), BQ_shape=q[low].astype(np.float32),
                    BP=np.concatenate([np.full(len(b["q"]), int(b["v"]), np.int64) for b in blocks])[low])
    starts = np.cumsum([0] + [len(b["q"]) for b in blocks])
    x = C[:, 0]
    under = int((q < floor).sum())
    pick = _least(q, max(WORST_LISTED, min(under, WORST_CAP)))
    ndim, ntag = _node_places(gmsh, index, len(X))
    on_face = np.flatnonzero(ndim == 2)
    prefix = {0: "V", 1: "E", 2: "F"}
    rows = []
    for k, i in enumerate(pick):
        bi = int(np.searchsorted(starts, i, side="right") - 1)
        b = blocks[bi]
        conn = b["conn"][int(i - starts[bi])]
        pts = X[conn]
        edges = [float(np.linalg.norm(pts[a] - pts[c])) for a, c in _EDGES.get(len(conn), [])]
        touches = sorted({f"{prefix[int(ndim[r])]}{int(ntag[r])}" for r in conn if ndim[r] < 3})
        row: dict[str, Any] = {
            "rank": k + 1, "shape": _r(float(q[i]), 4), "kind": b["kind"], "at_mm": [_r(float(x)) for x in C[i]],
            "size_mm": _r(float(H[i])), "shortest_edge_mm": _r(min(edges)) if edges else None,
            "part": f"P{b['v']}", "touches": touches}
        if not touches and len(on_face):
            d = np.linalg.norm(X[on_face] - C[i], axis=1)
            j = int(np.argmin(d))
            row["inside"] = {"nearest_face": f"F{int(ntag[on_face[j]])}", "depth_mm": _r(float(d[j]))}
        if k < 40:
            # its corners, so a picture can outline the element itself
            row["corners_mm"] = [[_r7(x) for x in p] for p in pts]
            r = 3.0 * max(float(H[i]), 1e-12)
            near = np.flatnonzero(np.abs(x - C[i, 0]) <= r)
            near = near[(np.linalg.norm(C[near] - C[i], axis=1) <= r) & (near != i)]
            if len(near):
                row["neighbours_size_mm"] = _r(float(np.median(H[near])))
        rows.append(row)
    return {"floor": floor, "under_floor": under, "listed": len(rows), "worst": rows, "metric": metric}


def keep_arrays(path: Path, arrays: dict[str, np.ndarray]) -> None:
    """np.savez_compressed at zlib's fastest level: the same file to np.load, a few percent larger, written several times
    faster (its coordinates hardly pack at any level)."""
    import zipfile

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as z:
        for name, a in arrays.items():
            with z.open(f"{name}.npy", "w", force_zip64=True) as fh:
                np.lib.format.write_array(fh, np.asanyarray(a), allow_pickle=False)


def growth(blocks: list[dict[str, Any]], X: np.ndarray | None = None) -> dict[str, Any] | None:
    """How fast the element size changes between neighbours (elements sharing a face): the largest ratio of the two
    sizes, and the 99th percentile of it."""
    keys, owner = [], []
    H = np.concatenate([b["h"] for b in blocks])
    start = 0
    mix = np.int64(-7046029254386353131)        # spreads a face's nodes over one 64-bit number (wrapping)
    for b in blocks:
        faces = _FACES.get(b["conn"].shape[1])
        if faces is None:
            start += len(b["h"])
            continue
        conn = b["conn"]
        for f in faces:
            four = [conn[:, j] if j >= 0 else np.full(len(conn), -1, dtype=np.int64) for j in f]
            c = np.sort(np.stack(four, axis=1), axis=1)
            keys.append(((c[:, 0] * mix + c[:, 1]) * mix + c[:, 2]) * mix + c[:, 3])
            owner.append(np.arange(len(conn), dtype=np.int64) + start)
        start += len(b["h"])
    if not keys:
        return None
    K = np.concatenate(keys)
    O = np.concatenate(owner)
    order = np.argsort(K)
    K, O = K[order], O[order]
    same = K[1:] == K[:-1]
    if not same.any():
        return None
    a, b = np.minimum(O[:-1][same], O[1:][same]), np.maximum(O[:-1][same], O[1:][same])
    ratio = np.maximum(H[a], H[b]) / np.maximum(np.minimum(H[a], H[b]), 1e-12)
    starts = np.cumsum([0] + [len(blk["h"]) for blk in blocks])

    def corners(i: int) -> list[list[float]] | None:
        bi = int(np.searchsorted(starts, i, side="right") - 1)
        if X is None:
            return None
        return [[_r7(x) for x in p] for p in X[blocks[bi]["conn"][int(i - starts[bi])]]]
    return {"max": _r(float(ratio.max()), 3), "p99": _r(float(np.percentile(ratio, 99)), 3),
            "meaning": "the size ratio of two elements that share a face",
            "worst_at": _jumps(np.vstack([blk["c"] for blk in blocks]), H, a, b, ratio, corners)}


#: WHERE THE GROWTH JUMPS ARE (the picture set's close-ups, Areen 16 Dec): the worst JUMPS_LISTED pairs, each a few of
#: its element sizes from any other listed
JUMPS_LISTED = 8


def _r7(v) -> float:
    """A coordinate kept to 7 figures: a 0.07 mm element 146 mm from the origin needs them (4 figures is 0.1 mm)."""
    return float(f"{float(v):.7g}")


def _jumps(C: np.ndarray, H: np.ndarray, a: np.ndarray, b: np.ndarray, ratio: np.ndarray,
           corners=None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for k in _least(-ratio, 400):
        i, j = int(a[k]), int(b[k])
        at = (C[i] + C[j]) / 2
        small = float(min(H[i], H[j]))
        if any(float(np.linalg.norm(at - np.asarray(o["at_mm"]))) <= 6.0 * max(small, o["sizes_mm"][0])
               for o in out):
            continue
        lo_i, hi_i = (i, j) if H[i] <= H[j] else (j, i)
        out.append({"at_mm": [_r(float(x)) for x in at], "ratio": _r(float(ratio[k]), 3),
                    "sizes_mm": [_r(small), _r(float(max(H[i], H[j])))],
                    # the two elements themselves (the smaller first), so a picture can outline them
                    "pair_mm": [[_r7(x) for x in C[lo_i]], [_r7(x) for x in C[hi_i]]]})
        if corners is not None:
            got = [corners(lo_i), corners(hi_i)]
            if all(got):
                out[-1]["pair_corners_mm"] = got
        if len(out) >= JUMPS_LISTED:
            break
    return out


def mesh_volume(X: np.ndarray, blocks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The volume the mesh fills, mm3, whole and by part, each element as it really is: a quadratic one with its curved
    sides (read by its corners alone, a good mesh of a ball is 4% short of it). None when a block's could not be read."""
    if not blocks:
        return None
    total = 0.0
    by_part: dict[str, float] = {}
    for b in blocks:
        s = b["volume"] if "volume" in b else SHAPE.block_volume(X, b["conn"])
        if s is None:
            return None
        total += s
        by_part[f"P{b['v']}"] = by_part.get(f"P{b['v']}", 0.0) + s
    return {"mesh_mm3": _r7(total), "by_part_mm3": {k: _r7(v) for k, v in by_part.items()}}


#: gmsh's 10-node tetrahedron -> the solver's (its last two midside nodes swapped)
GMSH_TET10_TO_SOLVER = (0, 1, 2, 3, 4, 5, 6, 7, 9, 8)


#: the solver measures kept per tetrahedron block (engines/fea_quality.element_measures)
_TET_KEYS = ("scaled_jacobian", "aspect", "jac_ratio", "min_dihedral", "max_dihedral")
#: WHAT IS KEPT OF EVERY TETRAHEDRON BESIDE THE MESH, in the mesh file's order, so a local fix on it measures only the
#: elements it changes: the solver measures, the mean edge, the limits it is past (fea_region_tools.past_bits) and the shape the region
#: tools hold
EACH = (*_TET_KEYS, "past", "held_shape", "size")
EACH_FILE = "elements.npz"


#: tetrahedra measured at a time: a chunk's arrays stay near the processor's cache
_TET_CHUNK = 20_000


def tet_measures(X: np.ndarray) -> dict[str, np.ndarray]:
    """engines/fea_quality.element_measures on one block of tetrahedra (E, 4|10, 3; midside nodes in the solver's
    order), in chunks on the job's cores: the corner scaled Jacobian (#1130: one figure for 4- and 10-node tets, below 0 when invalid,
    curved included), the aspect and Jacobian ratios, the dihedral angles."""
    from meshpipeline.engines.determinism import job_cpus
    from meshpipeline.engines.fea_quality import element_measures
    from meshpipeline.engines.gmsh.fea_region_tools import past_bits

    def one(at: int) -> list[np.ndarray]:
        m = element_measures(X[at:at + _TET_CHUNK])
        return [*(np.asarray(m[key], dtype=float) for key in _TET_KEYS), past_bits(m, 2 if X.shape[1] == 10 else 1),
                np.asarray(m["scaled_jacobian_curved"], dtype=float), cell_size.of_corners(X[at:at + _TET_CHUNK, :4])]
    starts = range(0, len(X), _TET_CHUNK)
    if len(starts) < 2:
        got = [one(at) for at in starts]
    else:                                 # (numpy lets go of Python's lock while it computes)
        with ThreadPoolExecutor(max_workers=max(1, min(int(job_cpus()), len(starts)))) as pool:
            got = list(pool.map(one, starts))
    return {k: np.concatenate([g[i] for g in got]) if got else np.zeros(0) for i, k in enumerate(EACH)}


def keep_each(folder: Path, tags: np.ndarray, each: dict[str, np.ndarray]) -> None:
    np.savez(folder / EACH_FILE, tags=tags, **each)


def each_of(folder: Path, msh) -> dict[str, np.ndarray]:
    """Every tetrahedron's kept measures (EACH) of the build in `folder` whose mesh file is `msh` (msh_file.MshFile):
    as the build kept them when they are of this very mesh, else measured now."""
    _k, tags, nodes = msh.getElements(3)
    try:
        with np.load(folder / EACH_FILE) as got:
            if np.array_equal(got["tags"], tags[0]):
                return {k: got[k] for k in EACH}
    except (OSError, KeyError, ValueError):
        pass
    ids, xyz, _p = msh.getNodes()
    row = np.zeros(int(ids.max()) + 1, dtype=np.int64)
    row[ids] = np.arange(len(ids))
    c = row[nodes[0]].reshape(len(tags[0]), -1)
    if c.shape[1] == 10:
        c = c[:, list(GMSH_TET10_TO_SOLVER)]
    return tet_measures(xyz.reshape(-1, 3)[c])


def shape_measures(blocks: list[np.ndarray], measured: Sequence[dict[str, np.ndarray] | None] | None = None) -> dict[str, Any]:
    """The tetrahedra's shape as the solvers judge it (engines/fea_quality.element_measures): the worst and the 99th
    percentile of aspect ratio (1 ideal) and Jacobian ratio (1 straight), the smallest and largest dihedral angle.
    `measured`: tet_measures already taken on the same blocks (not measured twice)."""
    parts: dict[str, list[np.ndarray]] = {"aspect": [], "jac_ratio": [], "min_dihedral": [], "max_dihedral": []}
    for k, X in enumerate(blocks):
        got = measured[k] if measured is not None and k < len(measured) else None
        m = got if got is not None else tet_measures(X)
        for key in parts:
            parts[key].append(np.asarray(m[key], dtype=float))
    a, j = np.concatenate(parts["aspect"]), np.concatenate(parts["jac_ratio"])
    lo, hi = np.concatenate(parts["min_dihedral"]), np.concatenate(parts["max_dihedral"])

    def fin(v: np.ndarray) -> np.ndarray:
        return v[np.isfinite(v)]
    out = {"metric": "solver shape measures on the tetrahedra (aspect 1 ideal; Jacobian ratio 1 straight)",
           "max_aspect": _r(float(fin(a).max()), 3) if len(fin(a)) else None,
           "aspect_p99": _r(float(np.percentile(fin(a), 99)), 3) if len(fin(a)) else None,
           "max_jacobian_ratio": _r(float(fin(j).max()), 3) if len(fin(j)) else None,
           "min_dihedral": _r(float(lo.min()), 2), "max_dihedral": _r(float(hi.max()), 2),
           "folded": int((~np.isfinite(a)).sum() + (~np.isfinite(j)).sum())}
    return out


def through_wall(scene: dict[str, Any], faces: dict[str, Any]) -> dict[str, float]:
    """Per thin face (one whose thickness the scene measured): its thickness over the median element size built on
    it - about how many elements lie through that wall."""
    out: dict[str, float] = {}
    for f in scene.get("faces") or []:
        t = f.get("thickness_mm")
        h = (faces.get(str(f.get("id"))) or {}).get("median")
        if t and h:
            out[str(f["id"])] = round(float(t) / float(h), 2)
    return out


def mesh_facts(gmsh, unit_to_mm: float = 1.0, each: dict[str, np.ndarray] | None = None
               ) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """The measured element size of the built mesh on every part, face and edge (engines/cell_size: each element's,
    then the place's by volume, area or length), the element kinds and counts, and the shape figure; plus element centroids and sizes for
    lookups anywhere. The shape figure (an FEA solid mesh, the one route that builds with gmsh here): the corner
    scaled Jacobian of every tetrahedron (#1130, held to SHAPE_FLOOR; a 10-node tet invalid when curved reads below 0)
    and Verdict's corner scaled Jacobian on its hexahedra, prisms and pyramids (engines/solid_shape); gmsh minSICN for
    any block that cannot be measured so, said in the metric. `gmsh`: gmsh itself, or a mesh file (msh_file.MshFile).
    `each`: every tetrahedron's measures (EACH) in the mesh's order, taken as they are; given empty, filled with those
    taken here (and their element "tags"), when the mesh is tetrahedra alone."""
    k = float(unit_to_mm)
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    index = np.full(int(tags.max()) + 1 if len(tags) else 1, -1, dtype=np.int64)
    index[tags.astype(np.int64)] = np.arange(len(tags))
    X = xyz.reshape(-1, 3) * k
    out: dict[str, Any] = {"parts": {}, "faces": {}, "edges": {}, "kinds": {}, "elements": 0, "nodes": int(len(tags))}
    cents, sizes, owner, amount = [], [], [], []
    surf: list[tuple[np.ndarray, ...]] = []         # each face's elements: centres, sizes, areas, the face
    lines: list[tuple[np.ndarray, ...]] = []        # each edge's: middles, lengths, the edge
    worst = []
    by_kind: dict[str, float] = {}
    # every element's shape, place, size and corners, for the worst-element list and the growth rate
    blocks: list[dict[str, Any]] = []
    tet_x: list[np.ndarray] = []
    used = np.zeros(len(tags), dtype=bool)     # every node the volume elements hold (their mid-side nodes too)
    tet_m: list[dict[str, np.ndarray] | None] = []
    # the kinds read on gmsh minSICN, and why a tetrahedron block's scaled Jacobian could not be measured
    sicn_kinds: set[str] = set()
    sj_missing: list[str] = []
    known, at = each if each else None, 0
    tet_tags: list[np.ndarray] = []
    for _d, v in gmsh.model.getEntities(3):
        types, etags, nodes = gmsh.model.mesh.getElements(3, v)
        per = []
        q_here = None
        for t, et, n in zip(types, etags, nodes, strict=True):
            c = _CORNERS.get(int(t))
            if c is None:
                continue
            nn = gmsh.model.mesh.getElementProperties(int(t))[3]
            used[index[np.asarray(n, dtype=np.int64)]] = True
            conn = index[np.asarray(n, dtype=np.int64).reshape(-1, nn)[:, :c]]
            tets = int(t) in (4, 11)
            h = known["size"][at:at + len(conn)] if tets and known is not None else cell_size.of_solids(X, conn)
            per.append(h)
            cents.append(X[conn].mean(axis=1))
            sizes.append(h)
            amount.append(_amounts(X, conn, 3))
            owner.append(np.full(len(h), v, dtype=np.int64))
            kind = _KIND.get(int(t), str(t))
            out["kinds"][kind] = out["kinds"].get(kind, 0) + int(len(h))
            out["elements"] += int(len(h))
            q = None
            if tets:
                # C (16 Dec): the solver's shape measures on the tetrahedra, midside nodes in the solver's order
                tet_m.append(None)
                tet_tags.append(np.asarray(et, dtype=np.int64))
                if known is not None:
                    tet_m[-1] = {key: known[key][at:at + len(h)] for key in EACH}
                    at += len(h)
                    tet_x.append(np.zeros((0, nn, 3)))
                else:
                    full = index[np.asarray(n, dtype=np.int64).reshape(-1, nn)]
                    if nn == 10:
                        full = full[:, list(GMSH_TET10_TO_SOLVER)]
                    tet_x.append(X[full])
                # THE FEA SHAPE FIGURE (#1130): the corner scaled Jacobian, the one the limit, the list and the
                # panel read. LOCAL FIX, NEVER FATAL: a block it cannot be measured on reads gmsh minSICN, said
                try:
                    got = tet_m[-1] or tet_measures(tet_x[-1])
                    tet_m[-1] = got
                    q = got["scaled_jacobian"]
                except Exception as exc:      # noqa: BLE001
                    sj_missing.append(f"{kind} in P{v}: {type(exc).__name__}: {exc}"[:200])
            elif kind in _SOLID_CARD:
                try:
                    from meshpipeline.engines import solid_shape

                    q = np.asarray(solid_shape.element_measures(X, conn, _SOLID_CARD[kind])["scaled_jacobian"], float)
                except Exception as exc:      # noqa: BLE001 - LOCAL FIX, NEVER FATAL: minSICN for that block, said
                    sj_missing.append(f"{kind} in P{v}: {type(exc).__name__}: {exc}"[:200])
            if q is None:
                q = np.asarray(gmsh.model.mesh.getElementQualities(list(et), "minSICN"))
                sicn_kinds.add(kind)
            if len(q):
                worst.append(q)
                by_kind[kind] = min(by_kind.get(kind, 1.0), _r(float(q.min()), 3))
                q_here = _r(float(q.min()), 3) if q_here is None else min(q_here, _r(float(q.min()), 3))
            blocks.append({"q": q if len(q) == len(h) else np.ones(len(h)), "c": cents[-1], "h": h, "v": v,
                           "kind": kind, "conn": conn,
                           "volume": SHAPE.block_volume(X, index[np.asarray(n, dtype=np.int64).reshape(-1, nn)], c, gmsh,
                                                        int(t), int(v), k)})
        allh = np.concatenate(per) if per else np.zeros(0)
        out["parts"][f"P{v}"] = cell_size.spread(allh, np.concatenate(amount[len(amount) - len(per):]) if per else None)
        if q_here is not None:
            out["parts"][f"P{v}"]["min_quality"] = q_here
    if tet_x:
        try:
            out["shape"] = shape_measures(tet_x, tet_m)
        except Exception as exc:      # noqa: BLE001 - the solver measures are a LOOK; the mesh stands without them
            out["shape"] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
    all_m = [m for m in tet_m if m]
    if each is not None and known is None and tet_m and len(all_m) == len(tet_m) and set(out["kinds"]) == {"tetrahedra"}:
        each.update({key: np.concatenate([m[key] for m in all_m]) for key in EACH}, tags=np.concatenate(tet_tags))
    # THE NODES OF THE SOLID MESH (16 Dec): the model's node list also holds nodes no volume element uses - the
    # mid-side nodes of a second-order surface on linear tets (the demo shaft: 48,653 listed, 21,383 in its tets) -
    # so the count is of the nodes the volume elements hold, the figure a solver deck carries
    if used.any():
        out["nodes"] = int(used.sum())
    q_all = np.concatenate(worst) if worst else np.zeros(0)
    metric, limit = SJ_METRIC, SHAPE_FLOOR
    if any(b["kind"] in _SOLID_CARD for b in blocks):
        metric += "; hexahedra, prisms and pyramids: the scaled Jacobian at their corners"
    if sicn_kinds:
        metric += "; read on gmsh minSICN instead: " + ", ".join(sorted(sicn_kinds))
    if sj_missing:
        metric += " (the scaled Jacobian could not be measured on " + "; ".join(sj_missing[:3]) + ")"
    out["quality"] = {"metric": metric, "limit": limit,
                      "under_limit": int((q_all < limit).sum()) if len(q_all) else 0,
                      "min": _r(float(q_all.min()), 3) if len(q_all) else None,
                      "p1": _r(float(np.percentile(q_all, 1)), 3) if len(q_all) else None,
                      "inverted": int((q_all <= 0).sum()) if len(q_all) else 0,
                      "min_by_kind": by_kind}
    vol = mesh_volume(X, blocks)
    if vol is not None:
        out["volume"] = vol
    held: dict[str, np.ndarray] = {}
    if blocks:
        try:
            out["bad_elements"] = bad_elements(gmsh, index, X, blocks, floor=limit, metric=metric, held=held)
        except Exception as exc:      # noqa: BLE001 - the list is a LOOK; the mesh stands without it
            out["bad_elements"] = {"error": f"{type(exc).__name__}: {exc}"}
        g = growth(blocks, X)
        if g is not None:
            out["growth"] = g
    for _d, s in gmsh.model.getEntities(2):
        types, _et, nodes = gmsh.model.mesh.getElements(2, s)
        per = []
        for t, n in zip(types, nodes, strict=True):
            c = _CORNERS.get(int(t))
            if c is None:
                continue
            nn = gmsh.model.mesh.getElementProperties(int(t))[3]
            conn = index[np.asarray(n, dtype=np.int64).reshape(-1, nn)[:, :c]]
            per.append(cell_size.of_plane(X, conn))
            surf.append((X[conn].mean(axis=1), per[-1], _amounts(X, conn, 2), np.full(len(conn), s, dtype=np.int64)))
        out["faces"][f"F{s}"] = (cell_size.spread(np.concatenate(per), np.concatenate([a for _c, _h, a, _s in surf[len(surf) - len(per):]]))
                                 if per else {"count": 0})
    for _d, c in gmsh.model.getEntities(1):
        types, _et, nodes = gmsh.model.mesh.getElements(1, c)
        per = []
        for t, n in zip(types, nodes, strict=True):
            if _CORNERS.get(int(t)) != 2:
                continue
            nn = gmsh.model.mesh.getElementProperties(int(t))[3]
            conn = index[np.asarray(n, dtype=np.int64).reshape(-1, nn)[:, :2]]
            per.append(np.linalg.norm(X[conn[:, 0]] - X[conn[:, 1]], axis=1))
            lines.append((X[conn].mean(axis=1), per[-1], np.full(len(conn), c, dtype=np.int64)))
        its = np.concatenate(per) if per else np.zeros(0)
        out["edges"][f"E{c}"] = cell_size.spread(its, its)
    C = np.vstack(cents) if cents else np.zeros((0, 3))
    H = np.concatenate(sizes) if sizes else np.zeros(0)
    O = np.concatenate(owner) if owner else np.zeros(0, dtype=np.int64)
    W = np.concatenate(amount) if amount else np.zeros(0)
    rows_kept = _sample(O)
    C, H, O, W = C[rows_kept], H[rows_kept], O[rows_kept], W[rows_kept]
    # the surface mesh for pictures of the mesh
    tris, towner, of, n_of = [], [], [], 0
    # (and where a triangle is curved, its midside nodes: the gap to the CAD is measured on the element's own surface)
    bent, mids, at = [], [], 0
    for _d, s in gmsh.model.getEntities(2):
        types, _et, nodes = gmsh.model.mesh.getElements(2, s)
        for t, n in zip(types, nodes, strict=True):
            c = _CORNERS.get(int(t))
            if c not in (3, 4):
                continue
            nn = gmsh.model.mesh.getElementProperties(int(t))[3]
            whole = index[np.asarray(n, dtype=np.int64).reshape(-1, nn)]
            conn = whole[:, :c]
            of.append(np.tile(np.arange(len(conn)) + n_of, c - 2))
            n_of += len(conn)
            if c == 4:
                conn = np.vstack([conn[:, [0, 1, 2]], conn[:, [0, 2, 3]]])
            elif nn == 6:
                M = X[whole[:, 3:]]
                bow = np.abs(M - SHAPE.midpoints(X[conn])).max(axis=(1, 2))
                here = np.nonzero(bow > 1e-6 * np.linalg.norm(X[conn[:, 1]] - X[conn[:, 0]], axis=1))[0]
                bent.append(here + at)
                mids.append(M[here])
            at += len(conn)
            tris.append(conn)
            towner.append(np.full(len(conn), s, dtype=np.int64))
    # (only the surface's own nodes go with it: the solid's are most of them and nothing draws those)
    T = np.vstack(tris) if tris else np.zeros((0, 3), dtype=np.int64)
    on = np.unique(T)
    for names, rows in ((("SC", "SH", "SW", "SO"), surf), (("LC", "LH", "LO"), lines)):
        if rows:
            cols = [np.concatenate(col) for col in zip(*rows, strict=True)]
            some = _sample(cols[-1])
            held.update({n: col[some] if n.endswith("O") else col[some].astype(np.float32) for n, col in zip(names, cols, strict=True)})
    out["part_faces"] = {f"P{v}": [f"F{abs(t)}" for _d, t in gmsh.model.getBoundary([(3, v)], combined=False, oriented=False)]
                         for _d, v in gmsh.model.getEntities(3)}
    arrays = {"C": C, "H": H, "O": O, "W": W, **held, "MX": X[on], "MT": np.searchsorted(on, T),
              "MF": np.concatenate(towner) if towner else np.zeros(0, dtype=np.int64),
              "MC": np.concatenate(bent) if bent else np.zeros(0, dtype=np.int64),
              "MM": np.concatenate(mids) if mids else np.zeros((0, 3, 3)),
              "ME": np.concatenate(of) if of else np.zeros(0, dtype=np.int64)}
    return out, arrays


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["split"]:
        _split_only(sys.argv[2])
        sys.exit(0)
    sys.exit(2)
