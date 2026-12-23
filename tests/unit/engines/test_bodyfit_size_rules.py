# Responsibility: Verify the wall's sizes as asked and as told: a wall size asked holds at the sharp edges and only a thin edge or a curve goes finer; the rule named at each finer place is the one that set it; a rebuild whose wall comes out as a finished build's is stopped; the built layer heights (middle, thinnest, where) stand beside the asked ones.
# Boundaries: gmsh in process for one small plate's wall mesh; plain records otherwise.
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import edge_sizing as ES
from meshpipeline.engines.bodyfit import size_rules as SR

WALL = 0.004


def _plate(ws, **spec):
    """The wall stage on a 60 x 40 x 12 mm block with a 2 mm thick, 20 mm wide tab on one end and a 6 mm hole."""
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    gmsh = pytest.importorskip("gmsh")
    ws.mkdir(parents=True, exist_ok=True)
    if not (ws / "body.brep").exists():
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            occ = gmsh.model.occ
            b, tab = occ.addBox(0, 0, 0, 0.06, 0.04, 0.012), occ.addBox(0.06, 0.01, 0, 0.02, 0.02, 0.002)
            hole = occ.addCylinder(0.03, 0.02, -0.01, 0, 0, 0.03, 0.003)
            both, _ = occ.fuse([(3, b)], [(3, tab)])
            occ.cut(both, [(3, hole)])
            occ.synchronize()
            gmsh.write(str(ws / "body.brep"))
        finally:
            gmsh.finalize()
    (ws / "bodyfit_cad.json").write_text(json.dumps({"file": "body.brep", "to_metres": 1.0}))
    (ws / "bodyfit_spec.json").write_text(json.dumps({"wall_m": WALL, "min_m": 0.0001, "curvature_points": 24, "layers": 5,
                                                       "estimated_cells": 100_000, "budget": 4_000_000,
                                                       "wall_area_m2": 0.008, "flow_axis": 0, **spec}))
    assert BM.main([str(ws), "surface", "2"]) == 0
    return json.loads((ws / "bodyfit_surface.json").read_text())


def test_a_wall_size_asked_holds_at_the_sharp_edges(tmp_path):
    rec = _plate(tmp_path / "a", edge_scale=ES.AS_THE_WALL)
    by = {b["what"]: b for b in rec["sizes"]["by"]}
    assert "sharp_edges" not in by
    assert by["thin_edges"]["least_mm"] < 1.3               # (the tab is 2 mm thick: two cells across it)
    assert by["curvature"]["least_mm"] == pytest.approx(2 * np.pi * 3 / 24, rel=0.4)
    assert by.get("none", {"area_pct": 0.0})["area_pct"] < 3.0
    own = _plate(tmp_path / "b")
    assert {b["what"]: b for b in own["sizes"]["by"]}["sharp_edges"]["area_pct"] > 20.0
    assert own["triangles"] > 2 * rec["triangles"]


@pytest.mark.parametrize("asked", [True, False])
def test_the_walls_row_and_its_checklist_line_read_one_number_where_the_size_was_asked(tmp_path, asked):
    """A wall whose edges and blades go finer by the stage's own rules read a quarter of the size asked in
    the row and "not met" in the checklist. Both measure it by area, without the places a rule had to make finer; where those
    are most of the wall and nobody asked for them, it is measured whole and both numbers are said."""
    from meshpipeline.engineer import acceptance as ACC
    from meshpipeline.engineer.mesh_facts import MeshFacts
    from meshpipeline.engineer.routes import built_sizes as BS
    _plate(tmp_path, **({"edge_scale": ES.AS_THE_WALL} if asked else {}))
    got = _wall_arrays(tmp_path)
    rows, facts = [{"id": "C1", "op": "size", "done": True, "note": "4 mm on the wall"}], {"parts": {}, "finer": []}
    BS.onto(facts, rows, case=tmp_path, q={}, plan={}, controls=[{"id": "C1", "op": "size", "where": ["all"], "size_mm": 4}],
            scene_npz=None, arrays=got)
    line = {"id": "A1", "says": "about 4 mm cells on the wall", "target": 4.0, "tolerance_pct": 25,
            "measure": {"what": "element_size", "where": ["all"], "stat": "median"}}
    mesh = MeshFacts({**facts, "cfd": {}}, got)
    v, built, note = ACC.measure(line, mesh, "bodyfit"), facts["wall_sizes"]["built_mm"], rows[0]["note"]
    assert v == pytest.approx(built, rel=1e-3) and ACC.within(line, v) is asked and f"built {built:.3g} mm in the middle" in note
    if asked:
        assert float(np.median(got["H"])) < facts["wall_sizes"]["everywhere_mm"] < built and "its thin edges" in note
        # (a wall built finer or coarser than asked away from those places is still said as it is)
        for k in (0.5, 1.6):
            assert ACC.within(line, ACC.measure(line, MeshFacts({**facts, "cfd": {}}, {**got, "H": got["H"] * k}), "bodyfit")) is False
    else:
        assert "which nobody asked for, made most of it finer" in note and "the finer cells at its sharp edges" in note
        assert mesh.size_where_asked(["all"], 4.0)["mostly_finer"] == pytest.approx(4.0, rel=0.25)


def _wall_arrays(ws):
    """The wall as meshed, as a flow mesh's facts hold it: each triangle's place, size and area (mm)."""
    raw = (ws / "bodyfit_surface.stl").read_bytes()
    p = np.frombuffer(raw[84:], dtype=np.dtype([("n", "<f4", 3), ("p", "<f4", (3, 3)), ("a", "<u2")]))["p"].astype(float)
    return {"C": p.mean(axis=1), "H": np.linalg.norm(p - np.roll(p, 1, axis=1), axis=2).mean(axis=1), "O": np.ones(len(p), int),
            "W": 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)}


def test_only_what_is_thin_is_thin():
    assert ES.edge_size(4.0, None, 0.1, ES.AS_THE_WALL) == 4.0
    assert ES.edge_size(4.0, 40.0, 0.1, ES.AS_THE_WALL) == 4.0
    assert ES.edge_size(4.0, 2.0, 0.1, ES.AS_THE_WALL) == 1.0
    assert ES.edge_size(4.0, 0.01, 0.1, ES.AS_THE_WALL) == 0.25          # (a knife edge asks no less than before)
    assert ES.edge_size(4.0, None, 0.1) == 1.0


def _finished(root, name, rec, plan, ops=(), ok=True):
    b = root / name
    (b / "case").mkdir(parents=True)
    (b / "result.json").write_text(json.dumps({"ok": ok}))
    (b / "job.json").write_text(json.dumps({"controls": list(ops)}))
    (b / "plan.json").write_text(json.dumps(plan))
    (b / "case" / "bodyfit_surface.json").write_text(json.dumps(rec))


def test_a_rebuild_that_gives_the_same_wall_stops_there(tmp_path):
    from meshpipeline.engines.bodyfit import runner as R
    plan = {"wall_m": WALL, "layers": 5, "curvature_points": 24, "edge_scale": 4.0}
    first = _plate(tmp_path / "w", edge_scale=ES.AS_THE_WALL)
    _finished(tmp_path / "builds", "b1", first, plan, [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 4}])
    out = tmp_path / "builds" / "b2"
    out.mkdir()
    # fewer points round a curve where 12 are the least a circle ever gets: nothing on this wall moves
    asked = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 4}, {"id": "C2", "op": "auto_refinement", "on": True}]
    before = SR.finished(out, {**plan, "sharp_edges": True}, asked)
    assert [b["build"] for b in before] == ["b1"]
    again = _plate(tmp_path / "w", edge_scale=ES.AS_THE_WALL, sharp_edges=True)
    rec: dict = {}
    got = R.same_mesh(tmp_path, {SR.BEFORE: before}, rec, again)
    assert got["rc"] != 0 and rec[SR.SAME_AS]["build"] == "b1" and got["bodyfit"] is rec
    # (a fix that goes on from a build meets that build's wall on purpose)
    assert R.same_mesh(tmp_path, {SR.BEFORE: before, R.SF.FIXES: [{"how": "layers"}]}, {}, again) is None
    moved = _plate(tmp_path / "w", edge_scale=ES.AS_THE_WALL, curvature_points=60)
    assert R.same_mesh(tmp_path, {SR.BEFORE: before}, {}, moved) is None
    # another stack, another download or a build that did not finish: nothing to compare with
    assert not SR.finished(out, {**plan, "layers": 8}, asked)
    assert not SR.finished(out, plan, [*asked, {"id": "C3", "op": "exports", "formats": ["fluent"]}])
    _finished(tmp_path / "other", "b1", first, plan, ok=False)
    (tmp_path / "other" / "b2").mkdir()
    assert not SR.finished(tmp_path / "other" / "b2", plan, [])


Q = {"layer_first_layer_m": 1.8e-5, "layer_first_layer_p10_m": 4.2e-6, "layer_first_layer_p90_m": 2.6e-5,
     "layer_first_layer_least_m": 1.5e-6, "layer_first_layer_least_at_m": [0.03, -0.01, 0.02],
     "layer_stack_m": 1.2e-3, "layer_built": {"stack_planned_m": 2.4e-3}, "layer_area_full_pct": 99.5,
     "layer_walls": {"wall": {"area_m2": 1.0, "every_pct": 99.5, "fewer_pct": 0.0, "none_pct": 0.5, "runs_out_pct": 0.5,
                              "fewer_at": [], "none_at": []}}}


def test_the_built_first_layer_is_said_beside_the_asked_one():
    from meshpipeline.engineer.routes import built_sizes as BS
    got = BS.layers(Q, {"first_m": 4e-5, "layers": 14}, None)
    assert got["first_layer_mm"] == {"asked": 0.04, "built": 0.018, "built_over_asked": 0.45, "most_of_the_wall": [0.0042, 0.026],
                                     "thinnest": 0.0015, "thinnest_at_mm": [30.0, -10.0, 20.0]}
    assert got["whole_stack_mm"]["built_over_asked"] == 0.5
    words = BS.layer_words(got)
    assert "0.018 mm in the middle of the wall where 0.04 was asked" in words and "0.0015 at the thinnest" in words
    assert BS.layers({"layer_area_full_pct": 0.0}, {"first_m": 1e-5}, None) is None
    assert "asked" not in BS.layers(Q, {"first_m": 4e-5, "layer_groups": [{"id": "C1"}]}, None)["first_layer_mm"]


def test_opus_is_told_where_the_first_layer_is_thinner_than_asked_and_why(tmp_path):
    from meshpipeline.engineer.routes import built_sizes as BS
    short = {"asked_mm": 0.04, "wall_share": 0.08, "by": [
        {"why": "facing", "wall_share": 0.05, "first_mm": 0.012, "least_mm": 0.004, "at_mm": [1.0, 2.0, 3.0]},
        {"why": "corner", "wall_share": 0.03, "first_mm": 0.02, "least_mm": 0.01, "at_mm": [4.0, 2.0, 3.0]}]}
    (tmp_path / "bodyfit_P.json").write_text(json.dumps({"wall_share_lowered_flat_top": 0.905, "lowered_flat_top_to": 0.5, "first_short": short}))
    q, plan = {**Q, "bodyfit": {"route": "P"}}, {"first_m": 4e-5, "layers": 14, "layer_growth": 1.2}
    facts, rows = {}, [{"id": "C2", "op": "layers", "done": True, "note": "14 layers"}]
    BS.onto(facts, rows, case=tmp_path, q=q, plan=plan, controls=[{"id": "C2", "op": "layers"}], scene_npz=None)
    thin, slow = facts["wall_layers"]["thinner_first"], facts["wall_layers"]["slower_growth"]
    assert thin["wall_pct"] == 8.0 and [r["wall_pct"] for r in thin["by"]] == [5.0, 3.0] and thin["by"][0]["at_mm"] == [1.0, 2.0, 3.0]
    assert "facing it is too near" in thin["by"][0]["why"] and slow["wall_pct"] == 90.5 and "(0.428 mm)" in slow["why"]
    note = rows[0]["note"]
    # (a mesh was built a second time only to set by hand the growth the mesher had taken itself)
    assert slow["growth_asked"] == 1.2 and 1.05 < slow["growth_there"] < 1.15 and "no reason to build again" in slow["building_again"]
    assert "grow more slowly on 90.5% of the wall (about 1.1" in note and "gains nothing" in note
    assert "thinner than asked on 8% of the wall" in note and "0.004 at the thinnest" in note
    from meshpipeline.engines.bodyfit import prism_layers as PL
    assert set(BS.SHORT) == {w for w in PL.SHORT_WHY if w}                    # every reason the builder notes has its words


def test_the_rule_that_set_a_size_is_named_and_no_other():
    from meshpipeline.engineer.routes import built_sizes as BS
    row = {"built_mm": 0.71, "target_mm": 3.0, "finer_by": [
        {"what": "sharp_edges", "area_pct": 61.0, "built_mm": 0.71, "least_mm": 0.7, "at_mm": [0, 0, 0]}]}
    said = BS.size_words(row)
    assert "0.71 mm there, finer than asked" in said and "sharp_edges" in said and "curv" not in said
    assert BS.size_words({"built_mm": 0.71, "target_mm": 3.0}).endswith("no rule was found for it")
    assert BS.size_words({"built_mm": 2.8, "target_mm": 3.0}) == " (built 2.8 mm)"
    # within what holds, and still another number than the one asked: what holds it there is said (5 mm on a 6 mm hole)
    assert "built 4 mm: its own edges take whole cells" in BS.size_words({"built_mm": 4.0, "target_mm": 5.0, "held_by": "whole_cells"})
    assert BS.size_words({"built_mm": 4.95, "target_mm": 5.0, "held_by": "whole_cells"}) == " (built 4.95 mm)"
    assert "coarser than the 3 mm asked" in BS.size_words({"built_mm": 4.4, "target_mm": 3.0})
    assert "the size C7 asked beside it" in BS.size_words({**row, "finer_by": [{**row["finer_by"][0], "what": "asked:C7"}]})


def test_the_wall_size_said_reaches_the_edges_unless_opus_asks_finer_ones():
    from meshpipeline.engineer.routes.hexcore import plan_overrides, wall_triangles
    scene = {"parts": [{"id": "P1"}], "faces": [{"id": "F1", "parts": ["P1"]}], "edges": []}
    base = {"wall_m": 0.01, "far_m": 0.1, "min_m": 1e-4, "layers": 5, "first_m": 1e-4, "layer_growth": 1.2, "edge_m": 3.0,
            "wall_area_m2": 0.1, "estimated_cells": 100_000, "growth_rate": 0.15}
    size = {"id": "C1", "op": "size", "where": ["all"], "size_mm": 3}
    asked = plan_overrides(dict(base), [size], scene, [])
    assert asked["edge_scale"] == ES.AS_THE_WALL
    fine = plan_overrides(dict(base), [size, {"id": "C2", "op": "auto_refinement", "on": True, "what": ["sharp_edges"]}], scene, [])
    assert "edge_scale" not in fine
    curved = plan_overrides(dict(base), [size, {"id": "C2", "op": "auto_refinement", "on": True, "what": ["curvature"],
                                                "points_per_circle": 36}], scene, [])
    assert curved["edge_scale"] == ES.AS_THE_WALL and curved["curvature_points"] == 36
    for other in ([], [{"id": "C1", "op": "count_target", "elements": 5e5}]):      # the mesher's own size, or a count's
        assert plan_overrides(dict(base), other, scene, [])["edge_scale"] == ES.AS_THE_WALL
    assert wall_triangles(asked) < wall_triangles(fine)
