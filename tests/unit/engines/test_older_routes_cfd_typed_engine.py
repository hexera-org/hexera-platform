# Responsibility: Verify A TYPED ENGINE GOES THROUGH OPUS (clean-out, 20 Dec): a CFD run starts on the hex core unless the
#   user named another engine; a typed snappyHexMesh or cfMesh round a body or through a part is built by Opus in the engineer's run (its
#   own route, engineer/routes/foam_cfd), settled at intake or with Opus in the chat; an engine that cannot mesh this
#   flow starts on the hex core, said with why; a run nobody chose an engine for starts on the catalog default.
# Boundaries: engines/cfd_engineer, engineer/catalog.connected, engineer/routes/foam_cfd strategies (no mesher run),
#   engines/{snappy,cfmesh}/spec run drivers, pipeline/engine_select's unpinned line; fakes only.
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from meshpipeline.engines import cfd_engineer as CE

EXT = {"purpose": "external_cfd"}
INT = {"purpose": "internal_cfd"}


# ----------------------------------------------------------------------------------------------------- start_engine
def test_an_automatic_run_starts_on_the_hex_core_with_why():
    assert CE.start_engine("external_cfd", None, "", "") == (CE.ROUTE_ENGINE, CE.ENGINE_LINE)
    # a system recommendation the user confirmed is not their own choice: the hex core
    assert CE.start_engine("external_cfd", None, "cfmesh", "suggested_confirmed") == (CE.ROUTE_ENGINE, CE.ENGINE_LINE)
    assert CE.start_engine("internal_cfd", None, "", "") == (CE.ROUTE_ENGINE, CE.ENGINE_LINE)


@pytest.mark.parametrize("engine,source", [("snappy", "user_direct"), ("cfmesh", "user_direct"),
                                           ("snappy", "dispute")])
def test_a_typed_engine_round_a_body_goes_to_opus_with_that_engine(engine, source):
    got = CE.start_engine("external_cfd", None, engine, source)
    assert got == (engine, CE.typed_line(engine))
    # the user is told which mesher, that it was theirs, and that Opus builds it - never a tool name (WORD-tmp9)
    from meshpipeline.contracts.display_names import engine_builds
    assert got[1].startswith(f"Mesh engine: {engine_builds(engine)} - you asked for this mesher")
    st = {**EXT, "engine": engine}
    assert CE.driver_for(st) is CE.drive
    assert CE.job_for(st).route_name == engine


def test_a_typed_gmsh_cfd_run_is_said_as_gmsh_s_own_build_never_opus_s():
    # gmsh CFD has no Opus route yet (it needs a polyMesh deliverable where OpenFOAM runs): the run box says so
    got = CE.start_engine("external_cfd", None, "gmsh", "user_direct")
    assert got == ("gmsh", CE.GMSH_TYPED_LINE) and "Opus does not build or review" in got[1]
    st = {**EXT, "engine": "gmsh"}
    assert CE.driver_for(st) is None


@pytest.mark.parametrize("engine", ["vmtk", "netgen", "snapgrid", "snappy_multiregion"])
def test_a_typed_engine_that_cannot_mesh_this_flow_starts_on_the_hex_core_said_plainly(engine):
    # reviewer_render R2 / application R10: never a run of Opus's that builds nothing - the hex core builds, and the
    # run box says which mesher was asked for and why it does not build here
    from meshpipeline.contracts.display_names import MESH_ENGINES
    got = CE.start_engine("external_cfd", None, engine, "user_direct")
    assert got is not None and got[0] == CE.ROUTE_ENGINE
    assert f"you asked for the {MESH_ENGINES[engine]}" in got[1] and "the hex core builds this mesh instead" in got[1]
    if engine in CE.ONLY_THROUGH_A_PART:
        assert "flow through a part only" in got[1]
    st = {**EXT, "engine": got[0]}
    assert CE.driver_for(st) is CE.drive


def test_a_typed_engine_on_a_2d_case_is_opus_s_as_in_3d():
    st = {**EXT, "dimensionality": "2D", "engine": "snappy"}
    assert CE.start_engine("external_cfd", None, "snappy", "user_direct", dimensionality="2D")[0] == "snappy"
    assert CE.driver_for(st) is not None


def test_the_typed_engines_spec_drives_through_opus_round_a_body_and_through_a_part():
    from meshpipeline.engines.registry import get_spec
    for engine in ("snappy", "cfmesh"):
        assert get_spec(engine).build_driver_for({**EXT, "engine": engine}) is CE.drive
        assert get_spec(engine).build_driver_for({**INT, "engine": engine}) is CE.drive


def test_through_a_part_is_the_hex_core_job():
    assert isinstance(CE.job_for({**INT, "engine": "bodyfit"}), CE.InternalCfdJob)
    assert CE.job_for({**EXT, "engine": "bodyfit"}).route_name == "bodyfit"


def test_a_typed_job_says_its_own_mesher_when_it_makes_no_mesh():
    # re-audit 4 end_to_end R1: the stop names the meshers the builds tried, and guesses no cause
    from meshpipeline.engineer.session import no_mesh_words
    said = no_mesh_words({"builds": {"b1": {"engine": "snappy"}}}, {"builds": ["b1"]})
    assert "snapped cube mesh" in said and "usually" not in said and not hasattr(CE.CfdJob("snappy"), "no_mesh")


# ------------------------------------------------------------------------------------------ settled with Opus in chat
class _HexCoreLike:
    also_builds = ("snappy", "cfmesh")


def test_the_chat_can_settle_a_typed_mesher_the_run_builds(tmp_path):
    from meshpipeline.engineer import catalog as CAT
    from meshpipeline.engineer.session import EngineerSession
    assert {"bodyfit", "snappy", "cfmesh"} <= CAT.connected({"bodyfit": _HexCoreLike()})
    assert CAT.connected({"bodyfit": object()}) == {"bodyfit"}
    s = EngineerSession(tmp_path / "run", purpose="cfd", routes={"bodyfit": _HexCoreLike()}, engineer=None,
                        checker=None)
    got = s._t_set_engine({"engine": "snappy", "as_asked": True}, {})
    assert got.get("engine") == "snappy" and s.s["engine"] == "snappy" and s.s["engine_as_asked"] is True


def _on_record(monkeypatch, engine, saves=()):
    """A conversation whose record has `engine`, with the card's Saves (`saves`: meshers set on it) not taken yet."""
    from meshpipeline.application import card_form as CF
    from meshpipeline.engineer import record as REC
    monkeypatch.setattr(REC, "read_session", lambda sid, into, **_k: {"engine": engine} if engine else {})
    monkeypatch.setattr(CF, "_log", lambda sid: [
        {"id": f"s{i}", "ops": [{"op": "set", "key": "mesher", "value": v}]} for i, v in enumerate(saves)])


@pytest.mark.parametrize("flow", [EXT, INT])
@pytest.mark.parametrize("was", ["bodyfit", "snappy", "cfmesh"])
@pytest.mark.parametrize("now", ["bodyfit", "snappy", "cfmesh"])
def test_the_mesher_on_the_card_is_the_run_s_engine_from_its_start(flow, was, now, monkeypatch):
    """Job a74716fc (22 Dec): the card was changed from the hex core to Snappy; the run built Snappy and was stored by
    the hex core's file list, so a good mesh was never delivered. Any change, either way, on a Save or in Opus's own
    record: the engine the run starts on, stages for, checks with and delivers as is the card's."""
    from meshpipeline.engines.registry import get_spec
    for record, saves in ((was, (now,)), (now, ())):
        _on_record(monkeypatch, record, saves)
        card = CE.card_engine("sid", flow)
        assert card == now
        engine, said = CE.start_engine(flow["purpose"], None, "bodyfit", "suggested_confirmed", card=card)
        assert engine == now and CE.engine_builds(now) in said
        assert get_spec(engine).build_driver_for({**flow, "engine": engine}) is CE.drive
        assert CE.job_for({**flow, "engine": engine}).route_name == now


def test_the_card_beats_the_mesher_named_at_the_first_message(monkeypatch):
    _on_record(monkeypatch, "snappy", ("bodyfit",))
    got = CE.start_engine("external_cfd", None, "snappy", "user_direct", card=CE.card_engine("sid", EXT))
    assert got == ("bodyfit", CE.ENGINE_LINE)


def test_a_card_mesher_that_cannot_mesh_this_flow_or_no_record_leaves_the_start_as_it_was(monkeypatch):
    _on_record(monkeypatch, "vmtk")                             # a passage mesher round a body
    assert CE.card_engine("sid", EXT) == "" and CE.card_engine("sid", INT) == "vmtk"
    _on_record(monkeypatch, "")
    assert CE.card_engine("sid", EXT) == "" and CE.card_engine("", EXT) == ""
    assert CE.start_engine("external_cfd", None, "", "", card="") == (CE.ROUTE_ENGINE, CE.ENGINE_LINE)


def test_a_record_that_cannot_be_read_is_tried_again_and_never_guessed(monkeypatch):
    import time

    from meshpipeline.application import card_form as CF
    from meshpipeline.engineer import record as REC
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    monkeypatch.setattr(CF, "_log", lambda sid: [])
    asked: list[int] = []

    def _read(sid, into, **_k):
        asked.append(1)
        if len(asked) < 3:
            raise OSError("the store did not answer")
        return {"engine": "snappy"}

    monkeypatch.setattr(REC, "read_session", _read)
    assert CE.card_engine("sid", EXT) == "snappy" and len(asked) == 3
    monkeypatch.setattr(REC, "read_session", lambda *_a, **_k: (_ for _ in ()).throw(OSError("down")))
    with pytest.raises(OSError):
        CE.card_engine("sid", EXT)


# ---------------------------------------------------------------------------------- the routes' commands -> settings
SCENE = {"parts": [{"id": "P1"}, {"id": "P2"}]}


def _strategy(cls, controls, monkeypatch):
    import meshpipeline.cad.analysis as A
    monkeypatch.setattr(A, "recommend_refinement", lambda analysis, max_cells=0: {"base_cell": 0.016, "afford_level": 2})
    applied: list = []
    notes: list = []
    route = cls.__new__(cls)
    return route.strategy(controls, SCENE, {}, applied, notes), {r["id"]: r for r in applied}, notes


def test_snappy_sets_what_it_has_a_setting_for_and_says_the_rest(monkeypatch):
    from meshpipeline.engineer.routes.foam_cfd import SnappyCfd
    s, rows, _ = _strategy(SnappyCfd, [
        {"id": "C1", "op": "size", "size_mm": 2.0, "where": ["all"]},
        {"id": "C2", "op": "size", "size_mm": 1.0, "where": ["P1"]},
        {"id": "C3", "op": "size", "size_mm": 1.0, "where": [{"box": [0, 0, 0, 1, 1, 1]}]},
        {"id": "C4", "op": "layers", "count": 4, "first_mm": 0.1, "growth": 1.2, "where": ["all"]},
        {"id": "C5", "op": "count_target", "elements": 2_000_000},
        {"id": "C6", "op": "quality_limits", "max_skewness": 4}], monkeypatch)
    assert s["max_cells"] == 2_000_000 and s["wall_cell_m"] == pytest.approx(2e-3)     # the size asked, not a level near it
    assert s["n_layers"] == 4 and s["first_layer_m"] == pytest.approx(0.1e-3)
    assert s["quality"] == "strict"
    assert rows["C1"]["done"] and rows["C4"]["done"] and rows["C5"]["done"] and rows["C6"]["done"]
    assert not rows["C2"]["done"] and not rows["C3"]["done"]                   # single faces, a region: said, not set


def test_cfmesh_sets_wall_size_regions_and_layers(monkeypatch):
    from meshpipeline.engineer.routes.foam_cfd import CfMeshCfd
    s, rows, notes = _strategy(CfMeshCfd, [
        {"id": "C1", "op": "size", "size_mm": 3.0, "where": ["P1", "P2"]},
        {"id": "C2", "op": "size", "size_mm": 5.0, "where": [{"point": [0, 0, 0], "radius_mm": 50}]},
        {"id": "C3", "op": "layers", "count": 3, "growth": 1.15, "first_mm": 0.05, "where": ["P1"]}], monkeypatch)
    assert s["wall_cell"] == pytest.approx(3e-3)
    assert s["features"][0]["type"] == "sphere" and s["features"][0]["radius"] == pytest.approx(0.05)
    assert (s["n_layers"], s["thickness_ratio"], s["first_layer_thickness"]) == (3, 1.15, pytest.approx(5e-5))
    assert rows["C1"]["done"] and rows["C2"]["done"] and not rows["C3"]["done"]     # asked on one part, laid on all
    assert "whole wall" in rows["C3"]["note"]                                  # layers go on the whole wall
    assert not notes                                                           # a wall size was set


def test_no_size_leaves_the_mesher_its_own_rule_said(monkeypatch):
    from meshpipeline.engineer.routes.foam_cfd import CfMeshCfd, SnappyCfd
    assert "own level" in _strategy(SnappyCfd, [], monkeypatch)[2][0]
    assert "own size" in _strategy(CfMeshCfd, [], monkeypatch)[2][0]


# ------------------------------------------------------------------------------------- unpinned: the catalog default
def test_a_run_nobody_chose_an_engine_for_says_the_default_with_why(monkeypatch, tmp_path):
    import meshpipeline.pipeline.engine_select as ES
    import meshpipeline.settings.runtime as rtcfg
    from meshpipeline.contracts.display_names import MESH_ENGINE_WHY, engine_builds
    monkeypatch.setattr(rtcfg, "CORPUS_DIR", str(tmp_path))
    said: list = []

    async def _pub(job_id, text, op_id):
        said.append(text)

    monkeypatch.setattr(ES, "_publish", _pub)
    monkeypatch.setattr(ES, "_log_selection", lambda *a, **k: None)
    assert asyncio.run(ES.node_engine_select({"job_id": "j", "purpose": "external_cfd"}))["engine"] == "bodyfit"
    assert said[-1] == f"Mesh engine: {engine_builds('bodyfit')} - {MESH_ENGINE_WHY['bodyfit']}"
    # an unpinned FEA solid is Opus's to choose as it designs: no engine is named before it does (wave 8 B)
    said.clear()
    assert asyncio.run(ES.node_engine_select({"job_id": "j", "purpose": "structural"}))["engine"] == "gmsh"
    assert said == []


# ------------------------------------------------------------------- a typed engine before the plan step: Opus's part
def test_a_typed_engine_before_the_plan_step_leaves_the_part_opus_s():
    from tests._geometry_support import source_ref, source_row

    from meshpipeline.application import engineer_chat as EC
    step = source_ref(owner_id="alice", filename="wing.step", source_id="22222222-2222-4222-8222-222222222222")
    s = SimpleNamespace(id="33333333-3333-4333-8333-333333333333", owner_id="alice", job_id=None,
                        purpose="external_cfd", geometry_source=source_row(step), intake_patches=[],
                        dimensionality="", user_notes=[], request_txt=None,
                        messages=[{"role": "user", "content": "External CFD round this wing, use snappyHexMesh"}],
                        intake_gate={"mesh_engine": "snappy", "engine_source": "user_direct"})
    assert EC.owns(s)
