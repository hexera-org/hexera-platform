# Responsibility: Verify SHMESH-71's watchdog on gmsh's 2D mesh: a face gmsh holds too long stops the mesh there, named with
# its place and gmsh's words, and nothing is tried in Opus's place - and with nothing tripped the mesh is the same as
# with no watchdog at all.
# Boundaries: the real surface run and shell mesher on a small beaded sheet built here (a few seconds a mesh); gmsh's
# slowness is stood for by a zero time limit (every face "too long"), a stop on a face by the adapter's own _Periodic.
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("OCP.BRepPrimAPI")
gmsh = pytest.importorskip("gmsh")

from tests.unit.engines.test_surface_requirements import asked  # noqa: E402

from meshpipeline.engines import shell_writers, surface_run  # noqa: E402
from meshpipeline.engines.gmsh import shell_adapter as SA  # noqa: E402


def _beaded_sheet(path: Path, r: float = 1.0) -> Path:
    """A 120 x 80 sheet with one drafted bead 80 x 12 x 4 mm, its sharp edges rounded r, written as a surface STEP."""
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        box = occ.addBox(-60, -40, -10, 120, 80, 10)
        h, w, ln, below = 4.0, 12.0, 80.0, 2.0
        d = (h + below) / math.tan(math.radians(60))
        r1, r0, a = w / 2, w / 2 + d, ln / 2 - w / 2

        def loop(pts):
            tg = [occ.addPoint(*p) for p in pts]
            return occ.addPlaneSurface([occ.addCurveLoop([occ.addLine(tg[i], tg[(i + 1) % 4]) for i in range(4)])])

        s = loop([(-a, -r0, -below), (-a, r0, -below), (-a, r1, h), (-a, -r1, h)])
        bead = [t for t in occ.extrude([(2, s)], 2 * a, 0, 0) if t[0] == 3]
        for sx in (-1, 1):
            hs = loop([(sx * a, 0, -below), (sx * a, r0, -below), (sx * a, r1, h), (sx * a, 0, h)])
            rv = [t for t in occ.revolve([(2, hs)], sx * a, 0, 0, 0, 0, 1, math.pi if sx < 0 else -math.pi)
                  if t[0] == 3]
            bead = [t for t in occ.fuse(bead, rv)[0] if t[0] == 3]
        vol = [t for t in occ.fuse([(3, box)], bead)[0] if t[0] == 3]
        occ.synchronize()
        sharp = []
        for _d, f in gmsh.model.getBoundary(vol, oriented=False):
            for _d1, c in gmsh.model.getBoundary([(2, abs(f))], oriented=False):
                b = gmsh.model.getBoundingBox(1, abs(c))
                if not (abs(b[0]) < 59 and abs(b[3]) < 59 and abs(b[1]) < 39 and abs(b[4]) < 39 and b[2] > -1):
                    continue
                up = list(gmsh.model.getAdjacencies(1, abs(c))[0])
                lo, hi = gmsh.model.getParametrizationBounds(1, abs(c))
                x = gmsh.model.getValue(1, abs(c), [0.5 * (lo[0] + hi[0])])
                ns = []
                for f2 in up:
                    _p, uv = gmsh.model.getClosestPoint(2, f2, x)
                    n = np.array(gmsh.model.getNormal(f2, uv))
                    ns.append(n / np.linalg.norm(n))
                if len(ns) == 2 and abs(float(ns[0] @ ns[1])) < math.cos(math.radians(8)):
                    sharp.append(abs(c))
        vol = [t for t in occ.fillet([v[1] for v in vol], sorted(set(sharp)), [r]) if t[0] == 3]
        occ.synchronize()
        drop = []
        for _d, f in gmsh.model.getBoundary(vol, oriented=False):
            b = gmsh.model.getBoundingBox(2, abs(f))
            if ((abs(b[0] - b[3]) < 1e-6 and abs(abs(b[0]) - 60) < 1e-6)
                    or (abs(b[1] - b[4]) < 1e-6 and abs(abs(b[1]) - 40) < 1e-6) or abs(b[5] + 10) < 1e-6):
                drop.append(abs(f))
        occ.remove(vol)
        occ.remove([(2, f) for f in drop], recursive=True)
        occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return path


@pytest.fixture(scope="module")
def sheet(tmp_path_factory) -> Path:
    return _beaded_sheet(tmp_path_factory.mktemp("watch") / "bead.step")


def _run(ws: Path, step: Path) -> tuple[dict, dict]:
    ws.mkdir(parents=True, exist_ok=True)
    rec = surface_run.run(ws, step, mm_per_unit=1.0, thickness_mm=1.0, said_shell=True, source="bead.step",
                          requirements=asked(4.0))
    return rec, json.loads((ws / "shell_quality.json").read_text())


def _area(ws: Path) -> float:
    """The area the delivered mesh covers, mm2, read back from its deck."""
    rb = shell_writers.read_bdf(ws / "shell.bdf")
    cells = [np.array([rb.nodes[n] for n in ns[:4]], float) for ns in rb.elements.values()]
    # (the deck is in metres)
    return 1e6 * sum(0.5 * float(np.linalg.norm(np.cross(p[k] - p[0], p[k + 1] - p[0]))) for p in cells
                     for k in range(1, len(p) - 1))


def test_a_face_gmsh_holds_stops_the_mesh_there_and_is_named(tmp_path, sheet, monkeypatch):
    # (Opus cannot be asked from this process: nothing is tried in its place, the mesh ends and says where)
    monkeypatch.setattr(SA, "FACE_WATCH_S", 0.0)       # every face "held too long": the first one meshed stops it
    monkeypatch.setattr(SA, "FACE_WATCH_POLL", 0.02)
    children: list = []
    real = SA._mesh_shell_child
    monkeypatch.setattr(SA, "_mesh_shell_child", lambda *a, **k: children.append(1) or real(*a, **k))
    ws = tmp_path / "w"
    ws.mkdir()
    rec = surface_run.run(ws, sheet, mm_per_unit=1.0, thickness_mm=1.0, said_shell=True, source="bead.step",
                          requirements=asked(4.0))
    assert not rec["made"] and len(children) == 1
    assert "stopped on one face" in rec["why"] and "could not get past this face" in rec["why"]
    assert re.search(r"mm2, near -?[\d.e+-]+, -?[\d.e+-]+, -?[\d.e+-]+ mm", rec["why"]), rec["why"]


def test_with_nothing_tripped_the_watched_mesh_is_the_mesh_without_a_watchdog(tmp_path, sheet, monkeypatch):
    rec_on, applied_on = _run(tmp_path / "on", sheet)
    monkeypatch.setattr(SA, "FACE_WATCH", False)
    rec_off, applied_off = _run(tmp_path / "off", sheet)
    assert not applied_on["quality"].get("face_watch")
    if ((applied_on["quality"].get("structure") or {}).get("clean_free") or {}).get("switches", {}).get("whole"):
        # SHMESH-116: the whole route's quad mesher (cavity remeshing on) is not the same mesh twice - repeatability
        # is not a rule for it: both meshes valid, inside Nastran's limits, about as many elements
        for rec, applied in ((rec_on, applied_on), (rec_off, applied_off)):
            assert rec["made"] and applied["quality"]["valid"] and applied["quality"]["within_nastran"]
        assert abs(rec_on["elements"] - rec_off["elements"]) <= 0.1 * rec_off["elements"]
        return
    assert (tmp_path / "on" / "shell.bdf").read_bytes() == (tmp_path / "off" / "shell.bdf").read_bytes()
