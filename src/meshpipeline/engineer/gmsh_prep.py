# Responsibility: The mesher's own preparation of a CAD assembly read into gmsh: edges shorter than their own tolerance
#   dropped (they hang the surface mesher and confuse OpenCascade's booleans), and the bodies fragmented into one
#   conformal model only when the fragment is right (every body's pieces add up to the body), else the bodies it got
#   wrong left as drawn - never fatal.
# Boundaries: runs inside a gmsh child (engineer/gmsh_facts.load); no CAD repair (cad/repair owns that): it only removes
#   degenerate edges, the way a mesher prepares geometry, and decides what is fragmented with what.
# Collaborates with: engineer/gmsh_facts.py (load), engineer/routes/gmsh_fea.py (the build says what was done).
from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: an edge is degenerate when it is shorter than this many times the larger tolerance of its two vertices (OpenCascade
#: then cannot tell its ends apart)
DEGENERATE_TOL_X = 1.0
#: a solid whose degenerate edges were dropped is kept only if its volume moved less than this share
FIX_VOLUME_SHARE = 5e-3
#: a fragment is right when every body's pieces add up to the body within this share of its volume
CONSERVE_SHARE = 1e-3
#: fragments tried, each leaving out the bodies the last one got wrong, before every body is left as drawn
BOND_ROUNDS = 3


def _diag(gmsh) -> float:
    x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(-1, -1)
    return float(np.linalg.norm([x1 - x0, y1 - y0, z1 - z0])) or 1.0


# ---------------------------------------------------------------------------------------------------------- edges ---

def _degenerate(solid) -> tuple[int, float, float]:
    """(how many edges of `solid` are shorter than their own vertex tolerance, the longest of them, the largest such
    tolerance)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    edges = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(solid, TopAbs_EDGE, edges)
    n, longest, tol = 0, 0.0, 0.0
    for i in range(1, edges.Extent() + 1):
        e = TopoDS.Edge_s(edges.FindKey(i))
        if BRep_Tool.Degenerated_s(e):
            continue                     # a pole of a sphere or cone: degenerate by design, never dropped
        p = GProp_GProps()
        BRepGProp.LinearProperties_s(e, p)
        length = float(p.Mass())
        t = max(float(BRep_Tool.Tolerance_s(TopExp.FirstVertex_s(e))),
                float(BRep_Tool.Tolerance_s(TopExp.LastVertex_s(e))))
        if length < DEGENERATE_TOL_X * t:
            n, longest, tol = n + 1, max(longest, length), max(tol, t)
    return n, longest, tol


def _volume(shape) -> float:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    p = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, p)
    return float(p.Mass())


def fix_solid(solid) -> tuple[Any, int]:
    """`solid` with its degenerate edges (shorter than their own vertex tolerance) merged into their neighbours, and
    how many were dropped; the solid as it was (and 0) when there are none or the result is not a valid solid of the
    same volume."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.ShapeFix import ShapeFix_Wireframe

    n, longest, tol = _degenerate(solid)
    if not n:
        return solid, 0
    w = ShapeFix_Wireframe(solid)
    w.SetPrecision(longest * 1.01)
    w.SetMaxTolerance(max(tol, longest * 1.01))
    w.ModeDropSmallEdges = True
    try:
        w.FixSmallEdges()
        out = w.Shape()
    except Exception as exc:  # noqa: BLE001 - the solid as drawn
        logger.warning("degenerate edges: not dropped (%s)", str(exc)[:200])
        return solid, 0
    v0, v1 = _volume(solid), _volume(out)
    left, _l, _t = _degenerate(out)
    if not BRepCheck_Analyzer(out).IsValid() or v1 <= 0 or abs(v1 - v0) > FIX_VOLUME_SHARE * abs(v0) or left >= n:
        return solid, 0
    return out, n - left


#: HOW THE CAD IS READ, and what Opus may change after a build failed (Areen, 21 Dec: "yes build both"): the exact scale
#: to millimetres or gmsh's own; the mesher's preparation (short edges merged, zero-thickness skins left out) or the
#: part as drawn; the parts joined into one conformal model or each on its own; OpenCascade's healing or not
READING: dict[str, Any] = {"scaling": "exact", "prepare": True, "bond": True, "heal": False}


def reading_of(asked: dict[str, Any] | None) -> dict[str, Any]:
    """The full reading: what was asked, the build's own way for the rest."""
    return {**READING, **{k: v for k, v in (asked or {}).items() if k in READING}}


def dilate(gmsh, k: float) -> None:
    """gmsh's own scaling (a general transform: planes and cylinders become B-splines)."""
    if abs(k - 1.0) > 1e-12:
        gmsh.model.occ.dilate(gmsh.model.getEntities(), 0.0, 0.0, 0.0, k, k, k)
        gmsh.model.occ.synchronize()


def heal(gmsh) -> None:
    """OpenCascade's shape healing on the model read (small edges and faces fixed, gaps under its tolerance closed);
    undone when it loses a body or changes the volume. Never raises."""
    names = {t: gmsh.model.getEntityName(3, t) for _d, t in gmsh.model.getEntities(3)}
    centres = {t: np.array(gmsh.model.occ.getCenterOfMass(3, t)) for t in names}
    before = sum(float(gmsh.model.occ.getMass(3, t)) for t in names)
    with tempfile.TemporaryDirectory(prefix="gmsh_heal_") as d:
        kept = Path(d) / "read.brep"
        gmsh.write(str(kept))
        try:
            gmsh.model.occ.healShapes([], 1e-6 * _diag(gmsh), True, True, True, False, False)
            gmsh.model.occ.synchronize()
            now = [t for _d, t in gmsh.model.getEntities(3)]
            after = sum(float(gmsh.model.occ.getMass(3, t)) for t in now)
            if len(now) != len(names) or abs(after - before) > CONSERVE_SHARE * abs(before):
                raise RuntimeError("the healed part is not the same part")
        except Exception as exc:  # noqa: BLE001 - the part as read
            logger.warning("heal: undone (%s)", str(exc)[:200])
            _read_back(gmsh, kept, names, centres)


def unbonded(gmsh) -> dict[str, Any]:
    """Every part left as drawn, on its own (Opus asked): the joints tie them where they touch."""
    vols = [t for _d, t in gmsh.model.getEntities(3)]
    if len(vols) < 2:
        return {"bonded": False, "apart": []}
    return {"bonded": False, "apart": vols, "words": "every part is meshed on its own, as asked; the joints tie them "
            "where they touch"}


def to_mm(gmsh, k: float) -> None:
    """The model read, scaled by `k`, every surface kept as the CAD's own (a cylinder a cylinder, a plane a plane).
    gmsh's dilate is a general transform: it turns each one into a B-spline, on which an assembly's fragment failed and
    an edge no longer closed on its face (live 21 Dec: a part staged in metres; every lab run read millimetres).
    Parts keep their names. gmsh's own scaling stands in when the model cannot be written and read back."""
    if abs(k - 1.0) <= 1e-12:
        return
    from meshpipeline.cad.fea_assembly import _scaled as scaled

    vols = gmsh.model.getEntities(3)
    count = [len(gmsh.model.getEntities(d)) for d in (3, 2)]
    names = {t: gmsh.model.getEntityName(3, t) for _d, t in vols}
    centres = {t: np.array(gmsh.model.occ.getCenterOfMass(3, t)) * k for _d, t in vols}
    try:
        from OCP.BRep import BRep_Builder
        from OCP.BRepTools import BRepTools
        from OCP.TopoDS import TopoDS_Shape

        with tempfile.TemporaryDirectory(prefix="gmsh_mm_") as d:
            src, dst = Path(d) / "read.brep", Path(d) / "mm.brep"
            gmsh.write(str(src))
            shape = TopoDS_Shape()
            if not BRepTools.Read_s(shape, str(src), BRep_Builder()):
                raise RuntimeError("the model was not read back")
            if not BRepTools.Write_s(scaled(shape, k), str(dst)):
                raise RuntimeError("the scaled model was not written")
            _read_back(gmsh, dst, names, centres, expect=count)
    except Exception as exc:  # noqa: BLE001 - gmsh's own scaling, never a stop
        logger.warning("scale to mm: gmsh's own scaling used (%s)", str(exc)[:200])
        dilate(gmsh, k)


def _read_back(gmsh, brep: Path, names: dict[int, str], centres: dict[int, Any], expect: list[int] | None = None) -> None:
    """The model replaced by `brep` (millimetres); each part keeps its name: the solid read back whose centre is
    nearest the one it was. `expect`: how many volumes and faces it must hold, else the model is left and it raises."""
    model = gmsh.model.getCurrent()
    unit = gmsh.option.getString("Geometry.OCCTargetUnit")
    gmsh.option.setString("Geometry.OCCTargetUnit", "")      # a BREP reader takes no unit
    try:
        if expect is not None:
            gmsh.model.add(model + "_check")
            try:
                gmsh.model.occ.importShapes(str(brep))
                gmsh.model.occ.synchronize()
                got = [len(gmsh.model.getEntities(d)) for d in (3, 2)]
            finally:
                gmsh.model.remove()
                gmsh.model.setCurrent(model)
            if got != expect:
                raise RuntimeError(f"{got} volumes and faces read back, not {expect}")
        gmsh.model.remove()
        gmsh.model.add(model)
        gmsh.model.occ.importShapes(str(brep))
    finally:
        gmsh.option.setString("Geometry.OCCTargetUnit", unit)
    gmsh.model.occ.synchronize()
    for _d, t in gmsh.model.getEntities(3):
        c = np.array(gmsh.model.occ.getCenterOfMass(3, t))
        was = min(centres, key=lambda key: float(np.linalg.norm(centres[key] - c)))
        if names.get(was):
            gmsh.model.setEntityName(3, t, names[was])


def prepare_solids(gmsh, *, skins: bool = True) -> dict[str, Any] | None:
    """THE MESHER'S PREPARATION OF THE SOLIDS READ, before any fragment (ASM9, 21 Dec: a tube whose vent holes sit on its
    seam and whose boss holes are covered by skins; every surface mesher hung on it, the fragment misread it, and the
    volume mesher answered "a segment and a facet intersect" on the tube alone):
      * edges shorter than their own vertex tolerance merged into their neighbours (fix_solid);
      * zero-thickness skins - a face lying on another face of the same solid, no material between them - left out of
        the mesh, their outline opened through the face they lie on (cad/zero_skins, detect-and-mesh only).
    Each changed solid is put back in its place with its name; faces and edges are numbered afresh. Each change is kept
    only when the solid stays valid and closed with its volume. None when nothing changed (the model untouched).
    `skins` False: the edges only (the hex core opens skins itself, at its join).
    Never raises."""
    try:
        vols = gmsh.model.getEntities(3)
        if not vols or len(gmsh.model.getEntities(2)) != len({abs(t) for _d, t in gmsh.model.getBoundary(
                vols, combined=False, oriented=False)}):
            return None                  # free faces beside the solids: left as read
        return _rewrite(gmsh, vols, skins)
    except Exception as exc:  # noqa: BLE001 - the model as read
        logger.warning("mesher preparation: not done (%s)", str(exc)[:200])
        return None


def prepare_solid(solid, open_skins: bool = True) -> tuple[Any, int, int]:
    """(the solid to mesh, degenerate edges dropped, skins left out); the solid as it was when neither applies."""
    from meshpipeline.cad import zero_skins as ZS

    solid, dropped = fix_solid(solid)
    skins = 0
    if not open_skins:
        return solid, dropped, 0
    try:
        opened = ZS.open_skins(solid)
        if opened.solid is not solid:
            solid, skins = opened.solid, len(opened.skins)
    except Exception as exc:  # noqa: BLE001 - the skins as drawn
        logger.warning("mesher preparation: skins not looked for (%s)", str(exc)[:200])
    return solid, dropped, skins


def _rewrite(gmsh, vols: list[tuple[int, int]], open_skins: bool = True) -> dict[str, Any] | None:
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape

    names = {t: gmsh.model.getEntityName(3, t) for _d, t in vols}
    centres = {t: np.array(gmsh.model.occ.getCenterOfMass(3, t)) for _d, t in vols}
    with tempfile.TemporaryDirectory(prefix="gmsh_prep_") as d:
        src, dst = Path(d) / "read.brep", Path(d) / "prepared.brep"
        gmsh.write(str(src))
        shape = TopoDS_Shape()
        if not BRepTools.Read_s(shape, str(src), BRep_Builder()):
            return None
        solids, dropped, parts, skins, skinned = [], 0, 0, 0, 0
        ex = TopExp_Explorer(shape, TopAbs_SOLID)
        while ex.More():
            s, n, k = prepare_solid(TopoDS.Solid_s(ex.Current()), open_skins)
            solids.append(s)
            dropped, parts, skins, skinned = dropped + n, parts + bool(n), skins + k, skinned + bool(k)
            ex.Next()
        if not (dropped or skins) or len(solids) != len(vols):
            return None
        comp = TopoDS_Compound()
        b = BRep_Builder()
        b.MakeCompound(comp)
        for s in solids:
            b.Add(comp, s)
        BRepTools.Write_s(comp, str(dst))
        _read_back(gmsh, dst, names, centres)
    logger.info("mesher preparation: %d degenerate edge(s) dropped on %d part(s), %d skin(s) left out on %d part(s)",
                dropped, parts, skins, skinned)
    return {"edges": dropped, "parts": parts, "skins": skins, "skin_parts": skinned}


# -------------------------------------------------------------------------------------------------------- bonding ---

def _conserved(before: float, pieces: list[tuple[int, int]], gmsh) -> bool:
    after = sum(float(gmsh.model.occ.getMass(d, t)) for d, t in pieces if d == 3)
    return abs(after - before) <= CONSERVE_SHARE * abs(before) + 1e-9


def bond(gmsh, rebuild: Callable[[], None]) -> dict[str, Any]:
    """The bodies fragmented into one conformal model (bonded parts share the faces where they touch or overlap), and
    the fragment checked: every body's pieces must add up to the body (OpenCascade misreading a body as solid where it
    is hollow hands it the pieces of its neighbours, or loses some of it). A wrong fragment is undone (`rebuild` reads
    the part again, nothing fragmented) and made again without the bodies it got wrong; they are left as drawn, each
    its own volume, joined to the rest where they touch by the joints the build writes. A fragment that fails outright
    leaves every body as drawn. Never raises.

    Returns {"bonded": every body in one conformal model, "apart": [tags left as drawn], "words": what was done}."""
    vols = [t for _d, t in gmsh.model.getEntities(3)]
    if len(vols) < 2:
        return {"bonded": False, "apart": []}
    apart: list[int] = []
    why = ""
    for _round in range(BOND_ROUNDS):
        joined = [t for t in vols if t not in apart]
        if len(joined) < 2:
            break
        before = {t: float(gmsh.model.occ.getMass(3, t)) for t in joined}
        try:
            _o, m = gmsh.model.occ.fragment([(3, joined[0])], [(3, t) for t in joined[1:]])
            gmsh.model.occ.synchronize()
            bad = [t for t, pieces in zip(joined, m, strict=True) if not _conserved(before[t], pieces, gmsh)]
        except Exception as exc:  # noqa: BLE001 - undone below, the bodies as drawn
            why = f"the fragment failed ({str(exc)[:120]})"
            bad = None
        if bad == []:
            break
        rebuild()
        vols = [t for _d, t in gmsh.model.getEntities(3)]
        if bad is None:
            apart = list(vols)
            break
        why = "OpenCascade's fragment misread them (their pieces did not add up to the part)"
        apart += [t for t in bad if t not in apart]
    else:
        apart = list(vols)           # every round went wrong: the last one was undone, every body as drawn
    if not apart:
        return {"bonded": True, "apart": []}
    every = len(apart) >= len(vols) or len(vols) - len(apart) < 2
    if every:
        apart = list(vols)
    names = ", ".join(f"P{t}" for t in apart)
    words = (f"{names} could not be made one conformal mesh with the parts they touch: {why}. "
             + ("Every part is meshed as drawn" if every else f"{names} {'is' if len(apart) == 1 else 'are'} meshed "
                "as drawn, the other parts bonded")
             + "; the joints tie them where they touch")
    logger.warning("bond: %s", words)
    return {"bonded": not every, "apart": apart, "words": words}


# ------------------------------------------------------------------------------------------------- volume meshing ---

#: the model attribute naming the volumes left as drawn (bond's "apart"), set by the load for the build's mesher
APART_ATTRIBUTE = "meshpipeline.apart"


def mark_apart(gmsh, apart: list[int]) -> None:
    """Name the volumes left as drawn on the model, so every volume mesh of this model meshes them on their own."""
    if apart:
        gmsh.model.setAttribute(APART_ATTRIBUTE, [str(int(t)) for t in apart])


def mesh_groups(gmsh) -> list[list[int]]:
    """The volumes meshed together: the conformal rest, then each volume left as drawn on its own. One group (every
    volume) when none was left apart."""
    vols = [t for _d, t in gmsh.model.getEntities(3)]
    try:
        apart = [int(v) for v in gmsh.model.getAttribute(APART_ATTRIBUTE)]
    except Exception:  # noqa: BLE001 - no attribute: nothing left apart
        apart = []
    apart = [t for t in apart if t in vols]
    if _each(gmsh) and len(vols) > 1:
        return [[t] for t in vols]
    if not apart:
        return [vols]
    rest = [t for t in vols if t not in apart]
    return ([rest] if rest else []) + [[t] for t in apart]


#: the model attribute asking for every part to be volume-meshed on its own (the build's second line: mark_each)
EACH_ATTRIBUTE = "meshpipeline.each_part"


def mark_each(gmsh) -> None:
    """Every part of this model is volume-meshed on its own (mesh_groups): the build made again after the parts could
    not be meshed together. A failed volume mesh leaves gmsh meshing nothing more in that process, so this is a fresh
    build's choice, never a retry inside one."""
    gmsh.model.setAttribute(EACH_ATTRIBUTE, ["1"])


def _each(gmsh) -> bool:
    try:
        return bool(gmsh.model.getAttribute(EACH_ATTRIBUTE))
    except Exception:  # noqa: BLE001 - not asked
        return False


#: the finished surface mesh of a build whose volume is still being made, in the build's folder (mm): points P, triangles T
STAGE_SURFACE = "stage_surface.npz"


def keep_surface(gmsh, folder) -> None:
    """The surface mesh written beside the build as it stands before the volume is made, for the step's own picture
    (engineer/ws_tools/stage_views_hook). Whole or not at all; never fails the build."""
    from pathlib import Path

    import numpy as np
    try:
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        at = np.zeros(int(tags.max()) + 1, np.int64)
        at[tags.astype(np.int64)] = np.arange(len(tags))
        tris = [at[gmsh.model.mesh.getElementsByType(2)[1].astype(np.int64)].reshape(-1, 3)]
        quads = at[gmsh.model.mesh.getElementsByType(3)[1].astype(np.int64)].reshape(-1, 4)
        tris += [quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]]
        T = np.concatenate(tris)
        if not len(T):
            return
        used, inv = np.unique(T, return_inverse=True)
        tmp = Path(folder) / f"{STAGE_SURFACE}.part"
        with open(tmp, "wb") as fh:
            np.savez(fh, P=xyz.reshape(-1, 3)[used], T=inv.reshape(-1, 3))
        tmp.replace(Path(folder) / STAGE_SURFACE)
    except Exception as exc:  # noqa: BLE001 - a picture, never the build
        print(f"stage surface: not kept ({type(exc).__name__}: {exc})")


def from_triangles(gmsh) -> bool:
    """Whether the part was read from triangles (its faces are the triangles read: STL, OBJ, a mesh file)."""
    return any(gmsh.model.getType(2, t) == "Discrete surface" for _d, t in gmsh.model.getEntities(2))


def surface_once(gmsh) -> None:
    """The surface mesh, made only when there is none. gmsh makes it again from nothing every time it is asked for the
    second dimension, so asking twice threw away what was done to it in between: the cusps closed, the nodes put back
    on the CAD, the places it crossed itself mended (mesh hunt, 21 Dec)."""
    if not any(len(e) for e in gmsh.model.mesh.getElements(2)[1]):
        gmsh.model.mesh.generate(2)


def generate_volumes(gmsh) -> None:
    """gmsh's volume mesh, group by group (mesh_groups): a volume mesher that meshes every volume at once (HXT) or
    recovers every boundary together cannot take bodies that touch or overlap without sharing faces, so a body left as
    drawn is meshed on its own after the rest, and with mark_each every part is. Faces the parts share stay shared
    (the surface mesh is made once, for all).

    ONLY THE VOLUMES ARE VISIBLE WHILE THEY ARE FILLED (22 Dec): gmsh makes the whole surface again before a volume when
    any visible face does not carry its own "done" mark - and a surface put back from a build that stopped
    (engineer/spot) carries none. A hidden face is used as it is. A group that fails is hung on the error (`parts`)."""
    groups = mesh_groups(gmsh)
    # (a part read from triangles: the triangles it stands on look like a surface already made, and gmsh makes the real
    # one on the way to the volume, so its faces stay visible)
    whole = from_triangles(gmsh)
    if whole and len(groups) < 2:
        try:
            gmsh.model.mesh.generate(3)
        except Exception as exc:
            exc.parts = [t for g in groups for t in g]  # type: ignore[attr-defined]
            raise
        return
    surface_once(gmsh)
    only = gmsh.option.getNumber("Mesh.MeshOnlyVisible")
    gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
    try:
        for group in groups:
            gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
            gmsh.model.setVisibility([(3, t) for t in group], 1, recursive=whole)
            print("filling: " + " ".join(f"P{t}" for t in group), flush=True)   # (read by spot.from_log after a crash)
            try:
                gmsh.model.mesh.generate(3)
            except Exception as exc:
                exc.parts = list(group)  # type: ignore[attr-defined]
                raise
    finally:
        gmsh.model.setVisibility(gmsh.model.getEntities(), 1)
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", only)
