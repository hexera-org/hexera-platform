# Responsibility: Verify WALL-tmp44: a join the CAD kernel stopped with the same message on the plain try and on the
# first fuzzy try is not made a third time (said in the join record); a join that stopped differently, or lost the
# part, still gets every try.
# Boundaries: two synthetic boxes in gmsh; the kernel's join replaced by a stand-in that raises; no file, no mesher.
from __future__ import annotations

import pytest

from meshpipeline.engines.bodyfit import bodyfit_mesh as BM


def _two_boxes(gmsh) -> None:
    gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
    gmsh.model.occ.addBox(5, 0, 0, 10, 10, 10)
    gmsh.model.occ.synchronize()


def _run(monkeypatch, tmp_path, messages: list[str]) -> tuple[dict, int]:
    gmsh = pytest.importorskip("gmsh")
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("t")
        _two_boxes(gmsh)
        calls = []

        def fuse(*_a, **_k):
            calls.append(1)
            raise Exception(messages[min(len(calls), len(messages)) - 1])

        monkeypatch.setattr(gmsh.model.occ, "fuse", fuse)
        monkeypatch.setattr(BM, "_import_cad", lambda g, ws, cad: _two_boxes(g))
        rec: dict = {}
        assert not BM.join_solids(gmsh, tmp_path, {}, rec)
        return rec["join"], len(calls)
    finally:
        gmsh.finalize()


def test_a_join_stopped_the_same_way_twice_is_not_made_a_third_time(monkeypatch, tmp_path):
    j, n = _run(monkeypatch, tmp_path, ["Union failed - BOPAlgo_AlertBuilderFailed "])
    assert n == 2 and len(j["tries"]) == 2
    left = j["repeat_left_out"]
    assert left["rule"] == BM.RULE_JOIN_NO_REPEAT and left["tries_left_out"] == 1
    assert "BOPAlgo_AlertBuilderFailed" in left["words"] and "not tried again" in left["words"]
    assert "BOPAlgo_AlertBuilderFailed" in j["why"]


def test_a_join_stopped_two_different_ways_gets_every_try(monkeypatch, tmp_path):
    j, n = _run(monkeypatch, tmp_path, ["Union failed - first", "Union failed - second"])
    assert n == 3 and len(j["tries"]) == 3 and "repeat_left_out" not in j


def test_only_two_kernel_stops_with_the_same_message_count_as_the_same_failure():
    stop = "the join stopped (Union failed - X)"
    assert BM._stopped_same([{"lost": stop}, {"lost": stop}]) == stop
    assert BM._stopped_same([{"lost": stop}]) == ""
    lost = "the joined body no longer spans the part (its box is off by 1 mm on a part 10 mm across)"
    assert BM._stopped_same([{"lost": lost}, {"lost": lost}]) == ""
    assert BM._stopped_same([{"lost": stop}, {"lost": "the join stopped (Union failed - Y)"}]) == ""
