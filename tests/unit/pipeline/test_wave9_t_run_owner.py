# Responsibility: Verify wave 9 decision 3 on the run half of the one ownership check (pipeline/opus_run.kind_owns /
#   owns / owner_of): an uploaded run with no purpose or flow kind is Opus's, never kept; a kept run is one whose kind
#   is a kept route (shell / shell + solid / 2D / multi-region thermal / a thermal-model file) or that carries a
#   recorded hand-off to the shell route. And the ladder's sites on Opus's run (pipeline_runtime R1): the broken-mesh
#   advice is never asked of the ladder there, and the ladder itself is a tripwired kept path.
# Boundaries: opus_run and engine_fallback on plain run states; no store, no graph.
from __future__ import annotations

import pytest
from tests.unit.agents.intake import kept_part as KP

from meshpipeline.pipeline import opus_run as OR


def _uploaded(filename: str = "part.step", **over) -> dict:
    st = {"job_id": "j9", "session_id": "s9", "geometry": {"ref": KP.upload_ref(filename)}}
    st.update(over)
    return st


def test_an_uploaded_run_with_no_purpose_or_flow_kind_is_opus_s():
    st = _uploaded()
    assert OR.kind_owns(st) is True and OR.owns(st) is True
    assert OR.owner_of(st) == OR.OWNER_OPUS
    # a triangle file the same
    assert OR.owns(_uploaded("car.stl")) is True
    # a purpose no route names is not a kept route either
    assert OR.owns(_uploaded(purpose="something_else")) is True


def test_no_upload_and_no_kind_is_not_opus_s_run():
    assert OR.owns({"job_id": "j9"}) is False


@pytest.mark.parametrize("over", [
    {"dimensionality": "2D"},                                         # a 2D flow / 2D plane stress
    {"purpose": "external_cfd", "dimensionality": "2D"},
    {"purpose": "structural", "fea_mesh_as": "shell"},               # a shell
    {"purpose": "structural", "fea_mesh_as": "mixed"},               # shell + solid
    {"fea_mesh_as": "shell"},                                        # a shell with no purpose written
    {"purpose": "conjugate_heat_transfer"},                          # the multi-region thermal run
    {"flow_topology": "multi-region"},
])
def test_a_kept_route_s_kind_is_kept_even_with_an_upload(over):
    st = _uploaded(**over)
    assert OR.owns(st) is False and OR.owner_of(st) == OR.OWNER_KEPT


def test_a_thermal_model_file_is_kept_and_a_recorded_hand_off_wins():
    assert OR.owns(_uploaded("board.ecxml")) is False
    handed = _uploaded(**{OR.HANDOFF_KEY: {"mesh_as": "shell", "by": "opus"}})
    assert OR.owns(handed) is False
    assert OR.owns(_uploaded(purpose="structural", **{OR.HANDOFF_KEY: {"mesh_as": "solid"}})) is True


def test_opus_s_kinds_are_still_opus_s():
    assert OR.owns(_uploaded(purpose="structural")) is True
    assert OR.owns(_uploaded(purpose="external_cfd")) is True
    assert OR.owns(_uploaded(flow_topology="internal")) is True


def _broken_run(**over) -> dict:
    from meshpipeline.contracts.failure_cause import FailureCause
    st = _uploaded(purpose="external_cfd", flow_topology="external", engine="snappy",
                   engine_source="suggested_confirmed", retry_count=0, executor_success=False,
                   executor_failed_gate="finalize", executor_failure_cause=FailureCause.MESH_QUALITY.value,
                   request_txt="keep 5 prism layers")
    st.update(over)
    return st


def test_the_builder_is_never_told_the_ladder_moves_opus_s_run():
    from meshpipeline.pipeline import engine_fallback as EF
    st = _broken_run()
    assert OR.owns(st)
    assert EF.moves_on_from_broken_mesh(st) == ""
    assert OR.FIRED == []


def test_the_ladder_is_a_kept_path_only():
    from meshpipeline.pipeline import engine_fallback as EF
    with pytest.raises(OR.OpusTripwire, match="the engine ladder \\(engine_fallback.ladder\\)"):
        EF.ladder(_broken_run())
    OR.FIRED.clear()
    kept = _broken_run(dimensionality="2D", engine="cfmesh")
    assert not OR.owns(kept)
    EF.ladder(kept)                       # a kept 2D flow asks the ladder freely
    assert OR.FIRED == []
