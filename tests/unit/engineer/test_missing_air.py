# Responsibility: Verify that air of the CAD a finished flow mesh has no cells in is found, with its places (22 Dec: a mesh
#                 of a blower without the air between half of its blades passed every check): round a part, in a passage behind
#                 a thin blade and in a gap far thinner than the cells; nothing on a sound mesh; a sealed hollow told as closed
#                 off; flow inside a part said as not measured; and that it reaches Opus as a miss and a spot, and the delivered record.
# Boundaries: hand-built walls of blocks (no mesher, no gmsh, no model).
# Collaborates with: meshpipeline.engineer.missing_air, picture_set, session, meshpipeline.engines.cfd_engineer,
#                    meshpipeline.engineer.routes.hexcore (the mesh's ends).
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.engineer import missing_air as AIR
from meshpipeline.engineer import picture_set as PS
from meshpipeline.engineer.ready_mesh import SAID_ONLY
from meshpipeline.engineer.session import EngineerSession
from meshpipeline.engines import cfd_engineer as CE


def _skin(full, lines):
    """The faces between the full and the empty blocks of a grid (its lines along x, y, z), turned out of the empty ones:
    (nodes, quads, which of six directions each faces)."""
    full = np.pad(full, 1)
    quads, facing = [], []
    for ax in range(3):
        step = np.diff(full.astype(int), axis=ax)
        for way in (1, -1):                                   # (1: air before the solid along the axis)
            i = np.argwhere(step == way) - np.array([1 if a != ax else 0 for a in range(3)])
            u, v = [a for a in range(3) if a != ax]
            c = np.repeat(i[:, None], 4, axis=1)
            for k, (du, dv) in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))):
                c[:, k, u] += du
                c[:, k, v] += dv
            if (way == 1) != (ax != 1):
                c = c[:, ::-1]
            quads.append(c)
            facing.append(np.full(len(c), 2 * ax + (way == 1) + 1))
    q = np.concatenate(quads)
    nodes, at = np.unique(q.reshape(-1, 3), axis=0, return_inverse=True)
    X = np.column_stack([np.asarray(lines[a], float)[nodes[:, a]] for a in range(3)])
    return X, at.reshape(-1, 4), np.concatenate(facing)


def _tris(Q):
    return np.concatenate([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]])


def _scene(solid, lines):
    X, Q, facing = _skin(solid, lines)
    lo, hi = X.min(axis=0), X.max(axis=0)
    return SimpleNamespace(X=X, T=_tris(Q), F=np.tile(facing, 2), facts={"loaded": {"surface": True}}, path="",
                           diag=float(np.linalg.norm(hi - lo)), box=[*lo, *hi], by_id={},
                           nearest=lambda p: {"face": "F1", "point_mm": list(p)})


def _mesh(solid, lines, facts=None):
    """A mesh round the part whose wall is the skin of `solid`, and its far field."""
    X, Q, _f = _skin(solid, lines)
    size = np.linalg.norm(X[Q] - np.roll(X[Q], 1, axis=1), axis=2).mean(axis=1)
    lo, hi = X.min(axis=0), X.max(axis=0)
    long = float(np.linalg.norm(hi - lo))
    OX, OQ, _f = _skin(np.ones((1, 1, 1), bool), [[lo[a] - 2 * long, hi[a] + 2 * long] for a in range(3)])
    return SimpleNamespace(MX=X, MT=_tris(Q), C=X[Q].mean(axis=1), H=size, OX=OX, OT=_tris(OQ[:, ::-1]), wall=True,
                           facts={"cfd": {}, **(facts or {})})


def _lines(*n, h=1.0):
    return [np.arange(k + 1) * h for k in n]


def _slotted(wide=4):
    """A block of 30 x 20 x 16 mm with a slot through it from the top, `wide` mm wide and 12 deep; and the same without."""
    block = np.ones((30, 20, 16), bool)
    slot = block.copy()
    slot[13:13 + wide, :, 4:] = False
    return slot, block, _lines(30, 20, 16)


def test_the_skin_is_turned_out_of_the_air():
    X, Q, _f = _skin(np.ones((2, 3, 4), bool), _lines(2, 3, 4))
    t = X[_tris(Q)]
    assert np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6 == pytest.approx(-24.0)


def test_a_passage_left_without_cells_is_found_with_its_place_size_and_faces():
    slot, block, lines = _slotted()
    got = AIR.measure(_scene(slot, lines), _mesh(block, lines))
    assert got["places_found"] == 1 and got["closed_off"] == []
    one = got["places"][0]
    x, y, z = one["at_mm"]
    assert 13 < x < 17 and 0 < y < 20 and 4 < z < 16                       # (in its air, not on a wall)
    assert one["wide_mm"] == pytest.approx(4.0) and one["volume_mm3"] == pytest.approx(4 * 20 * 12, rel=0.1)
    assert one["cells_across"] == pytest.approx(4.0) and 5 < one["deep_mm"] < 16
    assert len(one["faces"]) == 3                                          # (its two sides and its floor)


def test_nothing_is_said_of_a_sound_mesh():
    slot, _block, lines = _slotted()
    got = AIR.measure(_scene(slot, lines), _mesh(slot, lines))
    assert got["places"] == [] and got["places_found"] == 0 and got["closed_off"] == [] and AIR.brief(got) is None


def test_a_wall_that_rounds_a_corner_off_by_a_cell_is_no_lost_air():
    slot, _block, lines = _slotted(6)
    rounded = slot.copy()
    rounded[13, :, 4] = rounded[18, :, 4] = True
    assert AIR.measure(_scene(slot, lines), _mesh(rounded, lines))["places"] == []


def test_the_cells_behind_a_thin_blade_do_not_count_for_its_bare_side():
    # blades 0.2 mm thick, 3 mm apart, 1 mm cells: every second passage empty, cells on the other side of each blade
    x = np.concatenate([[0.0], np.cumsum([1, 1, 1, 0.2] * 5)])
    solid = np.zeros((20, 15, 12), bool)
    solid[3::4] = True
    solid[:, :, 0] = True
    lines = [x, np.arange(16.0), np.arange(13.0)]
    filled = solid.copy()
    filled[4:7], filled[12:15] = True, True
    got = AIR.measure(_scene(solid, lines), _mesh(filled, lines))
    assert got["places_found"] == 2
    assert sorted(v["at_mm"][0] for v in got["places"]) == pytest.approx([4.7, 11.1], abs=1.5)
    assert all(v["wide_mm"] == pytest.approx(3.0) and v["volume_mm3"] == pytest.approx(3 * 15 * 11, rel=0.1)
               for v in got["places"])


def test_a_gap_far_thinner_than_the_cells_is_found():
    # two blocks 0.05 mm apart, in 1 mm cells
    lines = [np.concatenate([np.arange(11.0), 10.05 + np.arange(11.0)]), np.arange(13.0), np.arange(13.0)]
    apart = np.ones((21, 12, 12), bool)
    apart[10] = False
    got = AIR.measure(_scene(apart, lines), _mesh(np.ones_like(apart), lines))
    assert got["places_found"] == 1 and got["places"][0]["wide_mm"] == pytest.approx(0.05)
    assert got["places"][0]["volume_mm3"] == pytest.approx(0.05 * 144, rel=0.15)


def test_a_sealed_hollow_is_told_as_closed_off_and_is_no_miss():
    block = np.ones((16, 16, 16), bool)
    hollow = block.copy()
    hollow[5:11, 5:11, 5:11] = False
    got = AIR.measure(_scene(hollow, _lines(16, 16, 16)), _mesh(block, _lines(16, 16, 16)))
    assert got["places"] == [] and len(got["closed_off"]) == 1
    assert got["closed_off"][0]["volume_mm3"] == pytest.approx(216, rel=0.1)
    assert AIR.brief(got)["closed_off"] and AIR.misses({AIR.KEY: got}) == []


def _manifold():
    """A block with a channel through it along x and a branch up to the top; the air in it, and in the channel alone."""
    block = np.ones((30, 12, 20), bool)
    channel, both = np.zeros_like(block), np.zeros_like(block)
    channel[:, 4:8, 3:7] = both[:, 4:8, 3:7] = True
    both[13:17, 4:8, 3:] = True
    return block & ~both, channel, both, _lines(30, 12, 20)


def _inside(air, lines):
    """The mesh of the air in a part: it ends, without a wall, where that air meets the part's own box."""
    round_ = [np.concatenate([[v[0] - 1], v, [v[-1] + 1]]) for v in lines]
    X, Q, _f = _skin(~np.pad(air, 1), round_)
    lo, hi = np.array([v[0] for v in lines]), np.array([v[-1] for v in lines])
    c = X[Q].mean(axis=1)
    its = (c > lo - 0.5).all(axis=1) & (c < hi + 0.5).all(axis=1)          # (not the outer skin of the grid itself)
    end = its & ((np.abs(c - lo) < 1e-9) | (np.abs(c - hi) < 1e-9)).any(axis=1)
    wall = its & ~end
    return SimpleNamespace(MX=X, MT=_tris(Q[wall]), C=c[wall], H=np.ones(int(wall.sum())), OX=X, OT=_tris(Q[end]), wall=True,
                           facts={"cfd": {}})


def test_flow_inside_a_part_is_said_as_not_measured_and_is_no_miss():
    part, channel, _both, lines = _manifold()
    mesh = _inside(channel, lines)
    mesh.facts[AIR.KEY] = got = AIR.measure(_scene(part, lines), mesh)
    assert got == {"not_measured": AIR.INSIDE} and AIR.misses(mesh.facts) == [] and CE.final_check({}, mesh.facts) == []
    assert "inside a part" in AIR.brief(got)["not_measured"]
    # and by what the route wrote, whatever ends the mesh has
    slot, block, lines = _slotted()
    assert AIR.measure(_scene(slot, lines), _mesh(block, lines, facts={"cfd": {"flow": "internal"}}))["not_measured"]


def test_a_2d_mesh_is_not_measured():
    slot, block, lines = _slotted()
    assert AIR.measure(_scene(slot, lines), _mesh(block, lines, facts={"one_cell_deep_along": 1})) is None


def test_it_is_a_miss_with_its_place_and_a_spot_to_look_at():
    slot, block, lines = _slotted()
    scene, mesh = _scene(slot, lines), _mesh(block, lines)
    mesh.facts[AIR.KEY] = got = AIR.measure(scene, mesh)
    rows = CE.final_check({}, mesh.facts)
    assert len(rows) == 1 and rows[0][SAID_ONLY] and rows[0]["measured"] == got["places"][0]["volume_mm3"]
    assert "4 mm wide" in rows[0]["what"] and rows[0]["where"]["at_mm"] == got["places"][0]["at_mm"]
    assert rows[0]["where"]["touches"] == got["places"][0]["faces"]
    spot = next(s for s in PS.spots(scene, mesh, [], {}, fea=False) if s["kind"] == PS.AIR_KIND)
    assert spot["cut"]["centre_mm"] == got["places"][0]["at_mm"] and spot["cut"]["radius_mm"] > 12
    # a mesh with all its air says nothing
    assert CE.final_check({}, {AIR.KEY: AIR.measure(scene, _mesh(slot, lines))}) == []


def test_places_past_the_listed_ones_are_added_up():
    place = {"at_mm": [0, 0, 0], "size_mm": [1, 1, 1], "volume_mm3": 2.0, "cell_mm": 1.0}
    rows = AIR.misses({AIR.KEY: {"places": [place], "places_found": 4, "volume_mm3": 5.0}})
    assert [r["measured"] for r in rows] == [2.0, 3.0] and "3 more places" in rows[1]["what"]


def test_the_session_measures_every_flow_mesh_and_keeps_it(tmp_path):
    slot, block, lines = _slotted()
    mesh = _mesh(block, lines)
    mesh.path = tmp_path / "mesh_facts.json"
    mesh.path.write_text(json.dumps(mesh.facts))
    s = EngineerSession.__new__(EngineerSession)
    s._ensure_scene = lambda: _scene(slot, lines)
    s._air_vs_cad(mesh)
    assert mesh.facts[AIR.KEY]["places_found"] == 1
    assert json.loads(mesh.path.read_text())[AIR.KEY]["places_found"] == 1
    assert s._numbers(SimpleNamespace(facts=mesh.facts, summary=dict))[AIR.KEY]["places"]
    # a measure that breaks is said as not measured, never as nothing found
    s._ensure_scene = lambda: 1 / 0
    broken = _mesh(slot, lines)
    broken.path = mesh.path
    s._air_vs_cad(broken)
    assert s._numbers(SimpleNamespace(facts=broken.facts, summary=dict))[AIR.KEY]["not_measured"]
