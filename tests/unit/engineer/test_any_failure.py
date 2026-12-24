# Responsibility: Verify that a failure nobody foresaw, at any step of any mesher, is one stop to Opus: the same record, a script
#   among its ways, and a build that goes on with what the script made (contracts/fix_spot).
# Boundaries: the routes' own code runs - the CAD read, the fluid staged, the case planned, the locked box, gmsh's whole build -
#   with an invented error put into one step at a time. The flow meshers' own programs (OpenFOAM, Netgen, VMTK) are not run:
#   the seam they are called through (hexcore.run_case) answers, and what it is handed after the script is what is checked.
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from tests.unit.engineer.recorded import SAID as FIX_WORDS

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.sandbox import picture_jail

pytestmark = pytest.mark.skipif(not picture_jail.available()[0], reason="no locked box on this machine")
SAID = "an invented failure"
SRC = Path(FX.__file__).parents[2]
#: what every stop has, whatever stopped
SHAPE = {"step", "reason", "kind", "how_much", "faces", "parts", "places", "kept", "tried", "ways"}
MOVE = ("P = np.array(SPOT['at_mm'] or NODES[:1])\ni = np.linalg.norm(NODES - P[0], axis=1).argmin()\n"
        "NODES[i] += 1e-4 * np.ptp(NODES, axis=0).max()\n")
PORTS = [{"name": "inlet", "type": "inlet", "diameter_mm": 10.0, "near_mm": [0, 0, 0]},
         {"name": "outlet", "type": "outlet", "diameter_mm": 10.0, "near_mm": [0, 0, 60]}, {"name": "wall", "type": "wall"}]

#: runs the module it is given with one function of the code broken
BREAK = ("import importlib, os, runpy, sys\n"
         "m, f = os.environ['BREAK_AT'].split(':')\n"
         "def broken(*a, **k):\n    raise RuntimeError('" + SAID + "')\n"
         "setattr(importlib.import_module(m), f, broken)\n"
         "sys.argv = sys.argv[1:]\nrunpy.run_module(sys.argv[0], run_name='__main__', alter_sys=True)\n")


@pytest.fixture(autouse=True)
def _children(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(SRC))


@pytest.fixture(scope="module")
def cads(tmp_path_factory):
    """Two blocks side by side, and a block with a bore through it."""
    import gmsh
    d = tmp_path_factory.mktemp("cad")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        occ.addBox(0, 0, 0, 20, 20, 10)
        occ.addBox(20, 0, 0, 20, 20, 10)
        occ.synchronize()
        gmsh.write(str(d / "two.step"))
        gmsh.clear()
        block, bore = occ.addBox(-10, -10, 0, 20, 20, 60), occ.addCylinder(0, 0, -1, 0, 0, 62, 5)
        occ.cut([(3, block)], [(3, bore)])
        occ.synchronize()
        gmsh.write(str(d / "bored.step"))
    finally:
        gmsh.finalize()
    return d


def _round(route):
    """How the flow meets a part it goes round, as every such plan sets it: with one of these open the build stops for that first."""
    if route.purpose != "cfd" or (route.state or {}).get("flow_topology") != "external":
        return []
    return [{"id": "L1", "op": "flow", "direction": "+x"}, {"id": "L2", "op": "ground", "up": "+z", "on": False},
            {"id": "L3", "op": "domain", "unit": "lengths", "upstream": 2.0, "downstream": 3.0, "sides": 2.0, "top": 2.0}]


class Opus:
    """The session's own build-and-fix steps on a bare session, with what Opus would say given here."""

    def __init__(self, engine, route, run):
        from meshpipeline.engineer.session import EngineerSession
        self.s = s = EngineerSession.__new__(EngineerSession)
        route.scene(run)
        s.dir, s.routes, s.t, s.session_id = run, {engine: route}, {"warnings": []}, "x"
        s.s = {"engine": engine, "builds": {}, "controls": _round(route), "next_control": 100, "purpose": route.purpose}
        s.caps = SimpleNamespace(stall_s=600.0)
        s._checker = lambda: SimpleNamespace(review=lambda c: ([], []))
        self.route = route

    def build(self, bid, stop=None):
        """One build; `stop`: it stops so, in place of what it would have done."""
        from meshpipeline.engineer.routes.base import BuildResult
        s = self.s
        controls = [dict(c) for c in s.s["controls"]]
        if stop is not None:
            FX.unforeseen(s.dir / "builds" / bid, SAID, **stop)
            res = BuildResult(build_id=bid, ok=False, seconds=0.0, engine=s.s["engine"], error=SAID)
        else:
            res = s._made(self.route, bid, controls)
        s._reaches_opus(self.route, bid, res, controls)
        s.s["builds"][bid] = {"ok": res.ok, "controls": controls, "error": res.error}
        return res

    def stop(self, bid):
        got = self.s._stop_told(bid)
        assert got is not None and SHAPE <= set(got), got
        assert "script" in got["ways"] and got["reason"] and got["step"], got
        assert got["the_users_file"].startswith(("CAD: ", "triangles: ")), got          # (whose a fault is)
        return got

    def script(self, code, **more):
        got = _answer(self.s._t_fix_spot({**FIX_WORDS, "how": "script", "code": code, "why": "nothing else reaches it", **more}, None))
        assert got.get("next") == "build", got
        return self.s.s["controls"][-1]


def _answer(got):
    """A tool's answer, waited for as the session waits (a script is run ahead of its build on some routes)."""
    import inspect
    got = asyncio.run(got) if inspect.isawaitable(got) else got
    return got[0] if isinstance(got, tuple) else got          # (the answer, and the pictures that go with it)


def _breaks(monkeypatch, where):
    """The next child program runs with this function broken; the ones after it as they are."""
    from meshpipeline.engineer.routes import base
    real, left = base.run_watched, [where]

    def once(argv, **kw):
        if not left or argv[1] != "-m":
            return real(argv, **kw)
        env = {**(kw.pop("env", None) or os.environ), "BREAK_AT": left.pop()}
        return real([sys.executable, "-c", BREAK, *argv[2:]], env=env, **kw)
    monkeypatch.setattr(base, "run_watched", once)


# ------------------------------------------------------------------------------------------------- FEA on gmsh
@pytest.mark.parametrize("where", [
    "meshpipeline.engineer.gmsh_facts:load", "meshpipeline.engineer.gmsh_sizes:background",
    "meshpipeline.engineer.surface_cross:find", "meshpipeline.engineer.gmsh_prep:generate_volumes"],
    ids=["reading_the_part", "setting_the_sizes", "the_surface", "the_volume"])
def test_fea_solid(cads, tmp_path, monkeypatch, where):
    from meshpipeline.engineer.routes import gmsh_fea
    o = Opus("gmsh", gmsh_fea.GmshFea(str(cads / "two.step"), threads=1), tmp_path)
    o.s.s["controls"] = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 6.0}]
    import importlib
    m, f = where.split(":")
    if not hasattr(importlib.import_module(m), f):
        pytest.fail(f"{where} is no longer a step of the build: name the one that is")
    _breaks(monkeypatch, where)
    assert not o.build("b1").ok
    assert SAID in o.stop("b1")["reason"]
    # the whole part by Opus's own script, in place of the build's meshing
    o.script("gmsh.option.setNumber('Mesh.MeshSizeMax', 6)\ngmsh.model.mesh.generate(3)")
    r = o.build("b2")
    assert r.ok and r.elements > 0 and any("meshed by the script" in str(x.get("note")) for x in r.applied), r


def test_a_script_that_fails_loses_nothing_of_the_stop_it_was_for(cads, tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import gmsh_fea
    o = Opus("gmsh", gmsh_fea.GmshFea(str(cads / "two.step"), threads=1), tmp_path)
    o.s.s["controls"] = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 6.0}]
    assert not o.build("b1", {"faces": ["F2"], "parts": ["P1"], "at_mm": [[1.0, 2.0, 3.0]], "kind": "crossing", "count": 3}).ok
    first = o.stop("b1")
    # the whole part by a script that breaks: the place, the reason and what was kept are still there, and why it broke
    o.script("raise ValueError('mine')")
    assert not o.build("b2").ok
    now = o.stop("b2")
    assert all(now[k] == first[k] for k in ("step", "reason", "kind", "faces", "parts", "places", "ways")), now
    assert "mine" in now["your_last_fix_stopped"] and "mine" in now["tried"][0]["then"]
    assert [c["id"] for c in o.s.s["controls"]] == ["C1"]
    assert "did exactly this" in _answer(o.s._t_fix_spot({**FIX_WORDS, "how": "script", "code": "raise ValueError('mine')", "why": "y"}, None))["refused"]
    o.script("gmsh.option.setNumber('Mesh.MeshSizeMax', 6)\ngmsh.model.mesh.generate(3)")
    assert o.build("b3").ok


# ------------------------------------------------------------------------------------------------- flow
def _route(engine, inside, cads):
    from meshpipeline.engineer.routes import foam_cfd, hexcore, hexcore_internal
    cls = {("bodyfit", False): hexcore.HexCore, ("bodyfit", True): hexcore_internal.HexCoreInternal,
           **{(e, False): c for e, c in foam_cfd.ROUTES.items()}, **{(e, True): c for e, c in foam_cfd.INSIDE_ROUTES.items()}}[
        (engine, inside)]
    state = {"flow_topology": "internal", "intake_patches": PORTS} if inside else {"flow_topology": "external"}
    return cls(str(cads / ("bored.step" if inside else "two.step")), 1.0, state=state)


class Mesher:
    """The seam the flow meshers are called through: it fails as told, then takes what it is handed."""

    def __init__(self, monkeypatch, fails):
        self.fails, self.handed = [fails] if fails else [], []
        from meshpipeline.engineer.routes import hexcore
        monkeypatch.setattr(hexcore, "run_case", self)

    def __call__(self, case, **_kw):
        case = Path(case)
        self.handed.append({f.name: f.read_bytes() for f in case.iterdir() if f.is_file()})
        how = self.fails.pop() if self.fails else {"rc": 1, "log_tail": "(no mesher here)"}
        if how == "raises":
            raise OSError(SAID)
        for name in how.get("leaves") or []:
            (case / name).write_bytes((case / "input.stl").read_bytes() if (case / "input.stl").exists() else b"")
        return {k: v for k, v in how.items() if k != "leaves"}


def _went_on(o, mesher, code=MOVE):
    """The script's own row in the next build, and the mesher was handed it."""
    # (a stop with places takes a change near them alone, unless Opus says how far round them it goes)
    near = {"reach_mm": 2.0 * float(np.ptp(np.load(o.s.dir / "scene" / "scene.npz")["X"], axis=0).max())} if o.stop("b1")["places"] and code is MOVE else {}
    n, c = len(mesher.handed), o.script(code, **near)
    o.build("b2")
    row = [r for r in json.loads((o.s.dir / "builds" / "b2" / "result.json").read_text())["applied"] if r.get("id") == c["id"]]
    assert row and row[0]["done"], (row, o.s.s["builds"]["b2"]["error"])
    assert len(mesher.handed) == n + 1, o.s.s["builds"]["b2"]["error"]
    return row[0]


ROUTES = [("bodyfit", False), ("bodyfit", True), ("snappy", False), ("snappy", True), ("cfmesh", False), ("cfmesh", True)]
IDS = [f"{e}_{'inside' if i else 'outside'}" for e, i in ROUTES]


@pytest.mark.parametrize(("engine", "inside"), ROUTES, ids=IDS)
@pytest.mark.parametrize("fails", ["raises", {"rc": 1, "log_tail": SAID}, {"rc": 1, "log_tail": SAID, "stalled": True}],
                         ids=["the_machine_breaks", "the_mesher_ends", "it_hangs"])
def test_a_flow_mesher_that_fails_in_a_way_nobody_foresaw(cads, tmp_path, monkeypatch, engine, inside, fails):
    mesher = Mesher(monkeypatch, fails)
    o = Opus(engine, _route(engine, inside, cads), tmp_path)
    assert not o.build("b1").ok
    o.stop("b1")
    assert "script" in _went_on(o, mesher)["note"]


@pytest.mark.parametrize(("engine", "inside"), ROUTES, ids=IDS)
def test_the_case_that_could_not_be_planned(cads, tmp_path, monkeypatch, engine, inside):
    mesher = Mesher(monkeypatch, None)
    o = Opus(engine, _route(engine, inside, cads), tmp_path)
    if engine == "bodyfit":
        _breaks(monkeypatch, "meshpipeline.engines.bodyfit.internal:plan_case" if inside else
                "meshpipeline.engines.bodyfit.driver:plan_case")
    else:
        real, left = o.route._configure, [1]
        monkeypatch.setattr(o.route, "_configure", lambda *a: real(*a) if not left else left.pop() and _fail())
    assert not o.build("b1").ok and not mesher.handed
    assert SAID in o.stop("b1")["reason"]
    _went_on(o, mesher)


def _fail():
    raise RuntimeError(SAID)


#: the bore of bored.step as a closed skin: its wall (0) and a lid on each opening, turned so that `R` of it is the bore
FLUID = ("n = 48\nw = np.arange(n) * 2 * np.pi / n\n"
         "ring = lambda z: np.c_[R * np.cos(w), R * np.sin(w), np.full(n, z)]\n"
         "ops = SPOT['openings']\nz = [o['centre_mm'][2] for o in ops]\n"
         "NODES = np.vstack([ring(z[0]), ring(z[1]), [[0, 0, z[0]], [0, 0, z[1]]]])\n"
         "i, j = np.arange(n), (np.arange(n) + 1) % n\n"
         "TRIANGLES = np.vstack([np.c_[i, j, i + n], np.c_[j, j + n, i + n], np.c_[i * 0 + 2 * n, j, i], np.c_[i * 0 + 2 * n + 1, i + n, j + n]])\n"
         "PATCH = np.repeat([0, ops[0]['patch'], ops[1]['patch']], [2 * n, n, n])\n")


@pytest.mark.parametrize("engine", ["bodyfit", "snappy", "cfmesh"])
def test_where_no_fluid_could_be_made_inside_a_part_opus_makes_it(cads, tmp_path, monkeypatch, engine):
    """Nothing was meshed and nothing was kept there, so repair was all Opus had (22 Dec)."""
    from meshpipeline.engines.bodyfit import internal as I

    async def none(ws, state, **_k):
        (Path(ws) / I.STAGING_STOP).write_text(json.dumps({"why": "occ_failed", "words": SAID}))
        return {"ok": False, "why": "occ_failed", "words": SAID}
    monkeypatch.setattr(I, "stage_fluid", none)
    mesher = Mesher(monkeypatch, None)
    o = Opus(engine, _route(engine, True, cads), tmp_path)
    assert not o.build("b1").ok and not mesher.handed
    got = o.stop("b1")
    assert got["kind"] == "no_fluid" and SAID in got["reason"]
    assert {"again", "wrap"} <= set(got["ways"]) and "size" in got["ways_not_now"], "told, with why it cannot run yet"
    # a space wider than the bore is metal: not taken, said so, and the stop still stands
    o.script("R = 9.0\n" + FLUID)
    assert not o.build("b2").ok and not mesher.handed
    now = o.stop("b2")
    assert now["kind"] == "no_fluid" and "metal of the part" in now["your_last_fix_stopped"], now
    c = o.script("R = 5.0\n" + FLUID)
    o.build("b3")
    row = next(r for r in json.loads((tmp_path / "builds" / "b3" / "result.json").read_text())["applied"] if r.get("id") == c["id"])
    assert row["done"] and "the space your script made: 4.6" in row["note"] and "inlet" in row["note"], row
    assert len(mesher.handed) == 1, "and the mesher was handed it"


@pytest.mark.parametrize("kind", ["cubes", "layers", "fill", "join", "cells", "memory", "quiet", "a step made up here"])
@pytest.mark.parametrize("placed", [True, False], ids=["placed", "no_place"])
def test_a_step_of_the_hex_core_after_its_wall(cads, tmp_path, monkeypatch, kind, placed):
    at = [[20.0, 10.0, 10.0]] if placed else []
    mesher = Mesher(monkeypatch, {"rc": 1, "leaves": ["bodyfit_surface.stl"], "bodyfit": {"spot": {
        "kind": kind, "why": SAID, "count": len(at), "at_mm": at, "kept": ["wall"]}}})
    o = Opus("bodyfit", _route("bodyfit", False, cads), tmp_path)
    assert not o.build("b1").ok
    got = o.stop("b1")
    assert got["reason"] == SAID and got["kept"] == ["wall"] and bool(got["places"]) == placed
    row = _went_on(o, mesher, "d = np.ptp(NODES, axis=0).max()\nSIZES = [[*NODES[0], d / 20, d / 80]]")
    assert "1 place" in row["note"]
    assert b"spot_resume" in mesher.handed[-1]["bodyfit_spec.json"] or b"0.0005" in mesher.handed[-1]["bodyfit_spec.json"]


@pytest.mark.parametrize("stage", ["castellated", "snapped", "layered", "a stage made up here"])
def test_a_stage_of_snappy(cads, tmp_path, monkeypatch, stage):
    mesher = Mesher(monkeypatch, {"rc": 1, "log_tail": SAID, "fault_stage": stage, "stages_kept": []})
    o = Opus("snappy", _route("snappy", False, cads), tmp_path)
    assert not o.build("b1").ok
    assert SAID in o.stop("b1")["reason"]
    _went_on(o, mesher)


@pytest.mark.parametrize("engine", ["netgen", "vmtk"])
@pytest.mark.parametrize("step", ["plan", "machine", "mesher"])
def test_the_meshers_of_a_passage(cads, tmp_path, monkeypatch, engine, step):
    from tests.unit.engineer.test_surface_fix import _box

    from meshpipeline.cad.stl_io import write_stl_solids
    from meshpipeline.engineer import surface_fix as SF
    from meshpipeline.engineer.routes import netgen_cfd, vmtk_cfd
    base = tmp_path / "base"
    base.mkdir()
    cls = {"netgen": netgen_cfd.NetgenCfd, "vmtk": vmtk_cfd.VmtkCfd}[engine]
    (base / cls.staged_record).write_text("{}")
    C = _box() * 10.0
    if engine == "netgen":
        write_stl_solids(base / cls.skin, {"wall": [tuple(map(tuple, t)) for t in C * 1e-3]})
    else:
        import pyvista as pv
        P, i = np.unique(C.reshape(-1, 3).round(9), axis=0, return_inverse=True)
        pv.PolyData.from_regular_faces(P * 1e-3, i.reshape(-1, 3)).save(base / cls.skin)
    # (the mesher's own plan needs its real staging, made on a part by its own tests: it answers here, or breaks)
    left = [1] if step == "plan" else []
    monkeypatch.setattr(cls, "plan", lambda self, *a: _fail() if left and left.pop() else "")
    mesher = Mesher(monkeypatch, {"plan": None, "machine": "raises", "mesher": {"rc": 1, "log_tail": SAID}}[step])
    o = Opus(engine, cls(str(cads / "bored.step"), 1.0, base=base, state={"intake_patches": PORTS}), tmp_path / "run")
    assert not o.build("b1").ok
    assert SAID in o.stop("b1")["reason"]
    _went_on(o, mesher)
    skin = tmp_path / "run" / "builds" / "b2" / "case" / cls.skin
    was, now = SF.read(base / cls.skin).P, SF.read(skin).P
    assert (np.linalg.norm(was[None] - now[:, None], axis=2).min(axis=1) > 5e-5 * np.ptp(was, axis=0).max()).sum() == 1


# ------------------------------------------------------------------------------------------------- thin sheets
@pytest.mark.parametrize("stage", ["mid-surface", "the whole mesh"])
def test_a_thin_sheet(cads, tmp_path, monkeypatch, stage):
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.BRepTools import BRepTools

    from meshpipeline.engines import shell_run, shell_spot
    monkeypatch.setattr(shell_spot, "_pictures", lambda *a: ([], ""))
    seen = []

    def opus(spot, tried, pics):
        seen.append(FX.told(spot, shell_spot.step(spot), shell_spot.ways(spot), tried))
        return {"how": "script", "why": "its one wall could not be read: drawn halfway through the metal", "code":
                "x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(-1, -1)\n"
                "gmsh.model.occ.addRectangle(x0, y0, (z0 + z1) / 2, x1 - x0, y1 - y0)\ngmsh.model.occ.synchronize()\n"
                "gmsh.option.setNumber('Mesh.MeshSizeMax', 10)\ngmsh.model.mesh.generate(2)"}
    monkeypatch.setattr(shell_spot, "ANSWER", [opus])
    shell_spot.begin(tmp_path)
    part = tmp_path / "part.brep"
    BRepTools.Write_s(BRepPrimAPI_MakeBox(100.0, 60.0, 2.0).Shape(), str(part))
    record = {"mids": [], "bodies": [{"body": "Part_1", "verdict": "solid", "why": SAID}], "surface_faces": []}
    try:
        if stage == "mid-surface":
            got = shell_run._walls_answer({"stage": "mid-surface", "why": SAID, "faces": [], "cad_faces": [], "parts": [],
                                           "walls": [], "at_mm": [], "mm_per_unit": 1.0}, part, part, record)
        else:
            from meshpipeline.cad import midsurface as ms
            (tmp_path / "midsurface.brep").write_bytes(part.read_bytes())
            (tmp_path / ms.PART_FILE).write_bytes(part.read_bytes())
            got = shell_run._join_for(ValueError(SAID), record, part, tmp_path, 1.0)
    finally:
        shell_spot.begin(None)
    assert SHAPE <= set(seen[0]) and SAID in seen[0]["reason"] and "script" in seen[0]["ways"]
    assert got["mesh"].n_elements > 50 and got["record"]["mids"][0]["thickness_mm"] == pytest.approx(2.0, rel=1e-3)


# ------------------------------------------------------------------------------------------------- every place, the reason, no hint
#: the functions that write a stop, in the steps' own code: what they say and what they record
WRITERS = {
    "engineer/spot.py": ("say", "from_log", "check", "filled", "_beside", "solid", "left_open", "failed", "_touch_only", "look", "_narrow", "_edges_cross", "cut_beside"),
    "engineer/edge_cross.py": ("crossed", "narrowest"),
    "engineer/curve_spot.py": ("__init__", "run", "died"),
    "engineer/split_spot.py": ("run", "_stopped"),
    "engineer/split_hex.py": ("_named", "_where", "_folded"),
    "engineer/filled.py": ("died",),
    "engineer/find_spot.py": ("complete",),
    "engineer/foam_spot.py": ("say", "too_big"),
    "engineer/surface_fix.py": ("faults", "on_surface"),
    "engineer/cfd_wall.py": ("tell", "_suspect_places", "_no_faces"),
    "engineer/routes/hexcore_spot.py": ("say", "_room", "not_run", "words"),
    "engineer/routes/gmsh_fea.py": ("_to_the_spot", "_spot_fixed", "unforeseen"),
    "engineer/routes/hexcore_internal.py": ("no_fluid_stop", "_wall_stop"),
    "engines/shell_spot.py": ("walls_spot", "gaps_spot", "face_spot"),
    "engines/shell_run.py": ("_join_for",),
    "engines/fatal_places.py": ("tell", "places_of", "_read", "unplaced_words"),
    "engines/bodyfit/hexcore_block.py": ("pinch_places",),
    "engines/bodyfit/bodyfit_mesh.py": ("crossing_spots", "place_stop", "_wall_stop"),
    "engines/bodyfit/wall_spot.py": ("open_places", "file_places", "of_faces", "of_curves", "of_points", "_from_record", "spot"),
    "engines/bodyfit/spot_fill.py": ("_stop", "_bad_cells", "name_a_place", "join_places")}
#: words that name the way on, or judge one: which way is right is for Opus
HINT = re.compile(r"(?i)\bright (for|when)|\btry (a|an|the|another|again)\b|look for the|\bor (resurface|mesh the|change|deliver|rework)|"
                  r"another way|\bfill their|ask a finer|works? here\b|script (makes|changes|can)|set_\w+|a larger count_target")


def _written(path: str) -> dict:
    import ast
    tree = ast.parse((SRC / "meshpipeline" / path).read_text(encoding="utf-8"))
    got = {f.name: f for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)}
    assert set(WRITERS[path]) <= set(got), f"{path}: {set(WRITERS[path]) - set(got)} writes a stop no more: name the one that does"
    return {n: got[n] for n in WRITERS[path]}


@pytest.mark.parametrize("path", WRITERS)
def test_no_step_cuts_its_places_or_names_the_answer(path):
    """Read from the source: a list a stop is made from is never cut (a point has 3 numbers, one or two list heads are words'
    grammar), and no sentence of a stop says what to do about it."""
    import ast
    for name, f in _written(path).items():
        own = ast.get_docstring(f, clean=False)
        for x in ast.walk(f):
            if isinstance(x, ast.Slice) and x.lower is None and isinstance(x.upper, ast.Constant) and isinstance(x.upper.value, int):
                text = ast.unparse(x)
                on = next(ast.unparse(s.value) for s in ast.walk(f) if isinstance(s, ast.Subscript) and s.slice is x)
                assert x.upper.value in (1, 3) or (path, on) in CUT, f"{path} {name}: {on}[{text}] is cut off"
            if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value != own:
                assert not HINT.search(x.value), f"{path} {name}: {x.value!r} names the answer"


#: what else is cut there, none of it a place: an error of our own look for one, points along one rim and on one face that say which CAD face it is
CUT = {("engines/bodyfit/bodyfit_mesh.py", "str(exc)"), ("engines/bodyfit/wall_spot.py", "p[::max(1, len(p) // 4)]"), ("engines/bodyfit/wall_spot.py", "_face_points(gmsh, s)")}


def test_every_step_records_all_its_places_and_opus_reads_what_they_come_to(cads, tmp_path):
    """300 bad spots on two blocks, written by each step's own code: all of them in the record, and what is told adds up."""
    from meshpipeline.engineer import cfd_wall, foam_spot, spot
    from meshpipeline.engineer.routes import gmsh_fea, hexcore_spot
    from meshpipeline.engines import shell_spot
    from meshpipeline.engines.bodyfit import wall_spot
    route = gmsh_fea.GmshFea(str(cads / "two.step"), threads=1)
    route.scene(tmp_path)
    f = tmp_path / "scene" / "scene.json"
    scene = json.loads(f.read_text())
    g = np.random.default_rng(0)
    at = np.column_stack([g.uniform(0, 40, 300), g.uniform(0, 20, 300), np.where(np.arange(300) % 2, 10.0, 0.0)]).round(3)
    out = tmp_path / "builds" / "b1"
    (out / "case").mkdir(parents=True)
    (out / "plan.json").write_text(json.dumps({"wall_m": 5e-5}))
    rows = [{"at_mm": p, "faces": ["F1"]} for p in at.tolist()]

    def fea():
        spot.say(out, spot.Stopped(SAID, [1], [1], [], kind="open", count=300, places=rows, every=at), scene)
        return spot.read(out)
    said = {
        spot: fea,
        foam_spot: lambda: foam_spot.say(out, why=SAID, kind="layered", scene=scene, scene_npz=f.with_suffix(".npz"), cell_mm=0.05,
                                         points_mm=at.tolist(), count=300),
        hexcore_spot: lambda: hexcore_spot.say(out, {"kind": "cells", "why": SAID, "count": 300, "at_mm": at.tolist()}, f),
        cfd_wall: lambda: cfd_wall.tell(tmp_path, out, wall_spot.spot("folded", SAID, wall_spot.of_points(at))),
        shell_spot: lambda: shell_spot.gaps_spot([{"wall": "M1", "body": "P1", "edges": 300, "at_mm": at.tolist()}], 1.0)}
    for step, write in said.items():
        raw = write()
        told = FX.told(raw, step.step(raw), step.ways(raw))
        every = raw.get("all_mm") or raw["at_mm"]
        assert len(every) == 300 and np.allclose(np.sort(np.array(every), axis=0), np.sort(at, axis=0), atol=1e-3), step
        held = sum(p.get("how_many", 1) for p in told["places"])
        more = int(re.search(r"with ([\d,]+),", told["the_rest"])[1]) if told.get("the_rest") else 0
        assert held + more == 300 and held >= 150 and told["places_in_all"] == len(raw["places"]) > len(told["places"]), (step, told)
        assert told["reason"] and not HINT.search(told["reason"]) and told["faces"], step
        words = len(json.dumps({k: v for k, v in told.items() if k not in ("ways", "ways_not_now", "earlier_steps")}).split())
        assert words < 600, (step, words)


# ------------------------------------------------------------------------------------------------- nothing about one part
def test_the_one_front_names_no_mesher_no_part_and_no_face():
    """What Opus is told of the tool and of failures is general: no mesher's list in it, no part, no face, no size."""
    from meshpipeline.engineer import prompts
    text = FX.SAYS + json.dumps(FX.PROPERTIES)
    i = prompts.__dict__
    talk = next(v for v in i.values() if isinstance(v, str) and "A BUILD THAT FAILS IS YOURS" in v)
    talk = talk[talk.index("A BUILD THAT FAILS IS YOURS"):talk.index("ENGINES are chosen")]
    for said in (text, talk):
        assert not re.search(r"(?i)snappy|cfmesh|netgen|vmtk|gmsh|hex core", said), said
        assert not re.search(r"\b[FPEW]\d+\b", said), said
