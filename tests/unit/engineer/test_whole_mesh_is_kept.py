# Responsibility: Verify that a whole mesh which only misses checks a solver runs with is a finished build on every route: measured,
#   ready for "Use this mesh", with its stop told beside it (contracts/fix_spot.STANDS) and fixes made from there; and that a mesh
#   with broken cells is none.
# Boundaries: each route's own code runs up to the program that meshes and from the program that measures, which answer here
#   (hexcore.run_case, routes/base.run_child). What the hex core's own run records is tested in engines/test_hexcore_one_way.
from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path

import numpy as np
import pytest
from tests.unit.engineer.test_any_failure import (  # noqa: F401
    IDS,
    MOVE,
    PORTS,
    ROUTES,
    Mesher,
    Opus,
    _children,
    _route,
    _went_on,
    cads,
)
from tests.unit.engineer.test_surface_fix import _box

from meshpipeline.cad.stl_io import write_stl_binary, write_stl_solids
from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import ready_mesh as RM
from meshpipeline.engines import cfd_engineer as CE
from meshpipeline.sandbox import picture_jail

pytestmark = pytest.mark.skipif(not picture_jail.available()[0], reason="no locked box on this machine")
SKEW = "Max skewness = 4.6, 10 highly skew faces detected which may impair the quality of the results"
#: a line of checkMesh's nobody has listed, and one about shape alone that is not its skewness
UNKNOWN = "Cells with something new about them found, number of cells: 10"
FLAT = "Cells with small determinant (< 0.001) found, number of cells: 10"
BROKEN = "Zero or negative cell volume detected. Minimum negative volume: -1e-12, Number of negative volume cells: 10"
AT_MM = [[20.0 - 0.01 * k, 10.0, 10.0] for k in range(10)]


class Meshed(Mesher):
    """The mesher, which comes through and leaves a mesh with ten faces past checkMesh's skewness, or with ten broken cells."""

    def __init__(self, monkeypatch, whole: bool, polymesh: str = "constant/polyMesh", line: str | None = None):
        super().__init__(monkeypatch, None)
        self.line = line            # (it fails on this line alone, in a record from before the line was known; "": it holds no line)
        self.whole, self.polymesh, self.checked = whole, polymesh, True       # (checked: the mesher runs checkMesh itself)
        from meshpipeline.engineer.routes import base, hexcore

        def measured(_module, args, **_kw):
            job = json.loads(Path(args[1]).read_text())
            out = Path(job["out"])
            res = json.loads((out / "result.json").read_text()) if (out / "result.json").is_file() else {}
            facts = out / "mesh_facts.json"
            q = self.found
            facts.write_text(json.dumps({"quality": {"mesh_ok": False, "inverted": len(q["fatal"]), "max_skewness": q["max_skewness"],
                                                     "checkmesh_failed": [r["said"] for r in q["failed"]]}}))
            np.savez(out / "mesh_facts.npz", C=np.array(AT_MM), H=np.full(10, 0.25))
            res.update(ok=True, elements=1000, mesh_path=str(out / "case" / polymesh), facts_path=str(facts))
            if (json.loads((out / "native.json").read_text()).get("bodyfit") or {}).get("spot"):
                hexcore._stop_beside(out, Path(job["scene"]), res.setdefault("notes", []))
            (out / "result.json").write_text(json.dumps(res))
            return 0, 0.1, ""
        monkeypatch.setattr(base, "run_child", measured)

    def __call__(self, case, **kw):
        super().__call__(case, **kw)
        case, said = Path(case), SKEW if self.whole else BROKEN
        pm = case / self.polymesh
        pm.mkdir(parents=True, exist_ok=True)
        for name in ("points", "faces", "owner", "neighbour", "boundary"):
            (pm / name).write_text("0\n(\n)\n")
        write_stl_binary(case / "bodyfit_surface.stl", _box() * 1e-2)      # (its wall, for a script)
        at = [[v * 1e-3 for v in p] for p in AT_MM]
        fatal = [] if self.whole else ["negative-volume cells"]
        self.found = {
            "mesh_ok": False, "cells": 1000, "fatal": fatal, "failed_checks": 1, "max_skewness": 4.6, "skew_faces": 10 if self.whole else 0,
            "failed": [{"said": said, "invalid": not self.whole, "count": 10, "points": at}],
            **({"skew_points": at} if self.whole else {"fatal_points": at, "fatal_count": 10})}
        if self.line is not None:
            self.found = {"mesh_ok": False, "cells": 1000, "fatal": [], "failed_checks": 1, "max_skewness": 2.0, "skew_faces": 0,
                          "failed": [{"said": self.line, "invalid": False, "count": 10, "points": at}] if self.line else []}
            said = self.line or "a check that has no name"
        if self.checked:
            (case / "mesh_quality.json").write_text(json.dumps(self.found))
        if kw.get("engine", "bodyfit") != "bodyfit":
            return {"rc": 0, "fault_stage": "layered", "stages_kept": []}
        return {"rc": 0, "fault_stage": "layered", "stages_kept": [], "bodyfit": {"spot": {
            "kind": "cells", "why": f"every cell of the mesh is whole, and it misses 1 of OpenFOAM's checks: {SKEW}" if self.whole else said,
            "count": 10, "at_mm": AT_MM, "kept": ["wall", "cubes"], **({FX.STANDS: True} if self.whole else {})}}}


def _pressed(o, r) -> list[str]:
    """The builds "Use this mesh" may take, as the run lists them for the page."""
    facts = json.loads(Path(r.facts_path).read_text()) if r.facts_path else {}
    rec = {**r.to_dict(), "final_check": CE.final_check({}, facts)}
    return RM.ready_ids({"builds": {"b1": rec}}, {"builds": ["b1"]})


def _kept_with_its_stop(o, r, mesher, code=MOVE):
    out = o.s.dir / "builds" / "b1"
    assert not r.error, r.error
    assert r.ok and _pressed(o, r) == ["b1"]
    got = o.stop("b1")
    assert got["how_much"] == 10 and got["places"] and "skew" in got["reason"], got
    assert got[FX.STANDS] == FX.STANDS_SAID and "as_is" not in got["ways"], got
    # a second session that reads the same ended build is told the same
    before = (out / FX.FILE).read_text()
    o.s._reaches_opus(o.route, "b1", r, o.s.s["builds"]["b1"]["controls"])
    assert r.ok and (out / FX.FILE).read_text() == before and o.stop("b1") == got
    _went_on(o, mesher, code)            # (and Opus mends it from there)


@pytest.mark.parametrize(("engine", "inside"), ROUTES, ids=IDS)
def test_ten_faces_over_the_line_do_not_take_the_mesh_away(cads, tmp_path, monkeypatch, engine, inside):  # noqa: F811
    o, mesher = Opus(engine, _route(engine, inside, cads), tmp_path), Meshed(monkeypatch, whole=True)
    _kept_with_its_stop(o, o.build("b1"), mesher, "d = np.ptp(NODES, axis=0).max()\nSIZES = [[*NODES[0], d / 20, d / 80]]"
                        if engine == "bodyfit" else MOVE)


@pytest.mark.parametrize(("engine", "inside"), ROUTES, ids=IDS)
def test_a_mesh_with_broken_cells_is_no_finished_build(cads, tmp_path, monkeypatch, engine, inside):  # noqa: F811
    o = Opus(engine, _route(engine, inside, cads), tmp_path)
    Meshed(monkeypatch, whole=False)
    r = o.build("b1")
    got = o.stop("b1")
    assert not r.ok and _pressed(o, r) == [] and FX.STANDS not in got and "as_is" not in got["ways"], got


@pytest.mark.parametrize("line", [UNKNOWN, ""], ids=["a line nobody listed", "no line"])
@pytest.mark.parametrize(("engine", "inside"), ROUTES, ids=IDS)
def test_a_check_nobody_knows_to_be_harmless_holds_the_mesh_back(cads, tmp_path, monkeypatch, engine, inside, line):  # noqa: F811
    """No finished build, nothing for "Use this mesh" to take, and checkMesh's own words to Opus and to the user."""
    o = Opus(engine, _route(engine, inside, cads), tmp_path)
    Meshed(monkeypatch, whole=False, line=line)
    r = o.build("b1")
    got = o.stop("b1")
    assert not r.ok and _pressed(o, r) == [] and FX.STANDS not in got and "as_is" not in got["ways"], got
    assert (line or "no name") in got["reason"], got["reason"]
    facts = json.loads((o.s.dir / "builds" / "b1" / "mesh_facts.json").read_text()) if (o.s.dir / "builds" / "b1" / "mesh_facts.json").is_file() else None
    if facts is not None:
        (row,) = [m for m in CE.final_check({}, facts) if not m.get(RM.SAID_ONLY)]
        assert not line or line in row["words"], row


def test_snappys_other_checks_about_shape_are_told_beside_its_finished_mesh(cads, tmp_path, monkeypatch):  # noqa: F811
    o, _mesher = Opus("snappy", _route("snappy", False, cads), tmp_path), Meshed(monkeypatch, whole=True, line=FLAT)
    r = o.build("b1")
    got = o.stop("b1")
    assert r.ok and _pressed(o, r) == ["b1"] and got[FX.STANDS] == FX.STANDS_SAID and FLAT in got["reason"] and got["how_much"] == 10 and got["places"]


def test_a_stopped_build_taken_up_again_is_never_told_as_a_finished_mesh(cads, tmp_path, monkeypatch):  # noqa: F811
    """In a run from before a whole mesh was a finished build, the stopped one has that mark too."""
    o = Opus("bodyfit", _route("bodyfit", False, cads), tmp_path)
    Meshed(monkeypatch, whole=False, line=UNKNOWN)
    assert not o.build("b1").ok
    out = o.s.dir / "builds" / "b1"
    FX.write(out, {**(FX.read(out) or {}), FX.STANDS: True})
    assert FX.STANDS not in o.stop("b1") and o.s._has_a_stop("b1", False)


@pytest.mark.parametrize("engine", ["netgen", "vmtk"])
def test_the_same_of_the_meshers_of_a_passage(cads, tmp_path, monkeypatch, engine):  # noqa: F811
    """(VMTK judges its mesh by its own check, once it is measured: what that finds and a solver runs with stops nothing.)"""
    from meshpipeline.engineer.routes import netgen_cfd, vmtk_cfd
    base, cls = tmp_path / "base", {"netgen": netgen_cfd.NetgenCfd, "vmtk": vmtk_cfd.VmtkCfd}[engine]
    base.mkdir()
    (base / cls.staged_record).write_text("{}")
    C = _box() * 10.0
    if engine == "netgen":
        write_stl_solids(base / cls.skin, {"wall": [tuple(map(tuple, t)) for t in C * 1e-3]})
    else:
        import pyvista as pv
        P, i = np.unique(C.reshape(-1, 3).round(9), axis=0, return_inverse=True)
        pv.PolyData.from_regular_faces(P * 1e-3, i.reshape(-1, 3)).save(base / cls.skin)
    monkeypatch.setattr(cls, "plan", lambda self, *a: "")
    mesher = Meshed(monkeypatch, whole=True, polymesh=f"{vmtk_cfd.OPENFOAM_CASE}/constant/polyMesh" if engine == "vmtk" else "constant/polyMesh")
    mesher.checked = engine != "vmtk"
    o = Opus(engine, cls(str(cads / "bored.step"), 1.0, base=base, state={"intake_patches": PORTS}), tmp_path / "run")
    r = o.build("b1")
    if engine == "vmtk":
        assert r.ok and _pressed(o, r) == ["b1"] and FX.read(o.s.dir / "builds" / "b1") is None, r.error
    else:
        _kept_with_its_stop(o, r, mesher)


def _turn(tmp_path, monkeypatch, *then):
    """One whole turn whose first build comes back made, with its stop beside it; `then`: what Opus says after it. (what came out,
    the builds that were made, what the build told Opus)."""
    pytest.importorskip("gmsh")
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer import test_take_ready as TR
    from tests.unit.engineer.recorded import Recorded, checker_passes, reply, result, session

    from meshpipeline.contracts import build_stop as BS
    from meshpipeline.contracts import object_storage as OS
    held, seen = TR.Store(), {"built": []}
    monkeypatch.setattr(OS, "get_object_store", lambda: held)

    def told(messages):
        seen["answer"] = result(messages, "build")
        return then[0](messages) if callable(then[0]) else then[0]
    s = session(tmp_path, SP.two_blocks(tmp_path), Recorded([reply(*TR.FIRST), told, *then[1:]], when_empty=TR.REPORT), checker_passes())
    s.job_id, s.take = TR.JOB, BS.Reader(lambda: RM.taken(TR.JOB), every_s=0.0, forget=lambda: RM.take_back(TR.JOB))
    route = s._route()
    real = route.build

    def build(run_dir, bid, controls, **kw):
        seen["built"].append(bid)
        r = real(run_dir, bid, controls, **kw)
        FX.write(run_dir / "builds" / bid, {"why": SKEW, "kind": "finished", "count": 10, "at_mm": AT_MM[:1], "places": [{"at_mm": AT_MM[0]}],
                                            FX.STANDS: True})
        return r
    route.build = build
    out = asyncio.run(s.turn("blocks about 6 mm"))
    answer = seen["answer"]
    assert answer["ok"] and answer["failed_at"]["reason"] == SKEW and answer["failed_at"][FX.STANDS] == FX.STANDS_SAID, answer
    return out, seen["built"]


def test_use_this_mesh_hands_over_a_mesh_with_a_stop_beside_it(tmp_path, monkeypatch):
    """Opus goes on, the user presses, and that mesh is theirs."""
    from tests.unit.engineer import test_take_ready as TR
    from tests.unit.engineer.recorded import decide, reply

    from meshpipeline.application import take_mesh as TM
    said: dict = {}

    def goes_on(_messages):
        th = threading.Thread(target=lambda: said.update(asyncio.run(TM.take(TM.Run(TR.JOB, "sid"), "b1"))))
        th.start()
        th.join()
        return reply(("look_views", {"show": ["iso"]}), decide("rebuild", "the ten faces"))
    out, _built = _turn(tmp_path, monkeypatch, goes_on, reply(("look_views", {"show": ["iso"]}), decide()))
    assert said["build"] == "b1" == out.delivered and out.mesh_path


def test_opuss_word_to_keep_it_hands_it_over_with_nothing_made_again(tmp_path, monkeypatch):
    """The mesh is finished already: to keep it as it is, Opus delivers it, and no step of it runs a second time."""
    from tests.unit.engineer.recorded import decide, reply
    out, built = _turn(tmp_path, monkeypatch, reply(("look_views", {"show": ["iso"]}), decide()))
    assert built == ["b1"] and out.delivered == "b1" and out.mesh_path


def test_only_what_makes_a_mesh_invalid_holds_it_back():
    """The product's check has one list of that with the meshers (engines/checkmesh_validity)."""
    from meshpipeline.engineer.ready_mesh import SAID_ONLY

    def held(*lines):
        return [m for m in CE.final_check({}, {"quality": {"mesh_ok": False, "inverted": 0, "max_skewness": 2.0, "checkmesh_failed": list(lines)}})
                if not m.get(SAID_ONLY)]
    assert not held(SKEW) and not held("Concave cells (using face planes) found, number of cells: 10") and held(BROKEN) and held(SKEW, BROKEN)
    assert held(UNKNOWN) and held(SKEW, UNKNOWN) and UNKNOWN in held(SKEW, UNKNOWN)[0]["words"] and "skew" not in held(SKEW, UNKNOWN)[0]["words"]


def test_no_failed_line_of_a_log_is_left_out_of_the_facts(tmp_path):
    from meshpipeline.engineer.routes.hexcore import _checkmesh_failed
    (tmp_path / "log").write_text("".join(f" ***Problem with boundary patch {k} of type wall\n" for k in range(12)) + f" ***{UNKNOWN}\n")
    assert _checkmesh_failed(tmp_path / "log")["checkmesh_failed"][-1] == UNKNOWN and len(_checkmesh_failed(tmp_path / "log")["checkmesh_failed"]) == 13
    # (snappyHexMesh leaves no log: its record holds the lines)
    assert _checkmesh_failed(tmp_path / "none", {"failed": [{"said": UNKNOWN}]}) == {"checkmesh_failed": [UNKNOWN]} and _checkmesh_failed(tmp_path / "none") == {}


def test_what_is_kept_for_the_next_build_is_not_handed_over(tmp_path):
    case, ws = tmp_path / "b1" / "case", tmp_path / "ws"
    ws.mkdir()
    from meshpipeline.engines.bodyfit import hexcore as HX
    for f in ("constant/polyMesh/owner", f"{HX.CORE_DIR}/core/x", "_spaces/s1/constant/polyMesh/owner", "_spaces/s1/bodyfit_spec.json"):
        (case / f).parent.mkdir(parents=True, exist_ok=True)
        (case / f).write_text("x")
    (case / HX.JOIN_FILE).write_text("x")
    CE.deliver_case(ws, case, build={}, report="", floor={}, delivered="b1")
    got = {str(p.relative_to(ws)) for p in ws.rglob("*") if p.is_file()}
    assert got == {"constant/polyMesh/owner", "_spaces/s1/bodyfit_spec.json", "mesh_quality.json"}, got
