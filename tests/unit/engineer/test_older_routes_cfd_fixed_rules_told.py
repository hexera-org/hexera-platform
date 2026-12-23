# Responsibility: Verify THE CFD ENGINES' OWN FIXED RULES ARE TOLD TO OPUS (clean-out wave 3 G2, cfd R8 / R9, lead
#   decision 4): before Opus decides, the hex core's defaults name the rooms behind narrow openings it takes out
#   (enclosed_air.OPENING_CELLS), the wall re-meshed coarser (bodyfit_mesh.WALL_REFITS / REFIT_AT) and the default wall
#   cell's coarsening (plan.MAX_COARSEN), with their numbers read from the engine; after the build its facts say a
#   wall refit happened; the plan line says the planner's coarsening while it stands; Netgen's plan line gives its sizes
#   as built (EDGE_PER_H) and its shortest edge; a VMTK wall size under its finest share of the radius is said clamped.
# Boundaries: the route helpers and the planners' words on plain data; no mesher runs.
from __future__ import annotations

import json

from meshpipeline.engineer.routes import hexcore as HC
from meshpipeline.engineer.routes.vmtk_cfd import VmtkCfd
from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import enclosed_air as EA
from meshpipeline.engines.bodyfit import plan as BP
from meshpipeline.engines.netgen import plan as NP

SCENE = {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}]}


# ------------------------------------------------------------------- before the plan step: what Opus is told up front
def test_the_hex_core_defaults_name_its_fixed_rules_with_the_engines_own_numbers():
    d = HC.mesher_defaults([0, 0, 0, 1000, 400, 300])
    assert d["enclosed_rooms"]["opening_cells"] == EA.OPENING_CELLS
    assert d["wall_refits"]["max"] == BM.WALL_REFITS and d["wall_refits"]["cells_at"] == BM.REFIT_AT
    assert d["default_wall_coarsening"]["max_factor"] == BP.MAX_COARSEN
    for k in ("enclosed_rooms", "wall_refits", "default_wall_coarsening"):
        assert d[k]["rule"], k
    # no box yet (before the part is read): the same rules, still told
    assert HC.mesher_defaults(None)["enclosed_rooms"]["opening_cells"] == EA.OPENING_CELLS


def test_opus_is_told_the_wall_size_holds_at_the_edges_and_how_to_ask_finer_ones():
    """The external fan, 22 Dec: "about 6.25 mm wall cells" went on the card from the default, and most of the wall was built at
    1.5 mm by the edge rule, which no word before the build named."""
    from meshpipeline.engineer.routes import hexcore_internal as HI
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    d = HC.mesher_defaults([0, 0, 0, 80, 370, 400])
    wall, edge = d["wall_cell_mm"]["value"], d["sharp_edges"]
    # the wall's own cell, set or not, which the build keeps (engines/test_bodyfit_size_rules)
    assert edge["of_the_wall_cell"] == 1.0 and ES.edge_size(wall, None, 0.0, ES.AS_THE_WALL) == wall
    # ...and what the finer ones cost when it asks for them, in this part's own numbers
    assert f"{ES.edge_size(wall, None, 0.0):.4g} mm" in edge["rule"] and "set_automatic_refinement" in edge["rule"]
    assert HI.internal_defaults()["sharp_edges"] == HC.mesher_defaults(None)["sharp_edges"]


# ------------------------------------------------------------------------------------- after the build: its facts
def test_a_wall_refit_inside_the_build_is_in_its_facts(tmp_path):
    (tmp_path / "case").mkdir()
    assert "wall_refit" not in HC.build_choices(tmp_path, {})
    (tmp_path / "case" / "bodyfit_surface.json").write_text(json.dumps(
        {"wall_refits": 2, "wall_refit_words": "the small curved details of your part were meshed coarser"}))
    got = HC.build_choices(tmp_path, {})["wall_refit"]
    assert got == {"passes": 2, "words": "the small curved details of your part were meshed coarser"}
    # the internal wall stage's record, with no words of its own: still said
    (tmp_path / "case" / "bodyfit_surface.json").unlink()
    (tmp_path / "case" / "bodyfit_isurface.json").write_text(json.dumps({"wall_refits": 1}))
    assert "meshed again 1 time with its small details coarser" in HC.build_choices(tmp_path, {})["wall_refit"]["words"]


def _plan(**kw):
    base = {"wall_m": 0.008, "wall_why": "the body's largest extent over 128", "far_m": 0.5, "layer_words": "5 layers",
            "estimated_cells": 19_000_000}
    return {**base, **kw}


def test_the_plan_line_says_the_planners_coarsening_while_it_stands():
    words = "the wall cells were made 2 times coarser (4 mm to 8 mm): at 4 mm this part needs about 60 M cells"
    said = BP.plan_words(_plan(coarsened=words, coarsened_m=0.008))
    assert "The wall cells were made 2 times coarser" in said
    # the engineer's own size over the plan: the coarsening no longer stands, and is not said
    assert "coarser" not in BP.plan_words(_plan(wall_m=0.004, wall_why="the engineer's size on the wall",
                                                coarsened=words, coarsened_m=0.008))
    assert "coarser" not in BP.plan_words(_plan())


def test_netgens_plan_line_gives_the_sizes_as_built_and_its_shortest_edge():
    plan = {"cells_across": 16.0, "h_narrow_m": 0.002, "maxh_m": 0.003, "layers": 0, "estimated_cells": 650_000, "edge_per_h": NP.EDGE_PER_H}
    said = NP.plan_words(plan)
    assert "every cell about 3 mm, as it was set" in NP.plan_words({**plan, "edge_per_h": 1.0})
    assert f"{0.002 * NP.EDGE_PER_H * 1e3:.3g}-{0.003 * NP.EDGE_PER_H * 1e3:.3g} mm as built" in said
    assert f"{NP.EDGE_PER_H:g} times smaller" in said and f"{NP.MIN_EDGE_SHARE:g} of the smallest" in said


def test_a_vmtk_wall_size_under_its_finest_share_is_said_clamped(tmp_path):
    from meshpipeline.engines.vmtk.vmtk_runner import EDGE_LENGTH_FACTOR_MIN
    (tmp_path / "vmtk_staging.json").write_text(json.dumps({"radius_m": {"median": 0.01}}))
    route = VmtkCfd("part.step", 1.0, base="", state={"intake_patches": []}, job_id="j")
    applied: list = []
    s = route.spec(tmp_path, [{"id": "C1", "op": "size", "size_mm": 0.1, "where": ["all"]}], SCENE, applied, [])
    assert s["edge_length_factor"] == EDGE_LENGTH_FACTOR_MIN
    assert "clamped: 0.1 mm asked" in applied[0]["note"]
    applied.clear()
    route.spec(tmp_path, [{"id": "C1", "op": "size", "size_mm": 2.0, "where": ["all"]}], SCENE, applied, [])
    assert "clamped" not in applied[0]["note"]
