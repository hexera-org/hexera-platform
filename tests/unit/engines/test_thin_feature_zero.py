# Responsibility: Verify faces lying on each other never read as a thin plate.
# Boundaries: cad/thin_features.real_thickness on synthetic surfaces (engines/thin_body, engines/cad_fidelity and the
# reviewer's CAD views read it); their own use of it is tested beside them.
"""Job 470c3eb9 (shell-and-tube exchanger, shell side): the staged wall carries zero-thickness
sheets - baffle and end faces lying on each other, a baffle rim touching the shell - and the
thin-feature probe read them as plates "0.0 mm across". A reading inside the faces' own
tessellation error is a contact, not a plate."""
from __future__ import annotations

import math

import numpy as np
import pytest

from meshpipeline.cad.thin_features import measure_from_triangles, real_thickness


def _sheet(z: float, *, flip: bool, half: float = 0.05, n: int = 14, shift: float = 0.0):
    """One square sheet at height z; `flip` reverses its winding (its normal)."""
    xs = np.linspace(-half, half, n) + shift
    ys = np.linspace(-half, half, n) + shift
    tris = []
    for i in range(n - 1):
        for j in range(n - 1):
            a, b = (xs[i], ys[j], z), (xs[i + 1], ys[j], z)
            c, d = (xs[i + 1], ys[j + 1], z), (xs[i], ys[j + 1], z)
            tris += ([[a, c, b], [a, d, c]] if flip else [[a, b, c], [a, c, d]])
    return np.array(tris, dtype=float)


def _plate(thickness: float, **kw):
    return np.concatenate([_sheet(0.0, flip=False, **kw), _sheet(thickness, flip=True, **kw)])


def _cylinder(radius: float, *, segments: int, outward: bool, phase: float = 0.0,
              length: float = 0.1, rings: int = 4):
    """A tessellated cylinder about z, its normals outward or inward."""
    th = np.linspace(0.0, 2 * math.pi, segments + 1)[:-1] + phase
    zs = np.linspace(0.0, length, rings + 1)
    tris = []
    for k in range(rings):
        for i in range(segments):
            t0, t1 = th[i], th[(i + 1) % segments]
            p = [(radius * math.cos(t), radius * math.sin(t), z) for t in (t0, t1) for z in
                 (zs[k], zs[k + 1])]
            a, a_up, b, b_up = p
            tris += ([[a, b, b_up], [a, b_up, a_up]] if outward
                     else [[a, b_up, b], [a, a_up, b_up]])
    return np.array(tris, dtype=float)


def _thin(tris, cell_m: float = 0.0044):
    """The real thickness readings two cells of cell_m do not fit across, and the coincident count."""
    T = np.asarray(tris, dtype=float)
    t, coincident = real_thickness(T, measure_from_triangles(T))
    thin = np.isfinite(t) & ~coincident & (t < 2.0 * cell_m)
    return T, t, thin, int(coincident.sum())


# faces lying on each other are not a plate

def test_coincident_flat_sheets_read_zero_and_are_no_thickness():
    sheets = _plate(0.0)
    assert np.nanmin(measure_from_triangles(sheets).thickness_m) == 0.0   # the raw probe
    _, _, thin, coincident = _thin(sheets)
    assert not thin.any()
    assert coincident > 0, "the sheets must be recognised, not silently missed"


def test_a_zero_thickness_baffle_offset_in_its_plane_is_no_thickness():
    # the exchanger's case: two sheets in ONE plane, tessellated differently (centroids apart),
    # normals opposed - the probe reads exactly 0 across a lateral offset
    baffle = np.concatenate([_sheet(0.0, flip=False), _sheet(0.0, flip=True, n=11)])
    assert not _thin(baffle)[2].any()


def test_a_micron_reading_is_noise_not_a_plate():
    # 1 micron on a 140 mm part: float noise of coincident faces, far below any real feature
    assert not _thin(_plate(1e-6))[2].any()


def test_two_tessellations_of_one_curved_face_touching_are_no_thickness():
    # a baffle rim lying on the shell: the same 136 mm cylinder, tessellated twice and out of
    # phase, normals opposed. The chords disagree by up to ~0.3 mm - read as a "gap" by the
    # probe, but it is the facets' own sag, not a thickness.
    shell = _cylinder(0.136, segments=48, outward=True)
    rim = _cylinder(0.136, segments=48, outward=False, phase=math.pi / 48)
    both = np.concatenate([shell, rim])
    raw = measure_from_triangles(both).thickness_m
    assert np.isfinite(raw).any() and np.nanmin(raw[np.isfinite(raw)]) < 1e-3
    assert not _thin(both)[2].any()


def test_a_real_thin_sleeve_on_a_curved_face_is_still_found():
    # the guard must not blind the probe to a real curved plate: a 2 mm sleeve wall
    outer = _cylinder(0.136, segments=48, outward=True)
    inner = _cylinder(0.134, segments=48, outward=False, phase=math.pi / 48)
    _, t, thin, _ = _thin(np.concatenate([outer, inner]))
    assert thin.any(), "a 2 mm wall under a 4.4 mm cell must be detected"
    assert 0.0015 < float(t[thin].min()) < 0.0025


def test_a_real_plate_beside_coincident_sheets_is_still_read():
    plate = _plate(0.003)
    touching = _plate(0.0, shift=0.5)          # coincident sheets half a metre away
    T, t, thin, _ = _thin(np.concatenate([plate, touching]))
    assert thin.any() and (T[thin].reshape(-1, 3)[:, 0] < 0.3).all(), \
        "only the real plate reads thin; the touching sheets do not"
    assert float(t[thin].min()) == pytest.approx(0.003, rel=1e-6)


def test_non_finite_geometry_is_no_measurement_never_a_thickness():
    bad = np.full((4, 3, 3), np.nan)
    _, t, thin, _ = _thin(np.concatenate([_plate(0.003), bad]))
    # a few broken triangles beside a real plate: the plate is still found, the NaNs read nothing
    assert thin.any() and not thin[-4:].any()
    assert float(t[thin].min()) == pytest.approx(0.003, rel=1e-6)
