# Responsibility: Pin wave-6 lead decision 7 - a typed engine Opus has no route for (gmsh CFD) on Opus's run: a VALID
#   mesh a non-validity check refused is delivered (never-fatal rail, NODE-1), with the refusal said plainly and the
#   mesher named, and recorded as not reviewed - never lost at `__end__` because Opus did not build it.
# Boundaries: pipeline/executor._judge (its gates, finalize, fence and publisher faked), pipeline/graph routing and
#   agents/reviewer/visual.node_reviewer's not-reviewed line; no mesher, no model.
from __future__ import annotations

import asyncio
import json

import pytest

import meshpipeline.pipeline.executor as ex
from meshpipeline.engines import gates as GT
from meshpipeline.pipeline import graph as G
from meshpipeline.pipeline import opus_run as OR

#: a sound gmsh flow mesh: no fatal cells, cells counted - only its element quality is under the floor
QUALITY = {"fatal": [], "cells": 40000, "min_sicn": 0.004, "quality_bar": "cfd"}
FACTS = {"checks": [{"key": "min_sicn", "label": "element quality (SICN)", "measured": 0.004, "op": ">=",
                     "threshold": 0.01}]}


def _typed_gmsh(ws, **over) -> dict:
    # the stage before the plan step leaves no approval: the run is Opus's by its kind (a 3D external flow), the
    # engine the user typed is gmsh, and no Opus mark is in the workspace (Opus did not build it)
    st = {"job_id": "j-gmsh", "purpose": "external_cfd", "flow_topology": "external", "dimensionality": "3D",
          "engine": "gmsh", "engine_source": "user_direct", "retry_count": 0, "openfoam_workspace": str(ws),
          "intake_patches": [], "engine_params": {}, "repair_handback": {}}
    st.update(over)
    return st


class _Pub:
    def __getattr__(self, name):
        async def _noop(*a, **k):
            return None
        return _noop


@pytest.fixture
def judged(monkeypatch, tmp_path):
    from meshpipeline.application import execution_fence

    async def _owner(*a, **k):
        return None

    class _Gmsh:
        name = "gmsh"

        def finalize(self, *a, **k):
            return {"success": True, "output": "finalized"}

    class _TL:
        def __init__(self, *a, **k):
            pass

        def log(self, *a, **k):
            pass

    (tmp_path / "mesh_manifest.json").write_text(json.dumps({"schema_version": 1, "patches": ["body", "farfield"],
                                                             "quality": QUALITY}))
    monkeypatch.setattr(execution_fence, "assert_current_owner", _owner)
    monkeypatch.setattr(ex, "execution_publisher", lambda *a, **k: _Pub())
    monkeypatch.setattr(ex, "get_engine", lambda *a, **k: _Gmsh())
    monkeypatch.setattr(ex, "TrainingLogger", _TL, raising=False)
    refused = GT.refuse("[SICN] element quality 0.004 under the 0.01 floor", "mesh_quality", **FACTS)
    monkeypatch.setattr(GT, "run_gates", lambda gates, ctx, on_result=None: (False, "sicn_floor", refused))
    monkeypatch.setattr(ex, "rest_deliverable", lambda *a, **k: (True, "", None, []))
    return tmp_path


def test_the_run_is_opus_s_and_opus_does_not_build_it(tmp_path):
    st = _typed_gmsh(tmp_path)
    assert OR.owns(st) and not OR.builds(st) and not OR.drives(st)


def test_a_valid_typed_gmsh_cfd_mesh_a_check_refused_is_delivered_not_lost(judged):
    st = _typed_gmsh(judged)
    out = asyncio.run(ex.node_executor(st))
    # the proof of the bug (base 76b58b2a3): executor_success False, and the graph ended the run at __end__ on a valid
    # mesh - _opus_after_failure / _opus_kept_mesh need Opus's mark, which a gmsh build never has
    assert out["executor_success"] is True, out.get("executor_failed_gate")
    concern = [c for c in out["requirement_caveats"] if c.get("gate") == "sicn_floor"]
    assert concern and "0.004" in concern[0]["words"] and "0.01" in concern[0]["words"]
    assert "way_on" not in concern[0]                    # Opus's run: no fixed way on of the older routes
    after = {**st, **out}
    assert G.route_after_executor(after) == "node_reviewer"


def test_the_delivery_says_the_mesher_and_the_refusal_and_is_not_reviewed(judged, monkeypatch):
    from meshpipeline.agents.reviewer import visual as V
    monkeypatch.setattr(V, "execution_publisher", lambda *a, **k: _Pub())
    st = _typed_gmsh(judged)
    out = asyncio.run(ex.node_executor(st))
    rev = asyncio.run(V.node_reviewer({**st, **out}))
    said = rev["review_not_done"]
    assert rev["reviewer_verdict"] == "" and "NOT REVIEWED" in rev["reviewer_result"]
    from meshpipeline.engines.registry import engine_label
    assert said.startswith(engine_label("gmsh", start=True)) and "did not review" in said   # the mesher, named
    # a check refused it: the line never says every automatic check passed
    assert "checks passed" not in said and "refused" in said


def test_the_graph_on_the_base_shape_of_that_state_would_have_ended_on_nothing(judged):
    tmp_path = judged
    # the state the base executor left (refused, kept as sound with its concern): Opus's route ends it, because the
    # kept mesh carries no Opus mark. The executor now never leaves this state for a typed engine Opus has no route for
    st = _typed_gmsh(tmp_path, executor_success=False, executor_failed_gate="sicn_floor",
                     sound_attempts=[{"attempt": 0, "workspace": str(tmp_path), "manifest": {"quality": QUALITY},
                                      "refused": "sicn_floor"}])
    from meshpipeline.engines import resolution_policy as RP
    assert RP.deliverable_sound(st) is not None          # a valid mesh was there to deliver
    assert G.route_after_executor(st) == G.END


def test_opus_s_own_route_still_gets_the_refusal_back_while_attempts_are_left(judged):
    # an engine Opus builds (bodyfit) with no Opus mark yet: the refusal is not delivered here - Opus's next attempt
    # is told (R4); only a typed engine with no Opus route is delivered at once
    st = _typed_gmsh(judged, engine="bodyfit", engine_source="system")
    assert OR.drives(st)
    out = asyncio.run(ex.node_executor(st))
    assert out["executor_success"] is False


#: a valid mesh that misses 70% of the CAD surface: the last resort (LAD-cfd-tmp30)
FAR = {**QUALITY, "min_sicn": 0.2, "cad_fidelity": {"surface": {"cad_to_mesh": {"cad_missed_share": 0.7},
                                                                 "mesh_to_cad": {"wall_off_share": 0.1}},
                                                     "volume": {"error": 0.05}}}


def test_a_last_resort_on_opus_s_run_says_what_was_measured_never_that_no_engine_built_closer(judged, monkeypatch):
    """Wave 12 B (pipeline_runtime D2): "No engine built a closer one, so this valid mesh is delivered as the best there
    was" claims a comparison between engines - on Opus's run no ladder runs, so only the measured share is said. A kept
    run's ladder still says the whole sentence."""
    from meshpipeline.pipeline import engine_fallback as lad
    (judged / "mesh_manifest.json").write_text(json.dumps({"schema_version": 1, "patches": ["body", "farfield"],
                                                           "quality": FAR}))
    refused = GT.refuse("[CAD_FIDELITY] 70% of the CAD surface missed", "cad_fidelity")
    monkeypatch.setattr(GT, "run_gates", lambda gates, ctx, on_result=None: (False, "cad_fidelity", refused))
    st = _typed_gmsh(judged)
    out = asyncio.run(ex.node_executor(st))
    assert out["executor_success"] is True, out.get("executor_failed_gate")
    concern = [c for c in out["requirement_caveats"] if c.get("gate") == "cad_fidelity"]
    assert concern and concern[0]["last_resort"] == lad.LAD_FAR_FROM_CAD
    words = concern[0]["words"]
    assert words.startswith("About 70% ") and "much of the part's shape is missing from this mesh" in words
    assert "No engine" not in words and "best there was" not in words
    assert lad.MEASURED_WORDS not in concern[0] and "way_on" not in concern[0]
    # the kept ladder's concern (no owner in it) keeps its own sentence
    kept = lad.deliverable_refusal("cad_fidelity", FAR, {})
    assert kept["words"].endswith(lad.LADDER_BEST_THERE_WAS) and kept["words"].startswith(words)
