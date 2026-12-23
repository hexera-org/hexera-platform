# Responsibility: Verify the stored inside of a flow mesh (engines/flow_section.py): at every place of the plane it gives
#   exactly the faces between a kept cell and a cut-away one, with their real corners, their layers and their figures.
# Boundaries: small generated meshes read back by a reader of the tests' own; the page is tests/ui/test_section_flow.py's.
from __future__ import annotations

import json
import logging

import numpy as np
import pytest
from scipy.spatial import cKDTree
from tests.flow_grid_case import layered, write_flow_grid
from tests.flow_section_readback import Inside

from meshpipeline.engines import cfd_cell_measures as CM
from meshpipeline.engines import flow_section as FS
from meshpipeline.render.face_quality import cells_of

ROUND_A_BODY = {"xs": np.linspace(0, 10, 11), "ys": np.linspace(0, 8, 9), "zs": np.linspace(0, 6, 7),
                "body": ((4, 6), (3, 5), (2, 4))}
A_CHANNEL = {"xs": np.linspace(0, 1, 13), "ys": layered(0.2, 0.004, 3, 5), "zs": layered(0.2, 0.004, 3, 5)}


def _made(tmp_path, **grid):
    g = write_flow_grid(tmp_path, **grid)
    said = FS.write(tmp_path)
    assert said and said["cells"] == g["cells"] and said["bytes"] == (tmp_path / FS.INSIDE_FILE).stat().st_size
    m = CM.read_polymesh(tmp_path / "constant" / "polyMesh")
    centres, figures = cells_of(m)
    return g, Inside(tmp_path / FS.INSIDE_FILE), centres, figures


def _same_faces(got: np.ndarray, want: np.ndarray, near: float) -> None:
    """Both (n, 4, 3): the same faces, in whatever order, corner for corner."""
    assert len(got) == len(want)
    if len(want):
        away, at = cKDTree(got.mean(axis=1)).query(want.mean(axis=1))
        assert len(set(at)) == len(want) and away.max() <= near
        assert np.abs(got[at] - want).max() <= near


@pytest.mark.parametrize("grid", [ROUND_A_BODY, {**A_CHANNEL, "shake": 0.2}], ids=["round a body", "a channel"])
def test_a_cut_is_the_faces_between_kept_cells_and_the_others(tmp_path, grid):
    g, inside, centres, figures = _made(tmp_path, **grid)
    ni, own, nei = len(g["neighbour"]), g["owner"][:len(g["neighbour"])], g["neighbour"]
    corners = g["points"][g["faces"][:ni]]
    drawn = 0
    for k, axis in enumerate(inside.head["axes"]):
        for p in (0, 1, 9_000, 20_011, 32_768, 47_777, 65_000, FS.POSITIONS - 1):
            at = axis["lo"] + (axis["hi"] - axis["lo"]) * p / (FS.POSITIONS - 1)
            kept = centres[:, k] <= at + 1e-12
            on = np.flatnonzero(kept[own] != kept[nei])
            faces = inside.cut(k, p)
            shortest = min(np.diff(v).min() for v in (grid["xs"], grid["ys"], grid["zs"]))
            _same_faces(np.array([f["points"] for f in faces]).reshape(-1, 4, 3), corners[on], shortest / 100)
            drawn += len(on)
    assert drawn > 200


def test_the_two_sides_of_a_face_have_their_own_cells_figures(tmp_path):
    g, inside, centres, figures = _made(tmp_path, **{**A_CHANNEL, "shake": 0.25})
    own, nei = g["owner"][:len(g["neighbour"])], g["neighbour"]
    middle = g["points"][g["faces"][:len(nei)]].mean(axis=1)
    assert [k for k, _levels in inside.head["figures"]] == list(figures)
    for k in range(3):
        for f in inside.cut(k, 30_000):
            i = int(np.argmin(np.linalg.norm(middle - f["points"].mean(axis=0), axis=1)))
            low, high = sorted((own[i], nei[i]), key=lambda c: centres[c, k])
            for key, levels in inside.head["figures"]:
                gap = np.diff(levels).max()
                assert abs(f["figures"][key][0] - figures[key][low]) <= gap
                assert abs(f["figures"][key][1] - figures[key][high]) <= gap


def test_the_walls_faces_say_when_their_cell_is_kept(tmp_path):
    g, inside, centres, _figures = _made(tmp_path, **ROUND_A_BODY)
    names = [n for n, _k in inside.head["patches"]]
    assert names == list(g["patches"]) and [k for _n, k in inside.head["patches"]] == [k for _s, k in g["patches"].values()]
    behind = g["owner"][len(g["neighbour"]):]
    for k, axis in enumerate(inside.head["axes"]):
        for p in (0, 30_000, FS.POSITIONS - 1):
            at = axis["lo"] + (axis["hi"] - axis["lo"]) * p / (FS.POSITIONS - 1)
            assert np.array_equal(inside.skin[k] <= p, centres[behind, k] <= at + 1e-12)


def test_the_plane_runs_over_the_part_not_over_the_far_field(tmp_path):
    grid = {**ROUND_A_BODY, "xs": np.linspace(0, 100, 11)}
    _g, inside, _c, _f = _made(tmp_path, **grid)
    assert [(a["lo"], a["hi"]) for a in inside.head["axes"]] == [(40.0, 60.0), (3.0, 5.0), (2.0, 4.0)]


def test_inside_a_part_the_plane_runs_over_all_of_it(tmp_path):
    _g, inside, _c, _f = _made(tmp_path, **A_CHANNEL)
    assert np.allclose([(a["lo"], a["hi"]) for a in inside.head["axes"]], [(0, 1), (0, 0.2), (0, 0.2)])


@pytest.mark.parametrize("asked, rows", [(3, 3), (2, 2), (0, 3)])
def test_the_layers_on_a_wall_are_marked_as_many_as_were_asked(tmp_path, asked, rows):
    if asked:
        (tmp_path / "mesh_quality.json").write_text(json.dumps({"layers_requested": asked}))
    _g, inside, _c, _f = _made(tmp_path, **A_CHANNEL)
    y, z = A_CHANNEL["ys"], A_CHANNEL["zs"]
    marked = 0
    for f in inside.cut(0, 30_000):
        at = f["points"].mean(axis=0)
        j, k = np.searchsorted(y, at[1]) - 1, np.searchsorted(z, at[2]) - 1
        layer = min(j, len(y) - 2 - j) < rows or min(k, len(z) - 2 - k) < rows
        assert f["layer"] == (layer, layer), (j, k)
        marked += layer
    assert marked


def test_one_flat_cell_on_a_wall_is_no_boundary_layer(tmp_path):
    grid = {"xs": np.linspace(0, 1, 9), "ys": np.array([0, 0.05, 0.3, 0.55, 0.8]), "zs": np.linspace(0, 1, 6)}
    _g, inside, _c, _f = _made(tmp_path, **grid)
    assert not any(any(f["layer"]) for f in inside.cut(0, 30_000))


def test_equal_coordinates_stay_equal():
    # a large cell's side at x = 1 with a small cell's corner on it: the corner must not leave the side
    m = {"points": np.array([[1.0, 0, 0], [1.0, 9.0, 0], [0, 9.0, 0], [1.0, 3.1234567, 0], [1.0007, 3.1234567, 0],
                             [1.0007, 3.13, 0]]),
         "verts": np.array([0, 1, 2, 3, 4, 5]), "size": np.array([3, 3]), "start": np.array([0, 3])}
    grid, _origin, _step = FS._grid(m)
    assert len(set(grid[[0, 1, 3], 0])) == 1
    assert grid[3, 1] == grid[4, 1]


def test_a_slab_holds_little_more_than_a_plane_in_it_draws():
    rng = np.random.default_rng(1)
    low = rng.integers(0, FS.POSITIONS - 300, 60_000)
    high = low + rng.integers(1, 300, len(low))
    cuts = FS.slabs_of(low.astype(np.uint16), high.astype(np.uint16))
    assert cuts[0] == 0 and all(b > a for a, b in zip(cuts, cuts[1:], strict=False)) and len(cuts) > 10
    held = [int(((low < b) & (high > a)).sum()) for a, b in zip(cuts, [*cuts[1:], FS.POSITIONS], strict=True)]
    assert sum(held) < 1.5 * len(low)
    crossing = [int(((low <= a) & (high > a)).sum()) for a in cuts]
    assert all(h <= (1 + FS.STARTS) * c + 5 for h, c in list(zip(held, crossing, strict=True))[1:])


def test_faces_far_apart_leave_no_slab_out():
    cuts = FS.slabs_of(np.array([5, 60_000], np.uint16), np.array([9, 60_005], np.uint16))
    assert cuts[0] == 0 and cuts == sorted(set(cuts)) and cuts[-1] < FS.POSITIONS


def test_the_levels_keep_the_least_and_the_greatest_and_put_no_number_far_off():
    v = np.concatenate([np.random.default_rng(0).gamma(2.0, 3.0, 5000), [900.0]])
    levels, at = FS._levelled(v)
    back = np.array(levels)[at]
    assert back.min() == pytest.approx(v.min()) and back.max() == pytest.approx(900.0)
    assert (np.abs(back - v) <= 0.02 * v + 0.02 * np.median(v)).all()
    levels, at = FS._levelled(np.array([1.0, 2.0, np.inf, np.nan]))
    assert [levels[i] for i in at] == pytest.approx([1.0, 2.0, 2.0, 1.0])
    assert set(FS._levelled(np.full(4, 7.0))[0]) == {7.0}


def test_a_folder_with_no_mesh_gives_none_and_says_why(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        assert FS.write(tmp_path) is None
    assert "there is no polyMesh" in caplog.text and FS.need_bytes(tmp_path) == 0


def test_a_mesh_that_cannot_be_read_gives_none_and_no_file(tmp_path, caplog):
    write_flow_grid(tmp_path, **A_CHANNEL)
    (tmp_path / "constant" / "polyMesh" / "faces").write_text("nothing")
    with caplog.at_level(logging.WARNING):
        assert FS.write(tmp_path) is None
    assert "was not made" in caplog.text and not (tmp_path / FS.INSIDE_FILE).exists()


def test_the_memory_it_needs_grows_with_the_mesh(tmp_path):
    write_flow_grid(tmp_path / "a", **A_CHANNEL)
    write_flow_grid(tmp_path / "b", **{**A_CHANNEL, "xs": np.linspace(0, 1, 50)})
    assert FS.PROCESS_BYTES < FS.need_bytes(tmp_path / "a") < FS.need_bytes(tmp_path / "b")
