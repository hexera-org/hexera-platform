# Responsibility: Pin, for every engine x flow x geometry form, whether the engine is offered, and what a refusal says.
"""THE DECLARED CAPABILITY MATRIX, end to end.

Every engine declares the flows it is designed for and the geometry forms (CAD solid, surface)
it takes for each (EngineSpec.accepts). These tests pin the TRUE matrix on main, and that every
consumer derives from it: admission, the run's start-of-run choice, the fallback ladder, the
intake's proposal and comparison, and the closing message of a refused run.

The 2026-10-03 aorta STL (internal flow) is the case that started it: snappyHexMesh refused it
deep in its driver, the user read a crash, VMTK - which cannot take an STL either - was offered,
and the identical run was tried again."""
from __future__ import annotations

import asyncio
import itertools
from types import SimpleNamespace

import pytest

from meshpipeline.engines import capability as cap
from meshpipeline.engines.admission import AdmissionEvidence
from meshpipeline.engines.purposes import PURPOSES, is_compatible
from meshpipeline.engines.registry import (
    ENGINE_CATALOG,
    engine_label,
    engine_names,
    get_spec,
    resolve_engine_params,
)

#: THE TRUE MATRIX (2026-10-04, with the overnight work in): (engine, flow) -> the forms it takes.
#: A pair not listed is a flow the engine is not designed for. Internal flow from a surface comes
#: from the shared staging (cad/internal_surface, InputContract.internal_from_surface); gmsh meshes
#: an external body from a surface (engines/gmsh/surface_volume.py); the multi-region assembly is
#: read from an STL's solids (snappy_multiregion/surface_solids.py). Structural FEA takes a closed
#: triangle file too (18 Dec: cad/triangle_solid closes it and builds its solid).
EXPECTED: dict[tuple[str, str], set[str]] = {
    ("cfmesh", "external"): {"cad", "surface"},
    ("cfmesh", "internal"): {"cad", "surface"},
    ("snappy", "external"): {"cad", "surface"},
    ("snappy", "internal"): {"cad", "surface"},
    ("gmsh", "structural"): {"cad", "surface"},
    ("gmsh", "external"): {"cad", "surface"},
    ("gmsh", "internal"): {"cad", "surface"},
    ("vmtk", "internal"): {"cad", "surface"},
    ("netgen", "internal"): {"cad", "surface"},
    ("bodyfit", "external"): {"cad", "surface"},   # a triangle file is wrapped first (LAD-cfd-30, rulebook 140)
    ("bodyfit", "internal"): {"cad", "surface"},   # the staged wall of a triangle file (INT-tmp1)
    ("snappy_multiregion", "multi-region"): {"cad", "surface"},
    ("snapgrid", "multi-region"): {"cad"},
}

FILE_OF = {"cad": "part.step", "surface": "part.stl"}
_PATCHES = {
    "external": ({"name": "body", "type": "wall"}, {"name": "farfield", "type": "farfield"}),
    "internal": ({"name": "wall", "type": "wall"}, {"name": "inlet", "type": "inlet"},
                 {"name": "outlet", "type": "outlet"}),
}
_PURPOSE_OF = {p.flow_kind: k for k, p in PURPOSES.items()}


def _cad_only_fea(monkeypatch):
    """The roster as it was before 18 Dec: gmsh, the only FEA mesher, took a CAD solid only for a structural part.
    No real (engine, flow, form) of the flows below is refused by design any more, so the refusal machinery - what
    the refusal says, that nothing is built, the way on when no engine takes the file - is pinned on this roster."""
    import dataclasses

    from meshpipeline.engines.base import FlowSupport
    from meshpipeline.engines.registry import ENGINE_CATALOG
    spec = ENGINE_CATALOG["gmsh"]
    accepts = tuple(FlowSupport("structural", ("cad",)) if fs.flow == "structural" else fs for fs in spec.accepts)
    monkeypatch.setitem(ENGINE_CATALOG, "gmsh", dataclasses.replace(spec, accepts=accepts))


#: the one cell the old roster refused (_cad_only_fea)
_OLD_REFUSAL = ("gmsh", "structural", "surface")


def _cells():
    """Every (engine, flow, form) the system can be asked for."""
    return list(itertools.product(sorted(engine_names()), cap.FLOW_KINDS, cap.GEOMETRY_FORMS))


def _input_kind(spec, purpose: str) -> str | None:
    """A geometry kind this engine's capability accepts for the purpose (so only the FORM is
    under test), or None when the engine cannot serve the purpose at all."""
    for c in spec.capabilities:
        if is_compatible(spec, purpose, c.input_kind):
            return c.input_kind
    return None


def _state(engine: str, flow: str, form: str, **kw) -> dict:
    purpose = _PURPOSE_OF[flow]
    s = {"job_id": "t", "engine": engine, "engine_source": "user_direct", "purpose": purpose,
         "input_kind": _input_kind(get_spec(engine), purpose) or "body-surface",
         "dimensionality": "3D", "intake_patches": [dict(p) for p in _PATCHES.get(flow, ())],
         "engine_params": resolve_engine_params(engine, {}), "request_txt": "mesh it",
         "review_brief_txt": "", "retry_count": 0, "engine_ladder": {},
         # the reference alone: what an API turn and the ladder carry - the form is read from it
         "geometry": {"ref": {"suffix_hint": "." + FILE_OF[form].split(".")[-1],
                              "original_filename": FILE_OF[form]}}}
    s.update(kw)
    return s


# the declarations themselves

def test_every_implemented_engine_declares_what_it_takes_per_flow():
    for name in engine_names():
        sp = get_spec(name)
        assert sp.accepts, f"{name} declares no `accepts` - it could never be offered truthfully"
        for fs in sp.accepts:
            assert fs.flow in cap.FLOW_KINDS, f"{name}: unknown flow {fs.flow!r}"
            assert fs.forms and set(fs.forms) <= set(cap.GEOMETRY_FORMS), (
                f"{name}/{fs.flow}: forms {fs.forms} are not canonical geometry forms")


def test_the_declared_flows_agree_with_the_capabilities():
    # ONE fact, two declarations: the flows `accepts` names are exactly the purposes the
    # engine's mesh capabilities can serve - neither may claim a flow the other does not
    for name in engine_names():
        sp = get_spec(name)
        served = {PURPOSES[p].flow_kind for p in PURPOSES if is_compatible(sp, p)}
        assert {fs.flow for fs in sp.accepts} == served, (
            f"{name}: accepts {sorted(fs.flow for fs in sp.accepts)} but its capabilities serve "
            f"{sorted(served)}")


def test_the_matrix_is_the_true_one_on_main():
    for engine, flow, form in _cells():
        want = form in EXPECTED.get((engine, flow), set())
        got = bool(cap.accepts(get_spec(engine), flow, form))
        assert got is want, f"{engine} x {flow} x {form}: declared {got}, true {want}"


def test_a_purpose_names_its_flow():
    assert {p.flow_kind for p in PURPOSES.values()} == set(cap.FLOW_KINDS)
    assert cap.flow_of("internal_cfd") == "internal" and cap.flow_of("structural") == "structural"
    assert cap.flow_of("not a purpose") == ""


@pytest.mark.parametrize("source,form", [
    ("aorta.stl", "surface"), ("AORTA.STL", "surface"), (".stl", "surface"),
    ("wing.step", "cad"), ("wing.stp", "cad"), ("duct.iges", "cad"), ("duct.igs", "cad"),
    ("block.brep", "cad"), ("lumen.vtp", "surface"), ("part.obj", "surface"),
    ("part.ply", "surface"), ("vol.vtu", "surface"), ("m.msh", "surface"),
    ("/jobs/x/input.step", "cad"), ("C:\\cad\\car.STEP", "cad"),
    ("bracket.sldprt", ""), ("noext", ""), ("", ""), (None, "")])
def test_a_file_reads_as_cad_or_surface_and_unknown_says_nothing(source, form):
    assert cap.geometry_form(source) == form


def test_the_form_is_read_from_the_runs_geometry_reference():
    assert cap.geometry_form_of_state(_state("snappy", "internal", "surface")) == "surface"
    assert cap.geometry_form_of_state({"geometry": {"local_path": "/w/in.step",
                                                    "ref": {"suffix_hint": ""}}}) == "cad"
    assert cap.geometry_form_of_state({}) == "" and cap.geometry_form_of_state(None) == ""


def _with_formats(monkeypatch, *, kind=None, faceted=None):
    # FORMATS answers: contracts.intake_formats.geometry_kind and cad.ingest.step_facets.is_faceted_step
    from meshpipeline.cad.ingest import step_facets
    from meshpipeline.contracts import intake_formats
    if kind is not None:
        monkeypatch.setattr(intake_formats, "geometry_kind", kind)
    if faceted is not None:
        monkeypatch.setattr(step_facets, "is_faceted_step", faceted)
    cap._FACETED.clear()


def test_formats_answer_comes_first_when_it_has_landed(monkeypatch):
    kind = SimpleNamespace(value="surface")
    _with_formats(monkeypatch, kind=lambda s: kind if str(s).endswith(".dxf") else None)
    assert cap.geometry_form("panel.dxf") == "surface"     # a format only FORMATS knows
    assert cap.geometry_form("wing.step") == "cad"         # not known to it: the suffix answers


def test_a_step_file_that_is_a_faceted_mesh_is_a_surface(monkeypatch, tmp_path):
    scan = tmp_path / "scan.stp"
    scan.write_text("ISO-10303-21;")
    real = tmp_path / "wing.step"
    real.write_text("ISO-10303-21;")
    _with_formats(monkeypatch, faceted=lambda p: object() if p.name == "scan.stp" else None)
    assert cap.geometry_form(str(scan)) == "surface"
    assert cap.geometry_form(str(real)) == "cad"
    assert cap.geometry_form("scan.stp") == "cad", "a name alone cannot say a STEP is faceted"


def test_the_intake_reads_the_checks_reading_before_the_name(monkeypatch):
    # a turn never fetches the upload (API-NO-CAD): a STEP the geometry check read as the faceted mesh it is reads as a
    # surface (measured_choice.upload_form: the check's reading first); with no reading kept, the name answers
    import meshpipeline.application.geometry_check as gc
    checks = {"s": {"facts": {"read_as": "mesh"}}}
    monkeypatch.setattr(gc, "read_check", lambda sid: checks.get(str(sid)))
    ex = _intake("cad")
    assert ex._geometry_form() == "surface"
    checks.clear()
    assert ex._geometry_form() == "cad"


# admission: the one rule every consumer goes through

@pytest.mark.parametrize("engine,flow,form", _cells())
def test_admission_refuses_exactly_the_forms_an_engine_does_not_take(engine, flow, form):
    spec = get_spec(engine)
    purpose = _PURPOSE_OF[flow]
    codes = {r.code for r in spec.admit(AdmissionEvidence(
        engine=engine, purpose=purpose, geometry_form=form))}
    designed = (engine, flow) in EXPECTED
    refused = designed and form not in EXPECTED[(engine, flow)]
    assert ("geometry_form_unsupported" in codes) is refused, (engine, flow, form, codes)
    # an engine not designed for the flow is refused for THAT (purpose_incompatible), not its form
    assert ("purpose_incompatible" in codes) is (not designed), (engine, flow, form, codes)


@pytest.mark.parametrize("engine", sorted(ENGINE_CATALOG))
def test_an_unknown_form_is_never_refused(engine):
    for purpose in PURPOSES:
        for form in (None, ""):
            codes = {r.code for r in get_spec(engine).admit(AdmissionEvidence(
                engine=engine, purpose=purpose, geometry_form=form))}
            assert "geometry_form_unsupported" not in codes


def test_the_refusal_states_the_engines_own_limit_in_plain_words(monkeypatch):
    _cad_only_fea(monkeypatch)
    r = [x for x in get_spec("gmsh").admit(AdmissionEvidence(
        engine="gmsh", purpose=_PURPOSE_OF["structural"], geometry_form="surface"))
        if x.code == "geometry_form_unsupported"][0]
    assert r.phase == "declared" and r.field == "geometry"
    assert r.message == ("Tetrahedral or shell mesh cannot mesh a structural (FEA) part from a surface mesh (STL or a "
                         "similar triangle file): for a structural (FEA) part it needs a CAD solid "
                         "(STEP or IGES).")
    assert "crash" not in r.message.lower()


# who is offered: the roster, the start-of-run choice and the ladder

@pytest.mark.parametrize("flow,form", list(itertools.product(cap.FLOW_KINDS,
                                                             cap.GEOMETRY_FORMS)))
def test_the_engines_offered_for_a_file_are_exactly_those_that_take_it(flow, form):
    want = [e for e in cap.ladder_order(flow) if form in EXPECTED.get((e, flow), set())]
    assert cap.engines_for(flow, form) == want


#: the one spanwise patch a true 2D OpenFOAM case is declared with (engines/base: missing_empty_patch_2d)
_EMPTY_2D = {"name": "frontAndBack", "type": "empty"}


def _kept_kind(engine: str, flow: str) -> dict | None:
    """What makes this (engine, flow) a REAL kept route's run (opus_run._kept_kind), or None when it has none: the
    multi-region thermal run as it is (purpose conjugate_heat_transfer), a 2D flow on an engine that meshes 2D (with
    the 'empty' front/back patch a 2D intake declares), a structural part the geometry stage settled as a shell. Every
    3D flow run and every FEA solid is Opus's: no ladder walks there."""
    if flow == "multi-region":
        return {}
    if flow == "structural":
        return {"fea_mesh_as": "shell"}
    if "2D" in get_spec(engine).input_contract.dimensionalities:
        return {"dimensionality": "2D",
                "intake_patches": [dict(p) for p in _PATCHES.get(flow, ())] + [dict(_EMPTY_2D)]}
    return None


def _kept_state(engine: str, flow: str, form: str, **kw) -> dict:
    """A kept route's run, its owner read by the real start (opus_run.owner_of) - never set."""
    from meshpipeline.pipeline import opus_run
    st = _state(engine, flow, form, **{**_kept_kind(engine, flow), **kw})
    assert opus_run.owner_of(st) == opus_run.OWNER_KEPT, (engine, flow, form)
    return {**st, opus_run.RUN_OWNER: opus_run.OWNER_KEPT}


_KEPT_CELLS = [c for c in _cells() if (c[0], c[1]) in EXPECTED and _kept_kind(c[0], c[1]) is not None]


@pytest.mark.parametrize("engine,flow,form", _KEPT_CELLS)
def test_the_ladder_never_carries_an_engine_that_cannot_take_the_file(engine, flow, form):
    # the ladder walks on the kept routes only (2D flow, shell, the multi-region thermal run): there, no rung is an
    # engine that cannot take the uploaded file's form for the flow
    from meshpipeline.pipeline import engine_fallback as lad
    rungs = [r.engine for r in lad.ladder(_kept_state(engine, flow, form))]
    assert rungs[0] == engine
    for other in rungs[1:]:
        assert form in EXPECTED[(other, flow)], (
            f"{other} is a rung for {flow} from {form}, which it cannot take")


def test_the_kept_cells_cover_every_kept_route():
    # the matrix above is no empty sweep: the 2D flows, the shell and the multi-region run are all in it
    assert {(c[0], c[1]) for c in _KEPT_CELLS} == {
        ("cfmesh", "external"), ("cfmesh", "internal"), ("gmsh", "external"), ("gmsh", "internal"),
        ("gmsh", "structural"), ("snappy_multiregion", "multi-region"), ("snapgrid", "multi-region")}


@pytest.mark.parametrize("upload,rung", [("board.ecxml", True), ("board.step", False), ("board.stl", False)])
def test_the_multi_region_ladder_offers_the_snap_grid_only_on_a_file_it_takes(upload, rung):
    # the kept multi-region run on snappyHexMesh's regions: the snap grid is a rung on the ECXML thermal model it reads,
    # never on an STL (it takes a CAD solid only) nor on a STEP (it reads its own format only)
    from meshpipeline.pipeline import engine_fallback as lad
    st = _kept_state("snappy_multiregion", "multi-region", "cad",
                     geometry={"ref": {"suffix_hint": "." + upload.split(".")[-1], "original_filename": upload}})
    rungs = [r.engine for r in lad.ladder(st)]
    assert rungs[0] == "snappy_multiregion"
    assert ("snapgrid" in rungs) is rung, rungs


_OPUS_FLOW_CELLS = [c for c in _cells() if c[1] in ("external", "internal") and (c[0], c[1]) in EXPECTED]


@pytest.mark.parametrize("engine,flow,form", _OPUS_FLOW_CELLS)
def test_a_3d_flow_run_is_opus_s_and_no_ladder_moves_it(engine, flow, form):
    # every 3D flow run - the 2026-10-03 aorta STL on snappyHexMesh among them - is Opus's: a broken mesh never moves
    # it to another engine (the builder is told of no move), and a failed attempt goes back to Opus, never to the
    # rule ladder's classifier. Nothing on the way asks the kept ladder (the tripwire stays quiet)
    from meshpipeline.contracts.failure_cause import FailureCause
    from meshpipeline.pipeline import engine_fallback as lad
    from meshpipeline.pipeline import opus_run
    from meshpipeline.pipeline.graph import route_after_executor
    st = _state(engine, flow, form)
    assert opus_run.owner_of(st) == opus_run.OWNER_OPUS
    st[opus_run.RUN_OWNER] = opus_run.OWNER_OPUS
    assert lad.moves_on_from_broken_mesh(st) == ""
    failed = {**st, "retry_count": 1, "executor_success": False, "executor_failed_gate": "finalize",
              "executor_failure_cause": FailureCause.MESH_QUALITY.value,
              "executor_failure_facts": {"fatal": ["broken cells"], "meshers_started": 1}}
    assert route_after_executor(failed) != "node_classifier"
    assert lad.offer(failed, record=lad.with_attempt(failed, lad.classify(failed))) is None
    assert opus_run.FIRED == []


@pytest.mark.parametrize("form,engine", [("surface", "bodyfit"), ("cad", "bodyfit")])
def test_the_start_of_run_choice_reads_the_declarations(monkeypatch, tmp_path, form, engine):
    from tests.execution_publisher_double import install

    import meshpipeline.application.execution_publisher as _ep
    import meshpipeline.settings.runtime as rtcfg
    from meshpipeline.pipeline.engine_select import node_engine_select
    install(monkeypatch, _ep)
    monkeypatch.setattr(rtcfg, "CORPUS_DIR", str(tmp_path))
    st = _state("", "internal", form)
    st.pop("engine")
    # a run nobody chose an engine for starts on the catalog default for its purpose (the engineer's hex core),
    # whatever the file's form; the engineer reads the file from there
    assert asyncio.run(node_engine_select(st))["engine"] == engine


# surface internal flow (the shared staging, cad/internal_surface): only the declarations changed


_SURFACE_TAKERS = ("snappy", "cfmesh", "vmtk", "gmsh", "netgen", "bodyfit")


@pytest.fixture
def internal_from_surface():
    """Each internal-flow engine declares it once: InputContract.internal_from_surface."""
    for name in _SURFACE_TAKERS:
        assert ENGINE_CATALOG[name].input_contract.internal_from_surface is True, name


def test_internal_from_surface_is_read_from_the_engines_declaration(internal_from_surface):
    # no per-engine special case: every engine that declares it is offered for an STL
    assert cap.engines_for("internal", "surface") == ["cfmesh", "snappy", "bodyfit", "vmtk", "netgen", "gmsh"]
    for name in _SURFACE_TAKERS:
        assert get_spec(name).forms_for("internal") == ("cad", "surface")
        assert "internal flow" in cap.takes_line(get_spec(name))
        # ONE declaration: the accepts row names the CAD form, the input contract adds the surface
        assert next(fs for fs in get_spec(name).accepts if fs.flow == "internal").forms == ("cad",)
    assert ("internal flow from a CAD solid or a surface mesh"
            in cap.takes_line(get_spec("cfmesh")))
    # the other flows keep exactly what they declared
    assert get_spec("gmsh").forms_for("structural") == ("cad", "surface")
    assert get_spec("gmsh").forms_for("external") == ("cad", "surface")
    assert get_spec("snappy_multiregion").forms_for("multi-region") == ("cad", "surface")


@pytest.mark.parametrize("engine", _SURFACE_TAKERS)
@pytest.mark.parametrize("kind", ["fluid-domain", "body-surface", "solid-body"])
def test_a_surface_for_internal_flow_is_one_input_whichever_kind_was_confirmed(
        internal_from_surface, engine, kind):
    # the aorta STL was confirmed as the fluid volume; cfMesh refused that kind and Gmsh refused a
    # part's skin, for a distinction a surface does not carry - the staging finds the fluid's side
    codes = {r.code for r in get_spec(engine).admit(AdmissionEvidence(
        engine=engine, purpose="internal_cfd", input_kind=kind, geometry_form="surface",
        engine_params=resolve_engine_params(engine, {})))}
    assert not codes & {"purpose_incompatible", "input_kind_incompatible",
                        "geometry_form_unsupported"}, (engine, kind, codes)


@pytest.mark.parametrize("engine,kind,refused", [("gmsh", "body-surface", True),
                                                  ("cfmesh", "fluid-domain", False),
                                                  # INT-tmp8: a CAD fluid domain is meshed directly
                                                  ("bodyfit", "fluid-domain", False)])
def test_a_cad_solid_keeps_its_declared_kinds(internal_from_surface, engine, kind, refused):
    # a CAD solid's kind is real: a solid of the fluid and a solid of the part are meshed
    # differently, and each engine's capability still says which it takes (cfMesh declares a
    # fluid solid for internal flow; Gmsh does not declare a part's solid for it)
    codes = {r.code for r in get_spec(engine).admit(AdmissionEvidence(
        engine=engine, purpose="internal_cfd", input_kind=kind, geometry_form="cad",
        engine_params=resolve_engine_params(engine, {})))}
    assert ("input_kind_incompatible" in codes) is refused, codes


def test_the_aorta_stl_is_taken_by_snappy_and_the_hex_core_stays_out_on_its_own(internal_from_surface):
    # the aorta STL as the fluid volume: snappyHexMesh takes it now; the hex core is weak on a triangle file (no CAD
    # faces and no delivered evidence, INT-tmp1), so it is never moved to on its own (INT-tmp29). The 3D flow run is
    # Opus's, so no ladder walks it (test_a_3d_flow_run_is_opus_s_and_no_ladder_moves_it)
    from meshpipeline.pipeline import engine_fallback as lad
    st = _state("snappy", "internal", "surface", input_kind="fluid-domain")
    assert not get_spec("snappy").admit(lad._declared_evidence(st, "snappy"))
    assert lad.turf_holds_back("bodyfit", st)


def test_a_future_engine_is_offered_from_its_spec_alone():
    # adding an engine needs only its spec: the roster, the ladder order and the matrix read it
    from dataclasses import replace

    from meshpipeline.engines.base import FlowSupport
    fake = replace(get_spec("vmtk"), name="tubemesh", ladder_rank=5,
                   accepts=(FlowSupport("internal", ("cad", "surface")),))
    specs = {**{n: get_spec(n) for n in engine_names()}, "tubemesh": fake}
    assert cap.ladder_order("internal", specs)[0] == "tubemesh"
    assert cap.engines_for("internal", "surface", specs)[0] == "tubemesh"
    assert cap.accepts(fake, "internal", "surface") is True
    assert "tubemesh" in cap.who_can("internal", "surface", specs=specs)


# the intake: proposals, previews and comparisons are judged against the uploaded file

def _intake_preview(engine: str, flow: str, form: str) -> dict:
    from meshpipeline.agents.intake.validation import preview_admission
    purpose = _PURPOSE_OF[flow]
    return preview_admission(engine, purpose, _input_kind(get_spec(engine), purpose) or "",
                             dimensionality="3D", patches=list(_PATCHES.get(flow, ())),
                             engine_params=resolve_engine_params(engine, {}),
                             geometry_form=form)


@pytest.mark.parametrize("engine,flow,form", [c for c in _cells() if (c[0], c[1]) in EXPECTED])
def test_the_intake_preview_refuses_exactly_what_the_engine_cannot_take(engine, flow, form):
    r = _intake_preview(engine, flow, form)
    if form in EXPECTED[(engine, flow)]:
        assert "geometry_form_unsupported" not in (r.get("blocking_rule_codes") or []), r
        return
    assert r["verdict"] == "impossible"
    assert "geometry_form_unsupported" in r["blocking_rule_codes"]
    assert r["capability_reason"].startswith(f"{engine_label(engine, start=True)} cannot mesh")
    if not cap.engines_for(flow, form):
        # NO engine can: the way on is the file, said without naming any other engine
        assert "STEP or IGES" in r["safe_user_message"]
        assert "Ask me to list the compatible engines" not in r["safe_user_message"]
        others = [engine_label(n) for n in engine_names() if n != engine]
        said = r["safe_user_message"].replace(engine_label(engine), "")
        assert not any(o in said for o in others), r["safe_user_message"]


def test_a_comparison_lists_the_engines_that_cannot_take_the_file_as_needing_another(monkeypatch):
    from meshpipeline.agents.intake.recommendation import recommend_compatible_engines
    # 18 Dec: a closed triangle file is meshed for FEA (cad/triangle_solid)
    now = recommend_compatible_engines("structural", "solid-body", "3D", patches=[],
                                       authorized=True, geometry_form="surface")
    assert "gmsh" not in set(now.get("needs_other_input") or [])
    cad = recommend_compatible_engines("structural", "solid-body", "3D", patches=[], authorized=True,
                                       geometry_form="cad")
    verdict = {c["engine"]: c["verdict"] for c in now["candidates"]}
    assert verdict == {c["engine"]: c["verdict"] for c in cad["candidates"]}      # as for a STEP
    assert verdict[engine_label("gmsh")] != "impossible"
    # on a roster where the one FEA mesher took a CAD solid only, it needed another file
    with monkeypatch.context() as m:
        _cad_only_fea(m)
        recs = recommend_compatible_engines("structural", "solid-body", "3D", patches=[],
                                            authorized=True, geometry_form="surface")
    assert recs["compatible_engines"] == []
    assert set(recs["needs_other_input"]) >= {"gmsh"}
    # the aorta STL, internal flow: the engines that take a surface are compatible now
    surf = recommend_compatible_engines("internal_cfd", "fluid-domain", "3D",
                                        patches=list(_PATCHES["internal"]), authorized=True,
                                        geometry_form="surface")
    assert {"even-layer cube mesh", "snapped cube mesh"} <= set(surf["compatible_engines"])
    assert not set(surf.get("needs_other_input") or []) & set(_SURFACE_TAKERS)
    cad_recs = recommend_compatible_engines("internal_cfd", "fluid-domain", "3D",
                                            patches=list(_PATCHES["internal"]), authorized=True,
                                            geometry_form="cad")
    verdicts = {c["engine"]: c["verdict"] for c in cad_recs["candidates"]}
    # from a CAD solid they can (VMTK's own wall-layer question is still to ask: incomplete)
    assert verdicts["snapped cube mesh"] == "supported" and verdicts["tube mesh"] != "impossible"


def _intake(form: str, declared=("internal_cfd", "fluid-domain")):
    from meshpipeline.agents.intake.executor import IntakeExecutionState, IntakeToolExecutor
    ref = SimpleNamespace(suffix_hint="." + FILE_OF[form].split(".")[-1],
                          original_filename=FILE_OF[form])
    st = IntakeExecutionState(session_id="s", owner_id="o", revision="r1", user_msg_count=1,
                              latest_user_msg="aorta, internal flow", user_texts=(),
                              declared_case=declared, source_ref=ref)
    return IntakeToolExecutor(state=st, job_id="j", implemented_engines=engine_names(),
                              search_tool=None)


def test_the_intake_never_proposes_an_engine_that_cannot_take_the_upload(monkeypatch):
    # the aorta STL was proposed VMTK when VMTK could not take an STL. A file no engine takes for
    # the request (a surface for a structural part, on the roster before 18 Dec) gets no proposal,
    # and the model is handed the way on instead.
    _cad_only_fea(monkeypatch)
    ex = _intake("surface", declared=(_PURPOSE_OF["structural"], "solid-body"))
    out = asyncio.run(ex.run("propose_engine_selection", {"engine": "Gmsh", "reason": "fits"}))
    assert out.accepted is False
    assert "do not propose any engine" in out.content
    assert "STEP or IGES" in out.content
    assert ex.state.selection is None


@pytest.mark.parametrize("form", ["cad", "surface"])
def test_the_intake_proposes_gmsh_for_a_structural_part_from_either_form(form):
    # 18 Dec, the live grid: the bracket as STL, OBJ, GLB and a mesh 3DM was refused at the intake on every turn
    # ("export a STEP or IGES"); a closed triangle file is now meshed for FEA (cad/triangle_solid)
    ex = _intake(form, declared=(_PURPOSE_OF["structural"], "solid-body"))
    out = asyncio.run(ex.run("propose_engine_selection", {"engine": "Gmsh", "reason": "fits"}))
    assert out.accepted is True, out.content
    assert ex.state.selection["engine"] == "gmsh"
    assert "STEP or IGES" not in out.content


@pytest.mark.parametrize("form", ["cad", "surface"])
def test_the_intake_still_proposes_an_engine_that_takes_the_upload(form):
    # VMTK takes the aorta as a CAD solid and, through the shared staging, as an STL
    ex = _intake(form)
    out = asyncio.run(ex.run("propose_engine_selection", {"engine": "VMTK", "reason": "fits"}))
    assert out.accepted is True and ex.state.selection["engine"] == "vmtk"


def test_the_proposer_reads_each_engines_declared_takes_and_delivers_lines():
    from meshpipeline.engines.registry import catalog_menu
    menu = catalog_menu()
    for name in engine_names():
        assert cap.takes_line(get_spec(name)) in menu
        assert cap.delivers_line(get_spec(name)) in menu
    assert ("Takes: external flow from a CAD solid or a surface mesh; internal flow from a CAD "
            "solid or a surface mesh.") in menu
    assert "Delivers: hex-dominant cells, a body-fitted wall, near-wall prism layers." in menu
    assert "Delivers: tetrahedral cells, a body-fitted wall, no reliable near-wall prism" in menu


# the run: a refused-by-design file ends before anything is built, and says so

@pytest.fixture
def run_nodes(monkeypatch):
    from tests.execution_publisher_double import install

    import meshpipeline.application.execution_publisher as _ep
    import meshpipeline.pipeline.executor as ex
    import meshpipeline.pipeline.geometry_admission as ga

    class _TL:
        def __init__(self, job_id): pass
        def log(self, *a, **k): pass
    monkeypatch.setattr(ex, "TrainingLogger", _TL)
    install(monkeypatch, _ep)
    monkeypatch.setattr(ex, "execution_publisher", _ep.execution_publisher)

    def _no_staging(*_a, **_k):
        raise AssertionError("a refused-by-design input was staged")
    monkeypatch.setattr("meshpipeline.cad.staging.prepare_surface", _no_staging)
    return ga, ex


def _refused_run(ga, ex, tmp_path, engine: str, flow: str, form: str,
                 **kw) -> tuple[dict, str, dict]:
    """Admission, the executor's short-circuit, the ladder's closing record and the closing
    message - the path a refused-by-design run takes, with nothing mocked but the stream."""
    from tests._geometry_support import geometry_state

    from meshpipeline.application import final_result as fr
    from meshpipeline.pipeline import engine_fallback as lad
    from meshpipeline.pipeline.graph import route_after_executor
    st = _state(engine, flow, form, geometry=geometry_state(tmp_path, filename=FILE_OF[form]),
                **kw)
    st.update(asyncio.run(ga.node_geometry_admission(st)))
    st.update(asyncio.run(ex.node_executor(st)))
    assert route_after_executor(st) == "__end__", "a refused-by-design input was retried"
    rec = lad.final_record(st, succeeded=False, system_failure=False)
    result = fr.build_final_result(
        job_id="j", owner_id="o", status=fr.TerminalStatus.failed, engine=engine,
        purpose=st["purpose"], dimensionality="3D", approved_snapshot_id="",
        executor_success=False, reviewer_verdict="", failed_gate=st["executor_failed_gate"],
        api_failure="", attempts=int(st["retry_count"]), attempts_max=3, required_ready=False,
        delivered_types=[], optional_warnings=[],
        failure_cause=st["executor_failure_cause"], failure_facts=st["executor_failure_facts"])
    return st, fr.render_message(fr.with_engine_ladder(result, rec)), rec


@pytest.mark.parametrize("engine,flow,form", [
    c for c in _cells() if (c[0], c[1]) in EXPECTED
    and c[1] in ("external", "internal", "structural") and c[2] not in EXPECTED[(c[0], c[1])]] + [_OLD_REFUSAL])
def test_a_refused_by_design_run_says_why_builds_nothing_and_gives_the_way_on(
        run_nodes, tmp_path, monkeypatch, engine, flow, form):
    ga, ex = run_nodes
    if (engine, flow, form) == _OLD_REFUSAL:
        _cad_only_fea(monkeypatch)
    # the refusal machinery serves a kept route's run; on Opus's run an admission refusal goes to Opus before it builds
    # (tests/unit/pipeline/test_older_routes_pipeline_runtime.py). A REAL kept run, read by the real gate: the shell the
    # geometry stage settled for a structural part, a 2D flow otherwise - never a forged owner
    kept = {"fea_mesh_as": "shell"} if flow == "structural" else {"dimensionality": "2D"}
    from meshpipeline.pipeline import opus_run
    assert opus_run.owner_of(_state(engine, flow, form, **kept)) == opus_run.OWNER_KEPT
    st, text, rec = _refused_run(ga, ex, tmp_path, engine, flow, form, **kept)
    label = engine_label(engine, start=True)
    assert st["executor_failed_gate"] == "geometry"
    assert st["executor_failure_cause"] == "geometry_rejected"
    assert f"{label} cannot mesh {cap.flow_words(flow)} from a surface mesh" in text
    assert "Nothing was built" in text
    assert "Not tried again" in text
    for lie in ("crash", "stopped before", "on our side", "Mesh built"):
        assert lie not in text, f"{lie!r} in the message for a refusal by design:\n{text}"
    # the attempt that never built is recorded as attempt 0, refused before building
    assert rec["attempts"] == [{"attempt": 0, "engine": engine, "kind": "engine",
                                "cause": "geometry_rejected",
                                "reason": f"it cannot mesh {cap.flow_words(flow)} from a "
                                          "surface mesh",
                                "stop": "refused_by_design",
                                "refused_before_building": True}]
    from meshpipeline.pipeline import engine_fallback as lad
    # who can take THIS request (its boundaries and geometry kind too) from this file: the
    # ladder's own answer, recorded in the facts the message is told from
    able = lad.able_engines(st, exclude=(engine,))
    assert st["executor_failure_facts"]["able"] == able
    assert all(form in get_spec(e).forms_for(flow) for e in able)
    offer = rec["offer"]
    if able:
        # the out is an engine that takes this file - and only such an engine
        assert offer["kind"] == "engine" and offer["engine"] in able
    else:
        # no engine takes it: the out is the file
        assert offer["kind"] == "input"
        assert "STEP or IGES" in offer["text"] and "upload" in offer["text"]
    for other in engine_names():
        if other != engine and form not in (get_spec(other).forms_for(flow) or ()):
            assert f"use {engine_label(other)}" not in text, (
                f"{engine_label(other)} offered for a file it cannot take:\n{text}")


@pytest.mark.parametrize("engine", _SURFACE_TAKERS)
def test_the_aorta_stl_is_no_longer_refused_before_building(run_nodes, tmp_path, engine):
    # jobs d20ad762 / 26f5429a: the user named an engine, confirmed the STL as the fluid volume
    # itself, internal flow - refused by every engine on 2026-10-03. Each internal-flow engine now
    # takes it through the shared staging: admission does not stop it on its form.
    from tests._geometry_support import geometry_state
    ga, _ex = run_nodes
    st = _state(engine, "internal", "surface", input_kind="fluid-domain",
                geometry=geometry_state(tmp_path, filename="aorta.stl"))
    out = asyncio.run(ga.node_geometry_admission(st))
    assert "geometry_form_unsupported" not in str(out), out


def test_a_file_the_engine_takes_is_not_refused_on_its_form(run_nodes, tmp_path):
    from tests._geometry_support import geometry_state
    ga, _ex = run_nodes
    st = _state("snappy", "external", "surface",
                geometry=geometry_state(tmp_path, filename="car.stl"))
    assert asyncio.run(ga.node_geometry_admission(st)) == {}
