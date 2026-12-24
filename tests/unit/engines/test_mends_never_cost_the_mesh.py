# Responsibility: Verify that a finishing pass that breaks or makes the mesh worse gives back the mesh from before it, and that it is told (Areen's pipeline, 22 Dec).
# Boundaries: synthetic arrays and fakes; no mesher.
from __future__ import annotations

import json

import numpy as np
import pytest

from meshpipeline.engines.bodyfit import flat_mend as FM
from meshpipeline.engines.bodyfit import runner as RN
from meshpipeline.engines.bodyfit import skew_mend as SM
from meshpipeline.engines.bodyfit import spot_fill as SF
from meshpipeline.engines.bodyfit import straighten as ST

X = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1.4, 1, 0.3]])
T = np.array([[0, 1, 2, 3], [1, 2, 3, 4]])


def test_squaring_that_breaks_or_makes_it_worse_gives_the_points_back(monkeypatch):
    def breaks(*_a):
        raise IndexError("a row past the end")
    monkeypatch.setattr(ST, "_spots_straightened", breaks)
    got, rec = ST.straighten(X, T, bar_deg=1.0)
    assert (got == X).all() and rec["moved"] == 0 and "a row past the end" in rec["put_back"]


def test_worse_after_squaring_is_undone(monkeypatch):
    def worse(P, _T, _bar):
        P += 0.3                                                    # (in place, as the pass itself works)
        return P, {"before": 80.0, "after": 85.0, "bad_before": 1, "bad_after": 3, "moved": 5}
    monkeypatch.setattr(ST, "_straighten", worse)
    got, rec = ST.straighten(X, T, bar_deg=1.0)
    assert (got == X).all() and rec["after"] == 80.0 and rec["bad_after"] == 1 and rec["put_back"].startswith("3 faces past 1 degrees")


class _Gmsh:
    """A gmsh with one volume of tetrahedra, whose write breaks once when `break_at` cells are asked."""
    def __init__(self):
        self.nodes, self.cells, self.fail = None, None, True
        m = type("m", (), {})()
        m.mesh = self
        self.model = m
        self.option = self

    def clear(self, _dims):
        self.nodes = self.cells = None

    def addNodes(self, _d, _v, tags, xyz):
        self.nodes = (list(tags), list(xyz))

    def addElementsByType(self, _v, _k, _t, conn):
        if self.fail:
            self.fail = False
            raise RuntimeError("gmsh would not take the cells")
        self.cells = list(conn)


def test_a_flat_mend_that_cannot_be_written_back_leaves_the_volume_as_it_was():
    g = _Gmsh()
    tags, conn = np.arange(1, 6), T + 1
    with pytest.raises(RuntimeError):
        try:
            FM._write(g, 1, tags, X * 2, conn)
        except Exception:
            FM._write(g, 1, tags, X, conn)
            raise
    assert g.cells == conn.ravel().tolist() and g.nodes[1] == X.ravel().tolist()


def test_a_band_mend_that_breaks_half_way_puts_the_whole_mesh_back(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import band_mend as BM
    pm = tmp_path / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    (pm / "points").write_text("as built")

    def half_way(ws, *_a, **_k):
        (ws / "constant" / "polyMesh" / "points").write_text("half written")
        raise ValueError("lost a face")
    monkeypatch.setattr(BM, "mend_non_ortho", half_way)
    monkeypatch.setattr(RN, "_check", lambda ws, **_k: {"mesh_ok": True, "read": (ws / "constant" / "polyMesh" / "points").read_text()})
    monkeypatch.setattr(RN, "_spec_of", lambda _ws: {})
    q, rec = RN._band_mended(tmp_path, {"mesh_ok": True, "max_non_ortho": 89.0}, {}, bashrc="")
    assert "lost a face" in rec["band_mend"]["put_back"] and q["read"] == (pm / "points").read_text() == "as built"
    assert not (tmp_path / "before_band_mend").exists()


def test_a_skew_mend_that_breaks_puts_its_own_points_back_and_never_another_meshs(tmp_path, monkeypatch):
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines import foam_write as FW
    pm = tmp_path / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    (pm / "points").write_text("as built")
    (tmp_path / SM.BACKUP).write_text("of the mesh before")
    monkeypatch.setattr(SM, "skew_set", lambda _ws: np.array([3]))
    monkeypatch.setattr(CM, "read", lambda _ws: {"n_cells": 1})
    monkeypatch.setattr(CM, "kind_of_cells", lambda _m: np.array([0]))
    monkeypatch.setattr(SM, "mend_points", lambda *_a, **_k: (_ for _ in ()).throw(KeyError("before anything was written")))
    assert "put_back" in SM.mend(tmp_path) and (pm / "points").read_text() == "as built"

    def half_way(where, _x):
        (where / "points").write_text("half written")
        raise OSError("disk full")
    monkeypatch.setattr(SM, "mend_points", lambda *_a, **_k: (X, {"changed": True}))
    monkeypatch.setattr(FW, "write_points", half_way)
    rec = SM.mend(tmp_path)
    assert "disk full" in rec["put_back"] and not rec["changed"] and (pm / "points").read_text() == "as built"


def test_every_pass_that_was_undone_is_told_with_the_build():
    stage = {"fill_straightened": {"put_back": "ValueError: x"}, "fill_quality_pass": [{"method": ""}, {"method": "Netgen", "stopped": "broke"}],
             "band_flat_mend": [{"put_back": "no"}]}
    r = {"skew_mend": {"put_back": "worse", "band_mend": {"put_back": "worse too"}}}
    said = SF.mends_put_back(stage, r)
    assert len(said) == 5 and all(s.endswith("the mesh from before it was put back") for s in said)
    assert json.dumps(said) and SF.mends_put_back({}, {}) == [] and SF.mends_put_back({"fill_straightened": {"moved": 3}}, {}) == []
