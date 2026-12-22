# Responsibility: The mesher's own preparation of a CAD assembly read into gmsh: edges shorter than their own tolerance
#   dropped (they hang the surface mesher and confuse OpenCascade's booleans), and the bodies fragmented into one
#   conformal model only when the fragment is right (every body's pieces add up to the body), else the bodies it got
#   wrong left as drawn - never fatal.
# Boundaries: runs inside a gmsh child (engineer/gmsh_facts.load); no CAD repair (cad/repair owns that): it only removes
#   degenerate edges, the way a mesher prepares geometry, and decides what is fragmented with what.
# Collaborates with: engineer/gmsh_facts.py (load), engineer/routes/gmsh_fea.py (the build says what was done).
from __future__ import annotations

import json
import logging
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: an edge is degenerate when it is shorter than this many times the larger tolerance of its two vertices (OpenCascade
#: then cannot tell its ends apart)
DEGENERATE_TOL_X = 1.0
#: and when it is shorter than a coordinate of the part can be told apart in single precision, at the size of the model it is in:
#: a spray can had four edges of 0.00002 mm, longer than the tolerance its file states, and the triangles beside them
#: touched each other, which no volume mesher takes (22 Dec)
RESOLUTION = float(np.finfo(np.float32).eps)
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

def _size(shape) -> float:
    """The diagonal of the box of `shape`; 0 when it has none."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    return 0.0 if box.IsVoid() else float(np.sqrt(box.SquareExtent()))


def _degenerate(solid, size: float | None = None) -> tuple[int, float, float]:
    """(how many edges of `solid` are shorter than their own vertex tolerance or than RESOLUTION at `size`, the model's
    (the solid's own when not given), the longest of them, the largest such tolerance)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    edges = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(solid, TopAbs_EDGE, edges)
    least = RESOLUTION * (_size(solid) if size is None else size)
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
        if length < max(DEGENERATE_TOL_X * t, least):
            n, longest, tol = n + 1, max(longest, length), max(tol, t)
    return n, longest, tol


def _volume(shape) -> float:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    p = GProp_GProps()
    # (measured to a tenth of the share it is judged by: without one OpenCascade's volume of a spline face was up to
    # 3.6% off, and a nozzle's edges were kept for a volume that had not moved, 22 Dec)
    BRepGProp.VolumeProperties_s(shape, p, 0.1 * FIX_VOLUME_SHARE)
    return float(p.Mass())


def fix_solid(solid, size: float | None = None) -> tuple[Any, int]:
    """`solid` with its degenerate edges (see _degenerate) merged into their neighbours, and
    how many were dropped; the solid as it was (and 0) when there are none or the result is not a valid solid of the
    same volume."""
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.ShapeFix import ShapeFix_Wireframe

    n, longest, tol = _degenerate(solid, size)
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
    left, _l, _t = _degenerate(out, size)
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


#: the prepared part beside the scene (Prepared), and what was done to it
KEPT_BREP, KEPT_FACTS = "prepared.brep", "prepared.json"
#: whether a part is being prepared to be kept, and the BREP the model now in gmsh was last read back from (_read_back)
_LAST: dict[str, Any] = {"hold": False, "brep": None}


class Prepared:
    """THE PREPARED PART, KEPT FOR EVERY BUILD (22 Dec: each build prepared the same part again, 7 s of an aircraft's 55):
    the scene child keeps the model it numbered the faces on, and a build reads that very file back, so F numbers are
    the same by the same reading. Where the preparation found nothing to do, only that is kept, and the CAD is read as
    always. A part read another way after a failed build (healed, or in gmsh's own scaling) is prepared each time, and
    so is one with any trouble here."""

    def __init__(self, cad: str | Path, k: float, how: dict[str, Any]) -> None:
        p = Path(str(cad))
        self.k = float(k)
        self.cad = p
        self.how = dict(how)
        self.plain = bool(how.get("prepare")) and not how.get("heal") and how.get("scaling") == "exact"

    def _key(self) -> dict[str, Any]:
        import hashlib
        h = hashlib.sha256()
        with open(self.cad, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        return {"cad": h.hexdigest(), "unit_to_mm": self.k, "how": self.how}

    def hold(self, folder: Path | None) -> None:
        """The part is about to be read and prepared: its last BREP is held for `put`."""
        _LAST.update(hold=folder is not None and self.plain, brep=None)

    def put(self, gmsh, folder: Path | None, closed: int, dropped: dict[str, Any] | None) -> None:
        if folder is None or not self.plain:
            return
        try:
            brep = _LAST["brep"]
            if brep is not None:
                (folder / KEPT_BREP).write_bytes(brep)
            (folder / KEPT_FACTS).write_text(json.dumps({
                **self._key(), "rewritten": brep is not None, "closed": closed, "dropped": dropped,
                "names": {str(t): gmsh.model.getEntityName(3, t) for _d, t in gmsh.model.getEntities(3)},
                "faces": len(gmsh.model.getEntities(2))}), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 - every build prepares the part itself
            logger.warning("prepared part: not kept (%s)", str(exc)[:200])
        finally:
            _LAST.update(hold=False, brep=None)

    def _was(self, folder: Path | None) -> dict[str, Any] | None:
        """What the scene kept of this very CAD, unit and reading; None when it kept none."""
        if folder is None or not self.plain or not (Path(folder) / KEPT_FACTS).exists():
            return None
        try:
            was = json.loads((Path(folder) / KEPT_FACTS).read_text(encoding="utf-8"))
            return was if {k: was.get(k) for k in ("cad", "unit_to_mm", "how")} == self._key() else None
        except Exception as exc:  # noqa: BLE001 - prepared again, as before
            logger.warning("prepared part: not read (%s)", str(exc)[:200])
            return None

    def nothing_to_do(self, folder: Path | None) -> bool:
        """Whether the scene's own preparation left this part as it was read."""
        was = self._was(folder)
        return was is not None and not was.get("rewritten")

    def take(self, gmsh, folder: Path | None) -> tuple[int, dict[str, Any] | None] | None:
        """(closed, dropped) with the kept part in the model; None (the model as it was) when there is none for this
        CAD, unit and reading."""
        was = self._was(folder)
        if folder is None or was is None or not was.get("rewritten"):
            return None
        model = gmsh.model.getCurrent()
        unit = gmsh.option.getString("Geometry.OCCTargetUnit")
        try:
            gmsh.option.setString("Geometry.OCCTargetUnit", "")
            gmsh.model.occ.importShapes(str(Path(folder) / KEPT_BREP))
            gmsh.model.occ.synchronize()
            names = {int(t): n for t, n in was["names"].items()}
            if sorted(names) != [t for _d, t in gmsh.model.getEntities(3)] or was["faces"] != len(gmsh.model.getEntities(2)):
                raise RuntimeError("the kept part did not read back as it was")
            for t, n in names.items():
                if n:
                    gmsh.model.setEntityName(3, t, n)
            return int(was["closed"]), was["dropped"]
        except Exception as exc:  # noqa: BLE001 - prepared again, as before
            logger.warning("prepared part: prepared again (%s)", str(exc)[:200])
            gmsh.model.remove()
            gmsh.model.add(model)
            return None
        finally:
            gmsh.option.setString("Geometry.OCCTargetUnit", unit)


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
    if _LAST["hold"]:
        _LAST["brep"] = Path(brep).read_bytes()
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


def prepare_solid(solid, open_skins: bool = True, size: float | None = None) -> tuple[Any, int, int]:
    """(the solid to mesh, degenerate edges dropped, skins left out); the solid as it was when neither applies."""
    from meshpipeline.cad import zero_skins as ZS

    solid, dropped = fix_solid(solid, size)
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
        solids, dropped, parts, skins, skinned, size = [], 0, 0, 0, 0, _size(shape)
        ex = TopExp_Explorer(shape, TopAbs_SOLID)
        while ex.More():
            s, n, k = prepare_solid(TopoDS.Solid_s(ex.Current()), open_skins, size)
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


#: a piece is broken when its triangles hold a volume off the kernel's own number by more than this share of the piece
#: and all that its triangles' own distance from it can account for (that distance times its area), and it holds more
#: than this share of the body it came from
PIECE_OFF, PIECE_OFF_BODY = 0.03, 1e-3


def _broken_pieces(gmsh) -> set[int]:
    """The volumes whose faces do not hold them, by the kernel's own triangles (mesh hunt, 22 Dec: two pipe bends and a
    channel's leg, every part sound as drawn; the fragment left faces that cannot be triangulated or run across the
    part - up to 22 times its volume - while the kernel's volume and validity check said all was well. No surface mesher
    gets through such a face). Never raises: what cannot be measured is not judged."""
    try:
        solids = _solids_in_triangles(gmsh)
    except Exception as exc:  # noqa: BLE001 - not measured, so not judged
        logger.warning("bond: the pieces could not be measured (%s)", exc)
        return set()
    broken = set()
    for _d, v in gmsh.model.getEntities(3):
        mass, mid = float(gmsh.model.occ.getMass(3, v)), np.array(gmsh.model.occ.getCenterOfMass(3, v))
        near = min(solids, key=lambda s: float(np.linalg.norm(s[1] - mid)) + abs(abs(s[0]) - abs(mass)) ** (1 / 3),
                   default=None)
        if near is None or abs(abs(near[0]) - abs(mass)) > 1e-3 * abs(mass):
            continue
        # (a face with no triangles is no fault of its own: where the rest still holds the volume, only the kernel's
        # triangulator missed it, and gmsh may well mesh it - a turbine's part left unjoined for one such face, 22 Dec)
        if abs(abs(near[2]) - abs(mass)) > PIECE_OFF * abs(mass) + near[3]:
            broken.add(int(v))
    return broken


#: how far a body's triangles may stand off its faces when the volume it holds is measured, as a share of its own size
MEASURE_FINE = 1e-3


def _solids_in_triangles(gmsh) -> list[tuple[float, np.ndarray, float, float]]:
    """Every solid of the model: its volume and middle by the kernel, the volume its triangles hold (counted from its
    own middle, so a small face without any changes it little), how far that may be off by the triangles' own distance
    from the faces (MEASURE_FINE of the body's own size: a bolt in a ten-metre frame is measured as closely as alone)."""
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepTools import BRepTools
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS, TopoDS_Shape

    shape = TopoDS_Shape()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "pieces.brep"
        gmsh.write(str(path))
        if not BRepTools.Read_s(shape, str(path), BRep_Builder()):
            raise RuntimeError("the model could not be read back")
    solids, at = [], TopExp_Explorer(shape, TopAbs_SOLID)
    while at.More():
        solids.append(at.Current())
        at.Next()
    away = [MEASURE_FINE * (_size(s) or _diag(gmsh)) for s in solids]
    # (the finest first: a face two bodies share keeps the triangles it has when they are close enough)
    for k in np.argsort(away, kind="stable"):
        BRepMesh_IncrementalMesh(solids[k], away[k], False, 0.3, False)
    out = []
    for solid, off in zip(solids, away, strict=True):
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid, props)
        c = props.CentreOfMass()
        mid, held = np.array([c.X(), c.Y(), c.Z()]), 0.0
        skin = GProp_GProps()
        BRepGProp.SurfaceProperties_s(solid, skin)
        each = TopExp_Explorer(solid, TopAbs_FACE)
        while each.More():
            face, loc = TopoDS.Face_s(each.Current()), TopLoc_Location()
            tri = BRep_Tool.Triangulation_s(face, loc)
            if tri is not None and tri.NbTriangles():
                move = loc.Transformation()
                p = np.array([[q.X(), q.Y(), q.Z()] for q in
                              (tri.Node(k).Transformed(move) for k in range(1, tri.NbNodes() + 1))]) - mid
                t = np.array([tri.Triangle(k).Get() for k in range(1, tri.NbTriangles() + 1)], dtype=np.int64) - 1
                part = float(np.einsum("ij,ij->", p[t[:, 0]], np.cross(p[t[:, 1]], p[t[:, 2]]))) / 6.0
                held += -part if face.Orientation() == TopAbs_REVERSED else part
            each.Next()
        out.append((float(props.Mass()), mid, held, off * abs(skin.Mass())))
    return out


#: two points this close are one to the CAD kernel (OpenCascade's Precision::Confusion, in the model's units)
SAME_POINT = 1e-7


def _no_width(gmsh, bodies: list[int]) -> int:
    """How many faces of these bodies are narrower than the CAD kernel tells two points apart: no element fits on one,
    and every element that stands on it is flat or inside out."""
    n = 0
    for _d, f in gmsh.model.getBoundary([(3, t) for t in bodies], combined=False, oriented=False):
        round_it = sum(float(gmsh.model.occ.getMass(1, c))
                       for _e, c in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False))
        n += round_it > 0 and 2.0 * float(gmsh.model.occ.getMass(2, f)) / round_it < SAME_POINT
    return n


def bond(gmsh, rebuild: Callable[[], None]) -> dict[str, Any]:
    """The bodies fragmented into one conformal model (bonded parts share the faces where they touch or overlap), and
    the fragment checked: every body's pieces must add up to the body (OpenCascade misreading a body as solid where it
    is hollow hands it the pieces of its neighbours, or loses some of it), and no body may gain a face of no width (two
    edges a hair apart, taken for two: a folding chair's elements there were inside out). A wrong fragment is undone (`rebuild` reads
    the part again, nothing fragmented) and made again without the bodies it got wrong; they are left as drawn, each
    its own volume, joined to the rest where they touch by the joints the build writes. A fragment that fails outright
    leaves every body as drawn. Never raises.

    Returns {"bonded": every body in one conformal model, "apart": [tags left as drawn], "words": what was done}."""
    vols = [t for _d, t in gmsh.model.getEntities(3)]
    if len(vols) < 2:
        return {"bonded": False, "apart": []}
    apart: list[int] = []
    why, whys = "", []
    off_as_drawn = _broken_pieces(gmsh)
    for _round in range(BOND_ROUNDS):
        joined = [t for t in vols if t not in apart]
        if len(joined) < 2:
            break
        before = {t: float(gmsh.model.occ.getMass(3, t)) for t in joined}
        flat = {t: _no_width(gmsh, [t]) for t in joined}
        try:
            _o, m = gmsh.model.occ.fragment([(3, joined[0])], [(3, t) for t in joined[1:]])
            gmsh.model.occ.synchronize()
            bad = [t for t, pieces in zip(joined, m, strict=True) if not _conserved(before[t], pieces, gmsh)]
            if not bad:
                # (a body whose own triangles were off as drawn says nothing about the fragment)
                broken = _broken_pieces(gmsh)
                bad = [t for t, pieces in zip(joined, m, strict=True) if t not in off_as_drawn and any(
                    v in broken and abs(float(gmsh.model.occ.getMass(3, v))) > PIECE_OFF_BODY * abs(before[t])
                    for _d, v in pieces)]
            thin = [t for t, pieces in zip(joined, m, strict=True)
                    if t not in bad and _no_width(gmsh, [v for d, v in pieces if d == 3]) > flat[t]]
        except Exception as exc:  # noqa: BLE001 - undone below, the bodies as drawn
            why = f"the fragment failed ({str(exc)[:120]})"
            bad = None
        if bad == [] and not thin:
            break
        rebuild()
        vols = [t for _d, t in gmsh.model.getEntities(3)]
        if bad is None:
            apart = list(vols)
            break
        whys += ["OpenCascade's fragment misread them (their pieces did not add up to the part, or lost its faces)"] if bad else []
        whys += ["joining left a face of no width there"] if thin else []
        why = " and ".join(dict.fromkeys(whys))
        apart += [t for t in [*bad, *thin] if t not in apart]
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
    raw = from_triangles(gmsh) and MADE not in gmsh.model.getAttributeNames()
    if raw or not any(len(e) for e in gmsh.model.mesh.getElements(2)[1]):
        make_surface(gmsh)


#: on the model: its faces hold a surface mesh, not the triangles the part was read from
MADE = "meshpipeline.surface_made"


def make_surface(gmsh) -> None:
    """gmsh's surface mesh from nothing, known as one from then on (surface_once)."""
    gmsh.model.mesh.generate(2)
    gmsh.model.setAttribute(MADE, ["1"])


def can_mesh_again(gmsh) -> bool:
    """Whether every face can be cleared and meshed again: always on CAD; on faces read from triangles only when gmsh
    made them a geometry of their own (else the triangles are all there is of the part)."""
    if not from_triangles(gmsh):
        return True
    for _d, t in gmsh.model.getEntities(2):
        try:
            lo, hi = gmsh.model.getParametrizationBounds(2, t)
            if not all(b > a for a, b in zip(lo, hi, strict=True)):
                return False
        except Exception:  # noqa: BLE001 - no geometry on it
            return False
    return True


@contextmanager
def counted_as_made(gmsh) -> Iterator[None]:
    """gmsh never counts the mesh on faces read from triangles, so it makes them all again before it fills a volume or
    meshes one face, whatever is hidden. It looks for ONE face of another kind that is meshed: a triangle of its own,
    hidden, stands in the model meanwhile (22 Dec: 315 s of surface meshing again before every volume of a mixer)."""
    if not from_triangles(gmsh):
        yield
        return
    geo, mesh = gmsh.model.geo, gmsh.model.mesh
    lo = gmsh.model.getBoundingBox(-1, -1)[:3]
    at = [(lo[0] + x, lo[1] + y, lo[2]) for x, y in ((0, 0), (1, 0), (0, 1))]
    p = [geo.addPoint(*x) for x in at]
    c = [geo.addLine(p[i], p[(i + 1) % 3]) for i in range(3)]
    s = geo.addPlaneSurface([geo.addCurveLoop(c)])
    geo.synchronize()
    own = [(2, s)] + [(1, t) for t in c] + [(0, t) for t in p]
    n = int(mesh.getMaxNodeTag()) + 1
    for i in range(3):
        mesh.addNodes(0, p[i], [n + i], at[i])
    for i in range(3):
        mesh.addElementsByType(c[i], 1, [], [n + i, n + (i + 1) % 3])
    mesh.addElementsByType(s, 2, [], [n, n + 1, n + 2])
    gmsh.model.setVisibility(own, 0)
    try:
        yield
    finally:
        mesh.clear(own)
        for d in (2, 1, 0):
            geo.remove([e for e in own if e[0] == d])
        geo.synchronize()


def generate_volumes(gmsh) -> None:
    """gmsh's volume mesh, group by group (mesh_groups): a volume mesher that meshes every volume at once (HXT) or
    recovers every boundary together cannot take bodies that touch or overlap without sharing faces, so a body left as
    drawn is meshed on its own after the rest, and with mark_each every part is. Faces the parts share stay shared
    (the surface mesh is made once, for all).

    ONLY THE VOLUMES ARE VISIBLE WHILE THEY ARE FILLED (22 Dec): gmsh makes the whole surface again before a volume when
    any visible face does not carry its own "done" mark - and a surface put back from a build that stopped
    (engineer/spot) carries none. A hidden face is used as it is. A group that fails is hung on the error (`parts`)."""
    groups = mesh_groups(gmsh)
    surface_once(gmsh)
    only = gmsh.option.getNumber("Mesh.MeshOnlyVisible")
    gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
    try:
        with counted_as_made(gmsh):
            for group in groups:
                gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
                gmsh.model.setVisibility([(3, t) for t in group], 1)
                print("filling: " + " ".join(f"P{t}" for t in group), flush=True)   # (read by spot.from_log)
                try:
                    gmsh.model.mesh.generate(3)
                except Exception as exc:
                    exc.parts = list(group)  # type: ignore[attr-defined]
                    raise
    finally:
        gmsh.model.setVisibility(gmsh.model.getEntities(), 1)
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", only)
    fill_empty(gmsh)


#: a body smaller than this share of the part's volume may stay empty (a sliver the CAD's own rounding left)
EMPTY_SHARE = 1e-6


def empty_volumes(gmsh) -> list[int]:
    """The volumes left without one element in a mesh that has some, slivers of no size (EMPTY_SHARE) aside."""
    tags = [t for _d, t in gmsh.model.getEntities(3)]
    bare = [t for t in tags if not any(len(e) for e in gmsh.model.mesh.getElements(3, t)[1])]
    if not bare or len(bare) == len(tags):
        return []                    # (nothing at all was made: the build says that itself)

    def holds(t: int) -> float:
        try:
            return abs(float(gmsh.model.occ.getMass(3, t)))
        except Exception:  # noqa: BLE001 - not a CAD volume: its size is not known, so it counts
            return float("inf")
    sizes = {t: holds(t) for t in tags}
    whole = sum(v for v in sizes.values() if v != float("inf"))
    return [t for t in bare if sizes[t] > EMPTY_SHARE * whole]


def fill_empty(gmsh) -> None:
    """A PART LEFT EMPTY WITHOUT A WORD (mesh hunt, 22 Dec: a hinge was delivered with one of its parts holding no
    element, gmsh having ended normally): each such volume is filled on its own by Delaunay, on the surface mesh it
    shares with its neighbours; one that stays empty fails the build, named, never delivered as if it were whole."""
    bare = empty_volumes(gmsh)
    if not bare:
        return
    kept = {k: gmsh.option.getNumber(k) for k in ("Mesh.MeshOnlyVisible", "Mesh.Algorithm3D")}
    try:
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
        gmsh.option.setNumber("Mesh.Algorithm3D", 1)
        for t in bare:
            gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
            gmsh.model.setVisibility([(3, t)], 1, recursive=True)
            try:
                gmsh.model.mesh.generate(3)
            except Exception as exc:  # noqa: BLE001 - said below, with every other part it leaves empty
                print(f"part {t} was left empty and could not be filled on its own: {exc}")
    finally:
        gmsh.model.setVisibility(gmsh.model.getEntities(), 1)
        for k, v in kept.items():
            gmsh.option.setNumber(k, v)
    left = empty_volumes(gmsh)
    if left:
        raise RuntimeError("3D mesh failed: gmsh left " + ", ".join(
            gmsh.model.getEntityName(3, t).split("/")[-1] or f"volume {t}" for t in left) + " empty")
