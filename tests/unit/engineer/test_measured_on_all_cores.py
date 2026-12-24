"""The faces are drawn and the thicknesses measured on every core the machine gives: whatever their number, each fact and each array is
the same to the last digit, and what a worker could not make is made all the same."""
from __future__ import annotations

import json
import os

import numpy as np
import pytest

from meshpipeline.cad import fork_map as FM
from meshpipeline.engines.true_drawing import cross


@pytest.mark.parametrize("a, b", [((3,), (3,)), ((7, 3), (7, 3)), ((5, 3), (3,)), ((4, 3, 3), (4, 3, 3))])
def test_the_cross_product_is_numpys_own(a, b):
    rng = np.random.default_rng(3)
    one, two = rng.normal(size=a) * 1e3, rng.normal(size=b) / 7.0
    assert np.array_equal(cross(one, two), np.cross(one, two))


@pytest.fixture()
def three(monkeypatch):
    """Work shared at once, among three."""
    monkeypatch.setattr(FM, "ALONE_S", 0.0)
    monkeypatch.setenv("HEXERA_SHELL_WORKERS", "3")
    monkeypatch.setitem(FM._POOL_OFF, "off", False)


def test_the_answers_come_in_the_order_asked_from_more_than_one_worker(three):
    got = FM.shared(lambda i: (i * i, os.getpid()), list(range(40)))
    assert [v for v, _pid in got] == [i * i for i in range(40)]
    assert os.getpid() not in {pid for _v, pid in got} and FM.shared(lambda i: i, []) == []


def test_what_a_worker_could_not_make_is_made_here(three):
    here = os.getpid()

    def fn(i):
        if i == 5 and os.getpid() != here:
            raise MemoryError("no room")
        return i, os.getpid()
    got = FM.shared(fn, list(range(12)))
    assert [i for i, _pid in got] == list(range(12)) and got[5][1] == here


def test_work_that_is_soon_done_starts_nobody():
    assert {pid for _i, pid in FM.shared(lambda i: (i, os.getpid()), list(range(6)))} == {os.getpid()}


def _read(tmp_path, name):
    gmsh = pytest.importorskip("gmsh")
    from meshpipeline.engineer import gmsh_facts as GF
    path = tmp_path / "part.step"
    if not path.exists():
        gmsh.initialize(["-noenv"])
        try:
            occ = gmsh.model.occ
            plate = occ.addBox(0, 0, 0, 60, 40, 4)
            holes = [(3, occ.addCylinder(10 + 10 * i, 20, -1, 0, 0, 6, 2 + 0.3 * i)) for i in range(5)]
            occ.cut([(3, plate)], holes)
            ball = occ.addSphere(30, 20, 30, 12)
            occ.cut([(3, ball)], [(3, occ.addTorus(30, 20, 30, 10, 3))])
            occ.addCone(80, 0, 0, 0, 0, 20, 8, 0)
            occ.synchronize()
            gmsh.write(str(path))
        finally:
            gmsh.finalize()
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        GF.load(gmsh, str(path), keep=tmp_path / name)
        return GF.scene_facts(gmsh)
    finally:
        gmsh.finalize()


def test_a_part_is_measured_the_same_on_one_core_and_on_three(tmp_path, monkeypatch, three):
    from meshpipeline.engineer import kernel_drawing as DRAWN
    monkeypatch.setattr(DRAWN, "FACES", 3)          # (a small part, so more than one piece of it)
    shared, asked = FM.fork_map, []
    monkeypatch.setattr(FM, "fork_map", lambda fn, items, **kw: asked.append((kw["what"], len(items))) or shared(fn, items, **kw))
    facts, arrays = _read(tmp_path, "three")
    assert {"drawn faces", "thicknesses"} <= {what for what, n in asked if n > 1}
    monkeypatch.setenv("HEXERA_SHELL_WORKERS", "1")
    alone, own = _read(tmp_path, "one")
    assert json.dumps(facts, sort_keys=True) == json.dumps(alone, sort_keys=True)
    assert set(arrays) == set(own) and all(np.array_equal(arrays[k], own[k]) for k in own)
    assert any(f["thickness_mm"] for f in facts["faces"]) and any(e["wedge_deg"] for e in facts["edges"])
