# Responsibility: Verify the layers counted on the mesh reach the older reviewer's prompt to be cited.
# The older reviewer reviews kept routes' runs only (re-audit 3 tests R15), so its prompt is shown on a 2D flow round a
# section on cfMesh.
from __future__ import annotations

from pathlib import Path


def test_reviewer_context_surfaces_the_layer_number_when_present():
    from meshpipeline.agents.reviewer.context import build_review_prompt
    manifest = {
        "quality": {"layer_coverage_pct": 47.26,
                    "per_patch_layers": {"aircraft": {"layers": 2.36, "target": 5,
                                                      "coverage_pct": 53.1}}},
        "patches": {"aircraft": [1]}, "quality_criteria": {"criteria": []},
    }
    _sys, ctx = build_review_prompt(
        manifest=manifest, nav_context={}, workspace=Path("/tmp"),
        step_basename="naca_section.stl", patch_names=["aircraft"],
        patch_colour_legend="", mesh_units="m", request="r", review_brief="b",
        job_id="j", engine="cfmesh", purpose="external_cfd")
    assert "47.26%" in ctx
    assert "aircraft: 53.1%" in ctx
    assert "MEASURED" in ctx and "no layers" in ctx.lower()   # the anti-hallucination steer


def test_domain_bbox_shows_the_true_far_field_not_the_body():
    from pathlib import Path

    from meshpipeline.agents.reviewer.context import build_review_prompt
    manifest = {
        # true far-field domain (checkMesh) vs the tiny body - they must not be confused
        "quality": {"bounds": [-20.79, 0.0, -20.87, 29.6, 21.65, 21.09]},
        "geometry": {"body_box": {"xmin": 0.06, "xmax": 1.8, "ymin": 0.0, "ymax": 0.8,
                                  "zmin": -0.02, "zmax": 0.24}},
        "patches": {"aircraft": [1]}, "quality_criteria": {"criteria": []},
    }
    _sys, ctx = build_review_prompt(
        manifest=manifest,
        nav_context={"bbox_mm": {"xmin": 0.06, "xmax": 1.8, "ymin": 0.0, "ymax": 0.8,
                                 "zmin": -0.02, "zmax": 0.24}},
        workspace=Path("/tmp"), step_basename="g.stl", patch_names=["aircraft"],
        patch_colour_legend="", mesh_units="m", request="r", review_brief="b",
        job_id="j", engine="cfmesh", purpose="external_cfd")
    # the Domain bbox line carries the FAR-FIELD extent (29.6), not the body (1.8)
    assert "29.6" in ctx and "-20.79" in ctx
    assert "far-field mesh extent" in ctx.lower()
