# Responsibility: Three real parts a fluid flows through, made here as CAD and read by the part check's own code, for the
#   browser tier: a pipe, a manifold with four outlets and a valve body (a chamber, two ports at right angles, a drain).
# Boundaries: OpenCASCADE solids written to STEP and the worker's reading (geometry_check._scout_exact, _proposal,
#   skin_payload); no page, no store.
from __future__ import annotations

import json
import tempfile
from functools import cache
from pathlib import Path
from types import SimpleNamespace

_REF = SimpleNamespace(owner_id="o", source_id="s", suffix_hint=".step", original_filename="part.step")


def _solids(name: str):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    def cyl(r, h, p, d):
        return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*p), gp_Dir(*d)), r, h).Shape()

    def fuse(a, *bs):
        for b in bs:
            a = BRepAlgoAPI_Fuse(a, b).Shape()
        return a
    x, z = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)
    if name == "pipe":
        return BRepAlgoAPI_Cut(cyl(25, 200, (0, 0, 0), x), cyl(20, 220, (-10, 0, 0), x)).Shape()
    if name == "manifold":
        at = (50, 110, 170, 230)
        outer = fuse(cyl(25, 260, (0, 0, 0), x), *(cyl(12, 70, (a, 0, 0), z) for a in at))
        # the header's far end is closed: its bore stops 8 mm short of it
        inner = fuse(cyl(20, 262, (-10, 0, 0), x), *(cyl(8, 80, (a, 0, 0), z) for a in at))
        return BRepAlgoAPI_Cut(outer, inner).Shape()
    if name == "valve":
        body = BRepPrimAPI_MakeBox(gp_Pnt(-40, -40, -40), 80, 80, 80).Shape()
        inner = fuse(BRepPrimAPI_MakeSphere(gp_Pnt(0, 0, 0), 26).Shape(), cyl(15, 60, (-60, 0, 0), x),
                     cyl(12, 60, (0, 0, 0), z), cyl(5, 60, (0, 0, 0), (0.0, 1.0, 0.0)))
        return BRepAlgoAPI_Cut(body, inner).Shape()
    raise KeyError(name)


def write_step(name: str, path: Path) -> Path:
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    w = STEPControl_Writer()
    assert Interface_Static.SetCVal_s("write.step.unit", "MM")
    w.Transfer(_solids(name), STEPControl_AsIs)
    w.Write(str(path))
    return path


@cache
def read(name: str) -> tuple[str, str]:
    """(the check's facts, the skin as the page draws it), both as JSON text."""
    from meshpipeline.application import geometry_check as GC
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        facts, skin = GC._scout_exact(write_step(name, work / "part.step"), work, None, _REF)
        return json.dumps(GC.jsonable(facts)), json.dumps(GC.skin_payload(skin))
