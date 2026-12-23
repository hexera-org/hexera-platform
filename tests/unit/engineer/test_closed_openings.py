# Responsibility: Verify that a flow mesh's wall across an opening that was closed is held to the opening's lid: in its
#                 place it is no gap, off its opening or bulged it is found, and the record names every closed opening.
# Boundaries: hand-built triangle surfaces (a block with a bore), no kernel, no mesher, no model.
# Collaborates with: meshpipeline.engineer.closed_openings, meshpipeline.engineer.cad_gap.
"""23 Dec, a valve with two working ports into one passage, one closed on the card: a mesh of 4.7 million cells whose wall
lies on the CAD to 0.0013 mm was told "off the CAD by 5.92 mm" - half the 12 mm port, measured from the middle of its lid to
the side of the bore behind it."""
from __future__ import annotations

import json
import math
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.engineer import cad_gap as GAP
from meshpipeline.engineer import closed_openings as CO

R, TOP = 6.0, 40.0
CARD = [{"name": "inlet", "near_mm": [0.0, 0.0, TOP], "diameter_mm": 2 * R}]


def _ring(r: float, z: float, n: int = 72) -> np.ndarray:
    a = np.arange(n) * 2 * math.pi / n
    return np.column_stack([r * np.cos(a), r * np.sin(a), np.full(n, z)])


def _square(half: float, z: float, n: int = 72) -> np.ndarray:
    p = _ring(1.0, z, n)
    return np.column_stack([p[:, :2] / np.abs(p[:, :2]).max(axis=1)[:, None] * half, p[:, 2]])


def _band(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    i, j = np.arange(len(a)), np.roll(np.arange(len(a)), -1)
    return np.concatenate([np.stack([a[i], a[j], b[i]], axis=1), np.stack([a[j], b[j], b[i]], axis=1)])


def _block(chamfer: float = 0.0) -> np.ndarray:
    """A 40 mm block with a 12 mm bore right through it, its upper mouth chamfered when asked."""
    mouth = [_ring(R + chamfer, TOP)] if chamfer else []
    rims = [*mouth, _ring(R, TOP - chamfer), _ring(R, 0.0)]
    return np.concatenate([_band(_square(20, TOP), rims[0]), *(_band(p, q) for p, q in zip(rims, rims[1:], strict=False)),
                           _band(rims[-1], _square(20, 0.0)), _band(_square(20, 0.0), _square(20, TOP))])


def _scene(tri: np.ndarray):
    return SimpleNamespace(X=tri.reshape(-1, 3), T=np.arange(3 * len(tri)).reshape(-1, 3), F=np.ones(len(tri), np.int64), path="",
                           facts={"loaded": {"surface": True}}, diag=69.0, box=[-20.0, -20.0, 0.0, 20.0, 20.0, TOP],
                           nearest=lambda p: {"face": "F1"})


def _air(folder, lid_at=lambda r: TOP, r: float = R, closed=CARD, **staged):
    """The bore's air as a flow mesh has it: its wall, the wall across the closed upper mouth (`lid_at(radius)` its height),
    the outlet below; `folder` the run's, with what it says was closed."""
    case = folder / "engineer" / "builds" / "b1" / "case"
    case.mkdir(parents=True, exist_ok=True)
    if closed:
        (case / "closed_holes.json").write_text(json.dumps(closed))
    for name, rec in staged.items():
        (case / f"{name}.json").write_text(json.dumps(rec))
    top = float(lid_at(r))
    side = [_band(_ring(r, z), _ring(r, z + 1.0)) for z in np.arange(0.0, top)]
    rr = np.linspace(r, 0.02, 9)
    lid = [_band(_ring(a, float(lid_at(a))), _ring(b, float(lid_at(b)))) for a, b in zip(rr, rr[1:], strict=False)]
    out = [_band(_ring(a, 0.0), _ring(b, 0.0)) for a, b in zip(rr, rr[1:], strict=False)]
    parts = [np.concatenate(p) for p in (side, lid, out)]
    X, T = np.unique(np.round(np.concatenate(parts).reshape(-1, 3), 9), axis=0, return_inverse=True)
    return SimpleNamespace(MX=X, MT=T.reshape(-1, 3),
                           MF=np.repeat([1, 2, 3], [len(p) for p in parts]), path=str(case.parent / "mesh_facts.json"),
                           facts={"cfd": {}, "wall_surface_tags": [1, 2]})


def _left(gap) -> list[dict]:
    return [f for f in GAP.faults(gap, None) if f["what"] == GAP.LEFT]


def test_a_wall_on_the_lid_of_a_closed_opening_is_no_gap(tmp_path):
    gap = GAP.measure(_scene(_block()), _air(tmp_path))
    assert gap["max_mm"] < 0.01 and gap["spots"] == [] and _left(gap) == []
    [row] = gap["closed_openings"]
    assert row["at_mm"] == [0.0, 0.0, TOP] and row["round_size_mm"] == pytest.approx(12.0) and row["closed_by"] == CO.USER
    assert row["a_wall_of_this_mesh"] and row["off_its_lid_mm"] < 0.01


@pytest.mark.parametrize(("lid_at", "off"), [(lambda r: TOP - 2.0, 2.0), (lambda r: TOP - 1.5 * (1 - (r / R) ** 2), 1.5)],
                         ids=["2 mm down the bore", "bulged 1.5 mm into the space"])
def test_a_lid_that_stands_wrong_is_found(tmp_path, lid_at, off):
    gap = GAP.measure(_scene(_block()), _air(tmp_path, lid_at))
    assert gap["max_mm"] == pytest.approx(off, abs=0.05)
    [fault] = _left(gap)
    assert math.hypot(*fault["at_mm"][:2]) < 1.0


def test_a_wall_across_an_opening_nobody_closed_is_found(tmp_path):
    gap = GAP.measure(_scene(_block()), _air(tmp_path, closed=None))
    assert gap["max_mm"] == pytest.approx(R, abs=0.05) and _left(gap) and "closed_openings" not in gap


@pytest.mark.parametrize("record", ["bodyfit_staging", "netgen_staging", "bodyfit_fluid"])
def test_an_opening_the_build_closed_itself_is_known_from_its_record(tmp_path, record):
    at = [{"centroid": [0.0, 0.0, TOP / 1000.0], "area": math.pi * (R / 1000.0) ** 2}]
    mesh = _air(tmp_path, closed=None, **{record: {"sealed_at": at} if record == "bodyfit_fluid" else
                                          {"sealed": {"undeclared_openings": at}}})
    gap = GAP.measure(_scene(_block()), mesh)
    assert gap["max_mm"] < 0.01 and [r["closed_by"] for r in gap["closed_openings"]] == [CO.BUILD]


def test_a_lid_at_either_edge_of_a_chamfered_mouth_is_in_its_place_and_between_them_it_is_not(tmp_path):
    scene, card = _scene(_block(chamfer=1.0)), [{"name": "a", "near_mm": [0, 0, TOP], "diameter_mm": 2 * (R + 1.0)}]
    built = {"sealed": {"undeclared_openings": [{"centroid": [0.0, 0.0, (TOP - 1.0) / 1000.0], "area": math.pi * (R / 1000.0) ** 2}]}}
    inner = GAP.measure(scene, _air(tmp_path / "a", lambda r: TOP - 1.0, closed=card, bodyfit_staging=built))
    assert inner["max_mm"] < 0.01 and len(inner["closed_openings"]) == 1 and inner["closed_openings"][0]["a_wall_of_this_mesh"]
    # (a record of a lid where the CAD has no edge excuses nothing: 5 mm down the bore)
    deep = {"sealed": {"undeclared_openings": [{"centroid": [0.0, 0.0, (TOP - 5.0) / 1000.0], "area": math.pi * (R / 1000.0) ** 2}]}}
    assert _left(GAP.measure(scene, _air(tmp_path / "b", lambda r: TOP - 5.0, closed=card, bodyfit_staging=deep)))


def test_a_closed_opening_without_a_rim_on_the_cad_is_told_as_not_measured(tmp_path):
    gap = GAP.measure(_scene(_block()), _air(tmp_path, lambda r: 20.0, closed=[{"name": "a", "near_mm": [0, 0, 20.0], "diameter_mm": 12.0}]))
    assert _left(gap) == [] and "not_measured" in gap["closed_openings"][0]


def test_an_opening_closed_elsewhere_is_no_wall_of_this_mesh(tmp_path):
    other = _block() + np.array([100.0, 0, 0])
    gap = GAP.measure(_scene(np.concatenate([_block(), other])),
                      _air(tmp_path, closed=[*CARD, {"name": "outlet_3", "near_mm": [100.0, 0, TOP], "diameter_mm": 12.0, "by": "opus"}]))
    assert [(r["closed_by"], r["a_wall_of_this_mesh"]) for r in gap["closed_openings"]] == [(CO.USER, True), (CO.OPUS, False)]


def test_the_rim_is_the_one_of_the_openings_size_beside_others_in_its_plane():
    # a shaft's end inside the mouth and the block's own outline lie in the lid's plane too
    shaft = np.concatenate([_band(_ring(2.0, TOP), _ring(2.0, 0.0)), _band(_ring(2.0, TOP), _ring(0.01, TOP))])
    tri = np.concatenate([_block(), shaft])
    [lid] = CO.lids([{"at_mm": [0, 0, TOP], "area_mm2": math.pi * 36, "closed_by": CO.USER}], tri.reshape(-1, 3), np.arange(3 * len(tri)).reshape(-1, 3))
    assert np.linalg.norm(lid.tri[:, 1, :2], axis=1) == pytest.approx(np.full(72, R)) and lid.off == 0.0


def test_the_rim_of_a_hole_through_a_curved_wall_is_found_with_how_far_it_leaves_its_plane():
    bent = lambda p: np.column_stack([p[:, :2], np.sqrt(15.0 ** 2 - p[:, 1] ** 2)])      # noqa: E731
    tri = np.concatenate([_band(bent(_ring(a, 0)), bent(_ring(a + 1, 0))) for a in (5.0, 6.0, 7.0, 8.0)])
    [lid] = CO.lids([{"at_mm": [0, 0, 14.6], "area_mm2": math.pi * 25, "closed_by": CO.USER}], tri.reshape(-1, 3), np.arange(3 * len(tri)).reshape(-1, 3))
    deep = 15.0 - math.sqrt(15.0 ** 2 - 25.0)
    assert np.linalg.norm(lid.tri[:, 1, :2], axis=1) == pytest.approx(np.full(72, 5.0)) and 0.4 * deep < lid.off < 0.7 * deep
