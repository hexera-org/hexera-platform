# The engine-neutral layer census: walks from each wall face into the mesh and counts the flat,
# wall-parallel cells - the layers a mesher extruded. cfMesh prints no layer coverage, so its
# manifest reported none and the reviewer could not judge the layers the brief asked for.
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engines.layer_census import bl_cells, census

HDR = ('FoamFile\n{{\n    version 2.0;\n    format ascii;\n    class {cls};\n    object {obj};\n}}\n')


def _write_column_mesh(pm: Path, heights, nx: int = 3) -> None:
    """nx x nx cells in x/y (unit width each), stacked in z with the given heights; the z=0 face
    is the patch 'wall', every other boundary face 'side'."""
    zs = np.concatenate([[0.0], np.cumsum(heights)])
    nz = len(heights)
    pid = lambda i, j, k: i + (nx + 1) * (j + (nx + 1) * k)  # noqa: E731
    pts = [(float(i), float(j), float(z)) for z in zs for j in range(nx + 1) for i in range(nx + 1)]
    cid = lambda i, j, k: i + nx * (j + nx * k)  # noqa: E731
    internal, wall, side = [], [], []
    for k in range(nz):
        for j in range(nx):
            for i in range(nx):
                c = cid(i, j, k)
                if i + 1 < nx:
                    internal.append(([pid(i + 1, j, k), pid(i + 1, j + 1, k), pid(i + 1, j + 1, k + 1),
                                      pid(i + 1, j, k + 1)], c, cid(i + 1, j, k)))
                if j + 1 < nx:
                    internal.append(([pid(i, j + 1, k), pid(i, j + 1, k + 1), pid(i + 1, j + 1, k + 1),
                                      pid(i + 1, j + 1, k)], c, cid(i, j + 1, k)))
                if k + 1 < nz:
                    internal.append(([pid(i, j, k + 1), pid(i + 1, j, k + 1), pid(i + 1, j + 1, k + 1),
                                      pid(i, j + 1, k + 1)], c, cid(i, j, k + 1)))
                if k == 0:
                    wall.append(([pid(i, j, 0), pid(i, j + 1, 0), pid(i + 1, j + 1, 0), pid(i + 1, j, 0)], c))
                if k == nz - 1:
                    side.append(([pid(i, j, nz), pid(i + 1, j, nz), pid(i + 1, j + 1, nz),
                                  pid(i, j + 1, nz)], c))
                if i == 0:
                    side.append(([pid(0, j, k), pid(0, j, k + 1), pid(0, j + 1, k + 1), pid(0, j + 1, k)], c))
                if i == nx - 1:
                    side.append(([pid(nx, j, k), pid(nx, j + 1, k), pid(nx, j + 1, k + 1), pid(nx, j, k + 1)], c))
                if j == 0:
                    side.append(([pid(i, 0, k), pid(i + 1, 0, k), pid(i + 1, 0, k + 1), pid(i, 0, k + 1)], c))
                if j == nx - 1:
                    side.append(([pid(i, nx, k), pid(i, nx, k + 1), pid(i + 1, nx, k + 1), pid(i + 1, nx, k)], c))
    faces = [f for f, _, _ in internal] + [f for f, _ in wall] + [f for f, _ in side]
    owner = [o for _, o, _ in internal] + [o for _, o in wall] + [o for _, o in side]
    neigh = [n for _, _, n in internal]
    pm.mkdir(parents=True, exist_ok=True)
    (pm / "points").write_text(HDR.format(cls="vectorField", obj="points") + f"{len(pts)}\n(\n"
                               + "\n".join(f"({x} {y} {z})" for x, y, z in pts) + "\n)\n")
    (pm / "faces").write_text(HDR.format(cls="faceList", obj="faces") + f"{len(faces)}\n(\n"
                              + "\n".join(f"4({' '.join(map(str, f))})" for f in faces) + "\n)\n")
    (pm / "owner").write_text(HDR.format(cls="labelList", obj="owner") + f"{len(owner)}\n(\n"
                              + "\n".join(map(str, owner)) + "\n)\n")
    (pm / "neighbour").write_text(HDR.format(cls="labelList", obj="neighbour") + f"{len(neigh)}\n(\n"
                                  + "\n".join(map(str, neigh)) + "\n)\n")
    nI = len(internal)
    (pm / "boundary").write_text(
        HDR.format(cls="polyBoundaryMesh", obj="boundary") + "2\n(\n"
        f"    wall {{ type wall; nFaces {len(wall)}; startFace {nI}; }}\n"
        f"    side {{ type patch; nFaces {len(side)}; startFace {nI + len(wall)}; }}\n)\n")


def test_three_extruded_layers_are_counted(tmp_path):
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.05, 0.06, 0.072, 1.0, 1.0, 1.0])
    out = census(pm, 3, ["wall"])[0]["wall"]
    assert out["faces"] == 9 and out["coverage_pct"] == 100.0
    assert out["area_with_full_layers"] == 1.0 and out["mean_layers"] == 3.0


def test_a_mesh_without_layers_reads_none(tmp_path):
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [1.0, 1.0, 1.0, 1.0])
    out = census(pm, 3, ["wall"])[0]["wall"]
    assert out["coverage_pct"] == 0.0 and out["area_with_any_layer"] == 0.0


def test_one_of_two_asked_layers(tmp_path):
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.05, 1.0, 1.0])
    out = census(pm, 2, ["wall"])[0]["wall"]
    assert out["coverage_pct"] == 50.0 and out["area_with_full_layers"] == 0.0


def test_a_flat_background_cell_past_one_layer_is_not_a_second_layer(tmp_path):
    # ONE thin layer, then the first background cell - flat enough (0.5 of the face width) and
    # parallel, but ten times the layer's height: a single layer, not the two that were asked
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.05, 0.5, 1.0, 1.0])
    out = census(pm, 2, ["wall"])[0]["wall"]
    assert out["mean_layers"] == 1.0 and out["coverage_pct"] == 50.0
    assert out["layers_by_area"] == {1: 1.0}
    assert out["area_with_full_layers"] == 0.0


def test_a_growing_stack_is_counted_with_its_heights(tmp_path):
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.02, 0.024, 0.0288, 0.03456, 0.041472, 1.0, 1.0])
    out = census(pm, 5, ["wall"])[0]["wall"]
    assert out["mean_layers"] == 5.0 and out["mean_layers_found"] == 5.0
    assert abs(out["first_layer_m"] - 0.02) < 1e-9
    assert abs(out["growth"] - 1.2) < 1e-6
    assert abs(out["stack_m"] - 0.148832) < 1e-6


def test_each_wall_face_keeps_its_layers_height_and_growth(tmp_path):
    # the plot view's wall numbers (render/surface_extras)
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.02, 0.024, 0.0288, 0.03456, 0.041472, 1.0, 1.0])
    each: dict = {}
    census(pm, 5, ["wall"], per_face=each)
    assert each["wall"]["stack"] == pytest.approx(0.148832, abs=1e-6)
    assert each["wall"]["growth"] == pytest.approx(1.2, abs=1e-6)


def test_layers_short_of_the_request_read_as_short(tmp_path):
    # two layers where five were asked: 40% of the requested layer cells, and the figures say so
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.05, 0.06, 1.0, 1.0])
    out = census(pm, 5, ["wall"])[0]["wall"]
    assert out["mean_layers"] == 2.0 and out["coverage_pct"] == 40.0


def test_why_a_mesh_is_not_measured_is_said(tmp_path, monkeypatch):
    from meshpipeline.engines import cfd_cell_measures as cm
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.05, 1.0])
    monkeypatch.setattr(cm, "_limit_bytes", lambda: 1 << 10)
    out, why = lc.census(pm, 2, ["wall"])
    assert out == {} and why.startswith("not walked")
    monkeypatch.undo()
    (pm / "owner").write_text((pm / "owner").read_text().replace("format ascii", "format binary"))
    out, why = lc.census(pm, 2, ["wall"])
    assert out == {} and "could not be read" in why


def test_the_requested_count_is_the_users(tmp_path):
    from meshpipeline.engines.layer_census import requested_layers_for, stated_layers
    assert stated_layers("Resolve the near-wall flow with 5 prism layers (expansion ratio 1.2).") == 5
    assert stated_layers("Near-wall: wall functions, five boundary layers, growth 1.2") == 5
    assert stated_layers("n_layers = 8") == 8
    assert stated_layers("Inflate 5 prism boundary layers on the body.") == 5
    assert stated_layers("Add five wall boundary layers targeting y+ = 30-300.") == 5
    assert stated_layers("Use 3 layers on the wall for y+.") == 3
    assert stated_layers("a 3 layers deep stack of plates") == 0     # no near-wall layer word
    assert stated_layers("Standard mesh fidelity, 2 inlets.") == 0
    (tmp_path / "system").mkdir()
    (tmp_path / "system" / "meshDict").write_text("boundaryLayers { patchBoundaryLayers { wall { nLayers 2; } } }")
    assert requested_layers_for(tmp_path) == (2, 0, 2)
    (tmp_path / "request.txt").write_text("Internal CFD mesh ... 5 prism layers (expansion ratio 1.2).")
    assert requested_layers_for(tmp_path) == (5, 5, 2)


@pytest.mark.parametrize(("name", "text", "asked", "growth"), [
    ("system/meshDict", "wall { nLayers 2; thicknessRatio 1.3; }", 2, 1.3),
    ("system/snappyHexMeshDict", "addLayers true; layers { wall { nSurfaceLayers 7; } } expansionRatio 1.15;", 7, 1.15),
    ("system/snappyHexMeshDict", "addLayers false; layers { wall { nSurfaceLayers 7; } } expansionRatio 1.15;", 0, None),
    ("bodyfit_spec.json", '{"layers": 12, "layer_growth": 1.2}', 12, 1.2),
    ("netgen_spec.json", '{"layers": 4, "growth": 1.4}', 4, 1.4)])
def test_what_each_mesher_was_given_is_read_from_its_own_case(tmp_path, name, text, asked, growth):
    from meshpipeline.engines.layer_census import planned_growth_of, requested_layers_for
    (tmp_path / "system").mkdir()
    (tmp_path / name).write_text(text)
    assert requested_layers_for(tmp_path) == (asked, 0, asked) and planned_growth_of(tmp_path) == growth


def test_nothing_is_claimed_without_a_mesh_or_layers(tmp_path):
    assert census(tmp_path / "nope", 3, ["wall"])[0] == {}
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [1.0, 1.0])
    assert census(pm, 0, ["wall"])[0] == {}


# CFDREQ-14: a layer is the one asked only at the height asked
def test_layers_at_the_planned_height_count(tmp_path):
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.02, 0.024, 1.0, 1.0])
    out, _ = lc.census(pm, 2, ["wall"], planned_first_m=0.02)
    w = out["wall"]
    assert w["coverage_pct"] == 100.0 and w["coverage_at_plan_pct"] == 100.0 and w["area_at_plan"] == 1.0
    assert abs(w["first_cell_m"] - 0.02) < 1e-9 and w["first_vs_plan"] == 1.0


def test_a_stack_far_thicker_than_planned_is_not_the_layer_asked(tmp_path):
    # the shape of two layers, but the first one 150 times the planned height (static_mixer_004, cfMesh, resolved)
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.03, 0.036, 1.0, 1.0])
    out, _ = lc.census(pm, 2, ["wall"], planned_first_m=0.0002)
    w = out["wall"]
    assert w["coverage_pct"] == 100.0                     # by shape
    assert w["coverage_at_plan_pct"] == 0.0 and w["area_at_plan"] == 0.0
    assert w["first_vs_plan"] == 150.0
    q = lc.height_quality(out)                            # (the height is a figure of its own, never the count's)
    assert "layer_coverage_basis" not in q and q["layer_area_at_plan_pct"] == q["layer_coverage_at_plan_pct"] == 0.0
    assert abs(q["layer_first_cell_m"] - 0.03) < 1e-9


def test_the_first_cell_is_read_where_no_layer_grew(tmp_path):
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.7, 1.0])
    out, _ = lc.census(pm, 1, ["wall"], planned_first_m=0.01)
    assert abs(out["wall"]["first_cell_m"] - 0.7) < 1e-9 and out["wall"]["area_at_plan"] == 0.0


def test_a_neighbour_list_padded_for_boundary_faces_is_read_to_its_internal_faces(tmp_path):
    # cfMesh writes -1 in neighbour for every boundary face: the walk must not step through a wall into cell -1
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.05, 0.06, 0.072, 1.0])
    plain, _ = lc.census(pm, 3, ["wall"])
    nb = (pm / "neighbour").read_text()
    head, _, body = nb.partition("\n(\n")
    n_int = int(head.strip().split()[-1])
    n_all = len((pm / "owner").read_text().partition("\n(\n")[2].split()) - 1
    vals = body.rsplit(")", 1)[0].split() + ["-1"] * (n_all - n_int)
    (pm / "neighbour").write_text(head.rsplit(str(n_int), 1)[0] + f"{n_all}\n(\n" + "\n".join(vals) + "\n)\n")
    padded, _ = lc.census(pm, 3, ["wall"])
    assert padded == plain


def test_the_planned_first_layer_is_read_from_the_case(tmp_path):
    from meshpipeline.engines.layer_census import planned_first_of
    (tmp_path / "system").mkdir()
    assert planned_first_of(tmp_path) is None
    (tmp_path / "system" / "meshDict").write_text(
        "wall { nLayers 2; thicknessRatio 1.2; maxFirstLayerThickness 2.09567e-05; allowedDiscontinuity 0; }")
    assert planned_first_of(tmp_path) == 2.09567e-05
    (tmp_path / "system" / "snappyHexMeshDict").write_text("relativeSizes true; firstLayerThickness 0.3;")
    assert planned_first_of(tmp_path) is None


# CFDREQ-21: one wall-function layer at the height asked is a layer, whatever its share of the face's width
def test_one_wall_function_layer_at_the_planned_height_covers_the_wall(tmp_path):
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    # unit-wide wall faces, one layer 0.62 high (planned 0.5: half the wall cell), then the core
    _write_column_mesh(pm, [0.62, 0.5, 1.0, 1.0])
    out, _ = lc.census(pm, 1, ["wall"], planned_first_m=0.5)
    w = out["wall"]
    assert w["coverage_pct"] == 0.0                       # by shape: too tall for FLAT_RATIO
    assert w["area_at_plan"] == 1.0 and w["coverage_at_plan_pct"] == 100.0
    assert lc.height_quality(out)["layer_coverage_at_plan_pct"] == 100.0
    # the first cell twice the plan is not the layer asked, nor is a wall cell as tall as it is wide
    out, _ = lc.census(pm, 1, ["wall"], planned_first_m=0.3)
    assert out["wall"]["area_at_plan"] == 0.0 and out["wall"]["coverage_at_plan_pct"] == 0.0
    pm2 = tmp_path / "cubes" / "polyMesh"
    _write_column_mesh(pm2, [1.0, 1.0, 1.0])
    out, _ = lc.census(pm2, 1, ["wall"], planned_first_m=0.7)
    assert out["wall"]["area_at_plan"] == 0.0


def test_the_cells_across_a_boundary_layer_count_layers_and_core_cells(tmp_path):
    # CFDREQ-22: 4 layers (0.1, 0.12, 0.144, 0.173 = 0.537) then unit core cells: across a 1.0 layer, 4 layers and
    # 0.463 of the first core cell
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.1, 0.12, 0.144, 0.1728, 1.0, 1.0, 1.0])
    got, why = bl_cells(pm, ["wall"], 1.0, met_at=4.0)
    assert why == "" and got["bl_cells_median"] == pytest.approx(4.4632, abs=0.01)
    assert got["bl_area_met_pct"] == 100.0 and got["bl_faces"] == 9
    got, _ = bl_cells(pm, ["wall"], 1.0, met_at=9.5)
    assert got["bl_area_met_pct"] == 0.0
    # a layer thicker than the whole mesh counts what was crossed, nothing more
    got, _ = bl_cells(pm, ["wall"], 50.0, met_at=9.5)
    assert got["bl_cells_median"] == pytest.approx(7.0, abs=1e-6)
    # ten thin cells across a thin layer
    pm2 = tmp_path / "fine" / "polyMesh"
    _write_column_mesh(pm2, [0.01] * 12)
    got, _ = bl_cells(pm2, ["wall"], 0.1, met_at=9.5)
    assert got["bl_cells_median"] == pytest.approx(10.0, abs=1e-6) and got["bl_area_met_pct"] == 100.0
    assert bl_cells(pm2, ["nowall"], 0.1, met_at=9.5)[0] == {}


# CFDREQ-52: a wall-function ask is judged on the first cell - a thin part's own cell under the ask is treated
@pytest.mark.parametrize("heights, ask, key", [
    ([1.0, 1.0, 1.0], 2.0, "small_cells_area"),     # cells smaller than the ask: no layer fits or is needed
    ([0.5, 0.6, 1.0], 0.5, "area_at_ask"),           # a layer at the height asked
    ([1.0, 1.0], 0.2, "miss_thick_area"),            # a plain cell thicker than the ask: a real miss
    ([0.1, 1.0], 0.5, "miss_thin_area"),             # thinner than asked on a face wider than the ask: squashed
])
def test_the_wall_is_split_by_its_first_cell_against_the_ask(tmp_path, heights, ask, key):
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, heights)
    w = lc.census(pm, 1, ["wall"], planned_first_m=ask)[0]["wall"]
    assert w[key] == 1.0
    treated = key in ("small_cells_area", "area_at_ask")
    assert w["area_treated"] == (1.0 if treated else 0.0)
    q = lc.height_quality({"wall": w})
    assert q["layer_area_treated_pct"] == (100.0 if treated else 0.0)


def test_a_thin_part_cell_on_the_wall_is_never_read_as_a_jump(tmp_path):
    # a 0.8-high cell on a unit face, the ask 1.2: the part's own cell, under the ask - the thinner cell above it is
    # the band's grading, not a layer jumping to the core (CFDREQ-24's jump is for a layer at the height asked)
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.8, 0.3, 1.0])
    w = lc.census(pm, 1, ["wall"], planned_first_m=1.2)[0]["wall"]
    assert w["small_cells_area"] == 1.0 and w["area_under_jump"] == 0.0


def test_a_plain_wall_cell_under_the_ask_is_the_plan_s_miss_not_a_thin_part(tmp_path):
    # 1.5 mm typed over 1.09 mm plain wall cells (the lab's setup 1): the plain faces' own cells are under the ask -
    # not a thin part, so not treated; faces finer than the plain cell would be
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [1.0, 1.0])
    w = lc.census(pm, 1, ["wall"], planned_first_m=1.5, wall_cell_m=1.0)[0]["wall"]
    assert w["miss_plain_small_area"] == 1.0 and w["small_cells_area"] == 0.0 and w["area_treated"] == 0.0
    w2 = lc.census(pm, 1, ["wall"], planned_first_m=1.5, wall_cell_m=2.0)[0]["wall"]
    assert w2["small_cells_area"] == 1.0 and w2["area_treated"] == 1.0


# 22 Dec: a layer is counted by what it is, the cells that grew from the wall face, and not by how flat it is
def test_a_stack_on_wall_faces_as_narrow_as_it_is_tall_is_whole(tmp_path):
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.3 * 1.25 ** k for k in range(5)] + [1.0, 1.0])         # (the last three past 0.6 of a face)
    assert census(pm, 5, ["wall"])[0]["wall"]["layers_by_area"] == {5: 1.0}


def test_a_cell_of_the_fill_as_flat_as_a_layer_is_not_one_more(tmp_path):
    pm = tmp_path / "polyMesh"
    stack = [0.1 * 1.25 ** k for k in range(4)]
    _write_column_mesh(pm, stack + [0.4, 1.0])                                       # (over the last: 2.05 times, flat)
    assert census(pm, 5, ["wall"])[0]["wall"]["layers_by_area"] == {4: 1.0}
    _write_column_mesh(pm, stack + [0.21, 1.0])                                      # (1.08 times it, where 1.25 grows)
    assert census(pm, 5, ["wall"])[0]["wall"]["layers_by_area"] == {4: 1.0}


def test_a_patch_beside_the_wall_is_counted_and_kept_out_of_the_whole_walls_first_layer(tmp_path):
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.05, 0.06, 1.0])
    alone, both = census(pm, 2, ["wall"])[0], census(pm, 2, ["wall", "side"], beside=["side"])[0]
    assert both["wall"] == alone["wall"] and set(both) == {"wall", "side"}


def _step_end(pm: Path, upright: bool = False) -> None:
    """Two wall faces side by side: on the right one two layers, on the left the one cell their stack ends with, as tall
    as both at the shared edge and nothing at its other end (`upright`: as tall there too); the extrusion's own record
    names all three."""
    import json
    P = [(0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0),
         (1, 0, .1), (2, 0, .1), (1, 1, .1), (2, 1, .1), (1, 0, .22), (2, 0, .22), (1, 1, .22), (2, 1, .22)]
    end, low, up = 0, 1, 2
    inner = [([1, 4, 8, 6], end, low), ([6, 8, 12, 10], end, up), ([6, 7, 9, 8], low, up)]
    wall = [([0, 3, 4, 1], end), ([1, 4, 5, 2], low)]
    side = [([1, 2, 7, 6], low), ([4, 8, 9, 5], low), ([2, 5, 9, 7], low), ([6, 7, 11, 10], up), ([8, 12, 13, 9], up),
            ([7, 9, 13, 11], up), ([10, 11, 13, 12], up)]
    if upright:
        P += [(0, 0, .22), (0, 1, .22)]
        side += [([14, 10, 12, 15], end), ([0, 1, 6, 10, 14], end), ([3, 15, 12, 8, 4], end), ([0, 14, 15, 3], end)]
    else:
        side += [([0, 10, 12, 3], end), ([0, 1, 6, 10], end), ([3, 12, 8, 4], end)]
    pm.mkdir(parents=True)

    def put(name, cls, items):
        (pm / name).write_text(HDR.format(cls=cls, obj=name) + f"{len(items)}\n(\n" + "\n".join(items) + "\n)\n")
    put("points", "vectorField", [f"({x} {y} {z})" for x, y, z in P])
    put("faces", "faceList", [f"{len(f)}({' '.join(map(str, f))})" for f in [r[0] for r in inner + wall + side]])
    put("owner", "labelList", [str(r[1]) for r in inner + wall + side])
    put("neighbour", "labelList", [str(r[2]) for r in inner])
    (pm / "boundary").write_text(HDR.format(cls="polyBoundaryMesh", obj="boundary") + "2\n(\n"
                                 "    wall { type wall; nFaces 2; startFace 3; }\n"
                                 f"    side {{ type patch; nFaces {len(side)}; startFace 5; }}\n)\n")
    mean = np.mean([P[i] for i in (0, 1, 3, 4, 6, 8, 10, 12) + ((14, 15) if upright else ())], axis=0).tolist()
    (pm / "layerCells.json").write_text(json.dumps({"first": 0, "count": 3, "samples": {"0": mean}}))


def test_the_cell_a_stack_ends_with_is_no_layer_and_is_told_with_its_place(tmp_path):
    pm = tmp_path / "polyMesh"
    _step_end(pm)
    each: dict = {}
    out = census(pm, 2, ["wall"], per_face=each)[0]["wall"]
    assert out["layer_count_basis"] == "extrusion" and each["wall"]["count"].tolist() == [0, 2]
    assert (out["area_with_full_layers"], out["area_with_fewer_layers"], out["area_without_layers"]) == (0.5, 0.0, 0.5)
    assert out["fewer_at"] == [] and out["none_at"] == [{"faces": 1, "area_share": 0.5, "at_m": [0.5, 0.5, 0.0], "layers": [0, 0]}]
    assert out["area_run_out"] == 0.5


def test_spaces_put_side_by_side_are_each_counted_by_their_own_record(tmp_path):
    import json
    # (22 Dec, a block with two bores: only the first space's record was read, and the second's layers counted as none)
    pm = tmp_path / "polyMesh"
    _step_end(pm)
    one = json.loads((pm / "layerCells.json").read_text())
    P = np.array([[float(x) for x in ln.strip("()").split()] for ln in (pm / "points").read_text().splitlines() if ln.count(" ") == 2 and ln[0] == "("])
    two = np.array([P[i] for i in (1, 2, 4, 5, 6, 7, 8, 9)]).mean(axis=0).tolist()
    split = [{"first": 0, "count": 1, "samples": one["samples"]}, {"first": 1, "count": 2, "samples": {"1": two}}]
    (pm / "layerCells.json").write_text(json.dumps({"rule": "LAD-cfd-tmp38", "blocks": split}))
    each: dict = {}
    out = census(pm, 2, ["wall"], per_face=each)[0]["wall"]
    assert out["layer_count_basis"] == "extrusion" and each["wall"]["count"].tolist() == [0, 2] and out["area_run_out"] == 0.5
    # one space's record that does not fit this mesh: the whole record is left, and the cells' shapes are read
    split[1]["samples"]["1"][0] += 0.1
    (pm / "layerCells.json").write_text(json.dumps({"blocks": split}))
    assert census(pm, 2, ["wall"])[0]["wall"]["layer_count_basis"] == "shape"


def test_a_stack_runs_out_beside_a_layer_whether_or_not_the_mesher_kept_a_record(tmp_path):
    pm = tmp_path / "polyMesh"
    _step_end(pm)
    (pm / "layerCells.json").unlink()
    out = census(pm, 2, ["wall"])[0]["wall"]
    assert (out["layer_count_basis"], out["area_without_layers"], out["area_run_out"]) == ("shape", 0.5, 0.5)
    _step_end(tmp_path / "upright", upright=True)                                    # (with a face across, nothing runs out)
    (tmp_path / "upright" / "layerCells.json").unlink()
    assert census(tmp_path / "upright", 2, ["wall"])[0]["wall"]["area_run_out"] == 0.0


def _cfmesh(ws: Path, heights, layers: int, name: str = "wall", cap: str = "maxFirstLayerThickness 0.05; ") -> Path:
    (ws / "system").mkdir(parents=True, exist_ok=True)
    (ws / "system" / "meshDict").write_text("boundaryLayers\n{\n    patchBoundaryLayers\n    {\n"
                                            f"        {name}\n        {{ nLayers {layers}; thicknessRatio 1.2; {cap}allowedDiscontinuity 0; }}\n"
                                            "    }\n    optimiseLayer 1;\n    optimisationParameters { nSmoothNormals 3; }\n}\n")
    _write_column_mesh(ws / "constant" / "polyMesh", heights)
    return ws / "constant" / "polyMesh"


CAPPED = [0.05 * 1.2 ** k for k in range(4)]


@pytest.mark.parametrize(("heights", "layers", "asked", "count"), [
    (CAPPED + [0.29, 0.75, 0.8], 5, 5, 5),               # the last is what is left of the wall cell: 3.4 times the one below
    (CAPPED + [0.29, 0.3, 0.8], 5, 6, 5),                # ...and there is none past it, whatever was asked
    (CAPPED + [0.05, 0.75, 0.8], 5, 5, 4),               # (a cell thinner than the last is not it)
    (CAPPED[:1] + [0.4, 0.8], 2, 2, 2),
    (CAPPED + [0.29, 0.75, 0.8], 8, 8, 4)])              # (the stack stops short of the eighth)
def test_the_last_layer_cfmesh_cuts_from_the_wall_cell_is_what_is_left_of_it(tmp_path, heights, layers, asked, count):
    # 22 Dec: a 2D section asked for five had the fifth read as the fill on 84% of its wall; every line off the wall runs
    # straight through all five and turns at the sixth
    assert census(_cfmesh(tmp_path, heights, layers), asked, ["wall"])[0]["wall"]["layers_by_area"] == {count: 1.0}


def test_only_a_capped_cfmesh_stack_has_such_a_last_layer(tmp_path):
    heights = CAPPED + [0.29, 0.75, 0.8]
    for k, said in enumerate(({"cap": ""}, {"name": "wall_2", "cap": ""})):
        assert census(_cfmesh(tmp_path / str(k), heights, 5, **said), 5, ["wall"])[0]["wall"]["layers_by_area"] == {4: 1.0}
    # a patch the dictionary has under another name was cut as the rest were
    assert census(_cfmesh(tmp_path / "n", heights, 5, name="wall_2"), 5, ["wall"])[0]["wall"]["layers_by_area"] == {5: 1.0}


def test_the_face_across_a_leaning_cell_is_the_one_apart_from_the_wall(tmp_path):
    # the tail of a wing section, 22 Dec: a side of the wall cell lies closer to the wall's own direction than the face across
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    _write_column_mesh(pm, [0.1, 0.12, 0.144], nx=1)
    P = np.array([(x + 6 * z, y, z + 0.9 * x) for z in (0, .1, .22, .364) for y in (0.0, 1.0) for x in (0.0, 1.0)])
    (pm / "points").write_text(HDR.format(cls="vectorField", obj="points") + f"{len(P)}\n(\n"
                               + "\n".join(f"({x} {y} {z})" for x, y, z in P) + "\n)\n")
    owner, _n, geo, bnd, cstart, cf, _i = lc._read_mesh(pm)[0]
    wall = np.array([bnd["wall"][0]])
    c, a = geo.of(wall)
    f, _h, _p, _c, column = lc._step(owner, cstart, cf, geo, owner[wall], c, a / np.linalg.norm(a), wall)
    assert column[0] and sorted(geo.dat[geo.offs[f[0]]:geo.offs[f[0] + 1]].tolist()) == [4, 5, 6, 7]


def test_the_face_across_is_found_on_a_cell_with_a_cut_side(tmp_path):
    # seven faces, the side towards the two layers cut in two: across from the wall is the top, not the cut side's upper half
    from meshpipeline.engines import layer_census as lc
    pm = tmp_path / "polyMesh"
    _step_end(pm, upright=True)
    owner, _n, geo, bnd, cstart, cf, _i = lc._read_mesh(pm)[0]
    wall = np.array([bnd["wall"][0]])
    c, a = geo.of(wall)
    f, h, _par, _c = lc._far_face(owner, cstart, cf, geo, owner[wall], c, a / np.linalg.norm(a), wall)
    assert cstart[1] - cstart[0] == 7 and h[0] == pytest.approx(0.22)
    assert sorted(geo.dat[geo.offs[f[0]]:geo.offs[f[0] + 1]].tolist()) == [10, 12, 14, 15]


@pytest.mark.parametrize(("declared", "walls"), [
    ([{"name": "wall", "type": "wall"}, {"name": "opening_1", "type": "inlet"}], ["wall"]),
    ([], ["wall"]), ([{"name": "farfield", "type": "farfield"}], ["wall"]), ([{"name": "ground", "type": "wall"}], [])])
def test_a_part_in_the_open_air_is_counted_on_the_meshs_own_walls(tmp_path, declared, walls):
    # (a far field declares no wall, and cfMesh's layers were never measured: lab, 22 Dec)
    from meshpipeline.engines.layer_census import body_walls_of
    _write_column_mesh(tmp_path / "constant" / "polyMesh", [0.05, 0.06, 1.0])
    assert body_walls_of(tmp_path, declared) == walls
    assert body_walls_of(tmp_path / "none", []) == []


def test_how_much_of_the_wall_has_its_layers_lower_than_planned():
    # (the height asked in the middle of a wall, and lower on most of it)
    from meshpipeline.engines import layer_census as LC
    planned = 2.4e-3
    def lower(heights): return LC._stack_over([{"area_m2": 2.0, "stack_all_q_m": heights}], planned)["stack_lower_pct"]
    assert lower([1.2e-3 + 1.2e-5 * k for k in range(101)]) == pytest.approx(99, abs=1)
    assert lower([1.0e-3] * 30 + [planned] * 71) == pytest.approx(30, abs=1)
    assert lower([planned * 0.9999] * 101) == 0                                             # (the same number as it is told)
