# Responsibility: LAD-cfd-tmp63 - a room inside the body behind a narrow opening is measured and told, and keeps every cell.
# Boundaries: a synthetic wall; no mesher runs.
from __future__ import annotations

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import enclosed_air as EA
from meshpipeline.engines.bodyfit import runner as R

PM = ("points", "faces", "owner", "neighbour", "boundary")


def _box(lo, hi) -> np.ndarray:
    a, b = np.array(lo, float), np.array(hi, float)
    q = [((0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)),
         ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)), ((0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)),
         ((0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1))]
    return np.array([[a + np.array(p) * (b - a) for p in (f[0], f[i], f[i + 1])] for f in q for i in (1, 2)])


def _chamber(slot: float) -> np.ndarray:
    """A 40 mm block with a 20 mm chamber in it, open to the outside through a slot `slot` mm wide in its top."""
    h = 0.5 * slot
    parts = [((-20, -20, -20), (20, 20, -10)), ((-20, -20, -10), (20, -10, 10)), ((-20, 10, -10), (20, 20, 10)),
             ((-20, -10, -10), (-10, 10, 10)), ((10, -10, -10), (20, 10, 10)), ((-20, -20, 10), (-h, 20, 20)),
             ((h, -20, 10), (20, 20, 20)), ((-h, -20, 10), (h, -5, 20)), ((-h, 5, 10), (h, 20, 20))]
    return np.concatenate([_box(lo, hi) for lo, hi in parts])


def test_a_chamber_behind_a_narrow_slot_is_measured_and_told_and_keeps_all_its_cells(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    tris = _chamber(3.0)
    monkeypatch.setattr(BM, "_read_wall", lambda ws: (tris.reshape(-1, 3), np.arange(3 * len(tris)).reshape(-1, 3)))
    pm = tmp_path / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    for f in PM:
        (pm / f).write_text(f)
    got = R._narrow_rooms(tmp_path, {"wall_m": 2e-3, "wall_name": "body"})
    assert got["rooms"] == 1 and got["opening_mm"] == pytest.approx(6.0, rel=0.2) and got["volume_mm3"] > 4000
    at = np.array(got["places"][0]["at_mm"])
    assert (np.abs(at) < 10).all()                                    # a point in the chamber's own air
    assert "is meshed like the rest of the air" in got["words"]
    assert {f.name: f.read_text() for f in pm.iterdir()} == {f: f for f in PM}
    assert not hasattr(EA, "leave_out")


def test_a_reading_of_the_rooms_that_stops_never_costs_the_mesh(tmp_path, monkeypatch):
    monkeypatch.setattr(EA, "measure", lambda *a, **kw: 1 / 0)
    assert "were not measured" in R._narrow_rooms(tmp_path, {"wall_m": 1e-3})["why"]
