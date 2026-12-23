# Responsibility: LAD-cfd-17 / LAD-cfd-21 - the hex core is built one way, once: a step that fails stops the build at its place
# with its facts, nothing is tried another way, and what is finished is kept for the build after it.
# Boundaries: the native steps are faked; no mesher runs.
from __future__ import annotations

import json
import subprocess

import pytest

from meshpipeline.contracts import mesh_machine as MM
from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import plan as P
from meshpipeline.engines.bodyfit import runner as R
from meshpipeline.engines.bodyfit import spot_fill as SF
from meshpipeline.engines.bodyfit import wrapped_run as WRP
from meshpipeline.sandbox.safe_exec import MemoryExpired, StalledExpired

SOUND = {"mesh_ok": True, "fatal": [], "failed_checks": 0, "severe_non_ortho_faces": 0, "cells": 1000,
         "quality": {"mesh_ok": True, "cells": 1000}}


def _largest(ws):
    MM.write(ws, {"where": "gce", "machine": MM.CEILING.name})


@pytest.fixture
def case(tmp_path, monkeypatch):
    """The native run with its stages and its route faked: `go(route=..., stage=..., **spec)` -> (result, stages run,
    routes run). `route` is a record, or an exception its steps raise."""
    def go(*, route=None, stage=None, ok_core=True, **spec):
        (tmp_path / "bodyfit_cad.json").write_text("{}")
        P.write_spec(tmp_path, {"wall_name": "body", "layers": 5, "first_m": 1e-4, "layer_growth": 1.2, "wall_m": 1e-3,
                                **spec})
        stages, routes = [], []

        def step(ws, name, **kw):
            stages.append(name)
            if stage is not None and (got := stage(name)) is not None:
                if isinstance(got, BaseException):
                    raise got
                return got
            (ws / "bodyfit_surface.stl").write_bytes(b"\0" * 84)
            (ws / f"bodyfit_{name}.json").write_text("{}")
            return 0, {"seconds": 1.0, "wrap": {"wall_triangles": 1000, "alpha_mm": 0.5}}

        def prepare(ws, spec_, record, **kw):
            stages.append("cubes")
            record["hexcore"] = {"ok": ok_core, "why": "" if ok_core else "the cut stayed pinched", "seconds": 1.0}
            if ok_core:
                spec_[HX.SPEC_KEY] = record["hexcore"]
                (ws / HX.CORE_DIR / "core").mkdir(parents=True, exist_ok=True)
                (ws / HX.JOIN_FILE).write_bytes(b"x")

        def once(ws, name, spec_, **kw):
            routes.append((name, kw.get("filler")))
            r = SOUND if route is None else route
            if isinstance(r, BaseException):
                raise r
            if "mesh_ok" in r:
                (ws / "constant" / "polyMesh").mkdir(parents=True, exist_ok=True)
                (ws / "constant" / "polyMesh" / "owner").write_text(name)
            return {**r, "route": name}
        monkeypatch.setattr(R, "_stage", step)
        monkeypatch.setattr(R.HB, "prepare", prepare)
        monkeypatch.setattr(R, "_route_once", once)
        monkeypatch.setattr(R, "_census", lambda *a, **kw: {})
        monkeypatch.setattr(R, "_narrow_rooms", lambda *a, **kw: {})
        return R._run_bodyfit_local(tmp_path, timeout=3600), stages, routes
    go.ws = tmp_path
    return go


def test_a_sound_mesh_is_built_once_the_way_the_plan_says(case):
    out, stages, routes = case()
    assert out["rc"] == 0 and stages == ["surface", "cubes"] and routes == [("P", HX.CUBES)]
    rec = out["bodyfit"]
    assert rec["pick"]["route"] == "P" and not rec.get("spot") and rec["built"]["cells"] == 1000


def test_a_mesh_with_steep_faces_is_delivered_and_nothing_else_is_built(case):
    out, _stages, routes = case(route={**SOUND, "severe_non_ortho_faces": 4000})
    assert out["rc"] == 0 and len(routes) == 1


def test_a_mesh_that_misses_a_check_stops_there_and_the_mesh_stays(case):
    out, _stages, routes = case(route={**SOUND, "failed_checks": 1, "mesh_ok": False})
    assert out["rc"] != 0 and out["bodyfit"]["spot"]["kind"] == "cells" and out["bodyfit"]["spot"]["mesh_stands"]
    assert len(routes) == 1 and (case.ws / "constant" / "polyMesh" / "owner").is_file()


def test_a_route_that_makes_no_mesh_stops_the_build_there(case):
    out, stages, routes = case(route={"why": "two layer tops cross"})
    rec = out["bodyfit"]
    assert out["rc"] != 0 and len(routes) == 1 and stages == ["surface", "cubes"]
    assert rec["spot"]["why"] == "two layer tops cross" == rec["no_mesh_why"]
    assert rec["pick"]["route"] is None
    assert (case.ws / SF.KEPT).is_file() and (case.ws / HX.JOIN_FILE).is_file()        # the next build goes on from them


def test_broken_cells_stop_the_build_and_are_never_filled_another_way(case):
    out, _stages, routes = case(route={**SOUND, "mesh_ok": False, "fatal": ["open cells"]})
    assert out["bodyfit"]["spot"]["kind"] == "cells" and len(routes) == 1


def test_cubes_that_cannot_be_built_stop_the_build_before_any_fill(case):
    out, _stages, routes = case(ok_core=False)
    assert out["bodyfit"]["spot"]["kind"] == "cubes" and routes == []


def test_a_stalled_route_stops_the_build(case):
    out, _stages, routes = case(route=StalledExpired(["P"], 60, silence_s=900.0, ran_s=1000.0))
    spot = out["bodyfit"]["spot"]
    assert spot["kind"] in ("quiet", "fill") and "no progress" in spot["why"] and len(routes) == 1
    assert not out.get("out_of_memory")


def test_out_of_memory_on_the_largest_machine_stops_the_build(case):
    _largest(case.ws)
    out, _stages, routes = case(route=MemoryExpired(["P"], 60, used_gib=19.5, limit_gib=20.0))
    assert out["bodyfit"]["spot"]["kind"] == "memory" and len(routes) == 1


def test_out_of_memory_with_a_bigger_machine_left_goes_on_there_from_the_wall_and_the_cubes(case):
    out, _stages, routes = case(route=MemoryExpired(["P"], 60, used_gib=19.5, limit_gib=20.0))
    assert out["out_of_memory"] and out["used_gib"] == 19.5 and len(routes) == 1
    go = out["goes_on_from"]
    assert go["file"] == P.SPEC_FILE and go["plan"][SF.RESUME]
    assert go["words"] == "it went on from the finished wall and cubes"
    # the same plan on the bigger machine: neither the wall nor the cubes are made again
    again, stages, routes = case(**go["plan"])
    assert again["rc"] == 0 and stages == [] and len(routes) == 1
    assert again["bodyfit"]["surface"]["kept"] and again["bodyfit"]["kept"] == ["wall", "cubes"]


def test_a_wall_out_of_memory_with_a_bigger_machine_left_starts_over_there(case):
    out, stages, routes = case(stage=lambda name: MemoryExpired(["x"], 60, used_gib=19.5, limit_gib=20.0))
    assert out["out_of_memory"] and "goes_on_from" not in out and stages == ["surface"] and routes == []


def test_a_kept_wall_of_an_earlier_build_is_never_taken_for_a_fresh_one(case):
    case(route={"why": "stopped"})
    out, stages, _routes = case(stage=lambda name: (2, {"why": "a face could not be meshed"}))
    assert stages == ["surface"] and out["bodyfit"]["wall_stop"]
    assert R.goes_on_from(case.ws) is None


def test_a_mesh_past_the_ceiling_is_kept_and_its_numbers_told(case, monkeypatch):
    monkeypatch.setattr(P, "cell_ceiling", lambda spec=None: 1_000_000)
    out, stages, routes = case(route={**SOUND, "cells": 4_000_000, "quality": {"mesh_ok": True, "cells": 4_000_000}})
    assert out["rc"] == 0 and stages == ["surface", "cubes"] and len(routes) == 1
    past = out["bodyfit"]["past_cell_ceiling"]
    assert past == {"cells": 4_000_000, "ceiling": 1_000_000, "wall_mm": 1.0, "wall_mm_at_ceiling": 2.0}
    assert P.past_ceiling({"wall_m": 1e-3}, 1_000_000) == {}


# ---- the wrapped wall
CHOSEN = {"wrap": {"allowed": True, "chosen": True, "reason": "chosen"}}


def test_a_chosen_wrap_is_made_once_and_its_mesh_built_the_same_way(case):
    out, stages, routes = case(**CHOSEN)
    assert out["rc"] == 0 and stages == ["wrap", "cubes"] and routes == [("P", HX.CUBES)]
    assert out["quality"]["wrap"]["wrapped"]


def test_a_wrap_that_fails_stops_the_build_and_is_not_made_coarser(case):
    out, stages, routes = case(stage=lambda name: (2, {"wrap": {"refused": "it crossed itself"}}), **CHOSEN)
    assert stages == ["wrap"] and routes == [] and out["rc"] != 0
    assert "it crossed itself" in out["bodyfit"]["wall_stop"]["why"]


@pytest.mark.parametrize("largest", [False, True])
def test_a_wrap_out_of_memory_moves_up_a_machine_or_stops_with_its_numbers(case, largest):
    if largest:
        _largest(case.ws)
    exc = subprocess.TimeoutExpired(["wrap"], 600.0)
    exc.out_of_memory, exc.used_gib, exc.limit_gib = True, 29.8, 30.0
    out, stages, _routes = case(stage=lambda name: exc, wrap={**CHOSEN["wrap"], "alpha_min_mm": 0.4})
    assert stages == ["wrap"]
    rec = out["bodyfit"]
    if largest:
        why = rec["wall_stop"]["why"]
        assert "29.8 of 30.0 GB" in why and "wrap size of 0.4 mm" in why and not out.get("out_of_memory")
    else:
        assert out["out_of_memory"] and out["used_gib"] == 29.8 and not rec.get("wall_stop")


def test_layers_past_the_cell_limit_stop_a_wrapped_wall_before_anything_is_filled(case):
    tris = 5_000_000
    out, stages, routes = case(stage=lambda name: (0, {"wrap": {"wall_triangles": tris, "alpha_mm": 0.5}}),
                               **{**CHOSEN, "layers": 8})
    spot = out["bodyfit"]["spot"]
    assert stages == ["wrap"] and routes == [] and spot["kind"] == "memory"
    assert spot["cells"] > spot["limit"] and spot["layers_that_fit"] < 8
    assert f"{spot['limit']:,}-cell limit" in spot["why"]
    assert out["bodyfit"]["wrap"]["past_limit"]["layers_asked"] == 8


def test_a_wrapped_wall_keeps_every_layer_asked_within_the_limit(tmp_path):
    spec, rec = {"layers": 8}, {"wrap": {"wall_triangles": 100_000}}
    assert not WRP.past_limit(tmp_path, spec, rec, []) and spec["layers"] == 8 and "spot" not in rec


def test_the_report_beside_the_case_carries_the_stop(case):
    case(route={"why": "two layer tops cross"})
    rec = json.loads((case.ws / R.REPORT_FILE).read_text())
    assert rec["spot"]["why"] == "two layer tops cross" and rec["no_mesh_why"]
