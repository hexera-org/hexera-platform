# Responsibility: The FEA shell and shell + solid routes' run driver (the kept routes with no Opus path yet), and the rules FEA plan the stage's sizing, the shell + solid run's solid region and CAD repair's product_fea check still read (choose_plan, run_plan, make_plan, write_plan); every solid mesh is handed to the AI mesh engineer (engines/fea_engineer).
# Boundaries: no solid is planned, laddered or delivered here: a solid run is Opus's (driver_for), and a hex model that could not be built, a shell or shell + solid mesh that was not made, and the solid beside a mixed mesh are handed to Opus with why, said (solid_instead, R1 20 Dec). It publishes nothing itself beyond those lines (what the user reads comes through finalize and the manifest).
# Collaborates with: agents/builder/invoke.py (calls drive through EngineSpec.build_driver_for), engines/fea_engineer.py (every solid), engines/shell_run.py and engines/mixed_run.py (the shell and mixed meshes, in processes of their own), engines/fea_plan.py, engines/fea_size_field.py, engines/fea_plan_options.py (the stage's sizing), engines/product_mesh_check.py (CRS), contracts/decision_record.py (every decision cited).
"""THE FEA DRIVER: the shell and shell + solid routes.

One attempt:

1. a surface file is meshed as the surface it is (SURF-3, SURF-14);
2. the staged solid is measured, an assembly staged as its parts (PLAN-fea-17);
3. the notes' requirements read once (NOTE-7..9), the user's count read (PLAN-fea-27);
4. the shell or shell + solid mesh is made in its own process and delivered (SHSTAGE-6/7, MIXED-5);
5. the solid mesh - a hex model not built, a shell not made, the solid beside a mixed mesh - is Opus's (R1).
"""
from __future__ import annotations

import json
import logging
import math
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from meshpipeline.cad import surface_model as _surface_model
from meshpipeline.engines import fea_ai as FA
from meshpipeline.engines import fea_part_sizes as PS
from meshpipeline.engines import fea_plan as P

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

#: The plan measures every wall of a part up to this many surface triangles (the geometry check
#: stops at cad/fea_measure.MAX_RAY_TRIANGLES for speed; the plan cannot hold an unmeasured wall).
MAX_RAY_TRIANGLES = 5_000_000
#: The zones alone past this many elements are past the limit: the histogram stops counting.
STOP_ELEMENTS = 1.5 * P.ELEMENT_LIMIT


# #
# measure and plan (in the worker, pure but for the reading of the staged solid)
# #

def staged_solid(ws: Path) -> Path | None:
    """PLAN-fea-15: the staged solid the FEA path reads - gmsh's own B-rep file when the staging
    wrote one, else the STEP; None when neither is there."""
    return next((ws / n for n in P.STAGED_SOLIDS if (ws / n).exists()), None)


#: SHMESH-140: the box is read by a program of its own (when this process has no gmsh running). gmsh's STL bounds
#: mesh the part with OpenCASCADE's parallel mesher, which starts OpenCASCADE's thread pool in the process; a process
#: forked after that has the pool but not its threads, and gmsh's quad mesher waited on them forever in every forked
#: child (a plain plate: 150 s a try, then today's mesh). Read in a program of its own, the pool dies with it. Started
#: fresh, never forked: a fork while another thread is in a matrix product (a picture being drawn) can wait for ever on
#: numpy's own lock (22 Dec: 1 of 6 processes made to do that)
def box_apart(step: Path, work: Path) -> tuple[list[float], float]:
    """The staged solid's box and diagonal, read by a program of its own that writes to `work`; raises with how it ended."""
    from meshpipeline.engineer import reread as RR
    from meshpipeline.engineer.routes import base as BASE

    out = Path(work) / RR.BOX_FILE
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    code, _s, tail = BASE.run_child("meshpipeline.engineer.reread", [RR.BOX, str(step), str(out)],
                                    log=out.with_suffix(".log"), poll_s=.2)
    if code != 0 or not out.exists():
        raise RuntimeError(f"its reader {'was stopped' if code == BASE.STALLED else BASE.exit_words(code)}. {tail}")
    box, diag = json.loads(out.read_text(encoding="utf-8"))
    return [float(v) for v in box], float(diag)


def _metre_box(step: Path) -> tuple[list[float], float]:
    """The staged solid's box in metres, as gmsh reads it (the reader every gmsh run uses)."""
    import gmsh

    if gmsh.isInitialized():
        return _metre_box_here(step)
    with tempfile.TemporaryDirectory(prefix="fea_box_") as work:     # (it fails as its reader did: never tried again here)
        return box_apart(Path(step), Path(work))


def _metre_box_here(step: Path) -> tuple[list[float], float]:
    """_metre_box in this process."""
    import gmsh

    mine = not gmsh.isInitialized()
    if mine:
        gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("Geometry.OCCBoundsUseStl", 1)
        gmsh.model.add("fea_box")
        gmsh.model.occ.importShapes(str(step))
        gmsh.model.occ.synchronize()
        box = list(gmsh.model.getBoundingBox(-1, -1))
        gmsh.model.remove()
    finally:
        if mine:
            gmsh.finalize()
    diag = math.dist(box[:3], box[3:])
    return box, diag


def _faces_in(shape) -> int:
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape

    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, m)
    return m.Extent()


def _encloses(solid, diag: float) -> bool:
    """SHELL-15k: whether a solid made from a closed shell encloses a volume at all (more than cad/validity's
    ZERO_VOLUME_RATIO of the file's size cubed). A face written twice sews into a closed pocket of no volume: no
    solid, and the file is still the surface it is (SURF-9 leaves the second copy out)."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    from meshpipeline.cad.validity import ZERO_VOLUME_RATIO

    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid, g)
    return abs(float(g.Mass())) > ZERO_VOLUME_RATIO * diag ** 3


def _plain_solids(shape, tol: float, diag: float) -> tuple[Any, int, int]:
    """MESH-1 as it always was: the file's shells sewn within `tol`, each closed one made a solid. Returns (the
    compound of those solids, how many, how many faces they hold)."""
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid
    from OCP.TopAbs import TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Compound

    from meshpipeline.cad.validity_brep import _sew

    sewn = _sew(shape, tol) or shape
    comp = TopoDS_Compound()
    b = BRep_Builder()
    b.MakeCompound(comp)
    made = 0
    ex = TopExp_Explorer(sewn, TopAbs_SHELL)
    while ex.More():
        shell = TopoDS.Shell_s(ex.Current())
        ex.Next()
        if not BRep_Tool.IsClosed_s(shell):
            continue
        mk = BRepBuilderAPI_MakeSolid(shell)
        if mk.IsDone() and _encloses(mk.Solid(), diag):
            b.Add(comp, mk.Solid())
            made += 1
    for shell in _lone_closed_faces(sewn):
        # MESH-1d: a face that closes on itself (a whole sphere or torus, its only edges its seam and its poles) is a
        # closed shell of one face - the sewing hands it back as a face, never as a shell
        mk = BRepBuilderAPI_MakeSolid(shell)
        if mk.IsDone() and _encloses(mk.Solid(), diag):
            b.Add(comp, mk.Solid())
            made += 1
    if made:
        comp, made = _cavities_hollow(comp, made)
    return comp, made, _faces_in(comp) if made else 0


def _cavities_hollow(comp, made: int) -> tuple[Any, int]:
    """MESH-1h: a closed shell of the file inside another body is that body's cavity (cad/midsurface._with_voids, as the
    mid-surface reading has it), never a second solid filling it: a box round a sealed sphere was meshed as a full box
    with the sphere on top of it. Every solid's skin is turned out: the sewing leaves it either way, and a body read
    inside out has a negative volume. The solids as made when it cannot be told."""
    from OCP.BRep import BRep_Builder
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Compound

    from meshpipeline.cad.midsurface import _with_voids, outward_solids
    try:
        solids, at = [], TopExp_Explorer(comp, TopAbs_SOLID)
        while at.More():
            solids.append(TopoDS.Solid_s(at.Current()))
            at.Next()
        hollow = _with_voids(outward_solids(solids)) if len(solids) > 1 else outward_solids(solids)
        out, b = TopoDS_Compound(), BRep_Builder()
        b.MakeCompound(out)
        for s in hollow:
            b.Add(out, s)
        return out, len(hollow)
    except Exception:  # noqa: BLE001 - the solids as sewn
        logger.warning("fea driver: the cavities of the sewn solids were not read", exc_info=True)
        return comp, made


def solids_of_faces(shape, tol: float) -> Any | None:
    """THE ONE READING OF A FILE'S LOOSE FACES, for a reader with no staged file (engineer/gmsh_facts.close_faces): the
    plain sewing's solids, else the volumes the faces bound where bodies share a face (an edge of three faces or
    more). None when they do not hold the file (SOLIDS_HOLD_SHARE): it is a surface."""
    from meshpipeline.cad.validity_brep import _bbox, _sew

    lo, hi = _bbox(shape)
    if lo is None:
        return None
    diag = float(math.dist(tuple(lo), tuple(hi)))
    comp, made, held = _plain_solids(shape, tol * diag, diag)
    if (not made or _held_share(shape, comp) < SOLIDS_HOLD_SHARE) and _crowded(_sew(shape, tol * diag) or shape):
        other = _solidified(shape, diag)
        if other is not None and other[2] >= held:
            comp, made = _cavities_hollow(other[0], other[1])
    if not made or _held_share(shape, comp) < SOLIDS_HOLD_SHARE:
        return None
    return in_file_order(shape, comp, diag)


def _crowded(sewn) -> bool:
    """Whether three faces or more meet at an edge: bodies that share a face, which no sewing makes solids of."""
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

    m = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(sewn, TopAbs_EDGE, TopAbs_FACE, m)
    return any(m.FindFromIndex(i).Extent() > 2 for i in range(1, m.Extent() + 1))


def _scaled(shape, factor: float):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Pnt, gp_Trsf

    t = gp_Trsf()
    t.SetScale(gp_Pnt(0.0, 0.0, 0.0), float(factor))
    return BRepBuilderAPI_Transform(shape, t, True).Shape()


def _plain_solids_in_mm(step: Path, shape, diag: float) -> tuple[Any, int, int] | None:
    """MESH-1e: _plain_solids on the faces in millimetres, its solids scaled back to the staged unit. None when the
    staged file is already in millimetres, or the reading fails or makes no solid."""
    try:
        mm = staged_mm_per_unit(step)
        if abs(mm - 1.0) < 1e-9 or mm <= 0:
            return None
        comp, made, held = _plain_solids(_scaled(shape, mm), _sew_tolerance() * diag * mm, diag * mm)
        return (_scaled(comp, 1.0 / mm), made, held) if made else None
    except Exception as exc:  # noqa: BLE001 - the metre reading stands
        logger.info("fea driver: the faces were not read in millimetres (%s)", type(exc).__name__)
        return None


def _sew_tolerance() -> float:
    from meshpipeline.cad.validity_brep import SEW_TOLERANCE

    return float(SEW_TOLERANCE)


def _lone_closed_faces(sewn) -> list:
    """MESH-1d: each face of `sewn` that no shell holds and that closes on itself, as a shell of that one face."""
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Shell

    out = []
    ex = TopExp_Explorer(sewn, TopAbs_FACE, TopAbs_SHELL)
    while ex.More():
        face = TopoDS.Face_s(ex.Current())
        ex.Next()
        edges = TopExp_Explorer(face, TopAbs_EDGE)
        some, closes = False, True
        while edges.More():
            e = TopoDS.Edge_s(edges.Current())
            edges.Next()
            some = True
            if not (BRep_Tool.Degenerated_s(e) or BRep_Tool.IsClosed_s(e, face)):
                closes = False
                break
        if not (some and closes):
            continue
        shell = TopoDS_Shell()
        b = BRep_Builder()
        b.MakeShell(shell)
        b.Add(shell, face)
        shell.Closed(True)
        out.append(shell)
    return out


def _solidified(shape, diag: float, seen: dict | None = None) -> tuple[Any, int, int] | None:
    """SHELL-15j: the file's loose faces read as the solids they bound THE WAY THE MID-SURFACE EXTRACTION READS THEM
    (cad/midsurface.solidify, SHELL-15): a surface written in another form (an IGES file's surface of revolution or
    B-spline) re-made as the plane, cylinder, cone, sphere or torus it is, the sewing tolerance measured from the
    faces' own gaps, bodies that touch kept apart, a sealed cavity put into its body, every solid checked valid.
    Returns (the compound of those solids, how many, how many faces they hold); None when it makes none or fails.
    TIME-10: its volume maker stops at SOLIDIFY_LIMIT_S (`seen` is then told "solidify_unfinished": None)."""
    from OCP.BRep import BRep_Builder
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS_Compound

    from meshpipeline.cad import midsurface as ms

    try:
        read_as, _notes = ms.solidify(shape, 1.0, volumes_limit_s=SOLIDIFY_LIMIT_S)
        comp = TopoDS_Compound()
        b = BRep_Builder()
        b.MakeCompound(comp)
        made = 0
        ex = TopExp_Explorer(read_as, TopAbs_SOLID)
        while ex.More():
            solid = ex.Current()
            ex.Next()
            if not BRepCheck_Analyzer(solid).IsValid():
                return None
            if not _encloses(solid, diag):
                continue
            b.Add(comp, solid)
            made += 1
        return (comp, made, _faces_in(comp)) if made else None
    except ms.VolumesStopped:
        # TIME-10: the volume maker ran past its limit - the plain sewing stands, and the run says so
        logger.warning("fea driver: the loose faces' volume maker ran past %.0f s and was stopped", SOLIDIFY_LIMIT_S)
        if seen is not None:
            seen["solidify_unfinished"] = SOLIDIFY_LIMIT_S
        return None
    except Exception as exc:  # noqa: BLE001 - the plain sewing stands
        logger.warning("fea driver: the loose faces were not read as the extraction reads them (%s)",
                       type(exc).__name__)
        return None


#: TIME-10 (rulebook 77): THE VOLUME MAKER OF THE SECOND READING OF A FILE'S LOOSE FACES (_solidified, through
#: cad/midsurface._volumes_of) RUNS IN A PROCESS OF ITS OWN AND STOPS AT THIS MANY SECONDS; the plain stitch's reading
#: then stands, and the run says so. Unbounded it ran 930 s on a public 1,423-face IGES assembly and then failed, while
#: the plain stitch had already closed every face into 2 solids in 1.5 s. 3 times the slowest second reading measured
#: that made a solid (104 s, a public impeller)
SOLIDIFY_LIMIT_S = 300.0
#: MESH-1b: the share of the file's face area the solids read from its shells must hold to stand for the file (the
#: rest is an allowance for faces a solid reading re-makes - an IGES cylinder's two halves made one)
SOLIDS_HOLD_SHARE = _surface_model.CLOSED_HOLD_SHARE        # SURF-19: the surface route reads the same share


def _held_share(shape, comp) -> float:
    """MESH-1b: the share of `shape`'s face area that the solids `comp` hold (1.0 for a file of no area)."""
    from meshpipeline.cad.midsurface import _area

    whole = float(_area(shape))
    return 1.0 if whole <= 0 else min(1.0, float(_area(comp)) / whole)


RULE_FILE_ORDER = "MESH-1g"


def in_file_order(shape, comp, diag: float):
    """MESH-1g: THE SOLIDS MADE FROM A FILE'S CLOSED FACES KEEP THE FILE'S FACE ORDER. Face k of the run (its sizes, its
    named group, the delivered mesh) is face k the user saw and picked on the model at intake, which is numbered from
    the file as staged. Sewing hands the faces back in its own order: on a 69-face IGES pipe joint 62 faces changed
    number, so "0.5 mm on the 5 faces I picked" was looked up under the same five numbers on other faces (11 Dec).
    Each made face is tied to the file's face of the same area and centre; when every one is tied, one to one, the
    shells are rebuilt with their faces in the file's order (the same faces, edges and orientations - nothing is
    re-made). Anything else - a face merged, split or dropped, a placed shell, a check that fails - returns `comp`
    as it was. Never raises."""
    try:
        from OCP.BRep import BRep_Builder
        from OCP.BRepCheck import BRepCheck_Analyzer
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps
        from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
        from OCP.TopExp import TopExp
        from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Iterator, TopoDS_Shell, TopoDS_Solid
        from OCP.TopTools import TopTools_IndexedMapOfShape

        def faces_of(s):
            m = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(s, TopAbs_FACE, m)
            return m

        def sig(f):
            g = GProp_GProps()
            BRepGProp.SurfaceProperties_s(f, g)
            c = g.CentreOfMass()
            return abs(float(g.Mass())), (c.X(), c.Y(), c.Z())

        old_map, new_map = faces_of(shape), faces_of(comp)
        n = new_map.Extent()
        if n < 2 or n != old_map.Extent():
            return comp
        old = [sig(TopoDS.Face_s(old_map.FindKey(i))) for i in range(1, n + 1)]
        origin: list[int] = []
        for j in range(1, n + 1):
            a, c = sig(TopoDS.Face_s(new_map.FindKey(j)))
            near = [(math.dist(c, oc), i) for i, (oa, oc) in enumerate(old)
                    if abs(oa - a) <= FILE_ORDER_AREA * max(a, oa) and math.dist(c, oc) <= FILE_ORDER_CENTRE * diag]
            if not near:
                return comp
            origin.append(min(near)[1])
        if len(set(origin)) != n or origin == list(range(n)):
            return comp                       # not one to one, or already in the file's order

        def kids(s):
            it, out = TopoDS_Iterator(s, False, False), []
            while it.More():
                out.append(it.Value())
                it.Next()
            return out

        def first(s) -> int:
            return min(origin[new_map.FindIndex(f) - 1] for f in kids_faces(s))

        def kids_faces(s):
            m = faces_of(s)
            return [m.FindKey(i) for i in range(1, m.Extent() + 1)]

        b = BRep_Builder()
        out = TopoDS_Compound()
        b.MakeCompound(out)
        tops = kids(comp) if comp.ShapeType().name.endswith("COMPOUND") else [comp]
        if any(not t.Location().IsIdentity() for t in tops):
            return comp
        for top in sorted(tops, key=first):
            if top.ShapeType() != TopAbs_SOLID:
                return comp
            solid = TopoDS_Solid()
            b.MakeSolid(solid)
            for sh in kids(top):
                if sh.ShapeType() != TopAbs_SHELL or not sh.Location().IsIdentity():
                    return comp
                fs = kids(sh)
                if any(f.ShapeType() != TopAbs_FACE or not new_map.Contains(f) for f in fs):
                    return comp
                shell = TopoDS_Shell()
                b.MakeShell(shell)
                for f in sorted(fs, key=lambda f: origin[new_map.FindIndex(f) - 1]):
                    b.Add(shell, f)
                shell.Closed(sh.Closed())
                shell.Orientation(sh.Orientation())
                b.Add(solid, shell)
            solid.Orientation(top.Orientation())
            b.Add(out, solid)
        # the same solids, only listed in another order: every face still there once, in the file's order, and as
        # sound as the ones sewn
        got = faces_of(out)
        if got.Extent() != n or [origin[new_map.FindIndex(got.FindKey(i)) - 1] for i in range(1, n + 1)] != list(range(n)):
            return comp
        if BRepCheck_Analyzer(comp).IsValid() and not BRepCheck_Analyzer(out).IsValid():
            return comp
        va, vb = GProp_GProps(), GProp_GProps()
        BRepGProp.VolumeProperties_s(comp, va)
        BRepGProp.VolumeProperties_s(out, vb)
        if abs(float(va.Mass()) - float(vb.Mass())) > 1e-9 * max(abs(float(va.Mass())), 1e-300):
            return comp
        logger.info("%s: %d faces of the solids made from the file's faces put back in the file's order",
                    RULE_FILE_ORDER, sum(1 for k, o in enumerate(origin) if k != o))
        return out
    except Exception:  # noqa: BLE001 - the solids as sewn
        logger.warning("%s: the file's face order was not restored", RULE_FILE_ORDER, exc_info=True)
        return comp


#: a made face is the file's face when its area is within this share and its centre within this share of the diagonal
FILE_ORDER_AREA = 0.01
FILE_ORDER_CENTRE = 0.002


def solids_from_shells(ws: Path, seen: dict | None = None) -> int:
    """MESH-1: A FILE OF FACES THAT CLOSE is read as the solid it bounds: a STEP or IGES written as closed
    shells with no solid entity (aircraft and keel surfaces, 24 Oct gate) - the shells are made solids,
    sewn first only within the clean check's own tight tolerance (cad/validity_brep), nothing else
    touched. SHELL-15j: the same faces are also read the way the mid-surface extraction reads loose faces
    (_solidified), and that reading is the staged solid when it puts at least as many of the file's faces into
    solids - so an IGES copy's staged solid is its STEP's, for the solid mesh and the shell alike. Writes
    geometry.brep and returns how many solids it made (0: nothing to do, or no shell closes - the part is then
    meshed, or refused, as it stands). `seen` (when given) is told "open": True for a file with no solid none of
    whose shells closes - a surface for engines/surface_run to read (SURF-1). MESH-1b: solids that hold less than
    SOLIDS_HOLD_SHARE of the file's face area are no reading of the file - it is the surface it is ("open", and
    "partial" says what closed)."""
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    from meshpipeline.cad.scout import read_cad
    from meshpipeline.cad.validity_brep import SEW_TOLERANCE, _bbox

    step = staged_solid(ws)
    if step is None:
        return 0
    shape = read_cad(step)
    if TopExp_Explorer(shape, TopAbs_SOLID).More():
        return 0
    lo, hi = _bbox(shape)
    if lo is None:
        return 0
    diag = float(math.dist(tuple(lo), tuple(hi)))
    comp, made, held = _plain_solids(shape, SEW_TOLERANCE * diag, diag)
    read_as = _solidified(shape, diag, seen)
    if read_as is not None and read_as[2] >= held:
        comp, made, held = read_as
    if not made or _held_share(shape, comp) < SOLIDS_HOLD_SHARE:
        # MESH-1e: the faces read again in millimetres - the unit the surface route reads them in (SURF-15) - so the
        # two routes never read the same faces two ways
        in_mm = _plain_solids_in_mm(step, shape, diag)
        if in_mm is not None and in_mm[2] > held:
            comp, made, held = in_mm
            if seen is not None:
                seen["read_in_mm"] = made
    if made and (share := _held_share(shape, comp)) < SOLIDS_HOLD_SHARE:
        # MESH-1b: the solids stand for the FILE only when they hold its faces. A sheet with a few faces that happen
        # to close (two beads' pockets on a stamped panel: 8 of its 73 faces) is the surface it is - reading the
        # pockets as the part dropped the rest of it without a word, and a fragment was delivered as "passed"
        if seen is not None:
            seen["partial"] = {"solids": made, "faces_held": held, "faces": _faces_in(shape),
                               "area_share": round(share, 4)}
        made = 0
    if made:
        comp = in_file_order(shape, comp, diag)
        BRepTools.Write_s(comp, str(ws / "geometry.brep"))
        from meshpipeline.engines.shell_delivery import write_kept

        # MESH-1c: the staged file now holds this share of the upload - a shell made on it is measured against the
        # upload, so a reading that dropped faces is never a quiet pass
        write_kept(ws, ws / "geometry.brep", _held_share(shape, comp))
        if seen is not None:
            seen["closed"] = made          # SURF-14: the solids came from the file's closed surfaces
    elif seen is not None:
        seen["open"] = True
    return made


#: a measurement made with its suspect checks left for later: the workspace -> (its cache key, healed)
_PENDING: dict[str, tuple[str, bool]] = {}


def measure_staged(ws: Path, *, suspects: bool = True) -> tuple[dict, Any, float]:
    """(the measurement record in mm, its labelled surface in mm, the part's diagonal in m). `suspects` off: the
    suspected-defect checks are left for check_staged_suspects (the run says them as their own step); a record
    measured before already has them."""
    from meshpipeline.cad.fea_measure import measure_cad_surface
    from meshpipeline.cad.scout import read_cad

    step = staged_solid(ws) or ws / "geometry.step"
    _box, diag_m = _metre_box(step)
    shape = read_cad(step)
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    b = Bnd_Box()
    # THE TIGHT BOX: OpenCASCADE's plain box is padded by the shapes' tolerances, about 6% of an 8 mm
    # nut - every length of a small part's record (walls, radii, the cusps' places) came out short
    BRepBndLib.AddOptimal_s(shape, b, False, False)
    x0, y0, z0, x1, y1, z1 = b.Get()
    diag_read = math.dist((x0, y0, z0), (x1, y1, z1))
    if diag_read <= 0 or diag_m <= 0:
        raise ValueError("the staged solid has no size")
    # the staged STEP is in metres whatever unit its header names: the scale is read off the two
    # readers' boxes, so the record is millimetres either way - and a unit is a power of ten, so the
    # ratio is snapped to one (the two boxes never agree to the last digit)
    ratio = 1000.0 * diag_m / diag_read
    mm_per_unit = 10.0 ** round(math.log10(ratio)) if ratio > 0 else ratio
    # THE SAME SOLID, MEASURED BEFORE (cad/fea_measure_cache, keyed on the staged file's digest): its record is
    # read back and only the surface the plan sizes on is tessellated again - no walls ray-traced, no Boolean
    # checks run a second time (a landing gear's plan spent 1054 s of its 1090 s measurement on those)
    from meshpipeline.cad import fea_measure_cache as MC

    cache_key = MC.key_for(step, mm_per_unit=mm_per_unit, max_ray_triangles=MAX_RAY_TRIANGLES)
    kept = MC.load(cache_key)
    if kept is not None:
        surface = _surface_again(shape, mm_per_unit, healed=bool(kept.get("healed")))
        if surface is not None:
            logger.info("fea driver: the staged solid was measured before - its record reused")
            return kept["record"], surface, diag_m
    healed = False
    try:
        record, surface = measure_cad_surface(shape, mm_per_unit=mm_per_unit, max_ray_triangles=MAX_RAY_TRIANGLES)
    except Exception as exc:  # noqa: BLE001 - healed and measured again; a second failure is the part's
        # PLAN-fea-15: A SHAPE THE MEASURE CANNOT READ is healed (OpenCASCADE's ShapeFix: wires,
        # edges, faces, shells) and measured again, so the part still gets a plan
        from OCP.ShapeFix import ShapeFix_Shape

        logger.warning("fea driver: the staged solid could not be measured as read (%s) - healing it", exc)
        fix = ShapeFix_Shape(shape)
        fix.Perform()
        record, surface = measure_cad_surface(fix.Shape(), mm_per_unit=mm_per_unit,
                                              max_ray_triangles=MAX_RAY_TRIANGLES)
        record.setdefault("notes", []).append(f"the CAD was healed before it was measured ({exc})")
        healed = True
    if not suspects:
        _PENDING[str(ws)] = (cache_key, healed)
        return record, surface, diag_m
    _suspects_into(record, shape)
    MC.save(cache_key, {"record": record, "healed": healed})
    return record, surface, diag_m


def _suspects_into(record: dict, shape) -> None:
    """MESH-1: WHERE THE CAD MAY BE BROKEN, measured on this very solid (detect only, never a stop): the mesh is
    tried; a valid one is delivered with a note, and only a failure AT that spot is the CAD's. Each check is
    time-boxed (cad/suspect_defects); what it did not check in its time is said (`suspects_unchecked`)."""
    try:
        from meshpipeline.cad import suspect_defects as SD
        found, unchecked = SD.find_bounded(shape, record)
        record["suspects"] = found
        if unchecked:
            record["suspects_unchecked"] = unchecked
            record.setdefault("notes", []).append(SD.unchecked_words(unchecked))
    except Exception as exc:  # noqa: BLE001 - no suspects measured is no suspects
        logger.warning("fea driver: suspected defects not measured (%s)", type(exc).__name__)
        record.setdefault("suspects", [])


def staged_mm_per_unit(step: Path) -> float:
    """The staged solid's millimetres per unit as OpenCASCADE reads it - measure_staged's own reading (the two
    readers' boxes, the ratio snapped to a power of ten) - for the shell run (SHSTAGE-6)."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib

    from meshpipeline.cad.scout import read_cad

    _box, diag_m = _metre_box(step)
    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(read_cad(step), b, False, False)
    x0, y0, z0, x1, y1, z1 = b.Get()
    diag_read = math.dist((x0, y0, z0), (x1, y1, z1))
    if diag_read <= 0 or diag_m <= 0:
        raise ValueError("the staged solid has no size")
    ratio = 1000.0 * diag_m / diag_read
    return 10.0 ** round(math.log10(ratio))


def shell_env() -> dict[str, str]:
    """SHMESH-31g/21e: the environment a shell or surface run's own process gets - this process's, forwarded whole
    (shell_adapter.run_following adds that run's two stops). SHMESH-new2: with its hash order pinned
    (engines/determinism.PYTHON_HASH_SEED) while determinism is on - left to Python, each run's process walked its sets
    of names in another order, and the satellite look-alike's bottom plate came out 75% or 94% bricks run to run.
    RUN-21: a thread of the mesher with nothing to do sleeps (OMP_WAIT_POLICY, read once as the process starts) - left
    to spin, the idle ones slow the working ones (HXT on 32 threads, 2.45 M elements: 34.8 s spinning, 21.6 s asleep)."""
    from meshpipeline.engines import determinism as D

    env = dict(os.environ)
    if D.MESH_DETERMINISTIC:
        env["PYTHONHASHSEED"] = str(D.PYTHON_HASH_SEED)
    env["OMP_WAIT_POLICY"] = "PASSIVE"
    return env


def spec_sizes(part_sizes: dict | None, state, *, one_part: bool = False) -> dict | None:
    """NOTE-spec1: the element sizes the model spec gives a body or a picked face, added to the parts reading as sized
    entries (a body by its id, a face as an area of its own) - the spec's own, so they stand before a size the notes'
    reading gave the same place (the panel is where the user saw and set them). None or the reading as it was when the
    spec sizes nothing."""
    from meshpipeline.contracts import model_spec as SPEC
    spec = (state or {}).get("model_spec")
    # NOTE-34: on one part, a body size read from words sent with a pick is the pick's, never the whole part's
    bodies, told = PS.spec_body_sizes(spec, (state or {}).get("user_notes") or [], one_part=one_part)
    faces = SPEC.face_sizes(spec)
    if not bodies and not faces:
        if told and isinstance(part_sizes, dict) and part_sizes.get("status") == "used":
            return {**part_sizes, "dropped": [*(part_sizes.get("dropped") or []), *told]}
        return part_sizes
    got = dict(part_sizes or {})
    if told:
        got["dropped"] = [*(got.get("dropped") or []), *told]
    entries = [{"parts": [pid], "ask": "size", "min_mm": float(v), "max_mm": float(v), "rest_parts": [],
                "quote": f"{float(v):g} mm (Your model)"} for pid, v in bodies.items()]
    features = dict(got.get("features") or {})
    held = {(str(f), float(e["min_mm"])) for e in got.get("entries") or [] for f in e.get("picked") or []
            if e.get("min_mm") is not None and e.get("min_mm") == e.get("max_mm")}
    for k, (fid, v) in enumerate(sorted(faces.items()), start=1):
        if (str(fid), float(v)) in held:
            continue                     # NOTE-31: sized by the pick's own entry (cad/part_words.with_picks)
        area = f"Spec_Face_{k}"
        features[area] = [fid]
        entries.append({"parts": [area], "ask": "size", "min_mm": float(v), "max_mm": float(v), "rest_parts": [],
                        "quote": f"{float(v):g} mm on {fid} (Your model)"})
    taken = {p for e in entries for p in e["parts"]}
    kept = [e for e in got.get("entries") or [] if not (set(e.get("parts") or []) & taken)]
    got.update(status="used", entries=[*entries, *kept], features=features)
    return got


def spec_faces_once(part_sizes: dict | None) -> dict | None:
    """NOTE-31: a picked face sized by the pick's own entry (cad/part_words.with_picks) is not sized a second time as
    the model spec's face at the same size - one ask, one entry, said once ("the 5 faces you picked", not that and
    "your part" five times). A spec face at another size, or one no pick holds, stays."""
    if not isinstance(part_sizes, dict):
        return part_sizes
    entries = list(part_sizes.get("entries") or [])
    held = {(str(f), float(e["min_mm"])) for e in entries for f in e.get("picked") or []
            if e.get("min_mm") is not None and e.get("min_mm") == e.get("max_mm")}
    if not held:
        return part_sizes
    features = dict(part_sizes.get("features") or {})
    kept = []
    for e in entries:
        parts = [str(p) for p in e.get("parts") or []]
        if (len(parts) == 1 and parts[0].startswith("Spec_Face_") and e.get("min_mm") is not None
                and e.get("min_mm") == e.get("max_mm")):
            faces = [str(f) for f in features.get(parts[0]) or []]
            if faces and all((f, float(e["min_mm"])) in held for f in faces):
                features.pop(parts[0], None)
                continue
        kept.append(e)
    if len(kept) == len(entries):
        return part_sizes
    return {**part_sizes, "entries": kept, "features": features}


def requirements_section(read: dict, state) -> dict:
    """The notes' reading merged with the team's standard (meshing_standard.decide) as the run applies it - the one
    copy, read by the run (read_requirements) and by the plan step's cost (application/plan_cost, NOTE-26)."""
    from meshpipeline.engines import mesh_requirements as MR
    from meshpipeline.engines import notes_acted as NA

    # NOTE-15: what the notes say that the product acted on outside the reading (the engine they name, the kind of
    # mesh, the unit) is never told or counted as not applied
    sec = NA.apply(read, MR.notes_text(state or {}), NA.facts_of(state))
    # VER-any4: an ask of a change the model spec carries out (hex, a shell, left out...) is told by its own line, never
    # also "not applied" by the notes' reader
    from meshpipeline.application import change_spec as CS
    sec = CS.absorb(sec, state)
    # NOTE-xx: the count the chat said is the one the result judges (and the one element_target plans with)
    sec = MR.with_typed_count(sec, state, cells=False) or sec
    # NOTE-new1: the kind of mesh built, so an ask it never takes is said "Not for this mesh", never as applied
    return {**sec, MR.HERE_KEY: "solid"} if sec.get("status") not in (None, "none") else sec


def _surface_again(shape, mm_per_unit: float, *, healed: bool):
    """The labelled surface measure_cad_surface measured `shape` on (healed first when it was), tessellated
    again; None when it cannot be (the solid is then measured as before)."""
    from meshpipeline.cad.fea_measure import _brep_surface

    try:
        if healed:
            from OCP.ShapeFix import ShapeFix_Shape

            fix = ShapeFix_Shape(shape)
            fix.Perform()
            shape = fix.Shape()
        return _brep_surface(shape, float(mm_per_unit))[0]
    except Exception as exc:  # noqa: BLE001 - measured as before
        logger.info("fea driver: the kept measurement's surface could not be made again (%s)", type(exc).__name__)
        return None


def suspect_note(record: dict) -> str:
    """The note a delivered mesh carries when a check flagged a spot (MESH-1)."""
    from meshpipeline.cad import suspect_defects as SD
    sus = record.get("suspects") or []
    if not sus:
        return ""
    seen, said = set(), []
    for s in sus:
        key = (s.get("kind"), tuple(sorted(s.get("faces") or [])))
        if key not in seen:
            seen.add(key)
            said.append(SD.words(s))
    return (" ".join(said[:3]) + " The mesh was built and is valid; if your solver misbehaves there, check that "
            "spot in your CAD.")


def connection_of(state) -> str:
    """How an assembly's parts are joined, as the user answered on the stage (state fea_connection):
    bonded unless they said contact."""
    from meshpipeline.cad.fea_assembly import BONDED, CONTACT

    said = str((state or {}).get("fea_connection") or "").strip().lower()
    return CONTACT if said == CONTACT else BONDED


def gap_joins_of(state) -> bool:
    """PLAN-fea-18: whether parts across a small gap are joined (state fea_gap_joins), on unless the
    user switched it off on the stage."""
    said = (state or {}).get("fea_gap_joins")
    return True if said is None else bool(said)


def requirement_sizes(record: dict, asked: dict | None, part_sizes: dict | None,
                      diag_m: float, *, measure=None) -> tuple[dict, dict, dict | None]:
    """THE SIZES THE USER'S REQUIREMENTS SET, as the run applies them - the one copy, read by the run (drive) and by the
    plan step's cost (requirements_plan): the sizes part by part and area by area from the parts reading (AI-fea-9,
    PLAN-fea-29/32), a size for the WHOLE mesh on every part the user did not size (PLAN-fea-33), and a part or area
    asked "finer" or "coarser" with no number sized from the rules' own sizes (PLAN-fea-36). Returns (the sizes, the
    entries PLAN-fea-36 sized, each with what came of it - for the why record, fea_part_sizes.finer_outcomes and
    .settled - and the controls the notes set (NOTE-13) or None). Changes nothing it is given."""
    from meshpipeline.engines import mesh_requirements as MR

    asked = asked or {}
    sizes = PS.sizes_of(part_sizes)
    # PLAN-fea-36: a whole part asked "finer" or "coarser" with no number is sized once the plan's own sizes are known
    scaled = {k: v for k, v in sizes.items() if "scale" in v}
    sizes = {k: v for k, v in sizes.items() if "scale" not in v}
    if asked.get("status") == "used":
        # VER-mark20: a whole-mesh change steps every size; the reader's halving of the part alone, from the same
        # words, is dropped
        scaled = PS.without_whole_change(scaled, MR.requirements_of(asked))
    if asked.get("status") != "none":
        # PLAN-fea-33: a size the notes ask for the WHOLE mesh, held like the sizes per part (on every part the
        # user did not size themselves)
        from meshpipeline.engines import fea_requirements as FR
        sizes = FR.whole_sizes(sizes, MR.requirements_of(asked), FR.part_ids(P.zones(record)),
                               base_m=P.base_size(diag_m))
    controls = None
    if asked.get("status") == "used":
        from meshpipeline.engines import control_appliers as CA
        if CA.asked(MR.requirements_of(asked)):
            controls = MR.requirements_of(asked)
    if scaled:
        # VER-mark23: a change on a delivered mesh is sized from what that mesh measured there (`measure`: the run's)
        scaled = PS.with_measured(scaled, measure)
        scaled = PS.resolve_scales(scaled, P.zones(record), base_m=P.base_size(diag_m), whole=sizes)
        sizes = {**sizes, **{k: v for k, v in scaled.items() if not v.get("kept")}}
        # an area asked finer that keeps the rules' sizes (PLAN-fea-36) holds its zones against its part's size only
        # when that part has one (a size for the whole mesh, or its own): with none, the rules' sizes stand as they are
        sizes.update({k: v for k, v in scaled.items()
                      if v.get("kept") and PS.part_of_faces(v.get("faces") or []) in sizes})
    return sizes, scaled, controls


def requirement_inputs(record: dict, asked: dict | None, part_sizes: dict | None, surface, diag_m: float, *,
                       picks: bool = True, state: dict | None = None, ws: Path | None = None) -> dict:
    """WHAT THE PLANNER IS GIVEN FROM THE USER'S REQUIREMENTS - the one copy, used by the run (drive, before its first
    planning) and by the plan step's cost (fea_plan_options.requirements_plan, NOTE-26), so the count said in the
    chat and the count the run plans come from the same inputs: the parts reading with the faces picked on the model
    (NOTE-17, `picks`: not yet applied), the sizes (requirement_sizes), and what rides with the record into every plan
    - the controls the notes and the team's standard set (NOTE-13: a growth rate, elements through the walls) and the
    places asked finer that this rule sizes (PLAN-fea-36). Changes nothing it is given. Returns {"part_sizes",
    "sizes", "scaled", "controls", "finer", "record": the record the planner is given}."""
    from meshpipeline.engines import control_appliers as CA
    from meshpipeline.engines import mesh_requirements as MR

    # VER-mark19: a mark asking better shapes, layers or a look sizes nothing, whatever the parts reader made of its words
    part_sizes = PS.without_unsized_marks(part_sizes, (state or {}).get("user_notes") or [])
    # NOTE-31: words sent with faces picked never size a whole part, whatever the parts reader made of them
    part_sizes = PS.without_picked_words(part_sizes, (state or {}).get("user_notes") or [],
                                         MR.requirements_of(asked or {}))
    if picks:
        # VER-18: the run's state carries the marks of a second look; the plan step's cost has none
        from meshpipeline.engines.marked_spots import with_marks
        part_sizes = PS.with_picks(part_sizes, with_marks(MR.requirements_of(asked or {}), state), surface)
        part_sizes = spec_faces_once(part_sizes)
    measure = None
    if ws is not None:
        # VER-mark23: the run measures the delivered mesh a change was asked on; the plan step's cost does not (no ws)
        from meshpipeline.engines import mark_measure as MM

        def measure(job: str, faces: list[str], spot):
            return MM.size_at(MM.previous_mesh(Path(ws), job), faces, spot)
    sizes, scaled, controls = requirement_sizes(record, asked, part_sizes, diag_m, measure=measure)
    finer = PS.finer_outcomes(scaled)
    rec = dict(record)
    if controls is not None:
        rec[CA.RECORD_KEY] = controls
    if finer:
        rec[FA.SETTLED_KEY] = PS.settled(scaled)
    edges = edges_asked(part_sizes, surface)
    if edges:
        rec[P.EDGES_KEY] = edges
    return {"part_sizes": part_sizes, "sizes": sizes, "scaled": scaled, "controls": controls, "finer": finer,
            "record": rec, "edges": edges}


def edges_asked(part_sizes: Mapping | None, surface) -> dict | None:
    """NOTE-xx: "finer at the edges" as the planner takes it - {"pairs": the faces meeting at each sharp edge of the
    parts named, "scale", "quote", "edges": how many} - or None (no such ask, or no sharp edge)."""
    asks = PS.edge_asks(part_sizes)
    if not asks:
        return None
    a = asks[-1]                                    # the latest ask wins, as every ask of the notes
    parts = {str(p) for p in a["parts"]}
    names = [str(n) for n in getattr(surface, "names", None) or []]
    # (an assembly's faces are Part_k_Face_j: only the parts named; a single part's are all its own)
    mine = {n for n in names if n.rpartition("_Face_")[0] in parts} if any("_Face_" in n for n in names) else None
    pairs = P.sharp_edges(surface, mine)
    if not pairs:
        return None
    return {"pairs": pairs, "scale": float(a["scale"]), "quote": a["quote"], "edges": len(pairs)}


def run_plan(record: dict, surface, diag_m: float, *, ceiling_s, ai, kept: dict | None, key: str,
             target: dict | None = None, sizes: dict | None = None, correction: float | None = None) -> dict:
    """The plan the requirements make, for the plan card's cost (fea_plan_options.requirements_plan): the user's own
    count or sizes planned when they named one (PLAN-fea-27/29); with neither, the full-accuracy plan - the stage's
    kept one reused when it was made for this staged solid and this code and the AI changed nothing in it, held under
    the size built without asking (RUN-18)."""
    from meshpipeline.engines import fea_plan_options as PO

    if (target and not target.get("unread")) or sizes:
        return choose_plan(record, surface, diag_m, ceiling_s=ceiling_s, ai=ai, target=target, sizes=sizes,
                           correction=correction)
    unchanged, applied = _ai_changes_nothing(record, ai, diag_m)
    # NOTE-13: the stage made its plans before the notes were written, so a control the notes set (elements through
    # the walls, a growth rate) is in neither - they are planned again here, where make_plan applies it (job
    # 5656805e reused the stage's plan and meshed 2 through the walls for "5 elements through the thickness")
    from meshpipeline.engines import control_appliers as CA
    reuse = kept if (unchanged and not CA.asked(record.get(CA.RECORD_KEY))) else None
    got = PO.kept_plan(reuse, key)
    # RUN-18: a kept plan past the size built without asking is planned again under it
    if got is not None and int((got.get("estimate") or {}).get("elements") or 0) <= ask_above():
        if _used(ai) is not None:
            got = {**got, "ai": {**(ai or {}), "applied": applied}}      # said, though it changed no size
        return _restate(record, got)
    return choose_plan(record, surface, diag_m, ceiling_s=ceiling_s, ai=ai)


def _ai_changes_nothing(record: dict, ai: dict | None, diag_m: float) -> tuple[bool, list[dict]]:
    """Whether the AI's decision leaves the plan exactly as the rules make it (no zone size or reach changed, no
    budget, no micro detail kept) - the stage planned without it, so only then are its plans this run's. Returns
    (unchanged, the AI's rows as the rules applied them)."""
    used = _used(ai)
    if used is None:
        return True, []
    plain = P.zones(record)
    zl, applied = FA.apply_zones(plain, used, record, diag_m=diag_m)
    same = (element_target(None, ai) is None and not FA.refines(used)
            and [(z.get("id"), z.get("size_m"), z.get("reach_m")) for z in zl]
            == [(z.get("id"), z.get("size_m"), z.get("reach_m")) for z in plain])
    return same, applied


def prepare_assembly(ws: Path, record: dict, surface, *, connection: str, source_path: str = "",
                     gap_joins: bool = True, pairs: dict | None = None) -> dict:
    """PLAN-fea-17: an assembly's record for the plan, and its staged file for the mesher. Every
    face is renamed Part_k_Face_j (on the record and on the surface the size field reads), each part
    gets its own base size, and the parts are staged as the connection asks (cad/fea_assembly.stage).
    Returns the record (the same dict, renamed in place)."""
    import numpy as np

    from meshpipeline.cad import fea_assembly as A
    from meshpipeline.cad.scout import read_cad

    staged = staged_solid(ws) or ws / "geometry.step"
    shape = read_cad(staged)
    parts = A.solids(shape)
    names: list[str] = [""] * len(parts)
    notes: list[str] = []
    if source_path and Path(source_path).exists():
        try:
            names = A.match_body_names(A.read_body_names(source_path), parts)
        except Exception as exc:  # noqa: BLE001 - a courtesy: every part is still Part_k
            logger.info("fea driver: the CAD's part names were not read (%s)", exc)
    global_names = A.global_face_names(shape)
    renamed = A.rename_record(record, global_names)
    record.clear()
    record.update(renamed)
    if len(surface.names) == len(global_names):
        surface.names = list(global_names)
    sidecar = A.stage(shape, connection, ws, names=names, gap_joins=gap_joins, pairs=pairs)
    # each part's own size, read off the measured surface (millimetres): its faces' triangles
    bases = []
    for p in range(1, len(parts) + 1):
        faces = [n for n in record.get("faces") or {} if A.part_of_face(n) == p]
        labels = [k for k, n in enumerate(surface.names) if A.part_of_face(n) == p]
        tri = surface.tris[np.isin(surface.label, labels)] if labels else np.zeros((0, 3), dtype=np.int64)
        if not len(tri) or not faces:
            continue
        pts = surface.xyz[np.unique(tri)]
        diag = own_diag(pts)
        bases.append({"n": p, "id": A.part_id(p), "name": names[p - 1] if p - 1 < len(names) else "",
                      "diag_mm": round(diag, 6), "faces": sorted(faces, key=lambda f: int(f.rsplit("_", 1)[-1]))})
    record["part_bases"] = bases
    # MESH-8: the zero-thickness skins each part is meshed without (absent when there is none)
    skins = [sk for sk in sidecar.get("skins") or [] if sk.get("faces")]
    record["assembly_plan"] = {**({"skins": skins} if skins else {}), "staged": A.STAGED, "sidecar": A.SIDECAR, "connection": connection,
                               "mode": sidecar["mode"], "parts": sidecar["parts"], "pairs": len(sidecar["pairs"]),
                               "interfaces": len(sidecar["interfaces"]), "notes": notes + list(sidecar["notes"]),
                               # TIED FROM THE START: too many parts pass into each other to fuse (TIE_FIRST_PIECES)
                               "tie_first": sidecar.get("tie_first"),
                               # WHERE THE PARTS MEET, for the AI's joint suggestion (engines/fea_ai AI-fea-7)
                               "pair_list": [{"pair": i.get("id"), "kind": i.get("kind"), "parts": i.get("parts"),
                                              "area_mm2": i.get("area_mm2"), "at_mm": i.get("at_mm")}
                                             for i in sidecar["interfaces"]],
                               # PLAN-fea-19/20: every pair's type and every overlap's owner, with the reason
                               "joints": list(sidecar.get("joints") or []),
                               "joint_counts": dict(sidecar.get("joint_counts") or {})}
    if sidecar.get("joins"):
        # PLAN-fea-18: how the joints were found, the small-gap joints, and the faces no gap sizing
        # should read (the gap a joint joins, a skin of no thickness)
        record["assembly_plan"]["joins"] = sidecar["joins"]
    if sidecar.get("join"):
        # PLAN-fea-35: which parts were fused together, each fuse's limit and time, and what was tied instead
        record["assembly_plan"]["join"] = sidecar["join"]
    return record


def own_diag(pts) -> float:
    """PLAN-fea-17: a part's size as the diagonal of its OWN box (along its principal directions), so two copies of a
    part placed or turned differently get the same base size - the box along x, y and z made a blade turned 120
    degrees 5% smaller than its twin."""
    import numpy as np

    p = np.asarray(pts, dtype=float).reshape(-1, 3)
    if len(p) < 2:
        return 0.0
    q = p - p.mean(axis=0)
    axes = np.linalg.svd(q, full_matrices=False)[2]
    r = q @ axes.T
    return float(np.linalg.norm(r.max(axis=0) - r.min(axis=0)))


#: PLAN-fea-8: A COUNT THAT RAN OUT OF CUBES while still under the limit is counted again with four times the
#: cubes, up to this many; still short there, its floor under the limit is taken as fitting (engines/fea_plan.
#: finish: a plan short of its machine steps up when it runs, RUN-3). A plan that fits is never coarsened for a
#: count that merely stopped short (the corpus sweep of 27 Oct: 18 plans coarsened so; job
#: bf863215's 6.19M-element plan cut to 3.83M with its bolt fillets at 3 elements per quarter-turn, not 6).
MAX_CUBES_CEILING = 12_000_000


def walls_of(record: dict) -> dict[str, float]:
    """PLAN-fea-31: every face's measured wall in metres (the wall most of it agrees on, else its median)."""
    out: dict[str, float] = {}
    for name, row in (record.get("faces") or {}).items():
        row = row or {}
        t = row.get("thickness_wall_mm") or row.get("thickness_median_mm") or row.get("thickness_min_mm")
        if t is None:
            continue
        try:
            v = float(t)
        except (TypeError, ValueError):
            continue
        if math.isfinite(v) and v > 0:
            out[str(name)] = v * 1e-3
    return out


def _histogram(surface, zone_list: list[dict], diag_m: float, *, limit: float | None = None,
               recount: bool = True, scale: float = 1.0, walls: dict[str, float] | None = None,
               base_m: float | None = None, fits_only: bool = False):
    """The zones' volume histogram (engines/fea_size_field). With `limit`, it is counted to 1.5 times it
    (never less than STOP_ELEMENTS), and a count that ran out of cubes under the limit is counted again
    with more (MAX_CUBES_CEILING). `scale`: PLAN-fea-27's factor on the base size. `fits_only` (TIME-12): the
    caller reads only whether the plan fits, so the count stops as soon as the zones alone pass LIMIT_AIM of
    the limit - past it the plan cannot fit (the estimate is never less than the zones' own count), and a plan
    that fits never reaches that stop, so its histogram is the same to the bit."""
    from meshpipeline.engines import fea_size_field as SF

    field = SF.SizeField(surface, zone_list, growth=P.GROWTH, scale_to_m=1e-3, walls=walls)
    coarsest = float(base_m) if base_m else P.base_size(diag_m, scale)
    stop = STOP_ELEMENTS if limit is None else max(STOP_ELEMENTS, 1.5 * float(limit))
    if fits_only and limit is not None:
        stop = P.LIMIT_AIM * float(limit)
    cubes = SF.MAX_CUBES
    while True:
        hist = field.histogram(coarsest=coarsest, per_h3=P.PER_H3, stop_elements=stop, max_cubes=cubes)
        if hist.complete or hist.stopped != "cubes" or limit is None or not recount or cubes >= MAX_CUBES_CEILING:
            return hist
        if P.elements(hist, coarsest, P.PER_H3) > P.LIMIT_AIM * float(limit):
            return hist                     # past the limit already: counting further changes nothing
        cubes = min(MAX_CUBES_CEILING, 4 * cubes)


def make_plan(record: dict, surface, diag_m: float, *, limit: int = P.ELEMENT_LIMIT, zone_floor_m: float | None = None, hist=None,
              through: float | None = None, ai: dict | None = None,
              zone_floors: dict[str, float] | None = None, recount: bool = True,
              scale: float | None = None, beyond: float | None = None, sizes: dict | None = None,
              fits_only: bool = False, eased: float | None = None) -> dict:
    """The plan for this part: the zones the rules ask for, the
    coarsest base the part allows, the estimate against `limit`. `zone_floor_m`: PLAN-fea-8's
    coarsening (the finest zones floored, never past their validity minimums); `hist`: the zones'
    histogram when the caller already has it; `ai`: the AI's checked decision (engines/fea_ai), made
    exact by the rules before any coarsening. `zone_floors`: PLAN-fea-8's coarsening kind by kind (zone
    kind -> floor), the low-stress zones first (COARSEN_ORDER). `scale`: PLAN-fea-27's one factor on
    every size (the base and every zone, the minimums re-applied) for the user's element count; beyond:
    PLAN-fea-30's factor past those minimums, as far as valid elements allow. sizes: PLAN-fea-29's sizes the
    user asked for, part by part (engines/fea_part_sizes.per_part), held before any count moves the rest.
    fits_only: the caller reads only whether it fits (TIME-12, _histogram): a plan that does not fit may stop
    counting early, and its estimate is then a floor."""
    zone_list, applied = FA.apply_zones(P.zones(record), _used(ai), record,
                                        diag_m=diag_m)
    s, u = float(scale or 1.0), float(beyond or 1.0)
    # NOTE-13: THE CONTROLS the user's words set (contracts/mesh_controls), applied at this one seam by the
    # registry's appliers (the measurement record carries the set into every plan of the run)
    from meshpipeline.engines import control_appliers as CA
    growth = P.GROWTH
    if sizes:
        zone_list = P.user_sized(zone_list, sizes)
    # AFTER the sizes: a count the notes ask (elements through the walls) is the more exact ask, and it wins over a
    # size range - the saved meshing standard's "shortest edge over 0.5 x the global size" held a 1 mm wall's
    # elements at 5 mm, so the 5 through it the notes asked became 0.2 (job 4b1ee697)
    knobs: dict = {"zones": zone_list, "growth": growth, "gentle": growth < P.GROWTH}
    # AI-fea-12: a count asked for one place that the AI set there (an edge band, a thin run) is not also set on
    # every wall
    controls = CA.apply("fea_solid", record.get(CA.RECORD_KEY), knobs,
                        placed=FA.placed_controls(applied, CA.asked(record.get(CA.RECORD_KEY))))
    zone_list, growth = knobs["zones"], float(knobs["growth"])
    # NOTE-xx: "finer at the edges" - a zone along every sharp edge, at the one step of the part's own size (the
    # user's base when their sizes set one); relative, so under a count it moves with the count
    edges = P.edge_zones(record.get(P.EDGES_KEY), P.user_base(sizes or {}) or P.base_size(diag_m), zone_list)
    if edges:
        zone_list = [*zone_list, *edges]
    if s != 1.0 or u != 1.0:
        zone_list = P.scaled(zone_list, s, u)
    if eased and eased != 1.0:
        zone_list = P.eased(zone_list, float(eased))
    base_m = P.base_size(diag_m, s, u)
    ub = P.user_base(sizes or {})
    if ub:
        base_m = ub if not record.get("part_bases") else max(base_m, ub)
    for kind, f in sorted((zone_floors or {}).items()):
        zone_list = P.floored(zone_list, float(f), through or P.KEEP_THROUGH, kinds=(kind,))
    if zone_floor_m:
        zone_list = P.floored(zone_list, float(zone_floor_m), through or P.KEEP_THROUGH)
    if sizes:
        # FEAREQ-new1: a longest edge typed is a hard cap - no size of the plan over what keeps every edge under it,
        # whatever the count or a coarsening asks
        from meshpipeline.engines import fea_requirements as FR
        zone_list, base_m = FR.capped(zone_list, base_m, FR.plan_cap_m(sizes))
    if hist is None:
        hist = _histogram(surface, zone_list, diag_m, limit=limit, recount=recount, scale=s,
                          walls=walls_of(record), base_m=base_m, fits_only=fits_only)
    plan = P.finish(record, zone_list, hist, diag_m=diag_m, limit=limit, growth=growth,
                    scale=s, beyond=u, base_m=base_m)
    if controls:
        plan["controls"] = controls
    if eased and eased != 1.0:
        plan["eased"] = round(float(eased), 4)           # NOTE-xx: the user's no-number places, eased for the count
    if sizes:
        plan["user_sizes"] = {k: dict(v) for k, v in sorted(sizes.items())}
    if zone_floors:
        plan["zone_floors_m"] = {k: float(v) for k, v in sorted(zone_floors.items())}
    if zone_floor_m:
        plan["zone_floor_m"] = float(zone_floor_m)
    if zone_floor_m or zone_floors:
        plan["resolution_short"] = P.shortfalls(zone_list)
    plan["mesh"] = {"algorithm3d": "hxt", "optimise_passes": 1}  # MESH-25: HXT first, Delaunay refills
    if record.get("skins"):
        plan["skins"] = list(record["skins"])           # MESH-8, a single part's (an assembly's ride in plan["assembly"])
    if ai:
        plan["ai"] = {**ai, "applied": applied}
        _with_ai(plan)
    # WHAT THE RESULT SCREEN SHOWS (engines/fea_results.py): every face, and every hot spot where it is
    plan["faces"] = [{"name": n, "kind": (r or {}).get("kind"), "area_mm2": (r or {}).get("area_mm2"),
                       "thickness_min_mm": (r or {}).get("thickness_min_mm")}
                      for n, r in sorted((record.get("faces") or {}).items(), key=lambda kv: P._face_order(kv[0]))]
    plan["hot_spots"] = [{k: h.get(k) for k in ("id", "type", "shape", "faces", "radius_mm", "angle_deg",
                                                "length_mm", "depth_mm", "local_thickness_mm", "capped")
                           if h.get(k) is not None}
                          | {"at_m": [round(float(c) * 1e-3, 9) for c in (h.get("at_mm") or [])]}
                          for h in record.get("hot_spots") or []]
    plan["measure"] = {"faces": len(record.get("faces") or {}), "counts": record.get("counts") or {},
                       "thinnest_wall_mm": (record.get("thickness") or {}).get("min_mm"),
                       "bodies": record.get("bodies"), "notes": list(record.get("notes") or [])}
    return plan


#: PLAN-fea-8's coarsening search: the zone floor doubles from the finest zone this many times at
#: most, then one step back where that still fits.
FLOOR_STEPS = 14
#: PLAN-fea-8: THE ORDER A PLAN OVER ITS LIMIT IS COARSENED IN, kind by kind - the low-stress bulk first,
#: the stress raisers last (27 Oct): rounds (sized for their shape only), capped sharp corners (their
#: stress never settles), walls and the parts' own sizes, then holes, fillets and notches.
COARSEN_ORDER: tuple[tuple[str, ...], ...] = (("round", "relief"), ("corner",), ("wall", "wall_spot", "taper", "part"),
                                              ("hole", "fillet", "notch", "junction", "section", "blend"))


def _group_floors(zone_list: list[dict], floors_done: dict[str, float], group) -> list[float]:
    """PLAN-fea-8's floors for `group`'s zones (the others as `floors_done` floors them): each twice the last, from
    the group's finest zone, while it still changes a zone's size - the last is the group at its validity minimums."""
    base = [dict(z) for z in zone_list]
    for kind, f in sorted(floors_done.items()):
        base = P.floored(base, f, kinds=(kind,))
    floor = min(float(z["size_m"]) for z in base if z["kind"] in group)
    floors: list[float] = []
    last: list[float] | None = None
    for _ in range(FLOOR_STEPS):
        floor *= 2.0
        got = [float(z["size_m"]) for z in P.floored(base, floor, kinds=group)]
        if got == last:
            break
        last = got
        floors.append(floor)
    return floors


def _coarsen_group(record: dict, surface, diag_m: float, *, limit: int, ai, group,
                   zone_list: list[dict], floors_done: dict[str, float], sizes: dict | None = None):
    """One step of PLAN-fea-8's coarsening: the first floor for `group`'s zones (the others as `floors_done`
    already floors them) under which the plan fits, found by halving the list of floors - each twice the
    last, from the group's finest zone, while it still changes a zone's size - then one step back where
    that still fits. Returns (the plan, the floors now in force, whether it fits), or None when no floor
    changes the group."""
    def floors_with(f: float) -> dict[str, float]:
        return {**floors_done, **dict.fromkeys(group, f)}

    floors = _group_floors(zone_list, floors_done, group)
    if not floors:
        return None
    tried: dict[int, dict] = {}

    def at(k: int) -> dict:
        if k not in tried:
            tried[k] = make_plan(record, surface, diag_m, limit=limit, ai=ai, sizes=sizes, recount=False,
                                 zone_floors=floors_with(floors[k]), fits_only=True)
        return tried[k]

    if not at(len(floors) - 1)["fits"]:
        # this kind at its validity minimums is not enough: kept there, and the next kind is coarsened
        return at(len(floors) - 1), floors_with(floors[-1]), False
    lo, hi = 0, len(floors) - 1                       # floors[hi] fits; find the first that does
    while lo < hi:
        mid = (lo + hi) // 2
        if at(mid)["fits"]:
            hi = mid
        else:
            lo = mid + 1
    best, f = at(hi), floors[hi]
    finer = make_plan(record, surface, diag_m, limit=limit, ai=ai, sizes=sizes, zone_floors=floors_with(0.75 * f),
                      recount=False, fits_only=True)
    if finer["fits"]:
        best, f = finer, 0.75 * f
    return best, floors_with(f), True


def complexity(record: dict) -> str:
    """The part's complexity class, for its fill rate (PLAN-fea-13): measured, never guessed - the
    CAD faces, the hot spots and the micro details. Complex geometry builds slower per element than
    simple geometry of the same element count (Areen, 21 Oct)."""
    faces = len(record.get("faces") or {})
    spots = len(record.get("hot_spots") or [])
    micro = len(record.get("micro") or [])
    if faces > COMPLEX_FACES or spots > COMPLEX_SPOTS or micro:
        return "complex"
    if faces <= SIMPLE_FACES and spots <= SIMPLE_SPOTS:
        return "simple"
    return "moderate"


def fill_rate(record: dict) -> tuple[float, str]:
    """(elements per second of one native pass at the slow end of the part's class, the class)."""
    cls = complexity(record)
    return FILL_RATES[cls], cls


def memory_elements(memory_gib: float | None = None) -> int:
    """PLAN-fea-16: the most elements the mesher's peak memory, with MEMORY_MARGIN to spare, fits in
    `memory_gib` - by the measured model peak = MEMORY_BASE_MB + BYTES_PER_ELEMENT x elements."""
    gib = MESH_JOB_MEMORY_GIB if memory_gib is None else float(memory_gib)
    room_mb = gib * 1024.0 / MEMORY_MARGIN - MEMORY_BASE_MB
    return max(0, int(room_mb * 1024.0 * 1024.0 / BYTES_PER_ELEMENT))


def _ceiling_gib() -> float:
    from meshpipeline.contracts import mesh_machine as MM
    return MM.ceiling_gib()


def element_limit(record: dict, ceiling_s: float | None = None) -> tuple[int, str]:
    """PLAN-fea-8's limit for this part, and why: what the LARGEST machine allowed holds (RUN-1, Areen
    24 Oct: a bigger machine replaces shrinking a mesh to fit - the plan is sized by the accuracy rules,
    and only a plan past the largest machine is coarsened, the last resort). NEVER LESS FOR TIME
    (PLAN-fea-13): `ceiling_s` is kept for the callers' signature and decides nothing."""
    from meshpipeline.contracts import mesh_machine as MM
    limit = memory_elements(MM.ceiling_gib())
    return limit, (f"what the largest machine allowed holds ({MM.CEILING.name}, {MM.CEILING.memory_gib:g} GiB; "
                   f"{BYTES_PER_ELEMENT:g} bytes an element, with {MEMORY_MARGIN:g} times to spare)")


#: WHAT THE MESH JOB WRITES BESIDE THE MESHER, per element: the solver files (about 1,600 bytes) and
#: their archive (about 700), measured on the lab VMs (adapters/mesh_execution/cloud_run_client's FEA
#: result sizes). Cloud Run keeps them in memory; a VM keeps them on disk.
WORKSPACE_BYTES_PER_ELEMENT = 2300.0


def memory_need(elements: float) -> tuple[float, float]:
    """(the mesher's peak in GiB, with MEMORY_MARGIN; the workspace's files in GiB) for a plan of
    `elements` (PLAN-fea-16's measured model)."""
    n = max(0.0, float(elements))
    process = MEMORY_MARGIN * (MEMORY_BASE_MB * 1024.0 * 1024.0 + BYTES_PER_ELEMENT * n) / 1024.0 ** 3
    return process, WORKSPACE_BYTES_PER_ELEMENT * n / 1024.0 ** 3


def limit_facts() -> dict:
    """PLAN-fea-16's numbers, for the why record."""
    return {"memory_gib": MESH_JOB_MEMORY_GIB, "bytes_per_element": BYTES_PER_ELEMENT,
            "base_mb": MEMORY_BASE_MB, "margin": MEMORY_MARGIN, "memory_elements": memory_elements(),
            "ceiling_elements": memory_elements(_ceiling_gib())}


def _used(ai: dict | None) -> dict | None:
    """The AI's decision when it is in use (engines/fea_ai: status "used"), else None."""
    return (ai or {}).get("decision") if (ai or {}).get("status") == "used" else None


def _with_ai(plan: dict) -> dict:
    """The AI's words and why-record entries after the rules' own (AI-fea-n)."""
    ai = plan.get("ai")
    if ai:
        plan["words"] = [*(plan.get("words") or []), *FA.words(ai, plan)]
        plan["decisions"] = [*(plan.get("decisions") or []), *FA.decisions(ai)]
    return plan


def settings_count(asked: dict | None) -> dict | None:
    """STD-1: the team's saved element count, the default count of every run - the merged set's count rows that came
    from the settings (a count in the run's notes takes them out, engines/meshing_standard.merge): {"elements",
    "mode": "about" | "at_most" | "at_least" | "range", "low"/"high", "source": "settings"}; None with none."""
    from meshpipeline.engines import mesh_requirements as MR
    req = MR.requirements_of(asked) or {}
    rows = [r for r in req.get("rows") or [] if str(r.get("field") or "").startswith("cells:")
            and r.get("from") == "settings"]
    if not rows:
        return None
    cells = req.get("cells") or {}
    got = {str(r["field"]).split(":", 1)[1]: int(cells.get(str(r["field"]).split(":", 1)[1]) or 0) for r in rows}
    got = {k: v for k, v in got.items() if v > 0}
    quote = str(rows[0].get("quote") or "")
    if got.get("target"):
        return {"elements": got["target"], "mode": "about", "quote": quote, "source": "settings"}
    if got.get("floor") and got.get("ceiling"):
        lo, hi = got["floor"], got["ceiling"]
        return {"elements": int(round((lo * hi) ** 0.5)), "mode": "range", "low": lo, "high": hi, "quote": quote,
                "source": "settings"}
    for what, mode in (("ceiling", "at_most"), ("floor", "at_least")):
        if got.get(what):
            return {"elements": got[what], "mode": mode, "quote": quote, "source": "settings"}
    return None


def typed_count(state: Mapping | None) -> dict | None:
    """NOTE-xx: the element count the user's own words state for the whole mesh, read in code (agents/intake/plan_talk
    .count_asks, the same reading the plan step's checklist row and reply carry): the newest of their notes that
    states one, as element_target's record ({"elements", "mode", "quote", "source": "notes"}); None with none."""
    from meshpipeline.agents.intake import plan_talk as PT
    from meshpipeline.contracts.user_notes import own_notes
    for n in reversed(own_notes((state or {}).get("user_notes") or [])):
        for c in PT.count_asks(str(n.get("text") or ""), n.get("counts_before") or ()):
            return {"elements": int(c["value"]), "mode": {"ceiling": "at_most", "floor": "at_least"}.get(
                str(c["what"]), "about"), "quote": str(n.get("text") or "")[:200], "source": "notes"}
    return None


def element_target(state: dict | None, ai: dict | None, asked: dict | None = None) -> dict | None:
    """AI-fea-4 / PLAN-fea-27: the element count the user named, as the AI read it from their words and the
    rules checked it (engines/fea_ai._target): {"elements", "mode", "low"/"high" for a range, "source": "ai"};
    None when it named none. The AI alone reads the notes (a saved decision answers for it when it is down,
    AI-fea-6). When the AI gave no answer and the user left notes, {"unread": True}: the plan is the rules'
    own and the words say a count in the notes was not applied this run. STD-1: with no count from the notes,
    the team's saved count (settings_count of the merged set `asked`) - the notes' count always wins."""
    typed = typed_count(state)
    if typed:
        # NOTE-xx: THE COUNT THE CHAT SAID IS THE COUNT THE RUN PLANS - read in code from the user's own words (NOTE-24,
        # the checklist's row and the reply's number); the AI's reading only where the code reads none ("half a
        # million" is read in code too; a range is the AI's). A typed count never waits on, or is lost to, a model
        return typed
    d = _used(ai)
    team = settings_count(asked)
    if d is None:
        if team:
            return team
        return {"unread": True} if (state or {}).get("user_notes") else None
    n = int(d.get("target_elements") or d.get("budget_elements") or 0)
    if not n:
        return team
    mode = str(d.get("target_mode") or "about")
    out: dict = {"elements": n, "mode": mode, "quote": "", "source": "ai"}
    if mode == "range":
        out.update(low=int(d["target_min"]), high=int(d["target_max"]))
    return out


def _gap(n: float, t: float) -> float:
    """How far an estimate is from the count, as a log ratio (0 = on it)."""
    return abs(math.log(max(float(n), 1.0) / max(float(t), 1.0)))


def _solve(at, lo: float, hi: float, n_lo: float, n_hi: float, aim: float, hit, steps: int) -> list:
    """PLAN-fea-27/30's search on ONE factor x whose count falls as x grows, with f(lo) = n_lo over the aim and
    f(hi) = n_hi under it: the line through the bracket's ends (log count against log x), kept inside the bracket
    (its geometric middle when the line leaves it or is flat), until an estimate is a hit or the steps run out.
    Returns [(x, count, plan)] tried."""
    tried: list = []
    side = [0, 0]                   # how many steps in a row moved the low end, the high end
    for _ in range(steps):
        if hi / lo < 1.0 + 1e-3:
            break
        ln_lo, ln_hi = math.log(max(n_lo, 1.0)), math.log(max(n_hi, 1.0))
        slope = (ln_hi - ln_lo) / (math.log(hi) - math.log(lo))
        x = math.exp(math.log(lo) + (math.log(aim) - ln_lo) / slope) if slope < -1e-6 else math.sqrt(lo * hi)
        if not (lo * (1 + 1e-6) < x < hi * (1 - 1e-6)) or max(side) >= 2:
            # the line keeps landing on one side (a count far from straight in log-log): halve the bracket
            x = math.sqrt(lo * hi)
            side = [0, 0]
        plan = at(x)
        n = float(plan["estimate"]["elements"])
        tried.append((x, n, plan))
        if hit(n):
            break
        if n > aim:
            lo, n_lo = x, n
            side = [side[0] + 1, 0]
        else:
            hi, n_hi = x, n
            side = [0, side[1] + 1]
    return tried


def _full_scale(zone_list: list[dict]) -> float:
    """PLAN-fea-27: the factor past which no zone moves (each at its accuracy minimum) - the base reaches its
    fifth of the part at 2."""
    out = TARGET_FULL
    for z in zone_list:
        cap = P.scale_cap(z)
        if cap is not None and not z.get("user") and float(z["size_m"]) > 0:
            out = max(out, cap[0] / float(z["size_m"]))
    return min(out, 1.0 / P.SCALE_MIN) * (1.0 + 1e-6)


def beyond_full(zone_list: list[dict], base_m: float, diag_m: float) -> float:
    """PLAN-fea-30: the second factor past which nothing moves - every zone at its validity limit (a curve at 3 per
    quarter-turn, a part's own base at a third of the part) or, with no such limit (a wall), at a third of the whole
    part, and the base at a third of the part. The search runs all the way there: only validity stops a count."""
    top = float(diag_m) / P.VALID_DIVISIONS
    out = top / float(base_m) if base_m else 1.0
    for z in zone_list:
        if z.get("user") or float(z.get("size_m") or 0.0) <= 0.0:
            continue
        vc = P.valid_cap(z)
        out = max(out, min(vc[0] if vc else top, top) / float(z["size_m"]))
    return max(1.0, out) * (1.0 + 1e-6)


#: PLAN-fea-27: the base reaches PLAN-fea-28's fifth at twice its tenth
TARGET_FULL = P.MIN_DIVISIONS / P.TARGET_MIN_DIVISIONS


#: NOTE-xx: the most the places asked finer with no number are eased for a count (their one step is a half: at 1.9
#: times that they are still a little finer than the mesh beside them)
EASE_MAX = 1.9


def target_plan(record: dict, surface, diag_m: float, *, ai: dict | None, target: dict,
                limit: int, rules: dict, sizes: dict | None = None, correction: float | None = None) -> dict:
    """PLAN-fea-27/30: the plan sized to the user's element count. `rules` is the rules' own plan (its estimate
    N0). Over the count, in this order, each solved on the REAL estimate (the size field's histogram):
      1. ONE factor s on every size - the base (to a fifth of the part) and every zone - inside the accuracy
         minimums (2 through every wall, 4 per quarter-turn of every curve, the corner cap);
      2. still over: a second factor past those minimums, as far as valid elements allow (PLAN-fea-30: 3 per
         quarter-turn of every curve, 3 elements across every part) - the minimums crossed are named;
      3. still over at the validity limits: that plan, the lowest this part can go, and said so.
    Under the count, s < 1: finer, never past the largest machine (the count is aimed at LIMIT_AIM of `limit` at
    most). The count only ever moves the sizes the user did not set (PLAN-fea-29: their sizes per part come
    first). The factors are monotone in the count, so a smaller count never plans more. `correction`: built over
    planned on a pass already built of this count (PLAN-fea-31's re-aim) - the estimates are read times it. Returns
    the plan with its `target` record."""
    asked = int(target["elements"])
    mode = str(target.get("mode") or "about")
    # the most the largest machine holds, with the solve's own tolerance to spare (an estimate near it still fits)
    cap = int(P.LIMIT_AIM * float(limit) / (1.0 + P.TARGET_TOLERANCE))
    aim: float = min(asked, cap)
    if mode == "range":
        # A RANGE: aimed at its middle, and any estimate inside it is a hit (the solve stops there)
        low, high = int(target["low"]), int(target["high"])
        ok_lo, ok_hi = float(min(low, cap)), float(min(high, int(P.LIMIT_AIM * float(limit))))
        if ok_lo >= ok_hi:
            ok_lo, ok_hi = aim / (1.0 + P.TARGET_TOLERANCE), aim * (1.0 + P.TARGET_TOLERANCE)
    else:
        ok_lo, ok_hi = aim / (1.0 + P.TARGET_TOLERANCE), aim * (1.0 + P.TARGET_TOLERANCE)

    k = float(correction or 1.0)

    def hit(n: float) -> bool:
        return ok_lo <= n * k <= ok_hi

    def miss(n: float) -> float:
        """How far outside what counts as a hit (0 inside)."""
        return 0.0 if hit(n) else min(_gap(n * k, ok_lo), _gap(n * k, ok_hi))

    n0 = float(rules["estimate"]["elements"])
    rec = {"asked": asked, "mode": mode, "source": target.get("source"), "quote": target.get("quote") or "",
           "aim": aim, "machine": aim < asked or (mode == "range" and int(target["low"]) > cap),
           "rules_elements": int(n0), "rules_base_m": rules["base_size_m"],
           # (a place asked finer with no number moves with the count: only a size the user typed comes first)
           **({"sizes_first": True} if any(not P.relative(v) for v in (sizes or {}).values()) else {}),
           **({"from_settings": True} if any(v.get("whole") and v.get("from") == "settings"
                                              for v in (sizes or {}).values()) else {}),
           **({"correction": round(k, 4)} if k != 1.0 else {}),
           **{k: target[k] for k in ("low", "high") if target.get(k)}}
    if ((mode == "at_most" and n0 * k <= asked) or (mode == "at_least" and n0 * k >= asked)
            or (mode == "range" and int(target["low"]) <= n0 * k <= int(target["high"]) and rules["fits"])):
        rules["target"] = {**rec, "scale": 1.0, "kept_rules": True, "steps": 0}
        return rules

    def at(s: float, u: float = 1.0) -> dict:
        return make_plan(record, surface, diag_m, limit=limit, ai=ai, scale=s, beyond=u, sizes=sizes)

    tried: list[tuple[float, float, float, dict]] = [(1.0, 1.0, n0, rules)]       # (s, u, count, plan)
    lowest = False
    aim = aim / k                                   # the estimate that builds the count (PLAN-fea-31's re-aim)
    eased_ok = False
    if not hit(n0) and n0 > aim and any(z.get("relative") for z in rules.get("zones") or []):
        # NOTE-xx: 0. OVER THE COUNT ONLY BECAUSE OF THE PLACES ASKED FINER WITH NO NUMBER (the edges, an area): those
        # places give first, the automatic refinement and the base keep the sizes they have with nothing typed - a
        # typed ask never makes the part's own refinement coarser unless the count is under what that alone needs
        # (3 Dec: "fine around the edges, about 500k" on a part whose plan with nothing typed was about 213k took
        # every hot spot 17% coarser to pay for the edges)
        def at_eased(f: float) -> dict:
            return make_plan(record, surface, diag_m, limit=limit, ai=ai, sizes=sizes, eased=f)

        p_e = at_eased(EASE_MAX)
        n_e = float(p_e["estimate"]["elements"])
        tried.append((1.0, 1.0, n_e, p_e))
        if hit(n_e) or n_e <= aim:
            eased_ok = True
            if not hit(n_e):
                tried += [(1.0, 1.0, n, p) for _x, n, p in _solve(at_eased, 1.0, EASE_MAX, n0, n_e, aim, hit,
                                                                   P.TARGET_STEPS)]
    if eased_ok:
        pass
    elif not hit(n0) and n0 < aim:
        # FINER: s under 1, down to SCALE_MIN
        p_min = at(P.SCALE_MIN)
        n_min = float(p_min["estimate"]["elements"])
        tried.append((P.SCALE_MIN, 1.0, n_min, p_min))
        if n_min > aim and not hit(n_min):
            tried += [(x, 1.0, n, p) for x, n, p in _solve(at, P.SCALE_MIN, 1.0, n_min, n0, aim, hit, P.TARGET_STEPS)]
    elif not hit(n0):
        # 1. COARSER INSIDE THE ACCURACY MINIMUMS
        zs = FA.apply_zones(P.zones(record), _used(ai), record, diag_m=diag_m)[0]
        if sizes:
            zs = P.user_sized(zs, sizes)
        s_full = _full_scale(zs)
        p_a = at(s_full)
        n_a = float(p_a["estimate"]["elements"])
        tried.append((s_full, 1.0, n_a, p_a))
        if not hit(n_a) and n_a < aim:
            tried += [(x, 1.0, n, p) for x, n, p in _solve(at, 1.0, s_full, n0, n_a, aim, hit, P.TARGET_STEPS)]
        elif not hit(n_a):
            # 2. PAST THE ACCURACY MINIMUMS, to the validity limits
            base_a = P.base_size(diag_m, s_full)
            u_full = beyond_full(p_a.get("zones") or [], base_a, diag_m)
            if u_full > 1.0 + 1e-3:
                p_b = at(s_full, u_full)
                n_b = float(p_b["estimate"]["elements"])
                tried.append((s_full, u_full, n_b, p_b))
                if not hit(n_b) and n_b < aim:
                    tried += [(s_full, x, n, p) for x, n, p in _solve(lambda u: at(s_full, u), 1.0, u_full, n_a, n_b,
                                                                      aim, hit, P.TARGET_STEPS)]
                elif not hit(n_b):
                    lowest = True              # 3. even at the validity limits: the lowest this part can go
            else:
                lowest = True
    fitting = [x for x in tried if x[3]["fits"]] or tried
    if lowest:
        s, u, n, best = max(fitting, key=lambda x: (x[1], x[0]))
    else:
        s, u, n, best = min(fitting, key=lambda x: (miss(x[2]), _gap(x[2], aim), x[0], x[1]))
    rec["aim"] = int(round(aim * k))
    zs = best.get("zones") or []
    best["target"] = {**rec, "scale": round(float(s), 4), "beyond": round(float(u), 4), "steps": len(tried) - 1,
                      "hit": hit(n), "lowest": bool(lowest and not hit(n)),
                      "held_by_minimums": False,
                      **({"eased": best["eased"]} if best.get("eased") else {}),
                      "crossed": sorted({str(z["crossed"]) for z in zs if z.get("crossed") and not z.get("user")}),
                      "base_capped": bool(s > 1.0 and u <= 1.0 and P.base_size(diag_m, s) < P.base_size(diag_m) * s * (1 - 1e-9)),
                      "tried": [[round(x[0], 4), round(x[1], 4), int(x[2])] for x in tried]}
    return best


def choose_plan(record: dict, surface, diag_m: float, *, ceiling_s: float | None = None, ai: dict | None = None, target: dict | None = None,
                sizes: dict | None = None, correction: float | None = None, guard: bool = True) -> dict:
    """_choose_plan, its passes sharing the counting processes and the surface distances (TIME-12)."""
    from meshpipeline.engines import fea_size_field as SF

    with SF.sizing():
        return _choose_plan(record, surface, diag_m, ceiling_s=ceiling_s, ai=ai, target=target,
                            sizes=sizes, correction=correction, guard=guard)


def ask_above() -> int:
    """RUN-18: the elements an FEA mesh is built to with no question (settings/policy.CELL_BUILD_WITHOUT_ASKING, the
    one number every route shares)."""
    from meshpipeline.engines.cell_need import build_without_asking
    return int(build_without_asking())


def _millions(n: float) -> str:
    m = float(n) / 1e6
    return f"{m:.0f} million" if m >= 10 else f"{m:.1f} million"


def held_words(needed: int, built: int, limit: int) -> str:
    """RUN-18's line for a plan held under the size built without asking: what the full mesh needs and what is built
    (a plain notice: no promised word action, wave 4 decision 2)."""
    return (f"The full-accuracy mesh needs about {_millions(needed)} elements, more than the {_millions(limit)} built "
            f"without asking, so this mesh is about {_millions(built)}. A run with an element count set builds to "
            "that count instead.")


def ask_words(needed: int, limit: int) -> str:
    """RUN-18's question when even the coarsest valid plan is past the size built without asking: nothing is meshed."""
    return (f"This part needs about {_millions(needed)} elements even at the coarsest sizes that keep every element "
            f"valid. That is more than the {_millions(limit)} built without asking, so nothing was meshed. A run with "
            "an element count, or a coarser element size for the whole part, goes ahead.")


def _choose_plan(record: dict, surface, diag_m: float, *, ceiling_s: float | None = None, ai: dict | None = None, target: dict | None = None,
                 sizes: dict | None = None, correction: float | None = None, guard: bool = True) -> dict:
    """PLAN-fea-8, NEVER A STOP BEFORE MESHING (Areen, 21 Oct): the rules' own plan when it fits under
    the limit; else the finest zones coarsened until it fits, never past what keeps elements valid,
    what that leaves short named (resolution_short); else - every zone at its validity minimum and
    still over - meshed so anyway. The returned plan always meshes.
    `target`: the element count the user named (element_target): PLAN-fea-27 scales the whole plan to it,
    both ways, inside the minimums and the largest machine; only a scaled plan that still does not fit the
    machine goes on to PLAN-fea-8's coarsening, as any plan over its limit does.
    `guard` (RUN-18): with no count or sizes typed, the plan is held to ask_above() - the next-best plan
    under it by the same coarsening, said (`held`); when even every zone at its validity minimum is past it, the plan
    carries `ask` and the run asks instead of meshing. Off only for the stage's own full row, which shows that mesh's
    size."""
    limit, why = element_limit(record, ceiling_s)
    held = 0
    user_led = bool(target and not target.get("unread")) or bool(sizes)
    if guard and not user_led and ask_above() < limit:
        # RUN-18: THE PART DECIDES UP TO THE SIZE BUILT WITHOUT ASKING - past it, the next-best plan under it (the
        # low-stress zones coarsened first, COARSEN_ORDER), said; a count or sizes the user typed win over it
        held = ask_above()
        limit, why = held, f"the {_millions(held)} elements built without asking"
    set_aside: list[str] = []
    if target and not target.get("unread"):
        # NOTE-xx: a whole part asked finer or coarser with no number is the count's to size - the count says how fine
        # the whole part is ("make it fine, about 300k" is one ask): its band would hold every zone and the count
        # could move none of them (3 Dec: 500k asked, about 30k planned)
        kept_sizes, set_aside = P.relative_whole(sizes)
        sizes = kept_sizes or None
    plan = make_plan(record, surface, diag_m, limit=limit, ai=ai, sizes=sizes)
    missed: dict | None = None
    # AI-fea-4: the AI gave no answer and the user left notes - a count in them is not applied, and said
    unread = bool(target and target.get("unread"))
    if unread:
        target = None
    if target:
        scaled_plan = target_plan(record, surface, diag_m, ai=ai, target=target, limit=limit,
                                  rules=plan, sizes=sizes, correction=correction)
        if set_aside:
            scaled_plan["target"]["count_sets_how_fine"] = set_aside
        if scaled_plan["fits"]:
            scaled_plan["limit"].update(why=why, memory=limit_facts())
            return _restate(record, scaled_plan)
        missed = {k: v for k, v in scaled_plan["target"].items() if k != "tried"}
        plan = make_plan(record, surface, diag_m, limit=limit, ai=ai, sizes=sizes)
    if not plan["fits"] and FA.refines(_used(ai)):
        # AI-fea-5: THE AI'S REFINEMENTS NEVER COST THE RULES' OWN ZONES. Over the limit, they are
        # left out first (its other choices stand) - the limit's coarsening is only ever for what
        # the rules themselves need (lab, 24 Oct: three parts the rules meshed whole came back with
        # walls short of 2 elements because a refinement had pushed the plan over the limit)
        ai = FA.without_refines(ai or {})
        plan = make_plan(record, surface, diag_m, limit=limit, ai=ai, sizes=sizes)
    zone_list, _ = FA.apply_zones(P.zones(record), _used(ai), record, diag_m=diag_m)
    if sizes:
        zone_list = P.user_sized(zone_list, sizes)
    plan["limit"].update(why=why, memory=limit_facts())
    if missed:
        plan["target_missed"] = missed
    if unread:
        plan["target_unread"] = True
    if plan["fits"]:
        return _restate(record, plan)
    needed = int(plan["estimate"]["elements"])
    said = f"about {needed:,} elements" if plan.get("histogram_complete", True) else f"more than {needed:,} elements"
    # PLAN-fea-8, THE LOW-STRESS BULK FIRST (27 Oct): the zones are coarsened kind by kind in COARSEN_ORDER -
    # rounds kept only for their shape, then the capped corners (whose stress never settles), then the walls
    # and the parts' own sizes - and each kind only as far as it must; the stress raisers (fillets, holes,
    # notches) only when everything before them is at its validity minimum and the plan is still over
    floors_done: dict[str, float] = {}
    best = plan
    fitted = False
    kept: list[str] = []
    for n_group, group in enumerate(COARSEN_ORDER):
        sel = [z for z in zone_list if z["kind"] in group]
        if not sel:
            continue
        found = _coarsen_group(record, surface, diag_m, limit=limit, ai=ai, group=group,
                               zone_list=zone_list, floors_done=floors_done, sizes=sizes)
        if found is None:
            continue
        best, floors_done, fitted = found
        if fitted:
            kept = sorted({k for g in COARSEN_ORDER[n_group + 1:] for k in g
                           if any(z["kind"] == k for z in zone_list)})
            # GIVE BACK: the kinds coarsened to their minimums before this one fitted are refined again as
            # far as the plan still fits, the latest first (the stress raisers' floor, once found, stands)
            for back in reversed(COARSEN_ORDER[:n_group]):
                if not any(k in floors_done for k in back):
                    continue
                others = {k: v for k, v in floors_done.items() if k not in back}
                whole = make_plan(record, surface, diag_m, limit=limit, ai=ai, sizes=sizes, zone_floors=others,
                                  recount=False, fits_only=True)
                if whole["fits"]:
                    best, floors_done = whole, others          # this kind needs no coarsening at all
                    continue
                again = _coarsen_group(record, surface, diag_m, limit=limit, ai=ai, group=back,
                                       zone_list=zone_list, floors_done=others, sizes=sizes)
                if again is not None and again[2]:
                    best, floors_done = again[0], again[1]
            break
    at_minimums = not fitted and not best["fits"]
    if at_minimums:
        # EVEN AT THEIR VALIDITY MINIMUMS the zones need more than the limit: meshed so anyway - the
        # least resolution that keeps every element valid - and said
        best["fits"] = True
    floor = max(floors_done.values()) if floors_done else 0.0
    if floors_done and not best.get("histogram_complete", True):
        # THE CHOSEN PLAN, COUNTED IN FULL ONCE (the search compared the candidates on the plain count)
        fits = best["fits"]
        best = make_plan(record, surface, diag_m, limit=limit, ai=ai, sizes=sizes, zone_floors=floors_done)
        best["fits"] = best["fits"] or fits or at_minimums
    best["limit"].update(why=why, memory=limit_facts())
    best["coarsened"] = {"needed": needed, "needed_words": said, "zone_floor_m": floor, "at_minimums": at_minimums,
                         # what was coarsened, kind by kind, and what kept the sizes its rules ask for
                         "floors_m": {k: float(v) for k, v in sorted(floors_done.items())}, "kept": kept,
                         # PLAN-fea-16: even the least valid mesh may not fit in the job's memory - meshed anyway
                         # past even the largest machine allowed: meshed anyway, said (RUN-2)
                         "over_memory": bool(at_minimums and int(best["estimate"]["elements"])
                                             > memory_elements(_ceiling_gib()))}
    if missed:
        best["target_missed"] = missed
    if unread:
        best["target_unread"] = True
    if held:
        built = int(best["estimate"]["elements"])
        best["held"] = {"rule": "RUN-18", "limit": held, "needed": needed, "elements": built,
                        "words": held_words(needed, built, held)}
        if at_minimums:
            # EVEN THE COARSEST VALID PLAN IS PAST IT: never a silent huge run - the run asks (drive)
            best["ask"] = {"rule": "RUN-18", "limit": held, "elements": built, "words": ask_words(built, held)}
    return _restate(record, best)


def _requirements_of(plan: dict) -> dict | None:
    """The notes' requirement set the plan carries (NOTE-7), or None."""
    from meshpipeline.engines import mesh_requirements as MR
    return MR.requirements_of(plan.get("requirements"))


def _restate(record: dict, plan: dict) -> dict:
    """The plan's words and decisions again, now that it says what was coarsened."""
    if plan.get("requirements"):
        # FEAW-new1: linear elements typed or saved - the solid is built of 4-node tetrahedra (every pass restates)
        from meshpipeline.engines import mesh_requirements as MR
        plan = P.with_order(plan, MR.requirements_of(plan["requirements"]))
    plan["words"] = P.words(record, plan)
    note = suspect_note(record)
    if note:
        # MESH-1: the spot a check flagged, said beside the mesh (meshed anyway)
        plan["words"] = [*plan["words"], note]
    plan["decisions"] = P.decisions(record, plan)
    plan = _with_ai(plan)
    # AI-fea-9: how the sizes in the notes were tied to the parts, and what was not applied
    plan["words"] = [*plan["words"], *PS.told(plan.get("part_sizes"), _requirements_of(plan))]
    if plan.get("requirements"):
        # NOTE-7, 8: what was read from the notes for the whole mesh, and what was not applied
        from meshpipeline.engines import mesh_requirements as MR
        plan["words"] = [*plan["words"], *MR.words(plan["requirements"])]
    said = (plan.get("ask") or plan.get("held") or {}).get("words")
    if said:
        plan["words"] = [*plan["words"], said]           # RUN-18: held under the size built without asking, or asked
    return plan


#: PLAN-fea-13: THE FILL RATE BY COMPLEXITY - elements per second of one native gmsh pass, at the
#: slow end of each class, measured on the FEA lab VMs (8 vCPU, the mesh job's 16 GiB, gmsh on one
#: thread). MEASURED 22 Oct on 12 lab parts of 68k-1.3M elements, after the deck writers matched
#: every CAD face in one pass (they had sorted the whole mesh once per face: a 446-face sprocket
#: built at 165 a second, now 1,539): the slowest of each class was simple 1,779, moderate 1,243,
#: complex 1,539 elements a second. Each rate sits under its class's slowest with margin.
FILL_RATES: dict[str, float] = {"simple": 1500.0, "moderate": 1100.0, "complex": 1000.0}
#: PLAN-fea-22: WHAT A RUN USUALLY TAKES - elements per second of the WHOLE run (check, plan, mesher, decks), the
#: median of the single-pass runs of each class on the lab (28 Oct, 21 runs of 2-16M elements at the size of the
#: machine their plan names: simple 1,650, moderate 2,490, complex 1,929), said beside the slow rate's upper end. A
#: pass made again takes longer; the stage says so.
FEA_USUAL_FILL_RATES: dict[str, float] = {"simple": 1650.0, "moderate": 2400.0, "complex": 1900.0}
#: threads -> the whole run's speed against FILL_RATE_CPUS threads (measured)
WHOLE_RUN_SPEEDUP: tuple[tuple[int, float], ...] = ((8, 1.0), (16, 1.2), (32, 1.3))


def speedup_on(threads: int) -> float:
    """The whole run's measured speed-up on `threads` against FILL_RATE_CPUS (WHOLE_RUN_SPEEDUP; 1 at or below it)."""
    import math

    from meshpipeline.engines.determinism import MAX_GMSH_THREADS
    t = max(1, min(int(threads), MAX_GMSH_THREADS))
    pts = WHOLE_RUN_SPEEDUP
    if t <= pts[0][0]:
        return pts[0][1]
    for (a, fa), (b, fb) in zip(pts, pts[1:]):
        if t <= b:
            return fa + (fb - fa) * (math.log2(t) - math.log2(a)) / (math.log2(b) - math.log2(a))
    return pts[-1][1]


def rate_on(rate: float, machine: dict | None) -> float:
    """A fill rate measured on FILL_RATE_CPUS threads, on the threads of `machine` (a mesh_machine decision)."""
    from meshpipeline.contracts import mesh_machine as MM
    return float(rate) * speedup_on(MM.cpus_of(machine))
#: the class boundaries (CAD faces, hot spots); any micro detail makes a part complex
SIMPLE_FACES, SIMPLE_SPOTS = 40, 20
COMPLEX_FACES, COMPLEX_SPOTS = 200, 100
#: PLAN-fea-16: THE MEMORY LIMIT. The mesh job's memory (deploy/gcp MESH_MEMORY: 32 GiB on dev and
#: prod, the Cloud Run most at 8 vCPU) and the mesher's peak, MEASURED on the lab VMs (22 Oct, the
#: gmsh driver's own VmHWM): 450 MB with nothing meshed, and 4.65 KB an element at 2.87M elements
#: (13.3 GB) and 5.04 KB at 2.71M (13.5 GB) - the tetrahedra, their curved midside nodes, the quality
#: arrays and the three solver files at once. BYTES_PER_ELEMENT is the worst of those, rounded up;
#: MEMORY_MARGIN covers the parts the lab did not see. With 32 GiB that is about 5.3M elements.
MESH_JOB_MEMORY_GIB = 32.0
MEMORY_BASE_MB = 450.0
BYTES_PER_ELEMENT = 5100.0
MEMORY_MARGIN = 1.25
#: PLAN-fea-13: NO GUESSED TIME LIMIT (Areen, 24 Oct). The mesher runs until it is done, and is
#: stopped only when it has shown NO SIGN OF LIFE for the stall window (contracts/native_time
#: STALL_WINDOW_S: no new output, no new step, no CPU burned - sandbox/liveness), or at the hard
#: ceiling of the machine it runs on.
#: THE CLOUD RUN JOB'S WALL: Cloud Run stops every run of the mesh job at its task timeout (deploy/gcp
#: MESH_TIMEOUT_SECONDS), a platform limit no setting here removes; less JOB_MARGIN_S for the hand-back.
#: A plan planned to pass it runs on a VM from the start, and a pass that meets it still working runs
#: again on a VM (RUN-5, contracts/mesh_machine.for_time / off_the_wall).
MESH_JOB_LIMIT_S = 14_400
JOB_MARGIN_S = 600
#: A VM HAS NO WALL. Its ceiling is only the backstop for a mesher that keeps printing but never
#: finishes; the stall watch is what stops a stuck one. Under the worker task's own 24-hour limit
#: (the run_simulation task's soft_time_limit, 86,400 s), with room to collect the result.
VM_CEILING_S = 20 * 3600
def ceiling_for(run=None, machine: dict | None = None) -> float:
    """PLAN-fea-13's hard ceiling for one pass: the wall of the machine it runs on - the Cloud Run
    job's limit less its margin, or VM_CEILING_S on a VM (RUN-5). NEVER what the attempt or the
    pipeline has left: a pass still making progress is not stopped by a clock (dev-areen 25 Oct: a
    pass cut at "the hard limit of 110 minutes", its retry given 1 minute). The pipeline's deadline
    moves on while the mesher makes progress (application/pipeline_budget.progress_extension), and
    the stall watch stops a stuck one. `run` is kept for the callers' signature and decides nothing."""
    if (machine or {}).get("where") == "gce":
        return float(VM_CEILING_S)
    return float(MESH_JOB_LIMIT_S - JOB_MARGIN_S)


def planned_seconds(plan: dict, rate: float | None = None) -> float | None:
    """The pass's planned time: its elements at the part's slow fill rate (PLAN-fea-13)."""
    amount = float((plan.get("estimate") or {}).get("elements") or 0)
    rate = rate if rate is not None else min(FILL_RATES.values())
    return amount / rate if rate and amount > 0 else None


def write_plan(ws: Path, plan: dict) -> None:
    (ws / P.PLAN_FILE).write_text(json.dumps(plan, indent=1, sort_keys=True))
    # the gmsh driver meshes this plan by the FEA adapter (engines/gmsh/driver.main reads only this marker)
    (ws / P.ADAPTER_FILE).write_text("engines/fea_driver.write_plan\n")
    # the re-runnable record the deliverable has always carried, in the AI spec's own words
    (ws / "gmsh_spec.json").write_text(json.dumps({
        "element_order": int(plan["element"]["order"]),
        "size": {"mode": "absolute", "value": plan["base_size_m"]},
        "optimize": True}, indent=1))


# #
# the attempt
# #

def _cite(job_id: str, entries: list[dict]) -> None:
    from meshpipeline.contracts import decision_record as dr

    for e in entries:
        dr.cite(job_id, stage=str(e.get("stage")), decided=str(e.get("decided")), value=e.get("value"),
                rule=str(e.get("rule")), inputs=e.get("inputs") or {}, alternatives=e.get("alternatives") or (),
                source=str(e.get("source") or dr.SOURCE_RULE), words=str(e.get("words") or ""))


def applies(state) -> bool:
    """Whether this run is FEA's: a structural purpose. What the part is meshed as (a solid, a thin sheet, a mix, a 2D
    model: engineer/mesh_as) is a setting of Opus's plan, and a face the user named with a role is Opus's to place."""
    return str((state or {}).get("purpose") or "").strip() == "structural"


def driver_for(state):
    """engines/gmsh/spec's run driver (EngineSpec.build_driver_for), or None: every FEA run is Opus's
    (engines/fea_engineer)."""
    if not applies(state):
        return None
    from meshpipeline.engines import fea_engineer as FE
    return FE.drive


__all__ = ["rate_on", "WHOLE_RUN_SPEEDUP", "speedup_on", "shell_env", "FEA_USUAL_FILL_RATES", "run_plan", "connection_of", "element_target", "target_plan", "prepare_assembly", "BYTES_PER_ELEMENT", "MESH_JOB_MEMORY_GIB", "limit_facts", "memory_elements", "FILL_RATES", "FLOOR_STEPS", "WORKSPACE_BYTES_PER_ELEMENT", "memory_need", "MESH_JOB_LIMIT_S", "VM_CEILING_S", "ceiling_for", "planned_seconds", "choose_plan",
           "complexity", "element_limit", "fill_rate", "applies", "driver_for", "SOLIDIFY_LIMIT_S", "make_plan", "measure_staged", "write_plan"]
