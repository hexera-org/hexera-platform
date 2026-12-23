"""An opening's rim made an edge by the normals written into Netgen's STL (engines/netgen/netgen_rims.py)."""
from __future__ import annotations

import numpy as np

from meshpipeline.engines.netgen import netgen_rims as rims


def _mouth(slope_deg: float, n: int = 40) -> tuple[np.ndarray, np.ndarray]:
    """A flat round lid (label 1, facing +z) and the wall round it (label 0), falling away from the rim at
    `slope_deg` below the lid's plane: 0 is a wall flush with the lid, 90 a straight pipe."""
    t = np.linspace(0.0, 2 * np.pi, n, endpoint=False)
    a = np.radians(slope_deg)
    rim = np.column_stack([np.cos(t), np.sin(t), 0 * t])
    far = rim + np.column_stack([np.cos(a) * np.cos(t), np.cos(a) * np.sin(t), -np.sin(a) + 0 * t])
    mid, tris, tag = np.zeros(3), [], []
    for i in range(n):
        j = (i + 1) % n
        tris += [[mid, rim[i], rim[j]], [rim[i], far[i], far[j]], [rim[i], far[j], rim[j]]]
        tag += [1, 0, 0]
    return np.array(tris), np.array(tag)


def _turns(tris, tag, normals) -> np.ndarray:
    p = rims.rim_pairs(tris, tag == 1, tag)
    return np.degrees(np.arccos(np.clip(np.einsum("ij,ij->i", normals[p[:, 0]], normals[p[:, 1]]), -1, 1)))


def test_a_rim_too_flat_for_netgen_is_leaned_until_it_is_an_edge():
    for slope in (0.0, 5.0, 25.0):
        tris, tag = _mouth(slope)
        assert _turns(tris, tag, rims.unit_normals(tris)).max() < 30
        normals, leaned = rims.leaned_normals(tris, tag, [1], 30.0)
        assert leaned == 40 and _turns(tris, tag, normals).min() > 38
        assert np.allclose(np.linalg.norm(normals, axis=1), 1.0)
        # the wall's normals are the true ones, and no lid triangle is turned round
        assert np.array_equal(normals[tag == 0], rims.unit_normals(tris)[tag == 0])
        assert np.einsum("ij,ij->i", normals, rims.unit_normals(tris)).min() > 0.2


def test_a_rim_that_is_an_edge_already_keeps_its_true_normals():
    tris, tag = _mouth(90.0)
    normals, leaned = rims.leaned_normals(tris, tag, [1], 30.0)
    assert leaned == 0 and np.array_equal(normals, rims.unit_normals(tris))
