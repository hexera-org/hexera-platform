# Responsibility: The mesher's own preparation of a CAD assembly read into gmsh: edges shorter than their own tolerance
#   dropped (they hang the surface mesher and confuse OpenCascade's booleans), and the bodies fragmented into one
#   conformal model. A body the fragment gets wrong is FOUND here, with why and what it meets, never settled: a build
#   stops there (stop_unjoined) until Opus has said how the parts are joined (READING: bond, apart, join_within_mm).
# Boundaries: runs inside a gmsh child (engineer/gmsh_facts.load); no CAD repair (cad/repair owns that): it only removes
#   degenerate edges, the way a mesher prepares geometry.
# Collaborates with: engineer/gmsh_facts.py (load), engineer/routes/gmsh_fea.py (the build says what was done).
from __future__ import annotations

import functools
import json
import logging
import math
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.engines.gmsh import as_one, flat_face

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
#: HOW A JOIN NUMBERS THE FACES, EDGES AND POINTS IT MAKES: 2, from the first free number on; 1 (until 23 Dec), after the ones
#: that keep their old number because another body took them over as they were, found by a search in step with the square of
#: the part's size. The scene says which (`loaded`: "numbers"), and a build joins as the scene it was planned on did, so a
#: part planned on before keeps every F and E number. A scene that says nothing is of the first kind
NUMBERS = 2
#: looks at which bodies cannot be joined, each without the bodies the last one got wrong; what still goes wrong after them
#: is told of every body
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


def _box(shape) -> tuple[float, ...]:
    """A box that holds `shape`, its low and its high corner: never too small."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    return (*box.CornerMin().Coord(), *box.CornerMax().Coord())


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


#: HOW THE CAD IS READ, all of it Opus's to change (Areen, 21 Dec: "yes build both"): the exact scale to millimetres or
#: gmsh's own; the mesher's preparation (short edges merged, zero-thickness skins left out) or the part as drawn; the parts
#: joined into one conformal model or each on its own; these parts left out of the join, tied where they touch (`apart`); how
#: far apart two faces may be to be joined as one (`join_within_mm`, 0: the CAD's own tolerance); OpenCascade's healing or not
READING: dict[str, Any] = {"scaling": "exact", "prepare": True, "bond": True, "apart": [], "join_within_mm": 0.0, "heal": False}


def reading_of(asked: dict[str, Any] | None) -> dict[str, Any]:
    """The full reading: what was asked, the build's own way for the rest."""
    return {**READING, **{k: v for k, v in (asked or {}).items() if k in READING}}


def dilate(gmsh, k: float) -> None:
    """gmsh's own scaling (a general transform: planes and cylinders become B-splines)."""
    if abs(k - 1.0) > 1e-12:
        gmsh.model.occ.dilate(gmsh.model.getEntities(), 0.0, 0.0, 0.0, k, k, k)
        gmsh.model.occ.synchronize()


def heal(gmsh) -> str:
    """OpenCascade's shape healing on the model read (small edges and faces fixed, gaps under its tolerance closed);
    undone when it loses a body or changes the volume. What came of it, in words for whoever asked. Never raises."""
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
                raise RuntimeError(f"{len(names)} solid(s) of {before:.6g} mm3 became {len(now)} of {after:.6g} mm3")
        except Exception as exc:  # noqa: BLE001 - the part as read, and said
            logger.warning("heal: undone (%s)", str(exc)[:200])
            _read_back(gmsh, kept, names, centres)
            return f"OpenCascade's healing was asked for and is undone, so the part is as drawn: {str(exc)[:200]}"
    return "OpenCascade's healing was run on the part, as asked"


def unbonded(gmsh) -> dict[str, Any]:
    """Every part left as drawn, on its own (Opus asked)."""
    vols = [t for _d, t in gmsh.model.getEntities(3)]
    if len(vols) < 2:
        return {"bonded": False, "apart": []}
    return {"bonded": False, "apart": vols, "words": f"every part is meshed on its own, as asked: {NOT_HELD}"}


def to_mm(gmsh, k: float) -> str:
    """The model read, scaled by `k`, every surface kept as the CAD's own (a cylinder a cylinder, a plane a plane).
    gmsh's dilate is a general transform: it turns each one into a B-spline, on which an assembly's fragment failed and
    an edge no longer closed on its face (live 21 Dec: a part staged in metres; every lab run read millimetres).
    Parts keep their names. gmsh's own scaling stands in when the model cannot be written and read back; returns the words
    for that, "" otherwise."""
    if abs(k - 1.0) <= 1e-12:
        return ""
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
        return ("the part could not be scaled to millimetres exactly, so gmsh scaled it, which makes every surface a B-spline: "
                + str(exc)[:200])
    return ""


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


def prepare_solids(gmsh, *, skins: bool = True, said: list[str] | None = None) -> dict[str, Any] | None:
    """THE MESHER'S PREPARATION OF THE SOLIDS READ, before any fragment (ASM9, 21 Dec: a tube whose vent holes sit on its
    seam and whose boss holes are covered by skins; every surface mesher hung on it, the fragment misread it, and the
    volume mesher answered "a segment and a facet intersect" on the tube alone):
      * edges shorter than their own vertex tolerance merged into their neighbours (fix_solid);
      * zero-thickness skins - a face lying on another face of the same solid, no material between them - left out of
        the mesh, their outline opened through the face they lie on (cad/zero_skins, detect-and-mesh only).
    Each changed solid is put back in its place with its name; faces and edges are numbered afresh. Each change is kept
    only when the solid stays valid and closed with its volume. None when nothing changed (the model untouched).
    `skins` False: the edges only (the hex core opens skins itself, at its join). `said`: takes the words when it could
    not be done. Never raises."""
    try:
        vols = gmsh.model.getEntities(3)
        if not vols or len(gmsh.model.getEntities(2)) != len({abs(t) for _d, t in gmsh.model.getBoundary(
                vols, combined=False, oriented=False)}):
            return None                  # free faces beside the solids: left as read
        return _rewrite(gmsh, vols, skins)
    except Exception as exc:  # noqa: BLE001 - the model as read
        logger.warning("mesher preparation: not done (%s)", str(exc)[:200])
        if said is not None:
            said.append(f"tiny edges and zero-thickness skins were not looked for, so the part is as drawn: {str(exc)[:200]}")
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

def _conserved(before: float, pieces: list[tuple[int, int]], volume: Callable[[int], float]) -> bool:
    after = sum(volume(t) for d, t in pieces if d == 3)
    return abs(after - before) <= CONSERVE_SHARE * abs(before) + 1e-9


def _turned(before: float, pieces: list[tuple[int, int]], volume: Callable[[int], float], area: Callable[[int], float]) -> list[int]:
    """The pieces of a body that are inside out against the body as drawn. OpenCascade can give a hollow back as a body of its own,
    inside out: it counts against the rest, and hides that the body now fills the hollow and what stands in it. (One thinner than
    the kernel tells two points apart holds nothing, and its sign is rounding.)"""
    return [t for d, t in pieces if d == 3 and volume(t) * before < 0 and abs(volume(t)) > SAME_POINT * area(t)]


def _area(gmsh, body: int) -> float:
    return sum(float(gmsh.model.occ.getMass(2, f)) for _e, f in gmsh.model.getBoundary([(3, body)], combined=False, oriented=False))


def _volumes_once(gmsh) -> Callable[[int], float]:
    """The kernel's own number for a solid of the model as it is now, each measured once."""
    return functools.cache(lambda t: float(gmsh.model.occ.getMass(3, t)))


#: a piece is broken when its triangles hold a volume off the kernel's own number by more than this share of the piece
#: and all that its triangles' own distance from it can account for (that distance times its area), and it holds more
#: than this share of the body it came from
PIECE_OFF, PIECE_OFF_BODY = 0.03, 1e-3


def _broken_pieces(gmsh, volume: Callable[[int], float], only: set[int] | None = None) -> set[int]:
    """The volumes whose faces do not hold them, by the kernel's own triangles (mesh hunt, 22 Dec: two pipe bends and a
    channel's leg, every part sound as drawn; the fragment left faces that cannot be triangulated or run across the
    part - up to 22 times its volume - while the kernel's volume and validity check said all was well. No surface mesher
    gets through such a face). `only`: these bodies, as they are drawn; None: every piece of a model just joined, where the
    join can have changed it. Never raises: what cannot be measured is not judged."""
    try:
        held = _volumes_in_triangles(gmsh, volume, only)
    except Exception as exc:  # noqa: BLE001 - not measured, so not judged
        logger.warning("bond: the pieces could not be measured (%s)", exc)
        return set()
    # (a face with no triangles is no fault of its own: where the rest still holds the volume, only the kernel's
    # triangulator missed it, and gmsh may well mesh it - a turbine's part left unjoined for one such face, 22 Dec)
    return {v for v, (got, off) in held.items() if abs(abs(got) - abs(volume(v))) > PIECE_OFF * abs(volume(v)) + off}


#: how far a body's triangles may stand off its faces when the volume it holds is measured, as a share of its own size, and how
#: much of a turn one spans
MEASURE_FINE, MEASURE_TURN = 1e-3, 0.3


def _bodies(gmsh) -> dict[int, Any]:
    """The kernel's body of every solid of the model, by its number, as they are read back from gmsh. Told by their order: gmsh
    writes the solids first, by number."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopoDS import TopoDS_Iterator, TopoDS_Shape

    shape = TopoDS_Shape()
    with tempfile.TemporaryDirectory(prefix="gmsh_bodies_") as d:
        gmsh.write(str(Path(d) / "model.brep"))
        if not BRepTools.Read_s(shape, str(Path(d) / "model.brep"), BRep_Builder()):
            raise RuntimeError("the CAD kernel could not read the model back")
    each, bodies = TopoDS_Iterator(shape), []
    while each.More():
        if each.Value().ShapeType() == TopAbs_SOLID:
            bodies.append(each.Value())
        each.Next()
    tags = [int(t) for _d, t in gmsh.model.getEntities(3)]
    if len(tags) != len(bodies):
        raise RuntimeError(f"{len(bodies)} bodies read back, not {len(tags)}")
    return dict(zip(tags, bodies, strict=True))


def _volumes_in_triangles(gmsh, volume: Callable[[int], float], only: set[int] | None = None) -> dict[int, tuple[float, float]]:
    """The volume the triangles of a solid hold, and how far that may be off by the triangles' own distance from the faces
    (MEASURE_FINE of the body's own size: a bolt in a ten-metre frame is measured as closely as alone). `only`: these solids,
    whole; None: every one that meets another, by its faces there (_where_they_meet), the others as the kernel has them."""
    from meshpipeline.cad.occ_box import incremental_mesh

    bodies = _bodies(gmsh)
    look = _where_they_meet(bodies) if only is None else {v: b for v, b in bodies.items() if v in only}
    away = {v: MEASURE_FINE * (_size(bodies[v]) or _diag(gmsh)) for v in look}
    # (the finest first: a face two bodies share keeps the triangles it has when they are close enough)
    for v in sorted(look, key=lambda v: away[v]):
        incremental_mesh(look[v], away[v], MEASURE_TURN)
    out = {}
    for v, faces in look.items():
        if _open_skin(bodies[v]):
            out[v] = math.inf, 0.0              # (no volume: its faces do not close round one)
            continue
        off, area = _off_by(faces)
        if off is None or abs(off) > PIECE_OFF * abs(volume(v)) + away[v] * area:
            incremental_mesh(bodies[v], away[v], MEASURE_TURN)
            held, area = _in_triangles(bodies[v])
        else:
            held = volume(v) + off
        out[v] = held, away[v] * area
    return out


def _open_skin(body: Any) -> int:
    """How many faces lie in a body and bound nothing, and how many edges its other faces do not pass once each way: none where
    the faces close round it. The kernel leaves both out of the volume it gives, and says nothing of them."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape

    way = {TopAbs_FORWARD: 1, TopAbs_REVERSED: -1}
    edges, passed, loose = TopTools_IndexedMapOfShape(), [0], 0         # (numbers in the map start at 1)
    faces = TopExp_Explorer(body, TopAbs_FACE)
    while faces.More():
        face = faces.Current()
        faces.Next()
        if face.Orientation() not in way:
            loose += 1
            continue
        round_it = TopExp_Explorer(face, TopAbs_EDGE)
        while round_it.More():
            edge = round_it.Current()
            round_it.Next()
            if (turn := way.get(edge.Orientation())) is None:
                continue
            k = edges.Add(edge)
            if k == len(passed):
                passed.append(0)
            passed[k] += turn
    return loose + sum(n != 0 and not BRep_Tool.Degenerated_s(TopoDS.Edge_s(edges.FindKey(k))) for k, n in enumerate(passed))


def _where_they_meet(bodies: dict[int, Any]) -> dict[int, Any]:
    """Of every solid that holds a point another one holds too, the faces at such points: a join puts every point, edge and face
    it makes or moves into both bodies it comes from, so no other face can have changed."""
    from OCP.BRep import BRep_Builder
    from OCP.TopAbs import TopAbs_FACE, TopAbs_VERTEX
    from OCP.TopExp import TopExp, TopExp_Explorer
    from OCP.TopoDS import TopoDS_Compound
    from OCP.TopTools import TopTools_IndexedMapOfShape

    points, build = TopTools_IndexedMapOfShape(), BRep_Builder()
    held = [0]                                  # (how many bodies hold each point, by its number there: they start at 1)
    for body in bodies.values():
        own = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(body, TopAbs_VERTEX, own)
        for i in range(1, own.Extent() + 1):
            k = points.Add(own.FindKey(i))
            if k == len(held):
                held.append(0)
            held[k] += 1

    def met(face: Any) -> bool:
        at = TopExp_Explorer(face, TopAbs_VERTEX)
        while at.More():
            if held[points.FindIndex(at.Current())] > 1:
                return True
            at.Next()
        return False
    out = {}
    for v, body in bodies.items():
        faces = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(body, TopAbs_FACE, faces)
        there = [f for i in range(1, faces.Extent() + 1) if met(f := faces.FindKey(i))]
        if there:
            out[v] = TopoDS_Compound()
            build.MakeCompound(out[v])
            for f in there:
                build.Add(out[v], f)
    return out


def _off_by(faces: Any) -> tuple[float | None, float]:
    """(how much more volume the triangles on `faces` hold than the faces themselves, by the kernel; None when a face has none
    at all, the triangles' area)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    each = TopExp_Explorer(faces, TopAbs_FACE)
    while each.More():
        tri = BRep_Tool.Triangulation_s(TopoDS.Face_s(each.Current()), TopLoc_Location())
        if tri is None or not tri.NbTriangles():
            return None, 0.0
        each.Next()
    real, drawn, area = GProp_GProps(), GProp_GProps(), GProp_GProps()
    BRepGProp.VolumeProperties_s(faces, real)
    BRepGProp.VolumeProperties_s(faces, drawn, False, False, True)
    BRepGProp.SurfaceProperties_s(faces, area, False, True)
    return float(drawn.Mass()) - float(real.Mass()), abs(float(area.Mass()))


def _in_triangles(body: Any) -> tuple[float, float]:
    """(the volume the triangles on `body` hold, their area), counted from the body's own middle, so a small face without any
    changes it little."""
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    from meshpipeline.cad.occ_box import surface_box

    box = surface_box(body)
    mid = 0.5 * (np.array(box[:3]) + np.array(box[3:])) if box else np.zeros(3)
    held = area = 0.0
    each = TopExp_Explorer(body, TopAbs_FACE)
    while each.More():
        face, loc = TopoDS.Face_s(each.Current()), TopLoc_Location()
        each.Next()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None or not tri.NbTriangles():
            continue
        p = np.array([tri.Node(k).Coord() for k in range(1, tri.NbNodes() + 1)], dtype=float)
        t = np.array([tri.Triangle(k).Get() for k in range(1, tri.NbTriangles() + 1)], dtype=np.int64) - 1
        if not loc.IsIdentity():
            move = loc.Transformation()
            M = np.array([[move.Value(r, c) for c in range(1, 5)] for r in range(1, 4)])
            p = p @ M[:, :3].T + M[:, 3]
        p = p - mid
        across = np.cross(p[t[:, 1]] - p[t[:, 0]], p[t[:, 2]] - p[t[:, 0]])
        part = float(np.einsum("ij,ij->", p[t[:, 0]], across)) / 6.0
        held += -part if face.Orientation() == TopAbs_REVERSED else part
        area += 0.5 * float(np.linalg.norm(across, axis=1).sum())
    return held, area


#: two points this close are one to the CAD kernel (OpenCascade's Precision::Confusion, in the model's units)
SAME_POINT = 1e-7


def _no_width(gmsh, bodies: list[int]) -> int:
    """How many faces of these bodies are narrower than the CAD kernel tells two points apart: no element fits on one,
    and every element that stands on it is flat or inside out."""
    return sum(_faces_of_no_width(gmsh, [(3, t)]) for t in bodies)


def _widths_met(gmsh, joined: list[int], pieces: list[Any]) -> dict[int, int]:
    """_no_width of each body in the pieces a join made of it; 0 where none of its faces that meet another body is so (the rest
    are as drawn)."""
    volumes = {v for p in pieces for d, v in p if d == 3}
    points = {v: {t for _d, t in gmsh.model.getBoundary([(3, v)], combined=False, oriented=False, recursive=True)} for v in volumes}
    times = Counter(t for mine in points.values() for t in mine)
    out = {}
    for t, p in zip(joined, pieces, strict=True):
        mine = [v for d, v in p if d == 3]
        near = [f for f in dict.fromkeys(gmsh.model.getBoundary([(3, v) for v in mine], combined=False, oriented=False))
                if any(times[x] > 1 for _d, x in gmsh.model.getBoundary([f], combined=False, oriented=False, recursive=True))]
        out[t] = _no_width(gmsh, mine) if _faces_of_no_width(gmsh, near) else 0
    return out


def _faces_of_no_width(gmsh, of: list[tuple[int, int]]) -> int:
    """How many of these faces, or of the faces of these bodies, are so narrow."""
    if not of:
        return 0
    n, long = 0, functools.cache(lambda c: float(gmsh.model.occ.getMass(1, c)))
    for _d, f in (of if of[0][0] == 2 else gmsh.model.getBoundary(of, combined=False, oriented=False)):
        round_it = sum(long(c) for _e, c in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False))
        n += round_it > 0 and 2.0 * float(gmsh.model.occ.getMass(2, f)) / round_it < SAME_POINT
    return n


def numbers_of(scene: Mapping[str, Any] | str | Path | None) -> int:
    """How the join of the scene a build was planned on numbered it (NUMBERS); no scene: as a join does now."""
    if isinstance(scene, str | Path):
        scene = json.loads(Path(scene).read_text(encoding="utf-8")) if Path(scene).is_file() else None
    if scene is None:
        return NUMBERS
    return int((scene.get("loaded") or {}).get("numbers") or 1)


@contextmanager
def _joining(gmsh, bodies: list[int], mm: float, numbers: int) -> Iterator[None]:
    """OpenCascade's booleans on `bodies` with faces and edges this far apart (mm) taken for one (0: the CAD's own tolerance),
    and in time with the part's size: gmsh takes the bodies it joined off its lists without searching every other one
    for each of their faces, edges and points (a thousand blocks took 200 s of that search beside 20 s of joining, 23 Dec).
    Only where nothing else holds one of them, or it would be lost there (_theirs_alone)."""
    quick = numbers == NUMBERS and _theirs_alone(gmsh, bodies)
    options = {"Geometry.ToleranceBoolean": float(mm or 0.0), **({"Geometry.OCCFastUnbind": 2.0} if quick else {})}
    was = {name: gmsh.option.getNumber(name) for name in options}
    try:
        for name, value in options.items():
            gmsh.option.setNumber(name, value)
        yield
    finally:
        for name, value in was.items():
            gmsh.option.setNumber(name, value)


def _theirs_alone(gmsh, bodies: list[int]) -> bool:
    """Whether no face, edge or point of `bodies` is another's too: another body's, or a loose face's or edge's."""
    held: dict[int, set[int]] = {2: set(), 1: set(), 0: set()}

    def parts(entities: list[tuple[int, int]]) -> Iterator[tuple[int, set[int]]]:
        while entities and entities[0][0] > 0:
            entities = gmsh.model.getBoundary(entities, combined=False, oriented=False)
            yield (entities[0][0], {t for _d, t in entities}) if entities else (0, set())
    for t in bodies:
        for d, mine in parts([(3, t)]):
            if held[d] & mine:
                return False
            held[d] |= mine
    others = [[(3, t)] for _d, t in gmsh.model.getEntities(3) if t not in set(bodies)]
    others += [[(d, t)] for d in (2, 1) for _d, t in gmsh.model.getEntities(d) if t not in held[d]]
    return not any(held[d] & theirs for other in others for d, theirs in parts(other))


def _boxes(gmsh) -> dict[int, np.ndarray]:
    return {int(t): np.array(gmsh.model.getBoundingBox(3, t)).reshape(2, 3) for _d, t in gmsh.model.getEntities(3)}


def _meets(boxes: dict[int, np.ndarray], t: int, of: dict[int, list[int]]) -> list[dict[str, Any]]:
    """The parts whose boxes reach part `t`'s, and the middle of where they do. `of`: the parts a joined piece came from."""
    tags, every = list(boxes), np.array(list(boxes.values()))
    low, high = np.maximum(every[:, 0], boxes[t][0]), np.minimum(every[:, 1], boxes[t][1])
    return [{"part": f"P{tags[i]}", "at_mm": [round(float(x), 4) for x in (low[i] + high[i]) / 2.0],
             **({"piece_of": [f"P{b}" for b in of[tags[i]]]} if tags[i] in of else {})}
            for i in np.flatnonzero((low <= high).all(axis=1)) if tags[i] != t]


def bond(gmsh, rebuild: Callable[[], None], *, leave: Sequence[int] = (), within: float = 0.0, numbers: int = NUMBERS) -> dict[str, Any]:
    """The bodies fragmented into one conformal model (bonded parts share the faces where they touch or overlap), and
    the fragment checked: every body's pieces must add up to the body (OpenCascade misreading a body as solid where it
    is hollow hands it the pieces of its neighbours, or loses some of it), and no body may gain a face of no width (two
    edges a hair apart, taken for two: a folding chair's elements there were inside out). `leave`: the parts Opus leaves out
    of the join; `within`: how far apart (mm) faces are still joined; `numbers`: how it numbers what it makes (NUMBERS).

    A BODY THE FRAGMENT GETS WRONG IS A STOP, AND OPUS'S TO SETTLE (Areen, 22 Dec: code never works round a failure). The
    fragment is undone (`rebuild` reads the part again) and made again without it, only to find every other body that goes
    wrong and to have a part to look at; what was found is told (`not_joined`) and no mesh is built on it (stop_unjoined).

    Returns {"bonded": every body but `apart` in one conformal model, "apart": [tags not in it], "not_joined": [{"part", "why",
    "meets"}] of those nobody asked to leave, "pieces": {a tag the join made: [the bodies it came from]}, "words"}."""
    vols = [t for _d, t in gmsh.model.getEntities(3)]
    if len(vols) < 2:
        return {"bonded": False, "apart": []}
    asked = [t for t in vols if t in set(leave)]
    if lost := sorted(set(leave) - set(vols)):
        raise ValueError(f"apart: {', '.join(f'P{t}' for t in lost)} is no part of the file as it is read, before the join: "
                         f"P{min(vols)} to P{max(vols)}")
    apart = list(asked)
    wrong: dict[int, Any] = {}
    made: dict[int, Any] = {}
    #: of a body in doubt after a join: (whether its own triangles were off as drawn, how many faces of no width it had). What it had
    #: before says nothing about the join
    drawn: dict[int, tuple[bool, int]] = {}
    for look in range(BOND_ROUNDS + 1):
        joined, bad, undone = [t for t in vols if t not in apart], {}, False
        if len(joined) < 2:
            break
        if look == BOND_ROUNDS:            # (still wrong without everything found so far: no body of these is sure)
            wrong |= dict.fromkeys(joined, f"without {', '.join(f'P{t}' for t in wrong)} the join of the others still went wrong")
            apart = list(vols)
            break
        as_read = _volumes_once(gmsh)
        before = {t: as_read(t) for t in joined}
        try:
            m = _fragment(gmsh, joined, within, numbers)
            volume = _volumes_once(gmsh)
            for t, pieces in zip(joined, m, strict=True):
                turned = _turned(before[t], pieces, volume, functools.partial(_area, gmsh))
                if turned or not _conserved(before[t], pieces, volume):
                    held = [v for d, v in pieces if d == 3]
                    now = sum(volume(v) for v in held if v not in turned)
                    bad[t] = (f"joined, it holds {now:.6g} mm3, and {before[t]:.6g} mm3 as drawn"
                              + (f"; {len(turned)} of its {len(held)} pieces came out inside out" if turned else ""))
            broken = _broken_pieces(gmsh, volume) if not bad else set()
            open_ = {t for t, pieces in zip(joined, m, strict=True)
                     if any(v in broken and abs(volume(v)) > PIECE_OFF_BODY * abs(before[t]) for _d, v in pieces)}
            flat = {t: n for t, n in _widths_met(gmsh, joined, m).items() if n and t not in bad}
            if doubt := (open_ | set(flat)) - set(drawn):
                rebuild()
                undone, off = True, _broken_pieces(gmsh, _volumes_once(gmsh), doubt)
                drawn |= {t: (t in off, _no_width(gmsh, [t])) for t in doubt}
            for t in joined:
                if t in open_ and not drawn[t][0]:
                    bad[t] = "joined, it has faces that no longer close round it"
                elif flat.get(t, 0) > drawn.get(t, (False, 0))[1]:
                    bad[t] = "joined, it gets a face of no width, narrower than the CAD kernel tells two points apart"
            if undone and not bad:               # (nothing the join did: the same join again, looked at already)
                undone = False
                m = _fragment(gmsh, joined, within, numbers)
        except Exception as exc:  # noqa: BLE001 - told of every body in it, below
            bad = dict.fromkeys(joined, f"OpenCascade could not join these {len(joined)} parts at all: {str(exc)[:160]}")
        if not bad:
            for t, pieces in zip(joined, m, strict=True):
                for v in [v for d, v in pieces if d == 3 and v != t]:
                    made.setdefault(int(v), []).append(t)
            break
        if not undone:
            rebuild()
        vols = [t for _d, t in gmsh.model.getEntities(3)]
        wrong |= bad
        apart += [t for t in bad if t not in apart]
    if not apart:
        return {"bonded": True, "apart": [], **({"pieces": made} if made else {})}
    every = len(vols) - len(apart) < 2
    boxes = _boxes(gmsh)
    rows = [{"part": f"P{t}", "why": why, "meets": _meets(boxes, t, made)} for t, why in sorted(wrong.items())]
    words = _join_words(asked, rows)
    logger.warning("bond: %s", words)
    return {"bonded": not every, "apart": list(vols) if every else apart, "words": words,
            **({"not_joined": rows} if rows else {}), **({"pieces": made} if made else {})}


def _join_words(left_out: Sequence[int], rows: list[dict[str, Any]]) -> str:
    """How the parts are joined, for whoever reads the mesh: the ones left out because it was asked, and the ones nobody has
    said anything about."""
    said = [f"{r['part']}: {r['why']}" + (f" (it meets {PLACES.words([x['part'] for x in r['meets']])})" if r["meets"] else "") for r in rows]
    return ". ".join(filter(None, [
        f"{', '.join(f'P{t}' for t in left_out)} left out of the join, as asked: {NOT_HELD}" if left_out else "",
        "not one mesh with the parts they meet, and nobody has said what to do there: " + "; ".join(said) if said else ""]))


def said_at_the_stop(loaded: dict[str, Any], controls: list[dict[str, Any]], reading: dict[str, Any] | None = None) -> dict[str, Any]:
    """`loaded` once Opus has answered the stop of the parts that are not joined (stop_unjoined) with parts to fill on their own
    (engineer/spot's `apart`): that says how they are joined as much as the reading does, so they, and those that meet no other part
    but them, are left out of the join because it was asked. The stop is never raised twice for the same parts, and the ones nobody
    has spoken of still stop the build."""
    from meshpipeline.engineer import spot as SPOT
    alone = {str(p) for c in SPOT.of(controls) if c.get("how") == "fill_apart" for p in c.get("parts") or []}
    rows = loaded.get("not_joined") or []
    still = [r for r in rows if r["part"] not in alone and not (r["meets"] and all(x["part"] in alone for x in r["meets"]))]
    if len(still) == len(rows):
        return loaded
    asked = {str(p) for p in reading_of(reading)["apart"]} | {r["part"] for r in rows if r not in still}
    return {**{k: v for k, v in loaded.items() if k != "not_joined"}, **({"not_joined": still} if still else {}),
            "bond_words": _join_words(sorted(int(p.lstrip("P")) for p in asked), still)}


def _fragment(gmsh, bodies: list[int], within: float, numbers: int) -> list[Any]:
    """These bodies in one conformal model; for each the pieces it is now."""
    with _joining(gmsh, bodies, within, numbers):
        _out, pieces = gmsh.model.occ.fragment([(3, bodies[0])], [(3, t) for t in bodies[1:]])
        gmsh.model.occ.synchronize()
    return pieces


def stop_unjoined(gmsh, loaded: dict[str, Any], reading: dict[str, Any] | None = None) -> None:
    """Raise the stop of the step that joins the parts, when some could not be joined and Opus has not said what to do with
    them: ONE stop, every part and place in it, with how far apart each pair really stands (measured here, for a stop only)."""
    from meshpipeline.engineer.spot import Stopped

    rows = loaded.get("not_joined") or []
    if not rows:
        return
    pairs: dict[tuple[int, ...], dict[str, Any]] = {}
    try:
        bodies = _bodies(gmsh)
    except Exception:  # noqa: BLE001 - each pair says for itself that it was not measured
        bodies = {}
    for r in rows:
        for x in r["meets"]:
            a, b = sorted((int(r["part"][1:]), int(x["part"][1:])))
            if (a, b) not in pairs:
                pairs[a, b] = {"parts": [f"P{a}", f"P{b}"], **_between(gmsh, a, b, x["at_mm"], bodies)}
    # (the ones that touch first: two boxes can meet round parts that do not)
    told = sorted(pairs.values(), key=lambda p: p["apart_mm"] or 0.0)
    stop = Stopped("the parts are not one conformal mesh: " + "; ".join(f"{r['part']}: {r['why']}" for r in rows),
                   [], [int(r["part"][1:]) for r in rows], [], kind="join", count=len(rows), places=told)
    how = reading_of(reading)
    stop.more = {"joined_now": {k: how[k] for k in ("bond", "apart", "join_within_mm", "heal")}, "meshed_so_far": "nothing"}
    raise stop


def _between(gmsh, a: int, b: int, at: list[float], bodies: dict[int, Any] | None = None) -> dict[str, Any]:
    """How far apart two parts stand (mm; 0: they touch or run into each other) and where, by the CAD kernel. `bodies`: _bodies, when
    they are read back already."""
    try:
        bodies = _bodies(gmsh) if bodies is None else bodies
        gap, where = _nearest(bodies[a], bodies[b])
    except Exception as exc:  # noqa: BLE001 - where their boxes meet, and said as not measured
        return {"at_mm": at, "apart_mm": None, "not_measured": str(exc)[:120]}
    return {"at_mm": [round(float(v), 4) for v in (at if where is None else where)], "apart_mm": float(f"{gap:.4g}")}


def _nearest(one: Any, other: Any) -> tuple[float, np.ndarray | None]:
    """(the least distance between two bodies, the middle of it; 0 and None where they touch or one holds some of the other).
    Face by face, the ones whose boxes are nearest first, until no box left is as near: asked of two whole bodies the kernel
    looks for every place at that distance on every pair of faces (152 s for six pairs of parts of 1,000 faces, 23 Dec)."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.TopAbs import TopAbs_FACE, TopAbs_IN, TopAbs_VERTEX
    from OCP.TopoDS import TopoDS
    from scipy.spatial import cKDTree

    from meshpipeline.engineer.kernel_drawing import _index

    def of(body: Any) -> tuple[list[Any], np.ndarray, list[Any], np.ndarray]:
        faces, points = _index(body, TopAbs_FACE), _index(body, TopAbs_VERTEX)
        each = [faces.FindKey(i) for i in range(1, faces.Extent() + 1)]
        ends = [BRep_Tool.Pnt_s(TopoDS.Vertex_s(points.FindKey(i))) for i in range(1, points.Extent() + 1)]
        return each, np.array([_box(f) for f in each]).reshape(-1, 6), ends, np.array([p.Coord() for p in ends]).reshape(-1, 3)
    (F, A, P, X), (G, B, Q, Y) = of(one), of(other)
    best, where = np.inf, None
    if len(X) and len(Y):                                   # (two corners: never farther than this)
        far, k = cKDTree(Y).query(X)
        i = int(np.argmin(far))
        best, where = float(far[i]), 0.5 * (X[i] + Y[k[i]])

    def apart(low: np.ndarray, high: np.ndarray, box: np.ndarray) -> np.ndarray:
        return np.linalg.norm(np.maximum(np.maximum(low - box[3:], box[:3] - high), 0.0), axis=-1)
    whole = [np.concatenate([Z[:, :3].min(axis=0), Z[:, 3:].max(axis=0)]) for Z in (A, B)]
    near = np.flatnonzero(apart(B[:, :3], B[:, 3:], whole[0]) <= best)
    size = [np.linalg.norm(Z[:, 3:] - Z[:, :3], axis=1) for Z in (A, B)]
    pairs = []
    for i in np.flatnonzero(apart(A[:, :3], A[:, 3:], whole[1]) <= best):
        d = apart(B[near, :3], B[near, 3:], A[i])
        pairs += [(float(d[j]), float(size[0][i] + size[1][near[j]]), int(i), int(near[j])) for j in np.flatnonzero(d <= best)]
    # (the smallest of the nearest first: their boxes say most of where they are)
    for d, _small, i, j in sorted(pairs):
        if d >= best or best < SAME_POINT:
            break
        found = BRepExtrema_DistShapeShape(F[i], G[j])
        if not found.IsDone() or found.NbSolution() < 1:
            raise RuntimeError("the CAD kernel gave no distance between two of their faces")
        if found.Value() < best:
            best = float(found.Value())
            where = 0.5 * (np.array(found.PointOnShape1(1).Coord()) + np.array(found.PointOnShape2(1).Coord()))
    if not np.isfinite(best):
        raise RuntimeError("no face of theirs was found")
    if best < SAME_POINT or any(BRepClass3d_SolidClassifier(TopoDS.Solid_s(body), points[0], SAME_POINT).State() == TopAbs_IN
                                for body, points in ((other, P), (one, Q)) if points):
        return 0.0, None
    return best, where


# ------------------------------------------------------------------------------------------------- volume meshing ---

#: the model attribute naming the volumes left as drawn (bond's "apart"), set by the load for the build's mesher
APART_ATTRIBUTE = "meshpipeline.apart"
#: what a part with nodes of its own means where it touches another (measured 22 Dec: no file holds the two together then)
NOT_HELD = "where it touches another part the two share no node, and only a joint set for them holds them together"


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
    """Whether the part was read from triangles (its faces are the triangles read: STL, OBJ, a mesh file). Faces of a CAD part meshed as one
    leave a surface of triangles in the model too, which bounds no part."""
    solid = bool(gmsh.model.getEntities(3))
    return any(gmsh.model.getType(2, t) == "Discrete surface" and (not solid or len(gmsh.model.getAdjacencies(2, t)[0]))
               for _d, t in gmsh.model.getEntities(2))


def surface_once(gmsh) -> None:
    """The surface mesh, made only when there is none. gmsh makes it again from nothing every time it is asked for the
    second dimension, so asking twice threw away what was done to it in between: the cusps closed, the nodes put back
    on the CAD, the places it crossed itself mended (mesh hunt, 21 Dec)."""
    raw = from_triangles(gmsh) and MADE not in gmsh.model.getAttributeNames()
    if raw or not any(len(e) for e in gmsh.model.mesh.getElements(2)[1]):
        make_surface(gmsh)


#: on the model: its faces hold a surface mesh, not the triangles the part was read from
MADE = "meshpipeline.surface_made"


def surfaces(gmsh, curves: bool = True) -> None:
    """gmsh's surface mesh at the sizes in force, large round faces unrolled for it; the curves too unless they stand. How
    long one that failed took is hung on its error (`took`, s: engineer/spot.look)."""
    from meshpipeline.engineer.gmsh_sizes import in_force
    began = time.monotonic()
    try:
        flat_face.generate(gmsh, in_force(), curves)
    except Exception as exc:
        exc.took = time.monotonic() - began  # type: ignore[attr-defined]
        raise


def make_surface(gmsh) -> None:
    """gmsh's surface mesh from nothing, known as one from then on (surface_once)."""
    surfaces(gmsh)
    gmsh.model.setAttribute(MADE, ["1"])


def one_mesh(gmsh) -> int:
    """Faces or curves meshed as one (engines/gmsh/as_one): gmsh leaves the first segments on their edges, and the one mesh runs across
    those, so HXT cannot fill the part. The ones no element of a face has as an edge are taken out, with the points only they use. How many."""
    if not as_one.any_joined(gmsh):
        return 0
    import numpy as np

    from meshpipeline.engineer import spot as SPOT
    bare = set(as_one.empty(gmsh))
    rim = {t for _d, t in gmsh.model.getEntities(1) if len(f := gmsh.model.getAdjacencies(1, t)[0].tolist()) and bare.isdisjoint(f)}
    z = SPOT.arrays(gmsh)
    ents, tags, conn = [(int(d), int(t)) for d, t in z["entities"]], z["node_tags"], z["conn"]
    n = int(tags.max(initial=0)) + 1
    of = lambda e: np.sort(e, axis=1) @ np.array([n, 1])                                            # noqa: E731
    faces = [(k + 1, conn[a:e].reshape(-1, k + 1)) for _i, k, a, e in z["blocks"].tolist() if k in (2, 3)]
    rims = np.unique(np.concatenate([of(c[:, [i, (i + 1) % k]]) for k, c in faces for i in range(k)] or [np.zeros(0, np.int64)]))
    stays = np.ones(len(conn), dtype=bool)
    for i, k, a, e in z["blocks"].tolist():
        if k == 1 and ents[i][1] in rim:
            stays[a:e] = np.repeat(np.isin(of(conn[a:e].reshape(-1, 2)), rims), 2)
    kinds = np.zeros(len(conn), dtype=np.int64)
    for _i, k, a, e in z["blocks"].tolist():
        kinds[a:e] = k
    used = np.isin(tags, conn[stays & (kinds != 15)])
    if used.all() and stays.all():
        return 0
    stays &= np.isin(conn, tags[used])
    blocks, at = [], np.concatenate([[0], np.cumsum(stays)])
    for i, k, a, e in z["blocks"].tolist():
        if at[e] > at[a]:
            blocks.append((i, k, at[a], at[e]))
    start, ustart, uv = [0], [0], []
    for i, (d, _t) in enumerate(ents):
        a, e = int(z["node_start"][i]), int(z["node_start"][i + 1])
        u = z["uv"][int(z["uv_start"][i]):int(z["uv_start"][i + 1])]
        uv.append(u.reshape(-1, d)[used[a:e]].ravel() if d and len(u) == d * (e - a) else np.zeros(0))
        start.append(start[-1] + int(used[a:e].sum()))
        ustart.append(ustart[-1] + len(uv[-1]))
    gmsh.model.mesh.clear()
    SPOT._put(gmsh, {**z, "node_start": np.array(start), "node_tags": tags[used], "xyz": z["xyz"].reshape(-1, 3)[used].ravel(),
                     "uv": np.concatenate(uv), "uv_start": np.array(ustart), "blocks": np.array(blocks, dtype=np.int64).reshape(-1, 4),
                     "conn": conn[stays]}, ents, (0, 1, 2))
    gmsh.model.setAttribute(MADE, ["1"])
    return int((~stays).sum()) // 2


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
    free = [1 + max((t for _d, t in gmsh.model.getEntities(d)), default=0) for d in range(3)]    # (numbers no part of the model has)
    p = [geo.addPoint(*x, tag=free[0] + i) for i, x in enumerate(at)]
    c = [geo.addLine(p[i], p[(i + 1) % 3], tag=free[1] + i) for i in range(3)]
    s = geo.addPlaneSurface([geo.addCurveLoop(c)], tag=free[2])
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


def unfilled(gmsh) -> list[tuple[int, list[int]]]:
    """The volumes the fill left with no element, each with its faces that have no triangle (none: its surface was whole)."""
    has = lambda dim, tag: any(len(t) for t in gmsh.model.mesh.getElements(dim, tag)[1])      # noqa: E731
    return [(v, sorted({abs(f) for _d, f in gmsh.model.getBoundary([(3, v)], oriented=False) if not has(2, abs(f))}))
            for _d, v in gmsh.model.getEntities(3) if not has(3, v)]


def generate_volumes(gmsh) -> None:
    """gmsh's volume mesh, group by group (mesh_groups): a volume mesher that meshes every volume at once (HXT) or
    recovers every boundary together cannot take bodies that touch or overlap without sharing faces, so a body left as
    drawn is meshed on its own after the rest, and with mark_each every part is. Faces the parts share stay shared
    (the surface mesh is made once, for all).

    ONLY THE VOLUMES ARE VISIBLE WHILE THEY ARE FILLED (22 Dec): gmsh makes the whole surface again before a volume when
    any visible face does not carry its own "done" mark - and a surface put back from a build that stopped
    (engineer/spot) carries none. A hidden face is used as it is. A group that fails, or a part
    left empty, is hung on the error (`parts`)."""
    groups = mesh_groups(gmsh)
    surface_once(gmsh)
    only = gmsh.option.getNumber("Mesh.MeshOnlyVisible")
    gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
    try:
        with counted_as_made(gmsh), as_one.lent(gmsh):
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
    if bare := empty_volumes(gmsh):         # (gmsh ends normally on one: 22 Dec, a hinge)
        why = "; ".join(f"P{v}: no surface mesh on " + ", ".join(f"F{f}" for f in faces) for v, faces in unfilled(gmsh)
                        if v in bare and faces)
        empty = RuntimeError("3D mesh failed: gmsh left " + ", ".join(
            gmsh.model.getEntityName(3, t).split("/")[-1] or f"volume {t}" for t in bare) + " empty" + (f" ({why})" if why else ""))
        empty.parts = bare  # type: ignore[attr-defined]
        raise empty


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
