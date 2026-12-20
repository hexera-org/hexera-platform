# Responsibility: Verify an engine is recommended, switched to and offered only when its declared passage capability covers the case, and that a case no other engine covers gets an honest out.
"""SEPARATE PASSAGES AND THE ENGINES THAT MESH THEM.

The round-3 sweep (2026-10-18) had 11 dev cases whose openings lie on several passages that do
not connect (two coronary trees, an AAA phantom's 5 and 9 outlet groups, a hotend nozzle). cfMesh
meshes them side by side (one cartesianMesh run per passage, merged); when its mesh failed, the
ladder moved to snappyHexMesh "which delivers the same approved mesh" - and snappy's driver, which
fills only the passage its seed point is in, refused every one before it ran. These tests hold
each engine to its declared passage count (FlowSupport.max_passages), everywhere an engine is
chosen: the recommender, the ladder's rungs, the switch, the offer a failed run ends with.
"""
# CLEAN-OUT (wave 3, 20 Dec, lead decision 9): the ladder walks these tests once pinned - a broken 3D cfMesh run moved
# to Netgen, never to snappyHexMesh, on a case of several passages, and the offers it ended with - are 3D flow runs,
# always Opus's: no ladder walks there. What stays is engine-neutral: the declarations, the count, the staging's count
# the ladder keeps, and the recommender.
from __future__ import annotations

import asyncio
import json
import logging

import numpy as np
import pytest

from meshpipeline.cad.fluid_passages import (
    MAX_PASSAGES,
    PASSAGES_READ_FILE,
    passage_count,
    staged_passage_count,
)
from meshpipeline.cad.shape_traits import ShapeTraits
from meshpipeline.engines.capability import covers_passages, engines_covering, ladder_order
from meshpipeline.engines.registry import engine_names, get_spec
from meshpipeline.pipeline import engine_fallback as lad

INTERNAL = [{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"},
            {"name": "outlet_2", "type": "outlet"}, {"name": "wall", "type": "wall"}]


def test_every_internal_engine_declares_how_many_passages_one_job_meshes():
    declared = {n: get_spec(n).max_passages_for("internal") for n in engine_names()
                if get_spec(n).max_passages_for("internal") is not None}
    assert set(declared) == set(ladder_order("internal"))
    # cfMesh meshes every passage side by side, up to what one mesh holds (its driver's own limit);
    # Netgen fills every closed piece of the staged boundary in one volume; snappy fills the one
    # its seed point is in; VMTK and gmsh fill one lumen / one volume; the hex core meshes each separate space with
    # its own inlet and outlet and puts them side by side (internal_run.run_spaces)
    assert declared == {"cfmesh": MAX_PASSAGES, "netgen": MAX_PASSAGES, "snappy": 1, "vmtk": 1,
                        "gmsh": 1, "bodyfit": MAX_PASSAGES}


@pytest.mark.parametrize("n, flow, expect", [
    (None, "internal", {"cfmesh", "snappy", "vmtk", "gmsh", "netgen", "bodyfit"}),   # not counted: nothing ruled out
    (1, "internal", {"cfmesh", "snappy", "vmtk", "gmsh", "netgen", "bodyfit"}),
    (2, "internal", {"cfmesh", "netgen", "bodyfit"}),
    (MAX_PASSAGES, "internal", {"cfmesh", "netgen", "bodyfit"}),
    (MAX_PASSAGES + 1, "internal", set()),
    (5, "external", {"cfmesh", "snappy", "gmsh", "bodyfit"}),                # passages are an internal fact
])
def test_the_capability_filter(n, flow, expect):
    order = ladder_order(flow)
    assert set(engines_covering(order, flow, n)) == expect
    assert all(covers_passages(get_spec(e), flow, n) == (e in expect) for e in order)


# the count: measured before the run, read off every attempt's own staging

def _two_tubes(scale: float = 1.0) -> tuple[np.ndarray, list[dict]]:
    from meshpipeline.cad.stl_io import _box_triangles

    def tube(x0):                     # an open square tube 10 x 10 x 40 mm, open at both ends
        return _box_triangles((x0, 0, 0), (x0 + 0.01, 0.01, 0.04))[:8]

    def port(name, role, x, z):
        return {"name": name, "type": role, "near_mm": [x, 5.0, z], "width_mm": 10.0,
                "height_mm": 10.0}

    tris = np.asarray(tube(0.0) + tube(0.03), dtype=float) * scale
    return tris, [port("inlet", "inlet", 5, 0), port("outlet", "outlet", 5, 40),
                  port("inlet_2", "inlet", 35, 0), port("outlet_3", "outlet", 35, 40),
                  {"name": "wall", "type": "wall"}]


def test_the_staging_counts_two_tubes_that_do_not_touch_as_two_passages():
    tris, patches = _two_tubes()
    assert passage_count(tris, patches) == 2
    assert passage_count(tris[:8], patches[:2] + patches[-1:]) == 1
    assert passage_count(tris, patches[:1]) is None                # one opening: nothing to count
    # a tube no inlet opens into is told and left out by the meshers' own staging (INS-40): no passage to count
    no_inlet = [patches[0], patches[1], {**patches[2], "name": "outlet_2", "type": "outlet"}, *patches[3:]]
    assert passage_count(tris, no_inlet) == 1


def test_the_shape_traits_carry_the_passage_count(tmp_path):
    from meshpipeline.cad.shape_traits import measure_file
    from meshpipeline.cad.stl_io import write_stl_binary

    tris, patches = _two_tubes(scale=1000.0)                       # the file is in millimetres
    path = tmp_path / "two_tubes.stl"
    write_stl_binary(path, [tuple(map(tuple, t)) for t in tris.tolist()])
    traits = measure_file(path, flow="internal", input_kind="body-surface", patches=patches,
                          surface_unit_to_m=0.001)
    assert traits.passages == 2
    assert measure_file(path, flow="external", patches=patches).passages is None


def test_an_attempts_own_staging_is_the_count_the_ladder_keeps(tmp_path):
    assert staged_passage_count(tmp_path) is None
    (tmp_path / PASSAGES_READ_FILE).write_text(json.dumps(
        {"passages": [{"ports": ["inlet"]}, {"ports": ["outlet_1"]}], "read": True}))
    assert staged_passage_count(tmp_path) == 2
    st = lad.with_staged_passages({"openfoam_workspace": str(tmp_path),
                                   "engine_ladder": {"passages": 1, "passages_source": "measured"}})
    assert lad.passages_of(st) == 2 and st["engine_ladder"]["passages_source"] == lad.PASSAGES_STAGED
    (tmp_path / PASSAGES_READ_FILE).write_text(json.dumps({"passages": [], "read": False}))
    assert staged_passage_count(tmp_path) is None


# the recommender

def test_the_recommender_ranks_only_engines_that_mesh_the_passages():
    from meshpipeline.engines.fitness import recommend
    able = ["cfmesh", "snappy", "vmtk", "gmsh"]
    several = ShapeTraits(flow="internal", form="cad", passages=2)
    assert recommend(several, able).ranking == ["cfmesh"]
    one = ShapeTraits(flow="internal", form="cad", passages=1)
    assert set(recommend(one, able).ranking) == set(able)
    # past every engine's declaration nothing is hidden: the run's own refusal says what to do
    many = ShapeTraits(flow="internal", form="cad", passages=MAX_PASSAGES + 1)
    assert set(recommend(many, able).ranking) == set(able)


# the start-of-run log

def test_a_confirmed_recommendation_is_not_logged_as_the_users_pin(caplog, monkeypatch):
    import meshpipeline.pipeline.engine_select as es

    async def _no_order(state, engine):
        return {}

    monkeypatch.setattr(es, "_measured_ladder", _no_order)
    monkeypatch.setattr(es, "_log_selection", lambda *a, **k: None)
    with caplog.at_level(logging.INFO, logger=es.logger.name):
        asyncio.run(es.node_engine_select({"job_id": "j", "engine": "cfmesh",
                                           "engine_source": lad.SOURCE_SUGGESTED}))
        asyncio.run(es.node_engine_select({"job_id": "j", "engine": "cfmesh",
                                           "engine_source": lad.SOURCE_USER}))
    lines = [r.getMessage() for r in caplog.records if "pinned" in r.getMessage()]
    assert "engine 'cfmesh' pinned (recommended, confirmed by the user)" in lines[0]
    assert "engine 'cfmesh' pinned (user named it)" in lines[1]
