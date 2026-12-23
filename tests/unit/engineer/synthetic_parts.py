# Responsibility: Small synthetic CAD parts for the engineer's tests (no customer CAD): a plate with boxes on top, a wing with a thin trailing edge, two blocks side by side, a bracket with holes, the dev trial's plate with five holes.
# Boundaries: test data only; each maker writes a .brep in mm and returns its path.
# Collaborates with: tests/unit/engineer/*.
from __future__ import annotations

import math
from pathlib import Path


def _write(gmsh, path: Path) -> Path:
    gmsh.model.occ.synchronize()
    gmsh.write(str(path))
    gmsh.finalize()
    return path


def _start(name: str):
    import gmsh

    if not gmsh.isInitialized():
        gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.clear()
    gmsh.model.add(name)
    return gmsh


def plate_with_boxes(folder: Path) -> Path:
    """A 100 x 60 x 6 mm plate with two 10 x 10 x 15 mm boxes standing on it (bonded): the plate is P1."""
    gmsh = _start("plate")
    gmsh.model.occ.addBox(0, 0, 0, 100, 60, 6)
    gmsh.model.occ.addBox(20, 20, 6, 10, 10, 15)
    gmsh.model.occ.addBox(70, 30, 6, 10, 10, 15)
    return _write(gmsh, folder / "plate_with_boxes.brep")


def two_blocks(folder: Path) -> Path:
    """Two separate 20 mm blocks, one on the left (x 0-20) and one on the right (x 40-60)."""
    gmsh = _start("blocks")
    gmsh.model.occ.addBox(0, 0, 0, 20, 20, 20)
    gmsh.model.occ.addBox(40, 0, 0, 20, 20, 20)
    return _write(gmsh, folder / "two_blocks.brep")


def plate_with_a_crack(folder: Path, side: float = 20.0, deep: float = 4.0, thick: float = 2.0) -> Path:
    """A square plate, one solid, with a crack of no width going in from the middle of one side: F9 and F10, its two walls,
    lie on each other and share the edge at its end. (Face by face in the CAD kernel: no cut makes such a part.)"""
    import numpy as np
    from OCP.BRep import BRep_Builder
    from OCP.BRepBuilderAPI import (
        BRepBuilderAPI_MakeEdge,
        BRepBuilderAPI_MakeFace,
        BRepBuilderAPI_MakeSolid,
        BRepBuilderAPI_MakeVertex,
    )
    from OCP.BRepTools import BRepTools
    from OCP.gp import gp_Dir, gp_Pln, gp_Pnt
    from OCP.TopoDS import TopoDS_Shell, TopoDS_Wire

    mid = side / 2
    round_it = [(0, 0), (mid, 0), (side, 0), (side, side), (mid, side), (mid, side - deep), (mid, side), (0, side)]
    points = [(*p, z) for z in (0.0, thick) for p in round_it]
    top = [[8, 9, 13, 14, 15], [9, 10, 11, 12, 13]]
    loops = [*top, *([i - 8 for i in reversed(f)] for f in top), *([i, (i + 1) % 8, (i + 1) % 8 + 8, i + 8] for i in range(8))]
    made, shell, edges = BRep_Builder(), TopoDS_Shell(), {}
    corners = [BRepBuilderAPI_MakeVertex(gp_Pnt(*p)).Vertex() for p in points]
    made.MakeShell(shell)
    for loop in loops:
        wire = TopoDS_Wire()
        made.MakeWire(wire)
        for i, j in zip(loop, loop[1:] + loop[:1], strict=True):
            if (j, i) in edges:
                made.Add(wire, edges[j, i].Reversed())
            else:
                edges[i, j] = BRepBuilderAPI_MakeEdge(corners[i], corners[j]).Edge()
                made.Add(wire, edges[i, j])
        wire.Closed(True)
        at = np.array([points[i] for i in loop], float)
        out = np.cross(at, np.roll(at, -1, axis=0)).sum(axis=0)
        made.Add(shell, BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(*at[0]), gp_Dir(*out)), wire, True).Face())
    shell.Closed(True)
    path = folder / "crack.brep"
    BRepTools.Write_s(BRepBuilderAPI_MakeSolid(shell).Solid(), str(path))
    return path


def block_with_a_ring_slot(folder: Path, wide: float) -> Path:
    """A 30 x 30 x 8 mm block with a ring slot of radius 10 mm, 4 mm deep and `wide` mm wide, open at the top."""
    gmsh = _start("slot")
    occ = gmsh.model.occ
    ring, _ = occ.cut([(3, occ.addCylinder(0, 0, 4, 0, 0, 6, 10 + wide))], [(3, occ.addCylinder(0, 0, 4, 0, 0, 6, 10))])
    occ.cut([(3, occ.addBox(-15, -15, 0, 30, 30, 8))], ring)
    return _write(gmsh, folder / "slot.brep")


def bracket_with_holes(folder: Path) -> Path:
    """A 80 x 40 x 10 mm block with two 8 mm holes through it and a 20 mm boss."""
    gmsh = _start("bracket")
    b = gmsh.model.occ.addBox(0, 0, 0, 80, 40, 10)
    h1 = gmsh.model.occ.addCylinder(15, 20, -1, 0, 0, 12, 4)
    h2 = gmsh.model.occ.addCylinder(65, 20, -1, 0, 0, 12, 4)
    gmsh.model.occ.cut([(3, b)], [(3, h1), (3, h2)])
    return _write(gmsh, folder / "bracket.brep")


#: the plate of the 14 Dec dev trial: 60 x 4 x 60 mm (x, y, z) with five 5.5 mm holes through its 4 mm thickness
PLATE_HOLES_XZ = ((15.0, 15.0), (45.0, 15.0), (30.0, 30.0), (15.0, 45.0), (45.0, 45.0))


def plate_with_holes(folder: Path) -> Path:
    """A 60 x 4 x 60 mm plate (thin along y) with five 5.5 mm holes through it (PLATE_HOLES_XZ)."""
    gmsh = _start("plate_holes")
    b = gmsh.model.occ.addBox(0, 0, 0, 60, 4, 60)
    holes = [(3, gmsh.model.occ.addCylinder(x, -1, z, 0, 6, 0, 2.75)) for x, z in PLATE_HOLES_XZ]
    gmsh.model.occ.cut([(3, b)], holes)
    return _write(gmsh, folder / "plate_holes.brep")


def wing(folder: Path, chord: float = 100.0, span: float = 200.0, te_mm: float = 0.6) -> Path:
    """A straight wing: a 12 % thick symmetric section with a blunt trailing edge te_mm thick, extruded along y."""
    gmsh = _start("wing")
    n = 40
    t = 0.12
    upper, lower = [], []
    for i in range(n + 1):
        x = 0.5 * (1 - math.cos(math.pi * i / n))
        yt = 5 * t * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x ** 2 + 0.2843 * x ** 3 - 0.1036 * x ** 4)
        yt = max(yt, te_mm / 2 / chord * x)       # keep the blunt trailing edge at te_mm
        upper.append((x * chord, yt * chord))
        lower.append((x * chord, -yt * chord))
    up = [gmsh.model.occ.addPoint(x, 0, z) for x, z in upper]
    lo = [up[0]] + [gmsh.model.occ.addPoint(x, 0, z) for x, z in lower[1:]]
    s_up = gmsh.model.occ.addBSpline(up)
    s_lo = gmsh.model.occ.addBSpline(lo)
    te = gmsh.model.occ.addLine(up[-1], lo[-1])
    loop = gmsh.model.occ.addCurveLoop([s_up, te, -s_lo])
    face = gmsh.model.occ.addPlaneSurface([loop])
    gmsh.model.occ.extrude([(2, face)], 0, span, 0)
    return _write(gmsh, folder / "wing.brep")
