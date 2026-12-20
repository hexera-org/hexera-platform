# Responsibility: Verify the engine fallback ladder switches only when another engine delivers the approved mesh, and offers - never delivers - anything less.
# KEPT-ROUTE STATES (clean-out wave 3, 20 Dec, lead decisions 7 and 9): the ladder, its offers and the word readers
# below run only on a kept route's run. The states here are REAL kept 2D flow runs - the declaration a 2D intake
# admits (a single 'empty' front/back patch; cfMesh from a body surface outside a body, gmsh from a fluid domain), and
# the owner the run's own start records (opus_run.owner_of: "kept"), never a forged one. Every 3D flow run is Opus's,
# so the snappyHexMesh / VMTK / hex-core rungs and the cfMesh <-> snappyHexMesh same-contract switch these tests once
# pinned on 3D states are no run's (on Opus's run: tests/unit/pipeline/test_older_routes_pipeline_runtime.py).
from __future__ import annotations

import asyncio
import time

import pytest

import meshpipeline.agents.builder.settings as bcfg
import meshpipeline.settings.policy as polcfg
from meshpipeline.engines.registry import engine_names, engines_producing_topology, get_spec
from meshpipeline.pipeline import engine_fallback as lad
from meshpipeline.pipeline import opus_run

#: the one spanwise patch a true 2D OpenFOAM case is declared with (engines/base: missing_empty_patch_2d)
EMPTY_2D = {"name": "frontAndBack", "type": "empty"}
EXTERNAL = [{"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}, EMPTY_2D]
INTERNAL = [{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"},
            {"name": "wall", "type": "wall"}, EMPTY_2D]


def _kept(s: dict) -> dict:
    """The owner the run's start records for this state (pipeline/engine_select via opus_run.owner_of) - read, never
    set: a state Opus would own is no fixture of the kept ladder."""
    assert "2D" in get_spec(str(s.get("engine"))).input_contract.dimensionalities, f"{s.get('engine')} meshes no 2D"
    owner = opus_run.owner_of(s)
    assert owner == opus_run.OWNER_KEPT, f"{s.get('engine')} {s.get('dimensionality')} is Opus's run, not a kept one"
    return {**s, opus_run.RUN_OWNER: owner}


def _external(**kw) -> dict:
    """A kept 2D external flow on cfMesh, from the body's surface."""
    s = {"job_id": "j", "engine": "cfmesh", "engine_source": lad.SOURCE_SUGGESTED,
         "purpose": "external_cfd", "input_kind": "body-surface", "dimensionality": "2D",
         "intake_patches": [dict(p) for p in EXTERNAL], "engine_params": {},
         "request_txt": "External flow around a wing section at 40 m/s, standard mesh.",
         "review_brief_txt": "", "retry_count": 1, "executor_success": False,
         "executor_failed_gate": "finalize", "builder_deadline_epoch": 0.0,
         "pipeline_deadline_epoch": 0.0, "engine_ladder": {}}
    s.update(kw)
    return _kept(s)


def _fluid_domain(**kw) -> dict:
    """A kept 2D internal flow on gmsh, from the fluid domain."""
    s = {"job_id": "j", "engine": "gmsh", "engine_source": lad.SOURCE_SUGGESTED,
         "purpose": "internal_cfd", "input_kind": "fluid-domain", "dimensionality": "2D",
         "intake_patches": [dict(p) for p in INTERNAL], "engine_params": {"element_order": "2"},
         "request_txt": "Internal flow through a blade-row passage section.", "review_brief_txt": "",
         "retry_count": 1, "executor_success": False, "executor_failed_gate": "sicn_floor",
         "builder_deadline_epoch": 0.0, "pipeline_deadline_epoch": 0.0, "engine_ladder": {}}
    s.update(kw)
    return _kept(s)


def test_the_fixtures_are_real_kept_2d_runs_their_engine_admits():
    # what a 2D intake declares, admitted by the engine as declared, and recorded as the kept route's at the start
    for st in (_external(), _fluid_domain(), _external(engine="gmsh", input_kind="fluid-domain")):
        assert "2D" in get_spec(st["engine"]).input_contract.dimensionalities
        assert not get_spec(st["engine"]).admit(lad._declared_evidence(st, st["engine"]))
        assert not opus_run.owns(st)
    # the same declaration in 3D is Opus's run, whatever the engine: no ladder walks there
    for engine in ("cfmesh", "gmsh", "snappy", "vmtk", "bodyfit", "netgen"):
        assert opus_run.owner_of({**_external(), "engine": engine, "dimensionality": "3D",
                                  opus_run.RUN_OWNER: ""}) == opus_run.OWNER_OPUS


def test_no_kept_2d_flow_run_has_another_rung():
    # the ladder of each real kept 2D flow is its own engine alone: gmsh takes no body surface outside a body, cfMesh
    # no fluid domain, and cfMesh builds no 'empty' boundary in internal flow - so a kept run stays on its engine
    for st in (_external(), _fluid_domain(), _external(engine="gmsh", input_kind="fluid-domain")):
        assert [r.engine for r in lad.ladder(st)] == [st["engine"]]


@pytest.fixture
def quiet(monkeypatch):
    """Record what the node would publish and capture, instead of reaching a stream."""
    import meshpipeline.pipeline.engine_select as es

    said: list[str] = []
    events: list[dict] = []

    async def _pub(job_id, text, op_id):
        said.append(text)

    def _log(job_id, payload, *, op_id="engine-select"):
        events.append({"op_id": op_id, **payload})

    monkeypatch.setattr(es, "_publish", _pub)
    monkeypatch.setattr(es, "_log_selection", _log)
    monkeypatch.setattr(bcfg, "MAX_BUILDER_RETRIES", 1)
    monkeypatch.setattr(polcfg, "ENGINE_FALLBACK_ENABLED", True)
    return said, events


def _node(state: dict) -> dict:
    return asyncio.run(lad.node_engine_fallback(state))


# the declarations the ladder stands on

def test_every_engine_that_produces_a_topology_is_on_its_ladder():
    for topo in ("external", "internal"):
        order = lad.fallback_order(topo)
        missing = set(engines_producing_topology(topo)) - set(order)
        assert not missing, f"{sorted(missing)} produce {topo} flow but are not on its ladder"


def test_the_ladder_order_is_read_from_the_engines_declarations_not_a_list():
    # every engine designed for the flow, read from its own spec, so a new engine joins from its
    # spec alone - and ranked by the measured rules over the whole flow, never a fixed order
    from meshpipeline.engines.capability import ladder_order
    from meshpipeline.engines.fitness import flow_ranking
    for flow in ("external", "internal"):
        assert set(lad.fallback_order(flow)) == set(ladder_order(flow))
        assert lad.fallback_order(flow) == flow_ranking(flow)
    import inspect
    src = inspect.getsource(lad)
    assert '"cfmesh", "snappy"' not in src, "the ladder lists engines by hand again"


def test_every_implemented_engine_declares_what_it_delivers():
    for name in engine_names():
        assert get_spec(name).delivered_mesh is not None, (
            f"{name} does not declare its delivered mesh - the ladder cannot compare it")


def test_every_failure_cause_has_a_ladder_class_and_every_gate_declares_one():
    # ONE vocabulary: the ladder classifies the executor's causes, never gate keys, so a new cause
    # or a gate without a declared cause cannot slip past it
    from meshpipeline.contracts.failure_cause import FailureCause
    assert set(lad._LADDER_CLASS) == set(FailureCause)
    for name in engine_names():
        for gate in get_spec(name).gates:
            assert gate.cause in lad._LADDER_CLASS, f"{name}.{gate.key} declares no known cause"


def test_a_cause_the_retry_policy_calls_hopeless_never_moves_the_run_unless_an_engine_changes_it():
    from meshpipeline.contracts.failure_cause import FailureCause, retry_can_help
    for cause in FailureCause:
        f = lad.classify({"engine": "cfmesh", "executor_success": False,
                          "executor_failed_gate": "manifest_valid",
                          "executor_failure_cause": cause.value})
        if not retry_can_help(cause):
            assert f.kind == lad.NEVER or cause in lad._ONLY_ANOTHER_ENGINE_CHANGES, (
                f"{cause} is hopeless to the retry policy but the ladder would switch on it")
    # the one the policy calls hopeless that another engine does change: a refused geometry
    assert lad.classify({"engine": "gmsh", "executor_failure_cause": "geometry_rejected",
                         "executor_failed_gate": "geometry"}).kind == lad.ENGINE
    # a mismatch the builder names (retry_may_fix) is retryable, and still never an engine switch
    assert lad.classify({"engine": "gmsh", "executor_failed_gate": "patch_contract",
                         "executor_failure_cause": "contract_mismatch",
                         "executor_failure_facts": {"retry_may_fix": True}}).kind == lad.NEVER
    # a mesh too coarse whose cheapest rebuild here is over the cell limit: not retried on this
    # engine (failure_cause.rebuild_over_limit), but another engine sizes its cells another way -
    # the run keeps its offer
    over = {"cells_across": 6.0, "needed": 12, "cells": 4_000_000, "cell_limit": 8_000_000,
            "rebuild_cells": 16_000_000}
    assert not retry_can_help("under_resolved", over)
    assert lad.classify({"engine": "cfmesh", "executor_failed_gate": "resolution_floor",
                         "executor_failure_cause": "under_resolved",
                         "executor_failure_facts": over}).kind == lad.FIXABLE


def test_a_record_without_a_cause_reads_the_cause_the_executor_would_have_recorded():
    # the gate's declared cause for this engine, else the seam's - the executor's own resolver
    assert lad.classify({"engine": "cfmesh", "executor_failed_gate": "patch_contract"}).kind \
        == lad.NEVER
    assert lad.classify({"engine": "cfmesh", "executor_failed_gate": "finalize"}).cause \
        == "engine_crashed"
    assert lad.classify({"engine": "gmsh", "executor_failed_gate": "sicn_floor"}).cause \
        == "mesh_quality"
    # nothing validated at all: the builder produced no mesh
    assert lad.classify({"engine": "cfmesh"}).kind == lad.ENGINE


# the run stays on its engine on these failures

@pytest.mark.parametrize("gate,cause", [
    # (a trial solve that did not converge is no longer here: no rules-made plan has a lever for it,
    # so LAD-cfd-8 moves the run at once - tests/unit/pipeline/test_retry_bears_on_refusal.py)
    ("quality_floor", "mesh_quality"), ("resolution_floor", "under_resolved"),
    ("manifest_valid", "cell_budget"),
    ("manifest_valid", "patch_not_captured"), ("", "")])
def test_a_small_failure_never_switches(quiet, monkeypatch, gate, cause):
    # A SMALL FAILURE - one measured check missed on the first try, or nothing the gates measured
    # at all (a review) - is answered by this engine's own levers, never by another engine: not
    # with attempts to spare, not with the other engine untried, not on any engine source
    monkeypatch.setattr(bcfg, "MAX_BUILDER_RETRIES", 3)
    for source in (lad.SOURCE_SUGGESTED, lad.SOURCE_SYSTEM):
        st = (_external(engine_source=source, executor_failed_gate=gate,
                        executor_failure_cause=cause) if gate else
              _external(engine_source=source, executor_success=True, executor_failed_gate="",
                        reviewer_verdict="FAIL"))
        out = _node(st)
        assert "engine" not in out, f"{gate or 'a review'} moved the run on the first failure"
        assert not out["engine_ladder"]["switches"]


@pytest.mark.parametrize("findings", [
    [],                                                       # the review gave no reason at all
    [{"axis_key": "prism_layer_coverage", "passed": False, "blocking": "", "improve": True}],
    [{"axis_key": "wake_resolution", "passed": False, "blocking": "requirement_absent",
      "improve": True}]])
def test_a_review_never_moves_the_run_to_another_engine(quiet, monkeypatch, findings):
    # THE AI REVIEW IS NO MEASUREMENT: whatever it found, on any attempt, the run stays on the
    # engine that built the mesh (a same-engine improvement retry, or delivery with concerns)
    monkeypatch.setattr(bcfg, "MAX_BUILDER_RETRIES", 3)
    for retry in (1, 2, 3):
        record = {"approved": "cfmesh", "source": lad.SOURCE_SUGGESTED, "switches": [],
                  "attempts": [{"attempt": n, "engine": "cfmesh", "kind": lad.REVIEW,
                                "cause": "review"} for n in range(1, retry)]}
        out = _node(_external(retry_count=retry, executor_success=True, executor_failed_gate="",
                              reviewer_verdict="FAIL", reviewer_axis_findings=findings,
                              engine_ladder=record))
        assert "engine" not in out, f"a review moved the run on attempt {retry}"
        assert out["engine_ladder"]["attempts"][-1]["kind"] == lad.REVIEW
    # and a review with nothing that makes the mesh the wrong problem is not called a failure
    said = lad.classify(_external(executor_success=True, executor_failed_gate="",
                                  reviewer_verdict="FAIL", reviewer_axis_findings=findings))
    if not any(f.get("blocking") for f in findings):
        assert "passed every check" in said.reason


def test_the_recorded_failure_cause_decides_when_it_is_present(quiet):
    # the executor's cause (contracts.failure_cause) outranks the coarse gate key
    out = _node(_external(executor_failed_gate="manifest_valid",
                          executor_failure_cause="engine_crashed"))
    assert out["engine_ladder"]["attempts"][-1]["kind"] == lad.ENGINE
    assert "engine" not in out and not out["engine_ladder"]["switches"]   # no other rung on a kept 2D run
    out = _node(_external(executor_failed_gate="manifest_valid",
                          executor_failure_cause="contract_mismatch"))
    assert "engine" not in out, "a contract mismatch - our own authoring - switched engines"
    assert out["engine_ladder"]["attempts"][-1]["kind"] == lad.NEVER


@pytest.mark.parametrize("gate,cause", [
    ("patch_contract", ""), ("boundary_types", ""), ("domain_extent", ""),
    ("patch_contract", "contract_mismatch"), ("boundary_types", "boundary_type"),
    ("domain_extent", "domain_extent"), ("manifest_valid", "contract_mismatch"),
    # a pre-flight refusal stands in for the gate it refused
    ("domain_extent", "domain_extent"), ("patch_contract", "contract_mismatch")])
def test_never_switches_on_a_failure_another_engine_cannot_fix(quiet, gate, cause):
    out = _node(_external(executor_failed_gate=gate, executor_failure_cause=cause))
    assert "engine" not in out, f"{gate}/{cause} moved the run to another engine"
    assert out["engine_ladder"]["attempts"][-1]["kind"] == lad.NEVER


def test_a_requirement_near_miss_is_never_a_reason_to_switch(quiet):
    out = _node(_external(executor_success=True, executor_failed_gate="",
                          requirement_caveats=[{"kind": "domain_extent"}]))
    assert "engine" not in out


# the switched engine keeps the approved contract

def test_an_engine_that_does_not_refine_the_wake_is_not_the_same_external_mesh():
    # the approved cfMesh plan of an external flow refines the wake from the shared wake plan (CFDREQ-28,
    # DeliveredMesh.wake_refinement); an engine that declares none (gmsh) would be a change that says so - never the
    # same mesh
    reqs = lad.plan_requirements(_external())
    assert lad.REQ_WAKE in reqs
    assert lad.uncovered(get_spec("cfmesh"), reqs) == ()
    assert lad.REQ_WAKE in lad.uncovered(get_spec("gmsh"), reqs)
    assert any("wake" in c for c in lad._plan_changes(get_spec("gmsh"), lad.layer_request("", ""), reqs))
    # a brief that wants no wake refinement holds no engine to it
    assert lad.REQ_WAKE not in lad.plan_requirements(_external(
        request_txt="External flow, no wake refinement please."))


def test_asked_for_layers_make_an_engine_without_reliable_layers_a_change():
    layered = _external(request_txt="External aero, y+ ~1 with 8 prism layers.")
    asked = lad.layer_request(layered["request_txt"])
    assert asked.requested
    # gmsh delivers tetrahedra with no prism layers; cfMesh extrudes layers over the whole wall
    approved = get_spec(layered["engine"])
    assert any("prism layers" in c for c in lad._changes(approved, get_spec("gmsh"), asked))
    assert not any("prism layers" in c for c in lad._changes(approved, get_spec("cfmesh"), asked))


def test_a_tet_engine_is_never_the_same_contract_as_a_hex_one():
    # the two engines of the 2D flow route deliver different kinds of cells and files: never the same contract
    kind = lad._kind_changes(get_spec("cfmesh"), get_spec("gmsh"))
    assert any("tetrahedral cells" in c for c in kind)
    assert any("hex-dominant cells" in c for c in lad._kind_changes(get_spec("gmsh"), get_spec("cfmesh")))


# relaxing is offered, never silent

def test_a_relaxation_is_never_switched_to_on_its_own(quiet):
    out = _node(_fluid_domain())
    assert "engine" not in out, "the run moved from gmsh to a hex engine without asking"


def test_the_run_ends_with_an_offer_that_states_the_change():
    # no other engine takes a kept 2D request as approved: the run ends with the out that works - what to change
    rec = lad.final_record(_fluid_domain(retry_count=2), succeeded=False, system_failure=False)
    offer = rec["offer"]
    assert offer["kind"] == "change" and offer["engine"] == "" and offer["same_contract"] is False
    assert offer["text"].startswith("The tetrahedral or shell mesh could not mesh this shape: its cells came out")
    assert "No other engine takes this request as approved" in offer["text"]
    assert "say in this chat what to change" in offer["text"]
    assert not rec["switches"]


@pytest.mark.parametrize("gate,cause", [("quality_floor", "mesh_quality"),
                                        ("solvability", "not_solvable")])
def test_fewer_layers_needs_evidence_that_the_layers_were_to_blame(gate, cause):
    st = _external(retry_count=2, executor_failed_gate=gate, executor_failure_cause=cause,
                   request_txt="External aero around a wing section, 8 prism layers, y+ 1.",
                   mesh_manifest={"quality": {"fatal": [], "max_non_ortho": 71.0}})
    offer = lad.final_record(st, succeeded=False, system_failure=False)["offer"]
    assert offer["kind"] != "fewer_layers", f"{gate} with no layer evidence offered fewer layers"
    # a check the executor recorded that names the layers is evidence too (#89's facts)
    named = lad.final_record({**st, "executor_failure_facts": {"checks": [
        {"key": "layer_coverage_pct", "measured": 12.0}]}}, succeeded=False,
        system_failure=False)["offer"]
    assert named["kind"] == "fewer_layers"
    # and the layer-inversion signature (folded prism layers) is evidence on its own
    folded = lad.final_record({**st, "mesh_manifest": {"quality": {"fatal": ["negative-volume cells"]}}},
                              succeeded=False, system_failure=False)["offer"]
    assert folded["kind"] == "fewer_layers" and (folded["layers_from"], folded["layers_to"]) == (8, 4)
    assert 'Reply "use 4 layers"' in folded["text"]


def test_fewer_layers_is_offered_for_a_review_only_when_the_review_faulted_layers():
    base = {"retry_count": 2, "executor_success": True,
            "executor_failed_gate": "", "reviewer_verdict": "FAIL",
            "request_txt": "External aero, 8 prism layers."}
    layers = lad.final_record(_external(**base, reviewer_axis_findings=[
        {"axis_key": "prism_layer_coverage", "passed": False}]),
        succeeded=False, system_failure=False)["offer"]
    assert layers["kind"] == "fewer_layers"
    domain = lad.final_record(_external(**base, reviewer_axis_findings=[
        {"axis_key": "farfield_clearance", "passed": False}]),
        succeeded=False, system_failure=False)["offer"]
    assert domain["kind"] != "fewer_layers", "fewer layers was offered for a review about the domain"


def test_fewer_layers_is_not_offered_when_the_review_failed_more_than_the_layers():
    # job e0fa8ad0: prism coverage AND wake resolution failed, and the run offered fewer layers -
    # which cannot touch the wake
    base = {"retry_count": 3, "executor_success": True,
            "executor_failed_gate": "", "reviewer_verdict": "FAIL",
            "request_txt": "Takeoff aero, 5 prism layers, wall functions."}
    offer = lad.final_record(_external(**base, reviewer_axis_findings=[
        {"axis_key": "prism_layer_coverage", "passed": False},
        {"axis_key": "wake_resolution", "passed": False},
        {"axis_key": "surface_capture", "passed": True}]),
        succeeded=False, system_failure=False)["offer"]
    assert offer is None or offer["kind"] != "fewer_layers"


def test_a_review_offer_names_the_review_never_a_mesher_that_could_not_finish():
    base = {"retry_count": 3, "executor_success": True,
            "executor_failed_gate": "", "reviewer_verdict": "FAIL",
            "request_txt": "Takeoff aero, 5 prism layers, wall functions."}
    layers = lad.final_record(_external(**base, reviewer_axis_findings=[
        {"axis_key": "prism_layer_coverage", "passed": False}]),
        succeeded=False, system_failure=False)["offer"]
    assert layers["kind"] == "fewer_layers" and layers["layers_to"] == 2
    assert "could not finish" not in layers["text"]
    assert layers["text"].startswith("The even-layer cube mesh built the mesh and it passed every automatic "
                                     "check, but the review found its 5 near-wall layers")
    assert 'Reply "use 2 layers"' in layers["text"]
    # a gate failure keeps the mesher-could-not-finish wording, which is true there
    gate = lad.final_record(_external(
        retry_count=2, executor_failed_gate="quality_floor",
        request_txt="External aero around a wing section, 8 prism layers, y+ 1.",
        mesh_manifest={"quality": {"fatal": ["negative-volume cells"]}}),
        succeeded=False, system_failure=False)["offer"]
    assert gate["text"].startswith("The even-layer cube mesh could not finish this mesh with the 8")
    # an offer after a review says the mesh was built and reviewed, not unmeshable
    domain = lad.final_record(_external(**base, reviewer_axis_findings=[
        {"axis_key": "farfield_clearance", "passed": False}]),
        succeeded=False, system_failure=False)["offer"]
    assert domain["kind"] == "change"
    assert domain["text"].startswith("The even-layer cube mesh built a mesh that passed every automatic "
                                     "check, but the review found it represents a different "
                                     "problem than you asked for.")
    assert "could not mesh this shape" not in domain["text"]


def test_no_offer_after_a_system_failure_or_a_success():
    assert lad.final_record(_external(), succeeded=False, system_failure=True)["offer"] is None
    rec = lad.final_record(_external(executor_success=True, executor_failed_gate="",
                                     reviewer_verdict="PASS"), succeeded=True,
                           system_failure=False)
    assert rec["offer"] is None and rec["delivered_by"] == "cfmesh"


def test_the_closing_message_carries_the_offer():
    from meshpipeline.application import final_result as fr

    failed = fr.build_final_result(
        job_id="j", owner_id="o", status=fr.TerminalStatus.failed, engine="gmsh",
        purpose="internal_cfd", dimensionality="2D", approved_snapshot_id="",
        executor_success=False, reviewer_verdict="", failed_gate="sicn_floor", api_failure="",
        attempts=2, attempts_max=3, required_ready=False, delivered_types=[],
        optional_warnings=[])
    rec = lad.final_record(_fluid_domain(retry_count=2), succeeded=False, system_failure=False)
    text = fr.render_message(fr.with_engine_ladder(failed, rec))
    assert text.strip().endswith(rec["offer"]["text"]), text
    # the record survives the durable round trip
    again = fr.FinalResult.from_dict(fr.with_engine_ladder(failed, rec).to_dict())
    assert again.engine_ladder == rec


# budgets are respected

def test_no_switch_without_a_regular_attempt_left(quiet):
    # the reviewer-feedback bonus attempt belongs to the engine that built the mesh
    out = _node(_external(retry_count=bcfg.MAX_BUILDER_RETRIES + 1, executor_success=True,
                          executor_failed_gate="", reviewer_verdict="FAIL"))
    assert "engine" not in out


@pytest.mark.parametrize("left_s", [None, 10.0, 600.0, 99_999.0])
def test_the_decision_is_the_same_whatever_the_time_left(quiet, left_s):
    # docs/RULES.md TIME-1 (SW-13 retired): "too little time left for the new engine" used to keep
    # the run where it was, so a busy machine took a different engine. The time left is no input.
    deadline = 0.0 if left_s is None else time.time() + left_s
    out = _node(_external(builder_deadline_epoch=deadline, pipeline_deadline_epoch=deadline))
    assert out.get("engine") == _node(_external()).get("engine")
    state = _external(builder_deadline_epoch=deadline)
    rec = lad.with_attempt(state, lad.classify(state))
    for now in (0.0, time.time(), time.time() + 1e6):
        assert lad.decide(state, record=rec, now=now) == lad.decide(state, record=rec)


def test_a_switch_spends_the_runs_own_attempt_counter(quiet):
    out = _node(_external())
    assert "retry_count" not in out, "the ladder bought itself an extra attempt"


def test_an_engine_whose_input_admission_measures_the_geometry_is_never_switched_to():
    # geometry admission runs once, before the first build; a mid-run switch would skip it - so an engine whose
    # input contract measures the geometry is never a rung a run moves to (the kept routes' engines measure nothing)
    assert lad._measures_its_input("vmtk")
    assert not lad._measures_its_input("gmsh") and not lad._measures_its_input("cfmesh")


def test_the_kill_switch_keeps_every_run_on_its_engine(quiet, monkeypatch):
    monkeypatch.setattr(polcfg, "ENGINE_FALLBACK_ENABLED", False)
    assert "engine" not in _node(_external())


# a pinned engine is not switched without asking

def test_a_user_named_engine_is_never_switched(quiet):
    out = _node(_external(engine_source=lad.SOURCE_USER))
    assert "engine" not in out
    assert not lad.may_switch_on_its_own(_external(engine_source=lad.SOURCE_USER))
    offer = lad.final_record(_external(engine_source=lad.SOURCE_USER, retry_count=2),
                             succeeded=False, system_failure=False)["offer"]
    assert offer["kind"] == "change" and offer["engine"] == ""
    assert "say in this chat what to change" in offer["text"]


@pytest.mark.parametrize("source", ["", "unknown", lad.SOURCE_USER])
def test_an_engine_of_unknown_provenance_reads_as_the_users(quiet, source):
    assert "engine" not in _node(_external(engine_source=source))


def test_a_dispute_keeps_its_engine_and_offers_nothing(quiet):
    st = _external(engine_source=lad.SOURCE_DISPUTE, user_dispute={"of_job_id": "p"})
    assert "engine" not in _node(st)
    assert [r.engine for r in lad.ladder(st)] == ["cfmesh"]
    assert lad.final_record({**st, "retry_count": 2}, succeeded=False,
                            system_failure=False)["offer"] is None


# who chose the engine

def _complete(engine: str, source: str) -> dict:
    return {"type": "intake_complete", "payload": {"mesh_engine": engine,
                                                   "engine_source": source}}


def test_provenance_is_read_from_the_approved_submission():
    from meshpipeline.pipeline.state_factory import engine_provenance

    events = [{"type": "intake_turn", "payload": {}}, _complete("snappy", "user_direct"),
              {"type": "intake_turn", "payload": {}}, _complete("cfmesh", "suggested_confirmed")]
    assert engine_provenance(events, "cfmesh") == "suggested_confirmed"
    # the latest submission is the approved one; an older one never speaks for it
    assert engine_provenance(events, "snappy") == "user_direct"
    assert engine_provenance(events[:2], "snappy") == "user_direct"


def test_unreadable_provenance_is_the_users():
    from meshpipeline.pipeline.state_factory import engine_provenance

    assert engine_provenance([], "cfmesh") == "user_direct"
    assert engine_provenance([_complete("cfmesh", "weird")], "cfmesh") == "user_direct"
    assert engine_provenance([_complete("snappy", "suggested_confirmed")], "cfmesh") == "user_direct"
    assert engine_provenance([_complete("cfmesh", "suggested_confirmed")], "cfmesh",
                             dispute=True) == "dispute"
    assert engine_provenance([], "") == "system"


def test_provenance_reaches_the_run_with_data_collection_off():
    # with collection off no intake_complete is buffered; the approval's own provenance event is
    import inspect

    import meshpipeline.agents.intake.approval as ap
    from meshpipeline.pipeline.state_factory import engine_provenance

    ev = ap.engine_provenance_event({"mesh_engine": "cfmesh",
                                     "engine_source": "suggested_confirmed",
                                     "request_txt": "never carried"})
    assert ev == {"type": "engine_provenance",
                  "payload": {"mesh_engine": "cfmesh", "engine_source": "suggested_confirmed"}}
    assert engine_provenance([ev], "cfmesh") == "suggested_confirmed"
    # the dispatched provenance is the approved one: it wins over an older buffered submission
    assert engine_provenance([_complete("cfmesh", "user_direct"), ev], "cfmesh") \
        == "suggested_confirmed"
    src = inspect.getsource(ap._build_dispatch_payload)
    assert "engine_provenance_event(approved)" in src, "the dispatch no longer carries provenance"
    assert "data_collection" not in src, "provenance must not depend on the collection mode"


def test_an_admission_refusal_is_not_recorded_as_a_build():
    st = _fluid_domain(retry_count=bcfg.MAX_BUILDER_RETRIES + 1, executor_failed_gate="geometry",
                       geometry_unsuitable_reason="[GEOMETRY_UNSUITABLE] the surface self-intersects")
    rec = lad.final_record(st, succeeded=False, system_failure=False)
    assert rec["attempts"] == [{"attempt": 0, "engine": "gmsh", "kind": lad.ENGINE,
                                "cause": "geometry_rejected",
                                "reason": "it cannot take this geometry as it is",
                                "stop": "refused_by_design",
                                "refused_before_building": True}]
    # and the refusal still ends with an out: what to change, said plainly
    assert rec["offer"]["kind"] == "change"
    assert "it cannot take this geometry as it is" in rec["offer"]["text"]


def test_the_run_seeds_provenance_after_the_pin_and_the_dispute():
    import inspect

    import meshpipeline.application.pipeline_run as pr

    src = inspect.getsource(pr._run_async)
    # (ENG-asks reads who chose the engine BEFORE the pin, from the submission alone, only to know whether the engine
    # may be changed for the notes' asks; the state's engine_source is still seeded after the pin and the dispute)
    at = src.index('initial_state["engine_source"] = engine_provenance(')
    assert src.index("pin_selected_engine(") < at and src.index("seed_dispute_run(") < at


# the graph

def test_the_ladder_sits_between_the_classifier_and_the_builder():
    from unittest.mock import patch

    import meshpipeline.pipeline.graph as g

    class _Rec:
        def __init__(self, *a, **k):
            self.nodes, self.edges = set(), []

        def add_node(self, name, fn=None):
            self.nodes.add(name)

        def add_edge(self, a, b):
            self.edges.append((a, b))

        def add_conditional_edges(self, *a, **k):
            pass

        def compile(self, **k):
            return self

    rec = _Rec()
    with patch.object(g, "StateGraph", return_value=rec):
        g.build_graph(checkpointer=object())
    assert "node_engine_fallback" in rec.nodes
    assert ("node_classifier", "node_engine_fallback") in rec.edges
    assert ("node_engine_fallback", "node_builder") in rec.edges
    assert ("node_classifier", "node_builder") not in rec.edges


# what the brief asked for

@pytest.mark.parametrize("text,requested,count", [
    ("8 prism layers at expansion 1.2", True, 8),
    ("wall-resolved, y+ ~ 1", True, None),
    ("5 boundary layers and 3 inflation layers", True, 5),
    ("no prism layers needed, a coarse draft", False, None),
    ("without boundary layers", False, None),
    ("flow around a car at 40 m/s", False, None),
])
def test_the_layer_request_is_read_from_the_brief(text, requested, count):
    lr = lad.layer_request(text)
    assert (lr.requested, lr.count) == (requested, count)


# what the corpus learns

def test_a_switch_reaches_the_training_trajectory_with_its_reason():
    from meshpipeline.capture.trajectory import _engine_select_episode

    ep = _engine_select_episode({"chosen": "snappy", "source": "fallback", "from": "cfmesh",
                                 "because": "finalize", "ladder": []})
    assert ep["decision"] == {"chosen": "snappy", "source": "fallback", "from": "cfmesh",
                              "because": "finalize"}
    # a start-of-run selection keeps its old shape
    assert _engine_select_episode({"chosen": "cfmesh", "source": "user"})["decision"] == {
        "chosen": "cfmesh", "source": "user"}


# a broken mesh moves on (e2e sweep 2026-10-17: cfMesh broke 7 of 8 DrivAer cars)

_BROKEN = {"executor_failure_cause": "mesh_quality",
           "executor_failure_facts": {"fatal": ["negative-volume cells"], "meshers_started": 1}}


def test_a_broken_mesh_is_the_engines_own_failing_and_says_what_broke():
    f = lad.classify(_external(**_BROKEN))
    assert f.kind == lad.ENGINE
    assert "broken" in f.reason and "negative-volume cells" in f.reason
    # the same cause without broken cells is still a bar a retry might clear
    assert lad.classify(_external(executor_failure_cause="mesh_quality",
                                  executor_failure_facts={})).kind == lad.FIXABLE


def test_a_broken_mesh_stays_on_a_kept_run_and_the_offer_says_what_broke(quiet, monkeypatch):
    # no other engine takes a kept 2D request: a broken mesh ends on its engine, said plainly - whoever chose it
    monkeypatch.setattr(bcfg, "MAX_BUILDER_RETRIES", 3)
    for source in (lad.SOURCE_SUGGESTED, lad.SOURCE_USER):
        st = _external(engine_source=source, **_BROKEN)
        assert "engine" not in _node(st)
        assert lad.moves_on_from_broken_mesh({**st, "retry_count": 0}) == ""
        offer = lad.final_record({**st, "retry_count": 2}, succeeded=False,
                                 system_failure=False)["offer"]
        assert "broken" in offer["text"] and "negative-volume cells" in offer["text"]


def test_a_told_step_aside_is_said_as_one_and_recorded_as_before(quiet):
    # LAD-cfd-31: an engine that refused in its own words - logged and said as a step aside, never as a crash
    facts = {"stepped_aside": True, "reason": "the wrap could not be made (the wrap did not finish within 30 minutes)",
             "meshers_started": 1}
    told = _external(executor_failed_gate="finalize", executor_failure_cause="engine_crashed",
                     executor_failure_facts=facts)
    plain = _external(executor_failed_gate="finalize", executor_failure_cause="engine_crashed",
                      executor_failure_facts={"meshers_started": 1})
    f = lad.classify(told)
    assert f.stepped_aside and f.reason.startswith("it stepped aside: the wrap could not be made")
    assert f.kind == lad.classify(plain).kind
    a, b = _node(told), _node(plain)
    assert a.get("engine") == b.get("engine")
    assert a["engine_ladder"]["attempts"][-1]["kind"] == b["engine_ladder"]["attempts"][-1]["kind"]
    assert a["engine_ladder"]["attempts"][-1]["reason"] == f.reason
