# Responsibility: Prove a mark on a finished shell changes the mesh at the mark, the way asked, and nowhere else (docs/RULES.md VER-shmark1..4): asks sized from what stood there, the finished plan kept, the change made on the finished mesh, and the facts counted.

import os
import signal
import subprocess
import sys
import time

import numpy as np
import pytest
from tests.unit.engines.test_shell_region_tools import _plate, _round_hole_plate

from meshpipeline.engines import shell_mark as SM
from meshpipeline.engines import shell_places as SP
from meshpipeline.engines.gmsh import shell_region_tools as RT
from meshpipeline.sandbox import liveness


def _mark(kind, ordinal=1, centre=(6.0, 6.0, 0.0), r_mm=3.0, **ask):
    return {"ordinal": ordinal, "ask": {"kind": kind, **ask}, "center_m": [v / 1000.0 for v in centre],
            "radius_m": r_mm / 1000.0, "picked": False, "faces": [], "change_of": "J1", "words": kind}


# VER-shmark1: what a relative ask means at the mark

def test_finer_and_coarser_are_shares_of_the_size_measured_there():
    assert SM.resolve({"kind": "finer"}, 2.4) == (1.2, "measured")
    h, _ = SM.resolve({"kind": "finer", "factor": 0.75}, 2.0)       # "a bit finer"
    assert abs(h - 1.4) < 1e-9
    assert SM.resolve({"kind": "coarser"}, 2.4) == (4.8, "measured")
    # (no measured size: the plan's standing size, never the global base)
    assert SM.resolve({"kind": "finer"}, None, 15.4) == (7.7, "planned")


def test_a_typed_size_wins_and_finer_is_never_coarser_than_what_stood():
    assert SM.resolve({"kind": "size", "size_mm": 3.0}, 1.0) == (3.0, "typed")
    h, _ = SM.resolve({"kind": "finer", "factor": 1.2}, 2.0)        # a bad factor still never coarsens
    assert h < 2.0
    h, _ = SM.resolve({"kind": "coarser", "factor": 0.9}, 2.0)
    assert h > 2.0
    assert SM.resolve({"kind": "finer"}, None, None) == (None, "")


def test_a_spot_place_is_sized_in_its_ball_from_the_measured_size_and_no_face_is_resized():
    rows = [{"size_mm": 15.4, "curve_mm": 1.27, "wall_mm": 3.0}, {"size_mm": 15.4, "wall_mm": 3.0}]
    owners = ["Mid_1", "Mid_2"]
    e = {"ask": "refine", "spot_m": [0.001, 0.056, -0.511, 0.0047], "at_mark_mm": 2.4, "quote": "finer here"}
    p = SP.spot_place(0, e, {"id": "F1", "name": "the plate"}, [0], rows, owners)
    assert p["spot"] and p["set_mm"] == 1.2 and p["before_mm"] == 2.4 and p["from"] == "measured"
    assert abs(p["radius_mm"] - 4.7) < 1e-9 and p["mids"] == ["Mid_1"]
    assert rows[0]["size_mm"] == 15.4                                # the plate keeps its size
    # (no measured size: the finest the plan stands at on its faces, its holes' size included)
    q = SP.spot_place(0, {**e, "at_mark_mm": None}, {"id": "F1"}, [0], rows, owners)
    assert q["set_mm"] == 0.635 and q["from"] == "planned"


def test_a_place_asked_finer_never_takes_its_holes_coarser():
    from meshpipeline.engines.gmsh import shell_adapter as sa
    places = {"places": [{"ask": "refine"}, {"ask": "size"}]}
    assert sa._place_ask(places, {"place": 0}) == "refine"
    assert sa._place_ask(places, {"place": 1}) == "size"
    assert sa._place_ask(places, {}) == ""


# VER-shmark3: which changes go the local route

def test_a_change_a_finished_sheet_cannot_take_at_a_place_says_why():
    one = {"marks": [_mark("finer")], "other_notes": 0}
    assert SM.not_there(one) == ""
    assert "could not be read" in SM.not_there(one, parent=False)
    assert "a size or better shapes" in SM.not_there({"marks": [_mark("layers")], "other_notes": 0})


def test_the_graded_size_is_the_edge_spacing_at_the_edge_and_the_target_inside():
    expr = RT.graded_size_expr(1.0, [([(0.0, 0.0)], 4.0)], 1.5)
    assert "4" in expr and "1" in expr and "0.5" in expr


def test_a_finer_hole_is_laid_again_round_with_rings_and_nothing_outside_moves():
    mesh, _n0 = _round_hole_plate()
    mesh = RT._consistent(mesh)
    h = SM.hole_at(mesh, (6.0, 6.0, 0.0), 2.0)
    assert h is not None and h["count"] == 16
    got = RT.apply_tool(mesh, None, "hole_size", {"hole": [h["nodes"][0]], "size_mm": h["spacing_mm"] / 2, "rings": 2})
    assert got.ok, got.note
    after = SM.hole_at(got.mesh, (6.0, 6.0, 0.0), 2.0)
    assert after["count"] == 32
    new, gone = RT.changed_elements(mesh, got.mesh)
    C = SM.centres(mesh)
    # (only elements near the hole were replaced; the plate's far corners are the same elements)
    assert all(np.linalg.norm(C[e][:2] - (6, 6)) < 6.0 for e in gone)
    assert RT._limits(got.mesh)["past"] <= RT._limits(mesh)["past"]


def test_a_spot_asked_coarser_is_redone_on_the_finished_mesh_with_the_rest_frozen():
    mesh = _plate(16, 16, tri_block=((0, 0), (0, 0)))
    mesh = RT._consistent(mesh)
    change = {"marks": [_mark("coarser", centre=(8.0, 8.0, 0.0), r_mm=3.0)], "other_notes": 0}
    new, info = SM.local(mesh, None, change, None)
    if info["marks"][0].get("kept"):
        # (a change that would leave a clean grid with triangles or knots is not kept, said)
        assert "triangles or knots" in info["marks"][0]["why"], info
        return
    assert not SM.flaws_rise(mesh, info["region"], new, RT.changed_elements(mesh, new)[0], info["marks"][0]["laid"])
    fx = SM.facts(mesh, new, change, region=info["region"])
    before, after = fx["marks"][0]["size_mm"]
    assert after > 1.3 * before
    assert fx["changed_outside"] == 0 and fx["rest_kept"]
    assert fx["asked"] == 1


def test_a_hole_asked_finer_is_laid_in_rings_and_rows_with_no_more_triangles():
    # VER-shmark5: the rim at the size asked, rings round it and rows out to a loop of the kept mesh (the count change
    # in 2:1 rows) - no free fill scattering triangles
    mesh, _n0 = _round_hole_plate()
    mesh = RT._consistent(mesh)
    h = SM.hole_at(mesh, (6.0, 6.0, 0.0), 2.0)
    got = RT.apply_tool(mesh, None, "hole_size", {"hole": [h["nodes"][0]], "size_mm": h["spacing_mm"] / 2, "rings": 2})
    assert got.ok, got.note
    assert got.facts["laid"] in SM.LAID_IN_ROWS, got.note
    assert abs(SM.hole_at(got.mesh, (6.0, 6.0, 0.0), 2.0)["count"] - 32) <= 4
    new, gone = RT.changed_elements(mesh, got.mesh)
    assert not SM.flaws_rise(mesh, gone, got.mesh, new, got.facts["laid"])
    assert sum(1 for e in new if e >= len(got.mesh.quads)) <= sum(1 for e in gone if e >= len(mesh.quads))


def test_ring_band_widths_fill_the_depth_and_grow_by_one_ratio():
    best = RT._fill_widths(0.5, 4.0, 1.5)[0]
    step, wid = best
    assert abs(sum(wid) - 4.0) < 1e-6 and step < 1.6
    assert all(b / a <= step + 1e-9 for a, b in zip(wid, wid[1:], strict=False))


def test_better_quality_lays_a_triangle_patch_in_rows_and_says_how():
    # VER-shmark5: rows first; kept only when the area it changed has fewer triangles and knots
    mesh = RT._consistent(_plate(12, 10, tri_block=((4, 8), (3, 7))))
    change = {"marks": [_mark("quality", centre=(6.0, 5.0, 0.0), r_mm=1.5)], "other_notes": 0}
    new, info = SM.local(mesh, None, change, None)
    assert not info["marks"][0].get("kept"), info
    m = info["marks"][0]
    assert m["how"] == "rows" and m["laid"] in SM.LAID_IN_ROWS
    assert len(new.trias) < len(mesh.trias)
    # what is told of it is what the two meshes measure there
    from meshpipeline.engineer.routes.sheet_fea import told_there
    s = m["shape"]
    assert s["flaws"][1] < s["flaws"][0] and s["worst_deg"][0] == round(max(SM._off_ideal(mesh, range(mesh.n_elements))), 1)
    done, said = told_there(m)
    assert done and f"round them there {s['flaws'][0]} -> {s['flaws'][1]}; worst corner angle there {s['worst_deg'][0]:.1f} -> " in said


@pytest.mark.parametrize(("off", "better"), [(0.0, False), (0.0005, False), (0.02, True), (0.3, True)])
def test_shapes_are_told_as_better_only_where_they_measure_better(off, better):
    # (22 Dec: clean rows evened out by a hair were told as "better shapes there", done: 1.9 degrees off before and after)
    mesh = RT._consistent(_plate(12, 10, tri_block=((0, 0), (0, 0))))
    at = int(np.argmin(np.linalg.norm(mesh.xyz - [6.0, 5.0, 0.0], axis=1)))
    mesh.xyz[at] += [off, 0.0, 0.0]
    new, info = SM.local(mesh, None, {"marks": [_mark("quality", centre=(6.0, 5.0, 0.0), r_mm=1.5)], "other_notes": 0}, None)
    from meshpipeline.engineer.routes.sheet_fea import told_there
    m = info["marks"][0]
    done, said = told_there(m)
    assert done is better, said
    if better:
        (w0, w1), (a0, a1) = m["shape"]["worst_deg"], m["shape"]["mean_deg"]
        assert w1 < w0 and f"worst corner angle there {w0:.1f} -> {w1:.1f} degrees" in said and f"{a0:.1f} -> {a1:.1f} on average" in said
    else:
        assert np.array_equal(new.xyz, mesh.xyz) and "were as good already" in said and "worst corner angle" in said


def test_a_spot_asked_finer_on_a_panel_is_a_grid_with_2_to_1_rows_and_no_triangles():
    mesh = RT._consistent(_plate(24, 24, tri_block=((0, 0), (0, 0))))
    change = {"marks": [_mark("finer", centre=(12.0, 12.0, 0.0), r_mm=1.0)], "other_notes": 0}
    new, info = SM.local(mesh, None, change, None)
    assert not info["marks"][0].get("kept"), info
    assert info["marks"][0]["laid"] == "grid", info["marks"][0]
    assert len(new.trias) == 0
    fx = SM.facts(mesh, new, change, region=info["region"])
    before, after = fx["marks"][0]["size_mm"]
    assert after < 0.8 * before and fx["changed_outside"] == 0


def test_a_spot_size_field_at_negative_coordinates_is_read_by_gmsh():
    # VER-shmark5 (lab, sh0001 rebuild): "z--511" killed the shell child (gmsh mathex parse error) - no mesh at all
    import gmsh

    from meshpipeline.engines.gmsh.shell_adapter import spot_size_expr
    expr = spot_size_expr(0.5, 1.4, (-1.0, -2.0, -511.18), 3.0)
    assert "--" not in expr
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("spot")
        gmsh.model.occ.addRectangle(-10, -10, 0, 20, 20)
        gmsh.model.occ.synchronize()
        f = gmsh.model.mesh.field.add("MathEval")
        gmsh.model.mesh.field.setString(f, "F", spot_size_expr(0.5, 1.4, (-1.0, -2.0, -0.5), 3.0))
        gmsh.model.mesh.field.setAsBackgroundMesh(f)
        gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
        gmsh.model.mesh.generate(2)
        assert len(gmsh.model.mesh.getNodes()[0]) > 100
    finally:
        gmsh.finalize()


# VER-shmark6: told as far as it got, never "done" for no change, rows never skewed or one way only

def test_rows_more_skewed_than_the_mesh_allows_are_not_kept():
    import dataclasses
    mesh = RT._consistent(_plate(8, 8, tri_block=((0, 0), (0, 0))))
    ids = list(range(len(mesh.quads)))
    assert RT.skew_rise(mesh, ids, mesh, ids) == ""
    X = mesh.xyz.copy()
    X[:, 0] += 1.2 * X[:, 1]                         # every quad sheared hard: about 50 deg off square
    sheared = dataclasses.replace(mesh, xyz=X)
    assert "skewed" in RT.skew_rise(mesh, ids, sheared, ids)


def test_a_grid_lies_round_the_mark():
    sq = [(0, 0), (4, 0), (4, 4), (0, 4)]
    assert RT._covers(np.array([2.0, 2.0]), sq, 1.0)
    assert RT._covers(np.array([2.0, 2.0]), sq[::-1], 1.0)
    assert not RT._covers(np.array([3.6, 2.0]), sq, 1.0)
    assert not RT._covers(np.array([5.0, 2.0]), sq, 0.0)


def test_a_spot_asked_finer_changes_both_ways_and_coarser_grows_its_block():
    mesh = RT._consistent(_plate(24, 24, tri_block=((0, 0), (0, 0))))
    change = {"marks": [_mark("finer", centre=(12.0, 12.0, 0.0), r_mm=1.0)], "other_notes": 0}
    new, info = SM.local(mesh, None, change, None)
    assert not info["marks"][0].get("kept"), info
    assert "a 12 x 12 grid" in info["marks"][0]["note"], info["marks"][0]["note"]
    change = {"marks": [_mark("coarser", centre=(12.0, 12.0, 0.0), r_mm=3.0)], "other_notes": 0}
    new, info = SM.local(mesh, None, change, None)
    assert not info["marks"][0].get("kept"), info
    fx = SM.facts(mesh, new, change, region=info["region"])
    before, after = fx["marks"][0]["size_mm"]
    assert after > 1.6 * before


def test_the_size_said_is_the_places_own_not_the_rows_round_it():
    mesh = _plate(12, 12)
    here = SM._edge_mean(mesh.xyz, SM._conn(mesh), range(mesh.n_elements))
    C = SM.centres(mesh)
    place = SM._ball(mesh, C, C[mesh.n_elements // 2 + 6], 1.6 * here)
    for by in (2, 3):
        got, info = SM._cut_there(mesh, None, {}, here / by, "typed", here, "", area=place)
        assert info["ok"], info
        assert abs(info["there_mm"][1] - here / by) < 0.02 * here
        new = RT.changed_elements(mesh, got)[0]
        assert SM._edge_mean(got.xyz, SM._conn(got), new) > 1.05 * here / by      # (with the rows round it: not what stands there)


@pytest.mark.parametrize("cut", ["fits", "refused"])
def test_a_size_that_the_new_elements_do_not_have_is_cut_in_place_or_told_as_not_as_asked(monkeypatch, cut):
    """With its neighbours fixed Gmsh laid 5.09 mm where 2.5 mm was asked, on one processor and not on another, and it read "done"
    (22 Dec). Here every new laying comes out as coarse as the old elements, whatever the processor."""
    from meshpipeline.engineer.routes import sheet_fea as SF
    mesh, real = _plate(), SM._apply
    was = SM.size_at(mesh, (6.0, 6.0, 0.0), 3.0)
    ran = []

    def coarse(m, cad, name, args):
        ran.append(name)
        if name == "remesh_sized":
            args = {**args, "size_mm": 0.95 * was}
        elif name == "split_in_place" and cut == "refused":
            return RT.ToolResult(False, m, note="no")
        return real(m, cad, name, args)
    monkeypatch.setattr(SM, "_apply", coarse)
    monkeypatch.setattr(SM, "worse_why", lambda *_a, **_k: "")
    mark = {**_mark("size", size_mm=0.45 * was, typed=True), "box_mm": [2.0, 2.0, -1.0, 10.0, 10.0, 1.0]}
    new, info = SM.local(mesh, None, {"marks": [mark], "other_notes": 0}, None)
    (m,) = info["marks"]
    held = np.flatnonzero(SM._held(SM.centres(new), mark["box_mm"])).tolist()
    now = SM._edge_mean(new.xyz, SM._conn(new), held)
    assert ran[0] == "remesh_sized" and "split_in_place" in ran and m["there_mm"][1] == pytest.approx(now)
    done, said = SF.told_there(m)
    if cut == "fits":
        assert m["laid"] == "split" and done is m["as_asked"] and now < 0.7 * was, (m["there_mm"], said)
    else:
        assert m["laid"] != "split" and not done and SF.off_the_size(m) and said.startswith("not as asked: about "), said
        assert f"{was:.3g} mm -> {now:.3g} mm there ({0.45 * was:.3g} mm asked)" in said, said


def _two_places() -> dict:
    return {"marks": [{**_mark("size", 1, (1.5, 3.0, 0.0), size_mm=0.6, typed=True), "box_mm": [0.0, 0.0, -1.0, 3.0, 6.0, 1.0]},
                      {**_mark("size", 2, (8.5, 3.0, 0.0), size_mm=0.6, typed=True), "box_mm": [7.0, 0.0, -1.0, 10.0, 6.0, 1.0]}], "other_notes": 0}


def _first_place_only(monkeypatch, does) -> list[str]:
    """`does()` before every tool that works at x < 5 mm, in the tool's own process; the names of the tools started."""
    real, start, ran = RT.apply_tool, RT.apply_apart, []

    def tool(mesh, cad, name, args):
        C = SM.centres(mesh)
        at = args.get("centre_mm") or C[[int(e) for e in args.get("region") or args.get("area")]].mean(axis=0)
        if at[0] < 5.0:
            does()
        return real(mesh, cad, name, args)
    monkeypatch.setattr(RT, "apply_tool", tool)
    monkeypatch.setattr(RT, "apply_apart", lambda m, cad, name, args: (ran.append(name), start(m, cad, name, args))[1])
    return ran


def _dies() -> None:
    os.kill(os.getpid(), signal.SIGSEGV)


def _sleeps() -> None:
    time.sleep(600.0)


# (a crash is told as one however long the system takes to write the dead program down: on a busy machine more than 2 s)
@pytest.mark.parametrize("does, says, still_s", [(_dies, "ended by signal 11 (SIGSEGV)", 120.0), (_sleeps, "stood still for 2 s", 2.0)])
def test_a_tool_that_crashes_or_stands_still_ends_its_place_and_says_how(monkeypatch, does, says, still_s):
    """One place is left as it was with how its tool ended, nothing else tried there in its stead; the other place is made."""
    monkeypatch.setattr(liveness, "STILL_S", still_s)
    mesh = _plate()
    ran = _first_place_only(monkeypatch, does)
    new, info = SM.local(mesh, None, _two_places(), None)
    one, two = info["marks"]
    assert one["kept"] and says in one["why"] and "remesh_sized" in one["why"] and "ToolStopped" not in one["why"]
    assert not two.get("kept") and two["there_mm"][1] < two["there_mm"][0]
    first = np.flatnonzero(SM._held(SM.centres(mesh), [0.0, 0.0, -1.0, 3.0, 6.0, 1.0])).tolist()
    assert not set(first) & set(RT.changed_elements(mesh, new)[1]) and ran[:2] == ["remesh_sized", "remesh_sized"]


def test_a_tool_that_works_past_the_silence_is_not_stopped(monkeypatch):
    """It has no clock: busy for three times as long as a silent one is given, in a process it started itself."""
    monkeypatch.setattr(liveness, "STILL_S", 1.0)

    def works() -> None:
        subprocess.run([sys.executable, "-c", "import time\nt = time.time()\nwhile time.time() - t < 3.0: pass"], check=True)
    _first_place_only(monkeypatch, works)
    _new, info = SM.local(_plate(), None, _two_places(), None)
    assert not any(m.get("kept") for m in info["marks"])


def test_a_crash_while_the_nearer_way_is_tried_leaves_what_was_laid(monkeypatch):
    mesh = _plate()
    was = SM.size_at(mesh, (6.0, 6.0, 0.0), 3.0)
    real = SM._apply

    def coarse(m, cad, name, args):
        if name == "split_in_place":
            raise RT.ToolStopped("the tool split_in_place ended by signal 11 (SIGSEGV)")
        return real(m, cad, name, {**args, "size_mm": 0.8 * was})
    monkeypatch.setattr(SM, "_apply", coarse)
    monkeypatch.setattr(SM, "worse_why", lambda *_a, **_k: "")
    mark = {**_mark("size", size_mm=0.45 * was, typed=True), "box_mm": [2.0, 2.0, -1.0, 10.0, 10.0, 1.0]}
    new, info = SM.local(mesh, None, {"marks": [mark], "other_notes": 0}, None)
    (m,) = info["marks"]
    assert not m.get("kept") and m["as_asked"] is False and "SIGSEGV" in m["note"] and RT.changed_elements(mesh, new)[0]
