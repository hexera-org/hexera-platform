# Responsibility: tests that a count asked sets the sizes on the flow meshers: the size solved, corrected by what the mesher counts, asked and built in the row, and a count the sizes cannot hold told before anything is meshed.
"""40 million cells asked, 3.5 million built, and the row said done (22 Dec): the count had only raised a limit."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engines import count_aim as CA
from meshpipeline.engines.snappy import count_case as CC
from meshpipeline.engines.snappy import native as N
from meshpipeline.engines.snappy import snappy_runner as R


# ------------------------------------------------------------------------------------- the size a count comes to
@pytest.mark.parametrize("power", [-2.0, -2.5, -3.0])
@pytest.mark.parametrize("asked", [2e5, 3e6, 4e7])
def test_the_size_solved_makes_the_count(power, asked):
    h, n = CA.solve(lambda x: 1.7 * x ** power, asked, 0.01)
    assert n == pytest.approx(asked, rel=0.04) and 1.7 * h ** power == pytest.approx(n)


def test_a_count_in_steps_and_with_a_fixed_part_is_still_reached():
    # half a million cells are fixed (a box sized by the user), and the rest moves in steps of the background grid
    def cells(h):
        return 5e5 + 40.0 / (1.0 / round(1.0 / h)) ** 2.2
    h, n = CA.solve(cells, 3e6, 0.05)
    assert abs(n / 3e6 - 1.0) < CA.band() and cells(h) == pytest.approx(n)


def test_the_ends_hold_and_the_nearest_is_answered():
    h, n = CA.solve(lambda x: x ** -2, 10.0, 0.01, coarsest=0.1)
    assert h == pytest.approx(0.1) and n == pytest.approx(100.0)
    h, n = CA.solve(lambda x: x ** -2, 1e9, 0.01, finest=1e-3)
    assert h == pytest.approx(1e-3) and n == pytest.approx(1e6)


def test_tries_go_on_only_while_they_help():
    assert not CA.again([3.0e6], 3e6) and CA.again([6e6], 3e6)
    assert CA.again([12e6, 5e6], 3e6) and not CA.again([12e6, 11e6], 3e6)       # (the part does not follow the size)
    assert CA.again([3.3e6], 3e6, "exactly 3,000,000") and not CA.again([3.3e6], 3e6)


def test_the_row_says_both_numbers_in_one_sentence():
    # (done or not, on every mesher: tests/unit/engineer/test_count_is_told.py)
    from meshpipeline.engineer.asked_built import told
    c = {"id": "N", "op": "count_target", "elements": 40_000_000}
    for flow, what in ((True, "cells"), (False, "elements")):
        rows = [{"id": "N", "op": "count_target", "done": True, "note": "it sets the wall cell"}]
        told(rows, [c], None, 3_500_000, flow=flow)
        assert rows[0]["asked"] == {what: 40_000_000} and rows[0]["built"] == {what: 3_500_000} and not rows[0]["done"]
        assert rows[0]["note"] == (f"40,000,000 {what} asked, 3,500,000 built (9% of them); a finer size on the whole "
                                   f"{'wall' if flow else 'part'} moves it; it sets the wall cell")


def test_the_measuring_step_of_snappy_and_cfmesh_is_given_the_plans_commands(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import foam_cfd as F
    c = {"id": "N", "op": "count_target", "elements": 40_000_000}
    asked = {}

    def measured(module, args, **_kw):
        asked.update(json.loads(Path(args[1]).read_text()))
        return 1, 0.0, ""
    monkeypatch.setattr("meshpipeline.engineer.routes.base.run_child", measured)
    monkeypatch.setattr("meshpipeline.engineer.routes.hexcore.run_case", _made)
    monkeypatch.setattr(F.FoamCfd, "_configure", lambda self, *a: ({"success": True}, {}))
    monkeypatch.setattr("meshpipeline.contracts.mesh_machine.route_build", lambda *a, **k: None)
    F.CfMeshCfd(tmp_path / "part.step").build(tmp_path / "run", "b1", [c])
    assert asked["controls"] == [c]


def _made(case, **_kw):
    (Path(case) / "constant" / "polyMesh").mkdir(parents=True, exist_ok=True)
    (Path(case) / "constant" / "polyMesh" / "owner").write_text("")
    return {"rc": 0}


# ------------------------------------------------------------------------------------- the case at a wall cell
BODY = {"bbox_min": [0.0, -0.1, -0.1], "bbox_max": [1.0, 0.1, 0.1], "L": 1.0, "extent": [1.0, 0.2, 0.2],
        "surface_area": 0.8, "watertight": True}


def _box_stl(path: Path, lo, hi) -> None:
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    p = np.array([[(lo, hi)[i >> k & 1][k] for k in range(3)] for i in range(8)])
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    out = ["solid s"]
    for a, b, c, d in quads:
        for t in ((a, b, c), (a, c, d)):
            out += ["facet normal 0 0 0", "outer loop", *(f"vertex {' '.join(f'{x:.9g}' for x in p[i])}" for i in t), "endloop", "endfacet"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join([*out, "endsolid s"]) + "\n")


def _pipe(ws: Path, **more) -> dict:
    """A square duct 0.2 x 0.2 x 1 m as the fluid of a case through a part."""
    (ws / "system").mkdir(parents=True, exist_ok=True)
    _box_stl(ws / "constant" / "triSurface" / "wall.stl", (0, 0, 0), (0.2, 0.2, 1.0))
    names = {"wall": "wall"}
    return {"names": names, "features": {"wall": "wall.eMesh"}, "wall_key": "wall", "interior_point": [0.1, 0.1, 0.5],
            "bbox_min": [0.0, 0.0, 0.0], "bbox_max": [0.2, 0.2, 1.0], "n_layers": 3, "last_layer_rel": 0.3,
            "max_cells": 20_000_000, "quality": "balanced", "port_sizes": {"inlet": 0.2}, "places": [],
            "expansion_ratio": 1.2, "first_layer_m": None, "stack_m": None,
            "fluid": R.fluid_size(ws, names, "wall"), **more}


def test_the_fluid_is_measured_off_its_own_surfaces(tmp_path):
    volume, area = _pipe(tmp_path)["fluid"]
    assert volume == pytest.approx(0.04) and area == pytest.approx(0.88)


@pytest.mark.parametrize("wall_mm", [2.0, 3.7, 6.0])
def test_the_case_through_a_part_is_written_at_the_wall_cell_asked(tmp_path, wall_mm):
    got = R.internal_at(tmp_path, _pipe(tmp_path), wall_mm * 1e-3)
    assert got["wall_cell_m"] == pytest.approx(wall_mm * 1e-3, rel=0.1)
    finer = R.internal_at(tmp_path, _pipe(tmp_path), wall_mm * 0.5e-3)
    assert 3.0 < finer["estimated_cells"] / got["estimated_cells"] < 9.0


@pytest.mark.parametrize("asked", [300_000, 3_000_000, 30_000_000])
def test_a_count_through_a_part_sets_the_wall_cell(tmp_path, asked):
    got = R.configure_internal(tmp_path, {R.COUNT_SET: True, "max_cells": asked, "wall_m": 4e-3}, _pipe(tmp_path, max_cells=asked))
    assert got["success"] and got["estimated_cells"] == pytest.approx(asked, rel=CA.band())
    assert got["count"]["asked"] == asked and CC.read(tmp_path)["wall_m"] == got["wall_cell_m"]
    # the number that stops snappyHexMesh cutting never sits under the count asked
    cap = int((tmp_path / "system" / "snappyHexMeshDict").read_text().split("maxGlobalCells")[1].split(";")[0])
    assert cap > asked


def test_a_count_the_fixed_sizes_cannot_hold_is_told_before_anything_is_meshed(tmp_path):
    # a box of 1 mm cells over the whole duct is 40 million cells by itself; 2 million are asked
    fine = [{"id": "C2", "region": {"box": [0, 0, 0, 0.2, 0.2, 1.0]}, "size_m": 1e-3}]
    got = R.configure_internal(tmp_path, {R.COUNT_SET: True, "max_cells": 2_000_000, "wall_m": 4e-3},
                               _pipe(tmp_path, max_cells=2_000_000, places=fine))
    assert not got["success"] and got["error"].startswith(CA.CLASH) and "2,000,000 cells were asked" in got["error"]
    assert not CC.read(tmp_path)


def test_a_wall_size_no_machine_can_mesh_is_told_with_its_count(tmp_path):
    got = R.configure_internal(tmp_path, {"max_cells": 20_000_000, "wall_m": 2e-4, R.WALL_SET: 2e-4}, _pipe(tmp_path))
    assert not got["success"] and got["error"].startswith(CA.CLASH) and "0.2 mm" in got["error"]


def test_a_wall_size_asked_is_never_stopped_short_by_the_cells_allowed(tmp_path):
    got = R.configure_internal(tmp_path, {"max_cells": 1_000_000, "wall_m": 2e-3, R.WALL_SET: 2e-3},
                               _pipe(tmp_path, max_cells=1_000_000))
    cap = int((tmp_path / "system" / "snappyHexMeshDict").read_text().split("maxGlobalCells")[1].split(";")[0])
    assert got["success"] and got["wall_cell_m"] == pytest.approx(2e-3, rel=0.1) and cap >= got["estimated_cells"] > 1_000_000


# ------------------------------------------------------------------------------------- the mesher counted, and set again
class _Mesher:
    """snappyHexMesh as the drive sees it: the case's own estimate times this part's `truth`, printed as it is cut."""

    def __init__(self, truth, power=0.0):
        self.truth, self.power, self.runs = truth, power, []

    def __call__(self, ws: Path, log: Path, watch=None) -> str | None:
        d = json.loads((ws / CC.FILE).read_text())
        n = self.truth * d["estimated"] * (d["wall_m"] / 4e-3) ** self.power
        log.write_text(f"Refined mesh : cells:{int(n)}  faces:9\nMesh refined in = 3 s.\n")
        self.runs.append((d["wall_m"], int(n)))
        return watch() if watch else None


def _driven(ws, mesher):
    """native's own loop, with the mesher faked."""
    drive = CC.drive(ws)
    if drive.look_first():
        mesher(ws, ws / "look.log")
        drive.looked(ws / "look.log")
    for _ in range(9):
        mesher(ws, ws / "snappy.log", drive.watch(ws / "snappy.log"))
        if not drive.off_count:
            break
        drive.set_again()
    return CC.outcome(ws)


@pytest.mark.parametrize("truth,power", [(1.0, 0.0), (0.5, 0.0), (2.3, 0.0), (0.6, 0.6)])
def test_what_the_mesher_counts_sets_the_size_right(tmp_path, truth, power):
    asked, m = 3_000_000, _Mesher(truth, power)
    R.configure_internal(tmp_path, {R.COUNT_SET: True, "max_cells": asked, "wall_m": 4e-3}, _pipe(tmp_path, max_cells=asked, n_layers=0))
    got = _driven(tmp_path, m)
    assert CA.met(got["count"]["cells"], asked), m.runs
    assert m.runs[0][1] * 3 < m.runs[1][1] or truth != 1.0, "the first look is a coarse one"
    assert got["wall_cell_m"] == m.runs[-1][0]
    full = [abs(n / asked - 1.0) for _h, n in m.runs[1:]]
    assert len(full) <= 3 and all(b <= 0.5 * a for a, b in zip(full, full[1:], strict=False)), m.runs
    assert f"{got['count']['cells']:,}" in CC.words(got)


def test_a_part_that_does_not_follow_the_size_ends_the_tries(tmp_path):
    asked = 3_000_000
    R.configure_internal(tmp_path, {R.COUNT_SET: True, "max_cells": asked, "wall_m": 4e-3}, _pipe(tmp_path, max_cells=asked, n_layers=0))

    class Stuck(_Mesher):
        def __call__(self, ws, log, watch=None):
            log.write_text("Refined mesh : cells:9000000  faces:9\nMesh refined in = 3 s.\n")
            self.runs.append((0, 9_000_000))
            return watch() if watch else None
    m = Stuck(1.0)
    got = _driven(tmp_path, m)
    assert len(m.runs) <= 3 and got["count"]["cells"] == 9_000_000          # (built, and its row says off)


def test_the_next_build_starts_from_what_this_one_measured(tmp_path):
    asked, m = 3_000_000, _Mesher(0.5)
    first = tmp_path / "builds" / "b1" / "case"
    R.configure_internal(first, {R.COUNT_SET: True, "max_cells": asked, "wall_m": 4e-3}, _pipe(first, max_cells=asked, n_layers=0))
    done = _driven(first, m)
    (first.parent / "plan.json").write_text(json.dumps({"configured": done}))
    known = CC.earlier(tmp_path)
    assert known["cells"] == done["count"]["cells"]

    def again(name, asked):
        ws = tmp_path / "builds" / name / "case"
        R.configure_internal(ws, {R.COUNT_SET: True, "max_cells": asked, "wall_m": 4e-3, "count_known": known},
                             _pipe(ws, max_cells=asked, n_layers=0))
        m.runs.clear()
        return _driven(ws, m)
    same = again("b2", asked)
    assert same["wall_cell_m"] == done["wall_cell_m"] and len(m.runs) == 1          # (no first look, the same size)
    more = again("b3", 12_000_000)
    assert len(m.runs) == 1 and CA.met(more["count"]["cells"], 12_000_000)


def test_a_build_that_fixes_a_place_keeps_the_size_of_the_build_it_fixes(tmp_path):
    # the build before stopped off its count (or before it was counted): its cells are fixed, never made at another size
    asked = 3_000_000
    before = {"asked": asked, "ratio": 0.4, "wall_m": 5e-3, "estimated": 1.0}
    (tmp_path / "builds" / "b1").mkdir(parents=True)
    (tmp_path / "builds" / "b1" / "plan.json").write_text(json.dumps({"configured": {"count": before}}))
    assert CC.earlier(tmp_path) == {} and CC.earlier(tmp_path, hold=True)["wall_m"] == 5e-3

    def wall(name, known):
        ws = tmp_path / "builds" / name / "case"
        return R.configure_internal(ws, {R.COUNT_SET: True, "max_cells": asked, "wall_m": 4e-3, "count_known": known},
                                    _pipe(ws, max_cells=asked, n_layers=0))["wall_cell_m"]
    counted = {**before, "cells": 900_000}
    assert wall("b2", {**counted, "hold": True}) == pytest.approx(5e-3, rel=0.1)
    assert wall("b3", counted) != pytest.approx(5e-3, rel=0.1)
    assert wall("b4", {**counted, "asked": 9_000_000, "hold": True}) != pytest.approx(5e-3, rel=0.1)     # (another count)


def test_layers_count_once_cut(tmp_path, monkeypatch):
    log = "Refined mesh : cells:1000000  faces:9\n"
    monkeypatch.setattr("meshpipeline.engines.size_brake.castellated_layer_cells", lambda ws, layers: (100_000, 500_000))
    (tmp_path / "system").mkdir()
    assert CC.counted(tmp_path, log) is None                                        # (still cutting)
    assert CC.counted(tmp_path, log + "Mesh refined in = 3 s.\n") == 1_500_000


# ------------------------------------------------------------------------------------- native: the drive round the runs
def test_native_cuts_coarse_first_then_builds_at_the_size_that_gives(tmp_path, monkeypatch):
    from meshpipeline.engines.snappy import stages as ST
    from meshpipeline.sandbox.safe_exec import StoppedByWatch
    asked, m, ran = 3_000_000, _Mesher(0.5), []
    ws = tmp_path
    R.configure_internal(ws, {R.COUNT_SET: True, "max_cells": asked, "wall_m": 4e-3}, _pipe(ws, max_cells=asked, n_layers=3))

    def guarded(args, **kw):
        cmd = args[-1]
        ran.append(cmd.split("&&")[-1].strip().split(" 2>")[0])
        if "surfaceFeatureExtract" in cmd:                      # (it leaves the sharp edges the case reads)
            for f in ST.edge_files(ws):
                (ws / f).write_text("x")
        if "blockMesh" in cmd:
            (ws / "constant" / "polyMesh").mkdir(parents=True, exist_ok=True)
            (ws / "constant" / "polyMesh" / "points").write_text("x")
        if "snappyHexMesh" in cmd and "Dict" not in cmd:
            log = next(p for p in (ws / "firstLook.log", ws / "snappyHexMesh.log") if p.name == Path(kw["stdout"].name).name)
            stop = m(ws, log, kw.get("watch"))
            if stop:
                raise StoppedByWatch(cmd, stop)
        return type("P", (), {"returncode": 0})()
    monkeypatch.setattr(N, "run_guarded", guarded)
    monkeypatch.setattr(N, "_rank_count", lambda **_k: 1)
    N._run_snappy_local(ws)
    d = CC.read(ws)
    assert [t["look"] for t in d["tries"]][0] is True and CA.met(d["tries"][-1]["cells"], asked), (d["tries"], ran)
    assert sum("snappyHexMesh" in c for c in ran) >= 2




# ------------------------------------------------------------------------------------- cfMesh: the same rule
_DICT = """surfaceFile "geom.fms";
maxCellSize 0.1;
localRefinement
{
    wall { cellSize 0.0125; refinementThickness 0.05; }
}
objectRefinements
{
    C2_0 { type sphere; cellSize 0.005; centre (0 0 0); radius 0.05; }
    wake0 { type box; cellSize 0.025; centre (1 0 0); lengthX 1; lengthY 1; lengthZ 1; }
}
boundaryLayers { nLayers 3; }
"""


def _cfmesh(ws: Path, flow: str = "internal") -> None:
    from meshpipeline.engines.cfmesh import cfmesh_runner as C
    (ws / "system").mkdir(parents=True, exist_ok=True)
    (ws / "system" / "meshDict").write_text(_DICT)
    (ws / "flow_topology").write_text(flow)
    (ws / C.RUN_PLAN_FILE).write_text(json.dumps({"estimated_cells": 900_000}))


def _cfmesh_runs(ws: Path, monkeypatch, cells):
    """cartesianMesh faked by `cells(wall cell, background)`: its two first counts, then the end unless it is stopped."""
    from meshpipeline.engines.cfmesh import native as M
    from meshpipeline.sandbox.safe_exec import StoppedByWatch
    starts = []

    def guarded(args, **kw):
        if kw.get("watch") is None:
            return type("P", (), {"returncode": 0})()
        d = (ws / "system" / "meshDict").read_text()
        wall, back = (float(d.split(k)[1].split(";")[0]) for k in ("wall { cellSize", "maxCellSize"))
        n = int(cells(wall, back))
        starts.append((wall, back, n))
        (ws / "cartesianMesh.log").write_text(f"{n // 5} cells\nFound {n // 5} boundary faces\n")
        if why := kw["watch"]():
            raise StoppedByWatch("cartesianMesh", why)
        return type("P", (), {"returncode": 1})()              # (what follows the mesher is not this test's)
    monkeypatch.setattr(M, "run_guarded", guarded)
    M._run_cartesian_mesh_local(ws, timeout=100_000)
    return starts


@pytest.mark.parametrize("flow", ["external", "internal"])
@pytest.mark.parametrize("power", [2.0, 3.0])
def test_cfmesh_is_driven_to_the_count_asked_and_keeps_the_sizes_given(tmp_path, monkeypatch, flow, power):
    from meshpipeline.engines.cfmesh import budgets as B
    from meshpipeline.engines.cfmesh import count_drive as CD
    _cfmesh(tmp_path, flow)
    region = {"name": "C2_0", "type": "sphere", "cellSize": 0.005, "centre": [0, 0, 0], "radius": 0.05}
    asked = 5_000_000
    assert CD.count_set(tmp_path, asked, regions=[region]) == ""
    starts = _cfmesh_runs(tmp_path, monkeypatch, lambda wall, back: 500_000 * (0.0125 / wall) ** power)
    assert CA.met(starts[-1][2] / 5 * 5, asked), starts                 # (octree cells + wall faces x (1 + 3 layers))
    assert len(starts) <= 3 and starts[-1][1] / starts[-1][0] == pytest.approx(8.0, rel=1e-3), "the background goes with the wall"
    d = (tmp_path / "system" / "meshDict").read_text()
    assert "C2_0 { type sphere; cellSize 0.005;" in d, "a size the user or Opus gave stays"
    rec = B.read_record(tmp_path)["count_drive"]
    assert [t["cells"] for t in rec["tries"]] == [n // 5 * 5 for _w, _b, n in starts]
    assert rec["factor"] == pytest.approx(starts[-1][0] / 0.0125, rel=1e-3)


def test_cfmesh_tells_a_count_its_given_sizes_cannot_hold_before_it_meshes(tmp_path):
    from meshpipeline.engines.cfmesh import count_drive as CD
    _cfmesh(tmp_path)
    region = {"name": "C2_0", "type": "sphere", "cellSize": 0.0005, "centre": [0, 0, 0], "radius": 0.05}
    why = CD.count_set(tmp_path, 1_000_000, regions=[region])
    assert "1,000,000 cells were asked" in why and "4,188,790" in why
    from meshpipeline.contracts.mesh_machine import ceiling_cells
    top = ceiling_cells()
    assert f"the largest machine there is holds about {top:,}" in CD.count_set(tmp_path, top + 1)
    assert CD.count_asked(tmp_path)[0] == 0 and not CD.drivable(tmp_path)          # (nothing left on the case)


def test_numbers_that_cannot_all_hold_are_a_stop_before_the_mesher(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import foam_cfd as F
    from meshpipeline.engines.cfmesh import count_drive as CD
    monkeypatch.setattr(CD, "count_set", lambda *a, **k: "about 2 cells were asked")
    monkeypatch.setattr("meshpipeline.engineer.routes.hexcore.run_case", lambda *a, **k: pytest.fail("it was meshed"))

    def configured(self, run_dir, case, job, controls, applied, notes):
        self.strategy(controls, {"parts": [], "faces": [], "edges": []}, {}, applied, notes)
        return {"success": True}, {}
    monkeypatch.setattr(F.FoamCfd, "_configure", configured)
    r = F.CfMeshCfd(tmp_path / "part.step")
    (tmp_path / "run" / "scene").mkdir(parents=True)
    (tmp_path / "run" / "scene" / "scene.json").write_text(json.dumps({"parts": [], "faces": [], "edges": []}))
    got = r.build(tmp_path / "run", "b1", [{"id": "N", "op": "count_target", "elements": 2}])
    assert not got.ok and "about 2 cells were asked" in got.error
    from meshpipeline.contracts import fix_spot as FX
    stop = json.loads((tmp_path / "run" / "builds" / "b1" / FX.FILE).read_text())
    assert stop["kind"] == "count" and "about 2 cells were asked" in json.dumps(stop)
