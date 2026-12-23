"""INT-tmp13: a leak through an unmarked hole in the internal staging is a stop with its place, its width, the passage
and the wall cell there - nothing is closed by code. INT-tmp12 / INT-tmp32: the wrap's way out, placed. Synthetic pipes
only (millimetres)."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from meshpipeline.cad.inside_space import leak_test
from meshpipeline.cad.internal_surface import InternalSurfaceError
from meshpipeline.engines.bodyfit import leak_facts as LF

R, L, N, DZ = 50.0, 400.0, 64, 2.5
PATCHES = [{"name": "in", "type": "inlet", "diameter_mm": 100.0, "near_mm": [0, 0, 0]},
           {"name": "out", "type": "outlet", "diameter_mm": 100.0, "near_mm": [0, 0, L]},
           {"name": "wall", "type": "wall"}]


def _pipe(hole_segments: int, hole_rings: int):
    """A pipe (radius 50, 400 long, along z) capped at both ends, with a hole of `hole_segments` x `hole_rings` cells
    cut in its side at mid-length, facing +x."""
    M = int(L / DZ)
    ang = 2 * math.pi * (np.arange(N) + 0.5 - hole_segments / 2.0) / N
    ring = lambda k: np.stack([R * np.cos(ang), R * np.sin(ang), np.full(N, k * DZ)], axis=1)  # noqa: E731
    T = []
    mid = M // 2 - hole_rings // 2
    for k in range(M):
        a, b = ring(k), ring(k + 1)
        for j in range(N):
            if j < hole_segments and mid <= k < mid + hole_rings:
                continue
            j2 = (j + 1) % N
            T += [[a[j], a[j2], b[j2]], [a[j], b[j2], b[j]]]
    lids = np.zeros(len(T) + 2 * N, bool)
    lids[len(T):] = True
    for z in (0.0, L):
        r = ring(int(z / DZ))
        c = np.array([0, 0, z])
        T += [[c, r[j], r[(j + 1) % N]] for j in range(N)]
    tri = np.asarray(T, float)
    V, inv = np.unique(tri.reshape(-1, 3), axis=0, return_inverse=True)
    return V, inv.reshape(-1, 3), lids


def _stop_of(hole_segments: int, hole_rings: int) -> InternalSurfaceError:
    """The surface staging's stop for that pipe, as cad/internal_surface raises it (the leak test's own reading)."""
    V, F, lids = _pipe(hole_segments, hole_rings)
    leak, _f = leak_test(V, F, np.array([0.0, 0.0, L / 2]), cells=2_000_000, lids=lids)
    assert leak is not None
    err = InternalSurfaceError("the closed fluid boundary leaks")
    err.leak = {"at_mm": [float(v) for v in leak.point], "width_mm": float(leak.width),  # type: ignore[attr-defined]
                "passage_mm": float(leak.passage)}
    return err


@pytest.mark.parametrize("hole,narrow", [((1, 2), True), ((6, 12), False)])
def test_a_side_hole_of_any_width_is_told_and_nothing_is_closed(tmp_path, hole, narrow):
    stop = _stop_of(*hole)                                           # about 5 x 5 mm, and about 29 x 30 mm
    got = LF.facts_of(tmp_path, stop, PATCHES)
    assert got is not None
    words, facts = got
    assert abs(facts["at_mm"][0][0] - R) < 5.0 and facts["width_mm"] == pytest.approx(stop.leak["width_mm"], abs=1e-3)
    assert (facts["width_mm"] < facts["wall_cell_mm"]) is narrow and facts["found_by"] == "staging"
    assert "not marked as an opening" in words and "the wall cells there are about" in words
    assert not any(w in words.lower() for w in ("mark it", "reply", "closed", "should"))
    assert not [f for f in tmp_path.iterdir() if f.is_file()]        # nothing written: no hole closed, nothing staged again


def test_any_other_stop_is_no_leak(tmp_path):
    assert LF.facts_of(tmp_path, InternalSurfaceError("the surface passes through itself"), PATCHES) is None


def test_wall_cell_is_the_plans_law_on_the_passage_beside_the_hole():
    from meshpipeline.engines.bodyfit import internal_plan as IP
    cell, _why = LF.wall_cell_mm(50.0, PATCHES)
    assert cell == pytest.approx(2 * 50.0 / IP.CELLS_ACROSS)
    assert LF.wall_cell_mm(5000.0, PATCHES)[0] == pytest.approx(100.0 / IP.CEILING_DIVISIONS)
    assert LF.wall_cell_mm(None, PATCHES)[0] == pytest.approx(100.0 / IP.FLOOR_DIVISIONS)
    assert LF.wall_cell_mm(50.0, [{"name": "wall", "type": "wall"}])[0] is None


def test_the_wraps_leak_refusal_is_read_from_its_report(tmp_path):
    words = "The fluid inside your part gets out through a hole that is not marked as an opening."
    (tmp_path / "inside_wrap_report.json").write_text(json.dumps(
        {"refused": "leak", "users": True, "words": words,
         "record": {"refusal": {"at": [1.0, 2.0, 3.0], "width_mm": 6.0, "lid": None}}}))
    got = LF.leak_of(tmp_path, InternalSurfaceError(words))
    assert got is not None and got["from"] == "wrap" and got["width_mm"] == 6.0 and got["at_mm"] == [1.0, 2.0, 3.0]
    assert LF.leak_of(tmp_path, InternalSurfaceError("something else entirely")) is None
    (tmp_path / "inside_wrap_report.json").write_text(json.dumps(
        {"refused": "leak", "users": True, "words": words,
         "record": {"refusal": {"at": [1.0, 2.0, 3.0], "width_mm": 6.0, "lid": "out"}}}))
    assert LF.leak_of(tmp_path, InternalSurfaceError(words)) is None   # past an opening's own lid: not a hole


def _wrap_left_no_place(tmp_path, hole_segments: int, hole_rings: int, *, lid_at_hole: bool = False):
    """The inside wrap's leak refusal with no place (its coarser wraps and its grid gave none), its soup and seeds in
    its work folder as the wrap leaves them."""
    from meshpipeline.cad.alpha_wrap.inside_stage import WORK_DIR
    from meshpipeline.cad.alpha_wrap.mesh_ops import write_stl
    V, F, lids = _pipe(hole_segments, hole_rings)
    wd = tmp_path / WORK_DIR
    wd.mkdir()
    write_stl(wd / "inside_soup.stl", V, F)
    np.savetxt(wd / "inside_seeds.xyz", np.array([[0.0, 0.0, 5.0], [0.0, 0.0, L - 5.0]]))
    (wd / "inside_wrap_record.json").write_text(json.dumps({"part_triangles": int((~lids).sum())}))
    ops = {"in": {"centre_mm": [0, 0, 0], "normal": [0, 0, -1], "half_mm": 50.0, "lid_radius_mm": 75.0},
           "out": {"centre_mm": [0, 0, L], "normal": [0, 0, 1], "half_mm": 50.0, "lid_radius_mm": 75.0}}
    if lid_at_hole:          # a third opening marked right on the hole: the way out is past its lid
        ops["side"] = {"centre_mm": [R, 0, L / 2], "normal": [1, 0, 0], "half_mm": 15.0, "lid_radius_mm": 22.5}
    words = "The fluid inside your part gets out through a hole that is not marked as an opening."
    (tmp_path / "inside_wrap_report.json").write_text(json.dumps(
        {"refused": "leak", "users": True, "words": words,
         "record": {"alpha_mm": 1.0, "openings": ops,
                    "refusal": {"from_opening": "in", "lid": None, "at": None, "width_mm": None}}}))
    return InternalSurfaceError(words)


def test_a_way_out_the_wrap_could_not_place_is_placed_by_the_flood_on_its_own_soup(tmp_path):
    """INT-tmp32: the wrap's leak refusal carried no place, so the stop had no place. The
    flood leak test on the wrap's own soup places it."""
    got = LF.leak_of(tmp_path, _wrap_left_no_place(tmp_path, 6, 12))
    assert got is not None and got["from"] == "wrap" and got["placed_by"] == LF.RULE_PLACED == "INT-tmp32"
    assert abs(got["at_mm"][0] - R) < 10.0 and abs(got["at_mm"][2] - L / 2) < 20.0
    assert 10.0 < got["width_mm"] < 45.0 and got["passage_mm"] is not None


def test_a_placed_wrap_way_out_is_told_the_same_way(tmp_path):
    got = LF.facts_of(tmp_path, _wrap_left_no_place(tmp_path, 6, 12), PATCHES)
    assert got is not None and got[1]["found_by"] == "wrap" and abs(got[1]["at_mm"][0][0] - R) < 10.0


def test_an_unplaced_way_out_found_at_an_openings_own_lid_is_not_a_hole(tmp_path):
    assert LF.leak_of(tmp_path, _wrap_left_no_place(tmp_path, 6, 12, lid_at_hole=True)) is None
    assert LF.past_a_lid([R, 0.0, L / 2 + 3.0], {"alpha_mm": 1.0, "openings": {
        "side": {"centre_mm": [R, 0, L / 2], "normal": [1, 0, 0], "half_mm": 15.0, "lid_radius_mm": 22.5}}})
    assert not LF.past_a_lid([R, 0.0, L / 2], {"alpha_mm": 1.0, "openings": {}})


def test_a_sealed_soup_leaves_the_unplaced_stop_as_it_came(tmp_path):
    assert LF.leak_of(tmp_path, _wrap_left_no_place(tmp_path, 0, 0)) is None


@pytest.mark.parametrize("inside_mm", [0.05, 2.0])
def test_the_wraps_way_out_has_a_place_from_a_seed_beside_its_lid(inside_mm):
    """b001_075: the wrap's seeds stand just inside their lids. leak_neck searched only clearances up to the seed's own,
    so a hole wider than twice that gave no place at all (and a seed in a wall cube gave none either) - now it starts
    on the seed's own side and climbs to the passage's middle first."""
    from meshpipeline.cad.alpha_wrap.inside import leak_neck
    V, F, _l = _pipe(6, 12)
    got = leak_neck(V[F], np.array([0.0, 0.0, inside_mm]), cells=2_000_000)
    assert got is not None
    at, width = got
    assert abs(float(at[0]) - R) < 10.0 and abs(float(at[2]) - L / 2) < 15.0
    assert 10.0 < width < 45.0
