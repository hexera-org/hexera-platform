# Responsibility: Verify every name the cfMesh bundle declares resolves within it, with no cross-engine import.
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from meshpipeline.engines.runtime import get_engine

ENGINES = Path(inspect.getsourcefile(get_engine)).parent
CFMESH = ENGINES / "cfmesh"

#: Every name resolved off the cfMesh engine adapter at run time, and who resolves it.
#: `pipeline/executor.py` drives the first group directly; `cfmesh/finalize.py` resolves the second
#: off the engine it is handed. Both routes end at `cfmesh_runner`, whether the name is DEFINED
#: there or re-exported into it.
DECLARED_RUNTIME_SURFACE: dict[str, str] = {
    "finalize":                    "pipeline/executor.py - the engine's finalization entry",
    "check_domain_extents":        "pipeline/executor.py - the A1 domain-extent gate",
    "check_solvability":           "pipeline/executor.py - the FV solvability gate",
    "run_cartesian_mesh":          "builder tools + the uniform engine seam in engines/base.py",
    "configure_mesh":              "builder tools - authoring entry",
    "tessellate_to_stl":           "cad/staging.py - the engine's CAD surface",
    "inspect_stl":                 "builder geometry tools + finalize (body bbox)",
    "check_mesh":                  "cfmesh/finalize.py - the quality facts",
    "write_manifest":              "cfmesh/finalize.py - publishes the measured facts",
    "read_stl_solids":             "cfmesh/finalize.py - review geometry",
    "build_review_msh":            "cfmesh/finalize.py - the reviewer's surface mesh",
    "export_volume_vtk":           "cfmesh/finalize.py - the sliceable volume",
    "review_surface_is_body_only": "cfmesh/finalize.py - declares the manifest completion rule",
    "name":                        "builder tools + manifest mesh_mode",
    "external_defaults":           "engineer/routes/foam_cfd.py - the defaults Opus is shown before the plan",
}

#: Capability BY DECLARATION: `finalize.py` asks `hasattr`/`getattr` and changes behaviour on the
#: answer. cfMesh must NOT declare these - it grows no prism layers, stages one geom.stl, and
#: body-fits no reference surface. Declaring one silently switches on a code path that has no
#: cfMesh meaning; the absence is the signal, so it is asserted as firmly as the presences above.
MUST_NOT_DECLARE: dict[str, str] = {
    "parse_layer_coverage":      "cfMesh grows no prism layers - there is no layer log to parse",
    "review_geometry_stls":      "cfMesh assembles exactly one geom.stl; the default is correct",
    "surface_capture_reference": "cfMesh does not body-fit a snapped wall to a reference CAD",
    "stage_declared":            "cfMesh does not open a CAD body at the declared ports before the "
                                 "builder starts (vmtk does); the builder hook is optional",
    "native_surface_suffixes":   "cfMesh reads only STL: cad/staging converts every other surface "
                                 "for it (vmtk declares .vtp, which it reads itself)",
}


@pytest.mark.parametrize("name", sorted(DECLARED_RUNTIME_SURFACE))
def test_every_declared_runtime_name_resolves_off_the_engine(name):
    resolved = getattr(get_engine("cfmesh"), name, None)
    assert resolved is not None, (
        f"get_engine('cfmesh').{name} no longer resolves. {DECLARED_RUNTIME_SURFACE[name]} reads "
        "it by name at run time, so nothing imports it statically and nothing else will fail.")


@pytest.mark.parametrize("name", sorted(MUST_NOT_DECLARE))
def test_cfmesh_declares_no_capability_it_does_not_have(name):
    assert not hasattr(get_engine("cfmesh"), name), (
        f"cfMesh now declares {name}: {MUST_NOT_DECLARE[name]}")


def _spawning_functions(module_name: str) -> list[str]:
    tree = ast.parse((CFMESH / module_name).read_text())
    out = []
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(c, ast.Call) and ast.unparse(c.func).endswith("run_guarded")
                for c in ast.walk(fn)):
            out.append(ast.unparse(fn))
    return out


def test_only_the_native_module_launches_the_cfmesh_mesher():
    MESHERS = ("cartesianMesh", "cartesian2DMesh", "createPatch")
    authoring = _spawning_functions("cfmesh_runner.py")
    assert authoring, "the authoring module spawns nothing at all - this check stopped checking"
    for fn_src in authoring:
        for binary in MESHERS:
            assert binary not in fn_src, f"cfmesh_runner still launches {binary}"
    # what it DOES still spawn is surface staging, which belongs with authoring
    assert any("surfaceFeatureEdges" in f for f in authoring), (
        "surface feature extraction left the authoring module unexpectedly")

    import meshpipeline.engines.cfmesh.native as native_mod

    native = _spawning_functions("native.py")
    assert native, "cfmesh/native.py spawns nothing - the native phase did not move"
    joined = " ".join(native)
    # the binaries are named once, as constants, and the spawning function uses those names
    assert native_mod.CARTESIAN_MESH == "cartesianMesh"
    assert native_mod.CARTESIAN_2D_MESH == "cartesian2DMesh"
    for ref in ("CARTESIAN_MESH", "CARTESIAN_2D_MESH", "createPatch"):
        assert ref in joined, f"cfmesh/native.py does not launch {ref}"


def test_dispatch_reaches_the_cfmesh_executor_through_its_owning_module():
    import meshpipeline.engines.cfmesh.native as native
    from meshpipeline.engines.dispatch import engine_runners

    runners = engine_runners()
    assert set(runners) == {"cfmesh", "snappy", "snappy_multiregion", "gmsh", "vmtk",
                            "snapgrid", "netgen", "bodyfit"}
    assert runners["cfmesh"] is native._run_cartesian_mesh_local, (
        "dispatch no longer resolves cfMesh's local executor from the module that owns it")
