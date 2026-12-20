# Responsibility: Verify the VMTK bundle's centerline-driven sizing, gates and delivered lumen mesh.
from __future__ import annotations

from meshpipeline.engines import registry as ec  # noqa: E402
from meshpipeline.engines.vmtk import vmtk_runner  # noqa: E402


def _ctx(workspace, *, engine, with_geometry=True):
    from pathlib import Path

    from meshpipeline.agents.builder.tool_context import BuilderToolContext
    geometry = None
    if with_geometry:
        from tests._geometry_support import materialized
        geometry = materialized(Path(workspace) / "_geom")
    return BuilderToolContext(workspace=Path(workspace), geometry=geometry, engine=engine)

# spec / registry / capability-first framing

def test_vmtk_is_an_implemented_engine():
    assert "vmtk" in ec.engine_names()
    sp = ec.get_spec("vmtk")
    assert sp.implemented
    # a surface, or a declared fluid solid whose boundary IS that surface (HEX-11)
    assert [(c.input_kind, c.output_kind) for c in sp.capabilities] == [
        ("body-surface", "fluid-volume"), ("fluid-domain", "fluid-volume")]


def test_engine_is_the_tool_the_domain_is_the_purpose():
    sp = ec.get_spec("vmtk")
    assert sp.name == "vmtk"                       # the tool, not 'vmtk_vascular'
    desc = sp.descriptor.lower()
    assert "centerline" in desc and "tetrahedral" in desc   # capability leads
    assert not desc.startswith("biomedical") and "vascular meshing" not in desc
    # it serves the ordinary CFD purposes - no bespoke 'vascular' purpose was invented
    from meshpipeline.engines.purposes import PURPOSES, is_compatible
    assert "vascular" not in PURPOSES
    assert is_compatible(sp, "internal_cfd")


# strategy resolution

def test_resolve_strategy_fills_defaults_and_drops_unknowns():
    s = vmtk_runner.resolve_strategy({"edge_length_factor": 0.15, "bogus": 1})
    assert s["edge_length_factor"] == 0.15
    assert s["boundary_layers"] == 5 and s["cap_openings"] is True
    assert "bogus" not in s


# the pype builder (the pure core)

_SEED = {"source_ids": [0], "target_ids": [1]}


def test_pype_is_radius_adaptive_by_construction():
    argv = vmtk_runner.build_pype({"edge_length_factor": 0.25, **_SEED})
    joined = " ".join(argv)
    assert "vmtkcenterlines" in joined
    assert "vmtkdistancetocenterlines" in joined and "-useradius 1" in joined
    assert "-elementsizemode edgelengtharray" in joined
    assert "-edgelengtharray DistanceToCenterlines" in joined
    assert "-edgelengthfactor 0.25" in joined
    assert "-edgelength " not in joined          # never an absolute cell size
    assert argv[-2:] == ["-ofile", "mesh.vtu"]


def test_pype_never_uses_an_interactive_seed_selector():
    for strat in ({"source_ids": [0], "target_ids": [1]},
                  {"source_points": [0, 0, 0], "target_points": [1, 1, 1]}):
        joined = " ".join(vmtk_runner.build_pype(strat))
        assert "openprofiles" not in joined and "pickpoint" not in joined
        assert "carotidprofiles" not in joined


def test_pype_seeding_modes_and_missing_seeds():
    ids = " ".join(vmtk_runner.build_pype({"source_ids": [2], "target_ids": [5, 7]}))
    assert "-seedselector profileidlist" in ids
    assert "-sourceids 2" in ids and "-targetids 5 7" in ids

    pts = " ".join(vmtk_runner.build_pype(
        {"source_points": [1.5, -2.0, 3.0], "target_points": [4.0, 5.0, 6.0]}))
    assert "-seedselector pointlist" in pts
    # Seeds are serialised round-trip-safe rather than at a fixed number of DECIMAL PLACES.
    # `%.6f` was an absolute 1e-6 grid, so a sub-micrometre lumen in metres had every endpoint
    # written as 0.000000 - see tests/unit/engines/test_vmtk_seed_precision.py.
    assert "-sourcepoints 1.5 -2.0 3.0" in pts
    assert "-targetpoints 4.0 5.0 6.0" in pts

    # explicit points win (they also work for a CLOSED lumen, which has no open profiles)
    both = " ".join(vmtk_runner.build_pype({**_SEED, "source_points": [0, 0, 0],
                                            "target_points": [1, 1, 1]}))
    assert "-seedselector pointlist" in both

    import pytest
    with pytest.raises(ValueError, match="seeding requires"):
        vmtk_runner.build_pype({"edge_length_factor": 0.3})   # no seeds at all


def test_pype_adds_boundary_layers_only_when_requested():
    with_layers = " ".join(vmtk_runner.build_pype({"boundary_layers": 4, **_SEED,
                                                   "boundary_layer_thickness_factor": 0.15}))
    assert "-boundarylayer 1" in with_layers
    # the thickness factor is a fraction of the RADIUS; vmtk wants it against the edge length
    # (0.15 asked / the default edge factor 0.15 = 1), and layers grow 1.25x (sublayer ratio 0.8)
    assert "-sublayers 4" in with_layers and "-thicknessfactor 1 " in with_layers
    assert "-sublayerratio 0.8" in with_layers
    assert "-boundarylayeroncaps 0" in with_layers   # layers on the wall, not the caps
    assert "-numberoflayers" not in with_layers      # not a real vmtk option

    no_layers = " ".join(vmtk_runner.build_pype({"boundary_layers": 0, **_SEED}))
    assert "-boundarylayer 0" in no_layers
    assert "-sublayers" not in no_layers


def test_pype_maps_cap_and_remesh_to_the_inverse_skip_flags():
    on = " ".join(vmtk_runner.build_pype({"cap_openings": True, "remesh_surface": True, **_SEED}))
    off = " ".join(vmtk_runner.build_pype({"cap_openings": False, "remesh_surface": False, **_SEED}))
    assert "-skipcapping 0" in on and "-skipremeshing 0" in on
    assert "-skipcapping 1" in off and "-skipremeshing 1" in off


def test_run_mesh_without_a_spec_fails_cleanly(tmp_path):
    # _run_vmtk_local is the EXECUTION (runs in the cloud container); run_cartesian_mesh is
    # now the cloud-dispatch seam, so the execution behaviour is tested on the local fn.
    res = vmtk_runner._run_vmtk_local(tmp_path, timeout=5)
    assert res["rc"] != 0 and not res["timed_out"]
    assert "vmtk_spec.json" in res["log_tail"]


# self-intersecting geometry is rejected up front (live model.vtp defect)

def test_vmtk_contract_requires_a_non_self_intersecting_surface():
    ic = ec.get_spec("vmtk").input_contract
    assert ic is not None and ic.require_no_self_intersection is True


def test_wrap_then_fill_engines_do_not_require_it():
    for e in ("snappy", "cfmesh"):
        ic = ec.get_spec(e).input_contract
        if ic is not None:
            assert ic.require_no_self_intersection is False, f"{e} should not require it"


def test_geometry_unsuitable_rejects_a_self_intersecting_surface():
    msg = ec.get_spec("vmtk").geometry_unsuitable({"self_intersecting": True})
    assert msg.startswith("[GEOMETRY_UNSUITABLE]")
    assert "self-intersect" in msg
    assert "no setting of it changes that" in msg              # says no strategy fixes it
    assert "wraps the surface" in msg and "fix the surface" in msg   # and names the ways on


def test_geometry_unsuitable_passes_a_clean_surface():
    assert ec.get_spec("vmtk").geometry_unsuitable({"self_intersecting": False}) == ""
    assert ec.get_spec("vmtk").geometry_unsuitable({}) == ""


def test_a_flagged_surface_is_ignored_by_an_engine_that_does_not_require_it():
    msg = ec.get_spec("snappy").geometry_unsuitable({"self_intersecting": True})
    assert "self-intersect" not in msg


# run_mesh enforces the input contract as a HARD, deterministic gate
# The spec method geometry_unsuitable is covered above, but the LIVE model.vtp bug was that
# nothing MADE the builder consult it: that build went read_file → configure_mesh → run_mesh
# WITHOUT ever calling measure_scales (the only tool that computes self_intersecting), so the
# self-intersection was never surfaced and it ground on an unmeshable lumen for many rounds.
# The rejection must therefore fire from run_mesh ITSELF, independent of which inspection
# tools the model happened to call.

_SCALES = {"diag": 1.0, "extent": [1.0, 1.0, 1.0], "min_feature": 0.01,
           "thin_gap": 0.1, "n_triangles": 10, "surface_area": 3.0}


def _stage_runnable_workspace(tmp_path):
    for f in ec.get_spec("vmtk").run_policy.required_files:
        (tmp_path / f).write_text("{}")
    (tmp_path / "input.stl").write_text("")
    return tmp_path


def test_run_mesh_rejects_a_self_intersecting_input_before_building(tmp_path, monkeypatch):
    from meshpipeline.agents.builder import tools
    from meshpipeline.engines.vmtk import vmtk_runner
    _stage_runnable_workspace(tmp_path)
    monkeypatch.setattr("meshpipeline.cad.analysis.analyze_surface", lambda *_a, **_k: dict(_SCALES))
    monkeypatch.setattr("meshpipeline.cad.surface_checks.self_intersection_report",
                        lambda *_a, **_k: {"pairs": 1})
    # the expensive off-box mesh dispatch must NEVER be reached for an unmeshable input
    def _boom(*_a, **_k):
        raise AssertionError("run_cartesian_mesh reached despite an unmeshable input")
    monkeypatch.setattr(vmtk_runner, "run_cartesian_mesh", _boom)

    out = tools.meshing.run_mesh(_ctx(tmp_path, engine="vmtk"))
    assert out["success"] is False
    assert out.get("geometry_unsuitable") is True
    assert out["error"].startswith("[GEOMETRY_UNSUITABLE]") and "self-intersect" in out["error"]
    assert "do NOT retry" in out["guidance"]   # tells the builder not to burn rounds reconfiguring


def test_run_mesh_lets_a_clean_input_reach_the_mesher(tmp_path, monkeypatch):
    from meshpipeline.agents.builder import tools
    from meshpipeline.engines.vmtk import vmtk_runner
    _stage_runnable_workspace(tmp_path)
    monkeypatch.setattr("meshpipeline.cad.analysis.analyze_surface", lambda *_a, **_k: dict(_SCALES))
    monkeypatch.setattr("meshpipeline.cad.surface_checks.self_intersection_report",
                        lambda *_a, **_k: None)
    reached = {"v": False}
    def _reached(workspace, *, timeout, context=None):
        reached["v"] = True
        return {"timed_out": False, "rc": 0, "log_tail": ""}
    monkeypatch.setattr(vmtk_runner, "run_cartesian_mesh", _reached)
    monkeypatch.setattr(vmtk_runner, "check_mesh",
                        lambda ws: {"cells": 1, "fatal": [], "mesh_ok": True})

    out = tools.meshing.run_mesh(_ctx(tmp_path, engine="vmtk"))
    assert reached["v"] is True, "a clean input must clear the gate and reach the mesher"
    assert "geometry_unsuitable" not in out


def test_run_mesh_gate_is_inert_for_wrap_then_fill_engines(tmp_path, monkeypatch):
    from meshpipeline.agents.builder import tools
    called = {"v": False}
    def _tripwire(*_a, **_k):
        called["v"] = True
        return True
    monkeypatch.setattr("meshpipeline.cad.surface_checks.self_intersection_report", _tripwire)
    (tmp_path / "input.stl").write_text("")
    assert tools.meshing.input_contract_rejection(ec.get_spec("snappy"), tmp_path) == ""
    assert called["v"] is False


def test_check_mesh_rejects_a_truncated_vtu_without_invoking_the_reader(tmp_path, monkeypatch):
    def _boom(*_a, **_k):
        raise AssertionError("the VTK reader must not be invoked on a truncated file")
    monkeypatch.setattr(vmtk_runner, "_read_surface", _boom, raising=False)
    (tmp_path / "mesh.vtu").write_text('<?xml version="1.0"?>\n<VTKFile type="Unstructu')
    q = vmtk_runner.check_mesh(tmp_path)
    assert q["mesh_ok"] is False
    assert any("truncated" in f for f in q["fatal"])
