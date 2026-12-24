"""Slits of the fluid no cell fits in, shut where they open into the passage (mesh hunt, 22 Dec): cad/crevices.py."""
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.cad import crevices

M = pytest.importorskip("manifold3d")

LONG, WIDE = 0.05, 0.01


def _fluid(*more) -> dict[str, np.ndarray]:
    """A square duct along x with `more` pieces of fluid joined to it, by patch: its two ends are openings."""
    solid = M.Manifold.cube((LONG, WIDE, WIDE))
    for m in more:
        solid += m
    m = solid.to_mesh64()
    t = np.asarray(m.vert_properties)[:, :3][np.asarray(m.tri_verts).astype(int)]
    x = t[:, :, 0]
    at = {"inlet": (np.abs(x) < 1e-12).all(axis=1), "outlet": (np.abs(x - LONG) < 1e-12).all(axis=1)}
    return {**{k: t[v] for k, v in at.items()}, "wall": t[~(at["inlet"] | at["outlet"])]}


def _slit(width: float, x: float = 0.02):
    """A slit of that width going 5 mm deep into the wall."""
    return M.Manifold.cube((width, 0.004, 0.006)).translate((x, 0.003, WIDE - 0.001))


def _volume(solids: dict[str, np.ndarray]) -> float:
    t = np.concatenate(list(solids.values()))
    return abs(float(np.einsum("ij,ij->", t[:, 0], np.cross(t[:, 1], t[:, 2])))) / 6.0


def _uses(solids: dict[str, np.ndarray]) -> set[int]:
    _x, i = np.unique(np.concatenate(list(solids.values())).reshape(-1, 3), axis=0, return_inverse=True)
    f = np.asarray(i).reshape(-1, 3)
    e = np.sort(np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]]), axis=1)
    return set(np.unique(e, axis=0, return_counts=True)[1].tolist())


def test_a_slit_far_too_narrow_for_a_cell_is_shut_at_its_mouth():
    got = crevices.shut(_fluid(_slit(1e-5)), "wall", WIDE)
    assert got is not None and got["count"] == 1 and got["width"] == pytest.approx(1e-5, rel=0.05)
    assert _volume(got["solids"]) == pytest.approx(LONG * WIDE * WIDE, rel=1e-4)
    assert got["solids"]["wall"][:, :, 2].max() < WIDE + 5e-5, "nothing of the slit is left above the wall"
    assert _uses(got["solids"]) == {2}
    assert got["at"][0] == pytest.approx(0.02, abs=2e-5)


def test_the_openings_keep_their_size():
    got = crevices.shut(_fluid(_slit(1e-5)), "wall", WIDE)
    for name in ("inlet", "outlet"):
        t = got["solids"][name]
        assert 0.5 * np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum() == pytest.approx(WIDE ** 2)


def test_a_duct_with_no_slit_and_one_with_a_slot_a_cell_fits_in_are_left_alone():
    assert crevices.shut(_fluid(), "wall", WIDE) is None
    assert crevices.shut(_fluid(_slit(1e-3)), "wall", WIDE) is None


def test_a_slit_that_is_the_only_way_through_is_left():
    a, b = M.Manifold.cube((0.02, WIDE, WIDE)), M.Manifold.cube((0.02, WIDE, WIDE)).translate((0.03, 0, 0))
    thin = M.Manifold.cube((0.012, WIDE, 1e-5)).translate((0.019, 0, 0.005))
    m = (a + b + thin).to_mesh64()
    t = np.asarray(m.vert_properties)[:, :3][np.asarray(m.tri_verts).astype(int)]
    x = t[:, :, 0]
    i, o = (np.abs(x) < 1e-12).all(axis=1), (np.abs(x - LONG) < 1e-12).all(axis=1)
    assert crevices.shut({"inlet": t[i], "outlet": t[o], "wall": t[~(i | o)]}, "wall", WIDE) is None


def test_a_blind_round_hole_is_shut_under_the_width_asked_for():
    """A 0.3 mm hole in the wall of a 10 mm duct: over a fiftieth of the opening, under two of the mesher's cells."""
    hole = M.Manifold.cylinder(0.004, 0.00015, 0.00015, 48).translate((0.02, 0.005, WIDE - 0.001))
    solids = _fluid(hole)
    assert crevices.shut(solids, "wall", WIDE) is None
    got = crevices.shut(solids, "wall", WIDE, width=0.00036)
    assert got["count"] == 1 and got["width"] == pytest.approx(0.0003, rel=0.02)
    assert _volume(got["solids"]) == pytest.approx(LONG * WIDE * WIDE, rel=2e-6)
    assert _uses(got["solids"]) == {2} and len(got["solids"]["wall"]) < 0.5 * len(solids["wall"])


def test_an_open_skin_is_not_touched():
    solids = _fluid(_slit(1e-5))
    solids["wall"] = solids["wall"][1:]
    assert crevices.shut(solids, "wall", WIDE) is None
