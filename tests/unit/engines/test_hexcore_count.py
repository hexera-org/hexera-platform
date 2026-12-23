# Responsibility: Verify a cell count asked sets the hex core's wall cell: from the plan's own estimate, from what an earlier build of the run came to, and again on the mesh machine once the wall and the hexahedra are made and once the mesh is; round a body and inside a part; what cannot be met is said before anything is meshed, and a build that fixes a place keeps its sizes.
# Boundaries: plans, records and the retry loop with its one run stubbed; no mesher runs.
from __future__ import annotations

import json

import pytest

from meshpipeline.engineer.routes import hexcore as H
from meshpipeline.engines import count_aim as CA
from meshpipeline.engines.bodyfit import count_again as CNT
from meshpipeline.engines.bodyfit import runner as R

SCENE = {"faces": [{"id": "F1", "parts": ["P1"]}], "edges": [], "parts": [{"id": "P1"}]}
PLAN = {"wall_m": 0.006, "far_m": 0.192, "min_m": 0.0005, "growth_rate": 0.2, "layers": 5, "first_m": 1e-4, "layer_growth": 1.2,
        "wall_area_m2": 0.0425, "edge_m": 0.4, "curvature_points": 48, "domain_min": [-0.5, -0.5, -0.5],
        "domain_max": [1.5, 0.5, 0.5], "body_min": [0, 0, 0], "body_max": [0.4, 0.1, 0.05], "estimated_cells": 600_000}


def _count(n, **kw):
    return {"id": "N", "op": "count_target", "elements": n, "sources": {"elements": {"from": "user", "quote": ""}}, **kw}


def _plan(controls, **kw):
    applied: list = []
    return H.plan_overrides({**PLAN, **kw}, controls, SCENE, applied), {r["id"]: r for r in applied}


def _cells(plan):
    return H.hexcore_estimate(plan)["cells"]


# ------------------------------------------------------------------------------------------------- the plan's wall cell
def test_the_count_sets_the_wall_cell_with_every_other_command_in():
    layers = {"id": "L", "op": "layers", "where": ["all"], "count": 10}
    few, _ = _plan([_count(1_000_000)])
    many, rows = _plan([_count(1_000_000), layers])                       # (set after the count, and still counted)
    assert _cells(few) == pytest.approx(1_000_000, rel=0.03) and _cells(many) == pytest.approx(1_000_000, rel=0.03)
    assert many["wall_m"] > few["wall_m"] and rows["N"]["done"] and "the size this count comes to" in rows["N"]["note"]


def test_an_earlier_build_s_count_sets_the_next_one_right():
    first, _ = _plan([_count(1_000_000)])
    known = {"asked": 1_000_000, "wall_m": first["wall_m"], "estimated": _cells(first), "ratio": 1.3, "cells": 1_300_000, CNT.FILL: 1.3}
    plan, _rows = _plan([_count(1_000_000)], _count_known=known)
    assert 1.3 * _cells(plan) == pytest.approx(1_000_000, rel=0.03) and plan[CNT.KEY][CNT.FILL] == 1.3
    # the count it did meet keeps its size, and a build that fixes a place keeps it whatever it came to
    same, _rows = _plan([_count(1_000_000)], _count_known={**known, "ratio": 1.05, "cells": 1_050_000})
    held, _rows = _plan([_count(1_000_000)], _count_known={**known, "hold": True})
    assert same["wall_m"] == held["wall_m"] == first["wall_m"] and held[CNT.KEY]["hold"]


def test_what_cannot_be_met_is_said_with_the_numbers():
    region = {"id": "R", "op": "size", "where": [{"box": [0, -100, -100, 400, 100, 100]}], "size_mm": 1.0}
    plan, _rows = _plan([region, _count(20_000)])
    why = H._count_sizes(plan, [])
    assert "about 20,000 cells were asked" in why and "comes to about" in why
    plan, _rows = _plan([_count(1_000_000)])
    assert H._count_sizes(plan, []) == ""


def test_the_far_cell_asked_is_the_end_of_the_wall_cell():
    far = {"id": "D", "op": "domain", "far_cell_mm": 8.0, "unit": "mm"}
    plan, _rows = _plan([far, _count(500_000)])
    assert plan["far_m"] == pytest.approx(0.008) and plan["wall_m"] <= 0.008 + 1e-12


# ------------------------------------------------------------------------------------------------- on the mesh machine
def _record(tris, cubes, join):
    return {"surface": {"triangles": tris}, "hexcore": {"ok": True, "cubes": cubes, "join_triangles": join}}


def _spec(**kw):
    curve = CNT.curve(lambda h: 1e6 * (h / 1e-3) ** -2.4, 1e-3, 0.1)
    return {"wall_m": 1e-3, "far_m": 0.05, "min_m": 1e-4, "edge_m": 0.1,
            "estimate_parts": {"wall_triangles": 100_000, "prisms": 300_000},
            CNT.KEY: {"asked": 1_000_000, "quote": "", "curve": curve, "coarsest_m": 0.1, **kw}}


def test_the_count_a_build_is_headed_for_is_read_from_its_wall_and_its_hexahedra():
    n = CNT.headed(_spec(), _record(200_000, 500_000, 100_000))
    assert n == int(200_000 * 3 + 500_000 + CNT.TETS_PER_TRIANGLE * 300_000)
    assert CNT.headed(_spec(**{CNT.FILL: 0.5}), _record(200_000, 500_000, 100_000)) == n // 2
    assert CNT.headed(_spec(), {"surface": {"triangles": 5}, "hexcore": {"ok": False}}) == 0      # (no hexahedra: not known)


def test_a_build_headed_elsewhere_starts_over_at_another_wall_cell_until_it_no_longer_helps():
    spec, rec = _spec(), _record(200_000, 500_000, 100_000)
    CNT.start(spec, rec)
    with pytest.raises(CNT.SizesAgain) as again:
        CNT.check(spec, rec)
    assert again.value.wall_m == pytest.approx(1e-3 * (rec[CNT.KEY]["headed"] / 1e6) ** (1 / 2.4), rel=0.02)
    spec = CNT.set_again(spec, again.value)
    assert spec["wall_m"] == again.value.wall_m and spec["estimated_cells"] == 1_000_000 and len(spec[CNT.KEY]["tries"]) == 1
    CNT.start(spec, rec := _record(100_000, 380_000, 60_000))
    CNT.check(spec, rec)                                                   # (inside the band: goes on)
    assert CA.met(rec[CNT.KEY]["headed"], 1_000_000) and len(rec[CNT.KEY]["tries"]) == 2
    assert rec[CNT.KEY]["wall_m"] == again.value.wall_m
    spec = CNT.set_again(_spec(tries=[{"wall_m": 1e-3, "cells": 1_880_000}]), again.value)
    CNT.check(spec, _record(190_000, 500_000, 100_000))                    # (hardly moved: built as it is)


def _made(tmp_path, cells):
    pm = tmp_path / "constant" / "polyMesh"
    pm.mkdir(parents=True, exist_ok=True)
    (pm / "owner").write_text(f'FoamFile\n{{\n    note "nPoints:9  nCells:{cells}  nFaces:9  nInternalFaces:9";\n}}\n')
    return tmp_path


def test_the_mesh_itself_is_counted_and_sets_the_projection_right(tmp_path):
    spec, rec = _spec(), _record(100_000, 380_000, 60_000)
    CNT.start(spec, rec)
    CNT.check(spec, rec)
    said = rec[CNT.KEY]["headed"]
    with pytest.raises(CNT.SizesAgain) as again:
        CNT.filled(spec, _made(tmp_path, 1_500_000))
    c = again.value.count
    assert c[CNT.FILL] == pytest.approx(1_500_000 / said) and c["tries"] == [{"wall_m": 1e-3, "cells": 1_500_000, "made": True}]
    assert again.value.wall_m == pytest.approx(1e-3 * 1.5 ** (1 / 2.4), rel=0.02)
    # the next try's projection reads what the fill came to, so it is not started over for that again
    spec = CNT.set_again(spec, again.value)
    CNT.check(spec, _record(60_000, 250_000, 40_000))
    CNT.filled(spec, _made(tmp_path, 1_050_000))
    assert spec[CNT.KEY]["headed"] == 1_050_000 and "(headed for)" not in CNT.words(spec[CNT.KEY], spec["wall_m"])


@pytest.mark.parametrize("how", [{"hold": True}, {"curve": []}, {"resume": True}])
def test_a_build_that_keeps_its_sizes_is_never_started_over(how):
    from meshpipeline.engines.bodyfit import spot_fill as SF
    rec, resume = _record(200_000, 500_000, 100_000), how.pop("resume", False)
    spec = {**_spec(**how), **({SF.RESUME: True} if resume else {})}
    CNT.start(spec, rec)
    CNT.check(spec, rec)
    assert rec[CNT.KEY]["headed"] > 1_500_000


def test_the_runner_starts_over_from_the_new_plan(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import plan as P
    P.write_spec(tmp_path, _spec())
    walls = []

    def once(ws, **_kw):
        spec, big = P.read_spec(ws), not walls
        walls.append(spec["wall_m"])
        rec = _record(200_000, 500_000, 100_000) if big else _record(100_000, 380_000, 60_000)
        CNT.start(spec, rec)
        CNT.check(spec, rec)
        return {"rc": 0, "bodyfit": rec}
    monkeypatch.setattr(R, "_run_bodyfit_once", once)
    out = R._run_counted(tmp_path, timeout=10, bashrc="")
    assert len(walls) == 2 and walls[1] > walls[0] and out["bodyfit"][CNT.KEY]["wall_m"] == walls[1]
    # our own ceiling never undoes a count that was asked
    assert R._over_ceiling_cells(tmp_path, {"rc": 0, "quality": {"cells": 10 ** 9}}) == 0


# ------------------------------------------------------------------------------------------------- inside a part
def _inside(**kw):
    return {"flow": "internal", "wall_m": 2e-3, "max_m": 4e-3, "far_m": 4e-3, "h_max_m": 3e-3, "h_narrow_m": 1e-3, "min_m": 2e-4,
            "size_file": "bodyfit_size.txt", "layers": 5, "first_m": 1e-4, "layer_growth": 1.2, "layer_treatment": "ours",
            CNT.KEY: {"asked": 3_000_000, "quote": "", "ratio": 1.0, "scale": 0.7, "curve": [[2e-3, 3_000_000.0]]}, **kw}


def test_inside_every_size_goes_with_the_count_but_the_ones_asked_at_a_place(tmp_path, monkeypatch):
    from meshpipeline.engines import region_size as RS
    from meshpipeline.engines.bodyfit import internal_plan as IP
    from meshpipeline.engines.bodyfit import plan as P
    P.write_spec(tmp_path, _inside(layer_treatment="engineer"))
    IP.write_sizes(tmp_path / "bodyfit_size.txt", [[0, 0, 0], [1, 0, 0], [2, 0, 0]], [2e-3, 1e-3, 1.5e-3], [0.01, 0.01, 0.01])
    RS.write(tmp_path, [{"points": [[1.0, 0.0, 0.0]], "m": 1e-3}])
    asked = (tmp_path / RS.FILE).read_bytes()
    made = iter([4_500_000, 3_100_000])

    def once(ws, **_kw):
        spec, rec = P.read_spec(ws), {}
        CNT.start(spec, rec)
        CNT.filled(spec, _made(tmp_path, next(made)))
        return {"rc": 0, "bodyfit": rec}
    monkeypatch.setattr(R, "_run_bodyfit_once", once)
    got = R._run_counted(tmp_path, timeout=10, bashrc="")["bodyfit"][CNT.KEY]
    k = 1.5 ** (-1 / CA.SLOPE)
    assert got["wall_m"] == pytest.approx(2e-3 * k, rel=0.02) and got["scale"] == pytest.approx(0.7 * k, rel=0.02)
    k, spec = got["wall_m"] / 2e-3, P.read_spec(tmp_path)
    assert spec["max_m"] == pytest.approx(4e-3 * k) and spec["min_m"] == pytest.approx(2e-4 * k) and spec["first_m"] == 1e-4
    _pts, h = IP.read_sizes(tmp_path / "bodyfit_size.txt")
    assert (tmp_path / RS.FILE).read_bytes() == asked
    assert h == pytest.approx([2e-3 * k, 1e-3 * k, 1.5e-3 * k]) and IP.read_hold(tmp_path / "bodyfit_size.txt")[0] == 0.01


def test_inside_a_smallest_cell_that_was_typed_stays_and_our_own_layers_follow_the_wall():
    from meshpipeline.engines.bodyfit import plan as P
    spec = _inside(min_typed=True)
    got = CNT.set_again(spec, CNT.SizesAgain(spec[CNT.KEY], 3e-3))
    assert got["min_m"] == 2e-4 and got["first_m"] == pytest.approx(P.layer_plan(3e-3)["first_m"])


def test_the_inside_plan_carries_the_count_and_says_what_no_size_comes_to():
    from meshpipeline.engineer.routes import hexcore_internal as HI
    row = [{"id": "N", "op": "count_target", "done": True, "note": "was"}]
    plan = {"estimated_cells": 2_000_000, "wall_m": 2e-3, "count_scale": 0.8, "cells_across": 14.0}
    assert HI._count_part(plan, _count(3_000_000), {"ratio": 1.5}, row) == ""
    assert plan["estimated_cells"] == 3_000_000 and plan[CNT.KEY]["scale"] == 0.8 and row[0]["note"].startswith("wall cells of 2 mm")
    why = HI._count_part({**plan, "estimated_cells": 2_000_000}, _count(100_000), {}, row)
    assert "about 100,000 cells were asked" in why and "2,000,000" in why


# ------------------------------------------------------------------------------------------------- the build around it
def test_the_plan_and_the_row_say_the_size_the_mesh_machine_settled_on(tmp_path):
    (tmp_path / "plan.json").write_text(json.dumps({"wall_m": 1e-3, "far_m": 0.05}))
    (tmp_path / "result.json").write_text(json.dumps({"applied": [{"id": "N", "op": "count_target", "done": True, "note": "was"}]}))
    got = {"asked": 1_000_000, "wall_m": 1.4e-3, "far_m": 0.05, "estimated_cells": 990_000, "headed": 990_000,
           "tries": [{"wall_m": 1e-3, "cells": 2e6}, {"wall_m": 1.4e-3, "cells": 990_000, "made": True}]}
    H._count_settled(tmp_path, [_count(1_000_000)], {"bodyfit": {CNT.KEY: got}})
    assert json.loads((tmp_path / "plan.json").read_text())["wall_m"] == 1.4e-3
    note = json.loads((tmp_path / "result.json").read_text())["applied"][0]["note"]
    assert note.startswith("wall cells of 1.4 mm") and "2,000,000 (headed for) at 1 mm" in note and "990,000 at 1.4 mm" in note


def test_a_large_size_is_said_in_whole_numbers():
    assert [CA.mm(v) for v in (0.01234, 1.29, 999.4, 1292.8, 12_345.0)] == ["0.0123", "1.29", "999", "1,293", "12,345"]


def test_what_a_build_came_to_is_read_for_the_next_one(tmp_path):
    b = tmp_path / "builds" / "b1"
    b.mkdir(parents=True)
    spec = _spec()
    (b / "native.json").write_text(json.dumps({"bodyfit": {CNT.KEY: {**spec[CNT.KEY], "wall_m": 1e-3, "headed": 1_000_000}}}))
    (b / "result.json").write_text(json.dumps({"ok": True, "elements": 1_250_000}))
    got = CNT.earlier(tmp_path)
    assert got["cells"] == 1_250_000 and got["ratio"] == pytest.approx(1.25, rel=1e-3) and got[CNT.FILL] == pytest.approx(1.25)
    assert CNT.earlier(tmp_path, hold=True)["hold"] and CNT.earlier(tmp_path / "none") == {}
    # a build that stopped before anything could be counted still says which sizes it was made with
    (b / "native.json").write_text(json.dumps({"bodyfit": {CNT.KEY: {**spec[CNT.KEY], "wall_m": 2e-3, "ratio": 1.2}}}))
    (b / "result.json").unlink()
    got = CNT.earlier(tmp_path, hold=True)
    assert got["wall_m"] == 2e-3 and got["ratio"] == 1.2 and got["cells"] == 0 and CNT.keeps(got, 1_000_000)
