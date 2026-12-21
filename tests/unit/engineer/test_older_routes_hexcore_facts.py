# Responsibility: Clean-out group H (20 Dec): what the hex core decides inside a build is told to Opus, never done
# silently (cfd.md R6, R7, R12, R14) - the wall a wrap or the CAD's own, the layer route the build picked, the cell
# ceiling's retry and its limit lifted by Opus's count, the defaults it was not told (rework reach and limit, the
# ceiling), the layer builder honoured through a part, and a fluid not found handed to Opus instead of ending the run.
# Checked before any build where the stage allows: the plan overrides, the defaults told before Opus decides, the job's
# find step and turn facts.
# Boundaries: pure functions, faked routes and files in tmp dirs; no mesher runs.
from __future__ import annotations

import asyncio
import json

from tests.unit.engines.test_bodyfit_internal import _internal_case, _ok

from meshpipeline.engineer.routes import hexcore as HC
from meshpipeline.engineer.routes import hexcore_internal as HI
from meshpipeline.engines import cfd_engineer as CE
from meshpipeline.engines.bodyfit import internal as I
from meshpipeline.engines.bodyfit import plan as P

SCENE = {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}], "edges": []}


def test_a_count_above_the_default_ceiling_lifts_the_ceiling_so_the_retry_never_undoes_it(monkeypatch):
    monkeypatch.setattr(HC, "_wall_for_count", lambda plan, target, npz=None: 0.001)
    big = P.cell_aim() * 2
    plan = HC.plan_overrides({"wall_m": 0.006, "far_m": 0.2, "min_m": 1e-4, "estimated_cells": 1_000_000,
                              "budget": P.cell_aim()},
                             [{"id": "C1", "op": "count_target", "elements": big}], SCENE, [])
    assert plan["budget"] == big and P.cell_ceiling(plan) == big
    small = HC.plan_overrides({"wall_m": 0.006, "far_m": 0.2, "min_m": 1e-4, "estimated_cells": 1_000_000,
                               "budget": P.cell_aim()},
                              [{"id": "C1", "op": "count_target", "elements": 1000}], SCENE, [])
    assert P.cell_ceiling(small) == P.cell_aim()


def test_the_engineer_is_told_the_ceiling_and_the_rework_defaults_before_it_decides():
    told = HC.mesher_defaults([0, 0, 0, 100, 50, 20])
    assert told["cell_ceiling"]["value"] == P.cell_aim() and "count_target" in told["cell_ceiling"]["rule"]
    assert told["rework"]["reach_wall_cells"] == HC.REWORK_REACH_WALL_CELLS
    assert told["rework"]["non_ortho_limit_deg"] == HC.REWORK_NON_ORTHO_DEG
    assert "builder" in HI.internal_defaults()["layer_routes"]


def test_the_cells_note_follows_the_ceiling_not_a_fixed_20_million(monkeypatch):
    monkeypatch.setattr(HC, "hexcore_estimate", lambda plan, *a, **k: {"cells": 30_000_000, "region_cubes": 0})
    res: dict = {"notes": []}
    HC._regions_estimate({"budget": 40_000_000}, res)
    assert res["notes"] == []                                       # under the engineer's own count: nothing said
    HC._regions_estimate({"budget": 0}, res)
    assert res["notes"] and str(P._cells(P.cell_aim())) in res["notes"][0]


def test_the_build_facts_say_the_wall_the_layer_route_and_the_ceiling_retry(tmp_path):
    (tmp_path / "native.json").write_text(json.dumps({"bodyfit": {
        "pick": {"route": "A2", "why": "route P missed a check", "rule": "LAD-cfd-18",
                 "skew_words": "a few skewed cells were mended"},
        "ceiling_retry": {"cells": 30_000_000, "ceiling": 20_000_000, "coarser": 1.35, "words": "made coarser"}}}))
    q = {"bodyfit": {"route": "A2"}, "wrap": {"wrapped": True, "reason": "not one closed solid",
                                              "sealed_gap_mm": 0.4, "words": "the wall is a wrap"}}
    got = HC.build_choices(tmp_path, q)
    assert got["layer_route"]["route"] == "A2" and got["layer_route"]["why"] == "route P missed a check"
    assert got["layer_route"]["skew_words"] and got["layer_route"]["is"] == P.ROUTE_WORDS["A2"]
    assert got["wall"]["wrapped"] and got["wall"]["why"] == "not one closed solid"
    assert got["ceiling_retry"]["coarser"] == 1.35 and got["ceiling_retry"]["words"] == "made coarser"
    plain = HC.build_choices(tmp_path / "none", {})
    assert plain["wall"]["wrapped"] is False and "own surface" in plain["wall"]["is"]
    assert "ceiling_retry" in HC.HexCore.native_keys


def test_a_layer_builder_through_a_part_is_honoured_and_said(tmp_path):
    applied: list = []
    cmd = HI.commands([{"id": "L1", "op": "layers", "count": 4, "builder": "grown_on_wall", "where": ["all"]}],
                      SCENE, tmp_path / "none.npz", applied)
    assert cmd["layer_route"] == "A" and applied[0]["done"] and "grown on wall first" in applied[0]["note"]


def test_the_grown_layers_run_first_inside_when_the_engineer_asks(tmp_path, monkeypatch):
    IR, started, spec = _internal_case(tmp_path, monkeypatch, {"iP": _ok(), "iP1": _ok(), "iA": _ok(), "iB": _ok()},
                                       layer_route="A")
    out = IR.run(tmp_path, spec, bashrc="")
    assert started == ["iA"] and out["bodyfit"]["pick"]["route"] == "iA"


def test_a_fluid_not_found_goes_to_the_engineer_not_to_fixed_words(tmp_path, monkeypatch):
    # cfd.md R6: the stop is kept, the job's find lets the session start (the part is staged), Opus is told it, and a
    # build says it instead of staging again
    got = asyncio.run(I.stage_fluid(tmp_path, {}, job_id="j", publish=None))
    assert not got["ok"] and I.staging_stop(tmp_path)["why"] == "not_cad"

    async def none(ws, state, **kw):
        (ws / I.STAGING_STOP).write_text(json.dumps({"why": "two_fluids", "words": "No space joins an inlet to an "
                                                     "outlet.", "way_forward": {"choices": [{"label": "Openings"}]}}))
        return {"ok": False, "why": "two_fluids", "words": "No space joins an inlet to an outlet."}
    monkeypatch.setattr(I, "stage_fluid", none)
    job = CE.InternalCfdJob()
    (tmp_path / "input.stl").write_text("solid x\nendsolid x\n")
    assert asyncio.run(job.find(tmp_path, {}, publish=None, job_id="j")) == ""
    facts = job.turn_facts(tmp_path)
    assert "could NOT be found" in facts and "two_fluids" in facts and "Openings" in facts
    route = HI.HexCoreInternal.__new__(HI.HexCoreInternal)
    route.base, route.state = str(tmp_path), {}
    base, why = route._staged_base(tmp_path / "run")
    assert base == "" and "No space joins an inlet to an outlet." in why
    (tmp_path / "input.stl").unlink()
    assert asyncio.run(job.find(tmp_path, {}, publish=None, job_id="j")).startswith("No space joins")
