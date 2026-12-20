# Responsibility: Verify the artifact policy is the single source of requiredness, and the planner carries the tier.
from __future__ import annotations


# one artifact-policy authority, used everywhere
def test_artifact_policy_is_the_single_source():
    from meshpipeline.agents.intake import admission_token as at
    from meshpipeline.application import artifact_policy as ap
    # the approved-intent derivation delegates to the policy
    assert at.required_output_classes("gmsh") == ap.required_output_classes("gmsh")
    # the terminal readiness predicate and the uploader classification share it
    assert ap.required_ready("gmsh", ["mesh_bundle", "viewer_data"]) is True
    assert ap.required_ready("gmsh", ["mesh"]) is False
    assert ap.is_required_class("gmsh", "mesh_bundle") is True
    assert ap.is_required_class("gmsh", "mesh") is False


def test_optional_export_is_never_promoted_to_required():
    from meshpipeline.application import artifact_policy as ap
    assert "mesh" in ap.OPTIONAL_CLASSES
    assert ap.required_output_classes("gmsh") == ["mesh_bundle", "viewer_data"]   # the optional class is not in it
    assert ap.optional_warnings(["mesh_bundle"]) == ["mesh"]       # absent optional → warning only


def test_unset_engine_has_no_policy_and_is_not_ready():
    from meshpipeline.application import artifact_policy as ap
    assert ap.required_output_classes("") == []
    assert ap.required_ready("", ["mesh_bundle"]) is False
    assert ap.required_ready(None, ["mesh_bundle"]) is False


def test_no_stray_mesh_bundle_literal_defines_requiredness():
    from pathlib import Path
    src = Path(__file__).parents[3] / "src" / "meshpipeline"
    up = (src / "application" / "artifact_uploader.py").read_text()
    assert "is_required_class" in up            # requiredness comes from the policy
    assert "required=True" not in up            # never hardcoded
    # The readiness policy moved with terminal assembly: terminal_finalize now derives it, and
    # pipeline_run must not re-derive it. Both halves of the original guard are kept.
    tf = (src / "application" / "terminal_finalize.py").read_text()
    pr = (src / "application" / "pipeline_run.py").read_text()
    assert "required_ready" in tf and "in _delivered_types" not in tf
    assert "required_ready" not in pr, "the orchestrator applies the readiness policy again"


def test_artifact_policy_version_is_bound_into_the_intent():
    from meshpipeline.agents.intake.admission_token import approved_intent_canonical
    from meshpipeline.application.artifact_policy import ARTIFACT_POLICY_VERSION
    canon = approved_intent_canonical(
        engine="cfmesh", purpose="external_cfd", input_kind="solid", dimensionality="3D",
        patches=[], engine_params={}, requested_mesh_fidelity=None, request_txt="x",
        source_ref=None)
    assert canon["artifact_policy_version"] == ARTIFACT_POLICY_VERSION


# the Planner receives the tier as bounded advisory context


