# Responsibility: Verify R2 of the clean-out: an all-solid FEA part with named supports, loads, joints or a hex body is Opus's (engines/fea_engineer), not the model route's - before the plan step as at the run - while a part with a shell body keeps the plate / bolt deck path.
# Boundaries: the route choice only (engines/fea_driver.mesh_as_of / driver_for, pipeline/engine_select, application/engineer_chat); nothing is meshed.
# Collaborates with: engines/fea_driver.py, engines/model_route.py, contracts/model_spec.py, application/engineer_chat.py.
"""R2 (clean-out, 20 Dec): named roles on a solid are Opus's to place."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

ROLES = {"constraints": [{"at": "Bolt holes", "kind": "fixed"}], "loads": [{"at": "Top face", "kind": "force"}]}


def _spec(**bodies) -> dict:
    return {**ROLES, "bodies": {k: {"treatment": v} for k, v in bodies.items()}}


@pytest.fixture()
def FD():
    from meshpipeline.engines import fea_driver
    return fea_driver


@pytest.mark.parametrize("spec", [
    _spec(Part_1="solid"),                                   # supports and loads on a solid
    _spec(Part_1="solid_hex"),                               # a hex body: Opus builds hexahedra where it can
    {**ROLES, "bodies": {}},                                 # roles, no treatment said
    {"connections": [{"kind": "bolt", "between": ["Part_1", "Part_2"]}],
     "bodies": {"Part_1": {"treatment": "solid"}, "Part_2": {"treatment": "solid"}}},   # a joint between solids
])
def test_a_solid_with_named_roles_is_opus_s_at_the_run(FD, spec):
    from meshpipeline.engines import fea_engineer as FE
    from meshpipeline.engines import model_route as MRT
    assert MRT.wanted(spec)                                  # (the analysis model is asked)
    state = {"purpose": "structural", "fea_mesh_as": "solid", "model_spec": spec}
    assert FD.mesh_as_of(state) == "solid"
    assert FD.driver_for(state) is FE.drive


def test_before_the_plan_step_the_same_part_is_opus_s(FD, monkeypatch):
    """The stage before the plan step: no approval, no settled mesh_as, only the panel's reading of the words with
    supports and loads on a solid - Opus owns the chat, and the run's route reads the same."""
    from meshpipeline.application import engineer_chat as EC
    from meshpipeline.application import shell_check
    from meshpipeline.engines import fea_engineer as FE
    from meshpipeline.engines import meshing_standard as MS
    from meshpipeline.pipeline.engine_select import chosen_while_designing
    monkeypatch.setattr(shell_check, "confirmed_choice", lambda sid, notes=None: ("solid", None))
    session = SimpleNamespace(id="s-before-plan", purpose="structural", dimensionality="3D",
                              intake_patches=[{"name": "Bolt holes", "type": "support"},
                                              {"name": "Top face", "type": "load"}],
                              user_notes=[], intake_gate={})
    assert EC.solid_path(session) and not EC.applies(session)          # before the plan step
    state = {"purpose": "structural", "model_spec": _spec(Part_1="solid"),
             "intake_patches": list(session.intake_patches)}
    assert FD.mesh_as_of(state) == "solid"
    assert FD.driver_for(state) is FE.drive and chosen_while_designing(state)
    assert MS.here_of(state, "fea") == "solid"
    # Opus is told the named places (and keeps each as a group)
    told = FE.named_said(FE.named_roles(state))
    assert "Bolt holes" in told and "Top face" in told


@pytest.mark.parametrize("fea_mesh_as", ["solid", "shell"])
def test_a_part_with_a_shell_body_keeps_the_plate_and_bolt_deck_path(FD, fea_mesh_as):
    state = {"purpose": "structural", "fea_mesh_as": fea_mesh_as,
             "model_spec": _spec(Part_1="shell", Part_2="solid")}
    assert FD.mesh_as_of(state) == "shell"
    assert FD.driver_for(state) is FD.drive


def test_a_hex_model_handed_to_the_solid_route_is_solid(FD):
    from meshpipeline.engines import model_route as MRT
    state = {"purpose": "structural", "model_spec": _spec(Part_1="shell"), MRT.TO_SOLID_KEY: True}
    assert FD.mesh_as_of(state) == "solid"


def test_the_run_names_no_model_engine_on_opus_s_part():
    """pipeline_run's NOTE-spec28 line ("Mesh engine: hex bricks ...") is never said on a part Opus picks the engine
    of (it names it when it picks): the guard reads the same route choice."""
    from meshpipeline.application import model_spec as SPEC
    from meshpipeline.pipeline.engine_select import chosen_while_designing
    solid = {"purpose": "structural", "fea_mesh_as": "solid", "model_spec": _spec(Part_1="solid_hex")}
    shell = {"purpose": "structural", "fea_mesh_as": "shell", "model_spec": _spec(Part_1="shell", Part_2="solid_hex")}
    assert chosen_while_designing(solid) and not chosen_while_designing(shell)
    assert SPEC.run_engine_line(shell["model_spec"])          # the shell route still says what it builds
