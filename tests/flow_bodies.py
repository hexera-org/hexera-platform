# Responsibility: MADE-UP BODIES A FLUID FLOWS ROUND, lying in their files any way round: a front wing with end plates and a
#   pylon, a car, half a body on its symmetry plane, a building on its ground, a hull. Each is made with the flow along +x and
#   up along +z, then turned so that the flow and up lie along the axes asked for.
# Boundaries: OpenCASCADE solids in mm and the STEP file of one; nothing of any real part. Shared by the unit and browser tiers.
from __future__ import annotations

from pathlib import Path

#: body -> (how it stands: on a ground, in free air), its rough size along the flow, across it and up, in mm
BODIES = {"wing": False, "car": True, "half": False, "building": True, "hull": False}
_AXIS = {"x": 0, "y": 1, "z": 2}


def axis_vector(axis: str) -> tuple[float, float, float]:
    v = [0.0, 0.0, 0.0]
    v[_AXIS[axis[-1]]] = -1.0 if axis[0] == "-" else 1.0
    return v[0], v[1], v[2]


def _box(x0, y0, z0, x1, y1, z1):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt
    return BRepPrimAPI_MakeBox(gp_Pnt(x0, y0, z0), gp_Pnt(x1, y1, z1)).Shape()


def _fuse(a, *rest):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    for b in rest:
        a = BRepAlgoAPI_Fuse(a, b).Shape()
    return a


def _prism(points, along):
    """A closed flat outline ([x, y, z] corners) pushed along a vector."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Pnt, gp_Vec
    wire = BRepBuilderAPI_MakePolygon()
    for p in points:
        wire.Add(gp_Pnt(*map(float, p)))
    wire.Close()
    return BRepPrimAPI_MakePrism(BRepBuilderAPI_MakeFace(wire.Wire()).Face(), gp_Vec(*along)).Shape()


def _aerofoil(x, z, chord, thick, tilt, y0, y1, n=14):
    """An inverted aerofoil from its leading edge (x, z), its tail turned up by `tilt` (rise over run), across y0..y1."""
    import math
    at = [0.5 * (1 - math.cos(math.pi * i / n)) for i in range(n + 1)]

    def half(s):
        return 5 * thick * (0.2969 * math.sqrt(s) - 0.1260 * s - 0.3516 * s * s + 0.2843 * s ** 3 - 0.1036 * s ** 4)
    camber = [-0.06 * 4 * s * (1 - s) for s in at]
    top = [(x + chord * s, z + chord * (c + half(s) + tilt * s)) for s, c in zip(at, camber, strict=True)]
    low = [(x + chord * s, z + chord * (c - half(s) + tilt * s)) for s, c in zip(at, camber, strict=True)]
    return _prism([(px, y0, pz) for px, pz in [*top[:-1], *reversed(low[1:])]], (0.0, y1 - y0, 0.0))


def _cylinder(r, h, at, along):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*at), gp_Dir(*along)), r, h).Shape()


def _loft(rings):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakePolygon
    from OCP.BRepOffsetAPI import BRepOffsetAPI_ThruSections
    from OCP.gp import gp_Pnt
    made = BRepOffsetAPI_ThruSections(True, True)
    for ring in rings:
        wire = BRepBuilderAPI_MakePolygon()
        for p in ring:
            wire.Add(gp_Pnt(*map(float, p)))
        wire.Close()
        made.AddWire(wire.Wire())
    made.Build()
    return made.Shape()


def _made(name: str):
    if name == "wing":          # (129 along the flow, 213 across, 39 high)
        half = 106.5
        return _fuse(_aerofoil(4, 12, 78, 0.13, 0.05, -half + 1, half - 1), _aerofoil(74, 22, 48, 0.11, 0.24, -half + 1, half - 1),
                     _box(0, -half, 0, 129, -half + 3, 39), _box(0, half - 3, 0, 129, half, 39),
                     _box(20, -6, 14, 62, 6, 39))
    if name == "car":           # (420 x 180 x 140, on its wheels)
        body = _prism([(0, -85, 25), (0, -85, 60), (110, -85, 85), (170, -85, 135), (310, -85, 135), (385, -85, 95),
                       (420, -85, 90), (420, -85, 25)], (0, 170, 0))
        wheels = [_cylinder(31, 24, (x, y, 31), (0, 1, 0)) for x in (75, 335) for y in (-90, 66)]
        return _fuse(body, *wheels)
    if name == "half":          # (half a body of 400, cut on y = 0, with its wing)
        import math

        def ring(x, r):
            return [(x, r * math.sin(math.pi * i / 10), -r * math.cos(math.pi * i / 10)) for i in range(11)]
        shell = _loft([ring(x, r) for x, r in ((0, 6), (40, 22), (110, 30), (300, 30), (400, 8))])
        return _fuse(shell, _prism([(150, 10, -3), (230, 10, -3), (215, 170, -3), (190, 170, -3)], (0, 0, 6)))
    if name == "building":      # (a tower on its podium, 300 high)
        return _fuse(_box(-90, -70, 0, 90, 70, 50), _box(-40, -30, 40, 40, 30, 300))
    if name == "hull":          # (600 long, 90 wide, 60 deep, the bow at -x)
        def rib(x, w, keel):
            return [(x, -w, 60), (x, -w * 0.9, 30), (x, 0, keel), (x, w * 0.9, 30), (x, w, 60)]
        return _loft([rib(x, w, k) for x, w, k in ((0, 2, 25), (90, 22, 8), (250, 45, 0), (450, 45, 0), (600, 36, 14))])
    raise KeyError(name)


def turned(shape, flow: str, up: str):
    """The body with its flow along `flow` and its up along `up`."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Trsf
    f, u = axis_vector(flow), axis_vector(up)
    assert abs(sum(a * b for a, b in zip(f, u, strict=True))) < 1e-9, "up lies along the flow"
    s = (u[1] * f[2] - u[2] * f[1], u[2] * f[0] - u[0] * f[2], u[0] * f[1] - u[1] * f[0])     # (up x flow: a true turn, no mirror)
    t = gp_Trsf()
    t.SetValues(f[0], s[0], u[0], 0, f[1], s[1], u[1], 0, f[2], s[2], u[2], 0)
    return BRepBuilderAPI_Transform(shape, t, True).Shape()


def body(name: str, flow: str = "+x", up: str = "+z"):
    return turned(_made(name), flow, up)


def write_step(name: str, path: Path, flow: str = "+x", up: str = "+z") -> Path:
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    w = STEPControl_Writer()
    assert Interface_Static.SetCVal_s("write.step.unit", "MM")
    w.Transfer(body(name, flow, up), STEPControl_AsIs)
    w.Write(str(path))
    return path
