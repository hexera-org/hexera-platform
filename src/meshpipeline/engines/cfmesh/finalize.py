# Responsibility: Decide whether a cfMesh run actually delivered, and record what it produced.
# Boundaries: delivery means every required member of the declared bundle is present.
from __future__ import annotations

import json
import logging
from pathlib import Path

from meshpipeline.contracts.mesh_units import COMPLETED_MESH_UNIT
from meshpipeline.engines.cfmesh.deliverable import (
    boundary_patch_names,
    delivery_problem,
)

logger = logging.getLogger(__name__)


def _stated_reference_length(ws: Path) -> float | None:
    """The reference length the user quoted the far field in, when the intake approved one."""
    from meshpipeline.engines.workspace_facts import read_far_field_request
    v = read_far_field_request(ws).get("reference_length_m")
    try:
        return float(v) if v and float(v) > 0.0 else None
    except (TypeError, ValueError):
        return None


def finalize(workspace_dir: str, intake_patches: list, engine: str, domain: str = "",
                     internal_flow: bool = False, engine_params: dict | None = None,
                     flow_topology: str = "") -> dict:
    from meshpipeline.engines.runtime import get_engine
    R = get_engine(engine)
    ws = Path(workspace_dir)
    # THE DELIVERABLE GATE. `owner` alone was the old test and it let a partial mesh through:
    # cartesianMesh writes incrementally, so a run killed by a timeout, an OOM or a cancellation
    # routinely leaves an `owner` beside nothing else. checkMesh cannot read such a case, so it
    # reports no fatal classes - and `success = not fatal` then read "no fatal classes" as a good
    # mesh, wrote the manifest and sent the case on to delivery.
    incomplete = delivery_problem(ws)
    if incomplete:
        return {"success": False, "stdout": "", "stderr": "", "output": incomplete}
    # VER-mark8..30: the asks at each mark that are met on the built mesh (better cells, a look, layers there) - before
    # the mesh is checked, so every step after reads the mesh as delivered
    from meshpipeline.engines.mark_rework import rework as _mark_rework
    _mark_rework(ws)
    # EACH STEP TIMED: the steps after the mesher are minutes a customer waits too (7.1 between the
    # mesher handing back and submit_mesh on a coronary tree, the CFD board, 21 Nov)
    import time as _time
    _t0 = _time.monotonic()
    _laps: dict = {}

    def _lap(name: str) -> None:
        _laps[name] = round(_time.monotonic() - _t0 - sum(_laps.values()), 1)
    q = R.check_mesh(ws)
    _lap("check_mesh")
    if internal_flow:
        # which under-resolved passages the flow can go round - read only when the measure put the
        # narrowest wall under the floor (engines/passage_flow.py, as in the snappy finalize)
        from meshpipeline.engines.passage_flow import passage_flow_of_polymesh
        q.update(passage_flow_of_polymesh(ws, q))
        # ...and the gap plan, for the delivery's note (as in the snappy finalize)
        from meshpipeline.engines.gap_sizing import quality_plan
        q.update(quality_plan(ws))
        _lap("passage_flow")
    # THE WALL LAYERS, counted on the mesh itself, one count for every mesher (engines/layer_walls): made where the mesh was
    # built, and here only when it is not on record or was made against another ask
    from meshpipeline.engines.layer_walls import onto as _layers_onto
    _layers_onto(q, ws, intake_patches)
    # CFDREQ-52: a wall-function ask is judged on the first cell, not the layer count
    try:
        from meshpipeline.engines.cfd_requirements import wall_function_cover
        q.update(wall_function_cover(ws, q))
    except Exception:
        logger.exception("finalize: wall-function first-cell cover failed (non-fatal)")
    # RUN-18: the plan's cell need (what the part needs, the limit it was built to, whether it was held under it)
    from meshpipeline.engines.cell_need import read_need
    _need_rec = read_need(ws)
    if _need_rec:
        q["cell_need"] = _need_rec
    _lap("layers")
    patch_entities, bbox = {}, (0.0,) * 6
    _review_tris: dict = {}   # per-patch triangles → precomputed reviewer camera views
    # The review surface the vision reviewer renders is built from the geometry THIS ENGINE
    # staged - snappy names a body triSurface, cfMesh assembles geom.stl. The engine DECLARES
    # its source STL(s) via review_geometry_stls (default: geom.stl); the shared code just
    # reads them and builds the mesh. No engine-name branches - capability by declaration.
    _stls = (R.review_geometry_stls(ws, internal_flow)
             if hasattr(R, "review_geometry_stls") else [ws / "geom.stl"])
    try:
        # a case meshed as several separate passages (cad/fluid_passages): every one is reviewed
        from meshpipeline.cad.fluid_passages import passage_surface_files
        _stls = [*_stls, *passage_surface_files(ws)]
    except ValueError:
        logger.exception("Executor: the further passages' surfaces could not be read (non-fatal)")
    _solids: dict = {}
    for _stl in _stls:
        if not Path(_stl).exists():
            continue
        try:
            for _name, _tris in R.read_stl_solids(_stl).items():
                # one patch on two passages (the wall of each) is both pieces, not the last one
                _solids.setdefault(_name, []).extend(_tris)
        except Exception:
            logger.exception("Executor: reading review geometry %s failed", _stl)
    # CFDREQ-64: a patch cut for layers on picked faces is drawn as the wall it was folded back into
    from meshpipeline.engines.cfd_layers_here import fold_review
    _solids = fold_review(ws, _solids)
    if _solids:
        _review_tris = _solids
        try:
            patch_entities, bbox = R.build_review_msh(ws, _solids)
        except Exception:
            logger.exception("Executor: review-mesh build failed (non-fatal)")
    _lap("review_mesh")
    # When an engine's review surface covers only the BODY (snappy: the far-field / symmetry
    # patches live in the blockMesh boundary, not the triSurface), declare the mesh's real
    # patches so the manifest matches the mesh AND the contract (the added ones carry no
    # review geometry). The engine declares this via review_surface_is_body_only.
    if getattr(R, "review_surface_is_body_only", False):
        for _pn in boundary_patch_names(ws):
            patch_entities.setdefault(_pn, [])
    # The faces this run made, one file for each patch (engines/boundary_files): the surface, each patch's area and the
    # wall's distance to the CAD are read off them. A mesh Opus built has no volume file: it looks at the mesh itself.
    try:
        from meshpipeline.engines.boundary_files import write_boundary
        write_boundary(ws)
    except Exception:
        logger.exception("Executor: the boundary files were not written (non-fatal)")
    # (a 2-D mesh is judged by the reviewer, on the volume file the mesh machine wrote it: engines/cfmesh/native)
    volume_path = next((str(p.relative_to(ws)) for p in sorted(ws.glob("VTK/**/internal.vtu"))), None)
    _lap("boundary_files")
    # The DELIVERABLE surface: the faces this run actually produced, converted from those files. Distinct from the
    # review mesh built earlier, which re-exports the CAD the mesher snapped TO - the right thing for the reviewer to
    # navigate by, and the wrong thing to hand a user, who asked for the surface that was generated.
    try:
        from meshpipeline.engines.surface_deliverable import build_surface_msh
        build_surface_msh(ws)
    except Exception:
        logger.exception("Executor: surface deliverable export failed (non-fatal)")
    # CFDREQ-28: THE WAKE REFINEMENT an external case authored (engines/wake_region.py), read as snappyHexMesh's is
    try:
        _w = json.loads((ws / "wake_refinement.json").read_text())
        if isinstance(_w, dict):
            q["wake_refinement"] = _w
    except (OSError, ValueError):
        pass
    # each boundary's AREA, off the same files: the shared port-area gate holds every
    # inlet/outlet to the opening the user declared (engines/region_check.py)
    try:
        from meshpipeline.engines.region_check import patch_areas_from_vtk, recorded_port_openings
        _areas = patch_areas_from_vtk(ws)
        if _areas:
            q["patch_areas_m2"] = {k: round(v, 10) for k, v in _areas.items()}
        # ...and the openings the staging measured on the geometry: the sizes the gate holds
        # them to (a typed size only where nothing was measured)
        _openings = recorded_port_openings(ws)
        if _openings:
            q["port_openings_m2"] = _openings
    except Exception:
        logger.exception("Executor: patch areas not measured (non-fatal)")
    _lap("surface_and_areas")
    body_bbox = None
    try:
        _bi = R.inspect_stl(ws)
        if "bbox_min" in _bi and "bbox_max" in _bi:
            body_bbox = (_bi["bbox_min"], _bi["bbox_max"])
    except Exception:
        logger.exception("Executor: body bbox read failed (non-fatal)")
    from meshpipeline.engines.boundary_types import roles_of
    patch_types = roles_of(ws, engine, patch_entities, intake_patches, internal=internal_flow)
    # SURFACE-CAPTURE ANCHOR - the OBJECTIVE 'surface capture' number (a vision reviewer
    # cannot read snap quality from a render; it confabulates 'good' from face counts or
    # 'staircased' from a blur). The ENGINE DECLARES which surfaces to compare - its snapped
    # wall vs its reference CAD - via an optional surface_capture_reference hook; the shared
    # metric just measures the deviation. Engines that do not body-fit a reference simply
    # don't define the hook, so there is NO engine-name list here (capability by declaration).
    _ref_fn = getattr(R, "surface_capture_reference", None)
    if callable(_ref_fn) and volume_path:
        try:
            from meshpipeline.cad.surface_checks import surface_deviation
            _pair = _ref_fn(ws, patch_types)
            if _pair:
                _sd = surface_deviation(*_pair)
                if _sd:
                    q["surface_deviation"] = _sd
        except Exception:
            logger.exception("Executor: surface-deviation metric failed (non-fatal)")
    _lap("surface_deviation")
    q["finalize_s"] = dict(_laps)
    logger.info("cfMesh finalize steps (s): %s", _laps)
    # The far-field box the builder PREPARED (recorded by prepare_surface) -
    # the domain-extent gate measures this, not the octree-padded mesh bounds.
    requested_box = None
    _gb = ws / "geom_box.json"
    if _gb.exists():
        try:
            import json as _json
            _d = _json.loads(_gb.read_text())
            requested_box = [_d["domain_min"], _d["domain_max"]]
        except Exception:
            logger.warning("Executor: could not read geom_box.json (non-fatal)")
    # mesh_mode must record the engine that ACTUALLY built this mesh: the dispute
    # flow pins the rebuild engine from it, and the quality report evaluates the
    # engine's own criteria set. (It previously defaulted to "cfmesh" for every
    # engine - a snappy mesh's dispute would have rebuilt with the wrong mesher.)
    R.write_manifest(ws, patch_types=patch_types, patch_entities=patch_entities,
                     bbox=bbox, quality=q, domain=domain or "",
                     body_bbox=body_bbox, mesh_bounds=q.get("bounds"),
                     requested_box=requested_box, volume_path=volume_path,
                     # STATED explicitly. Every engine receives prepared metre geometry and
                     # writes metres; the constant says so rather than a default assuming it.
                     mesh_units=COMPLETED_MESH_UNIT.value,
                     mesh_mode=getattr(R, "name", "") or engine or "cfmesh",
                     engine_params=engine_params or {}, flow_topology=flow_topology,
                     # the ruler the box was sized in (engines/far_field.py), so the extent
                     # check reads the margins in the unit they were asked in
                     reference_length=_stated_reference_length(ws))
    fatal = q.get("fatal", [])
    out = (f"[CFMESH] polyMesh cells={q.get('cells')} fatal={fatal} "
           f"non_ortho={q.get('max_non_ortho')} skew={q.get('max_skewness')}")
    return {"success": not fatal, "output": out, "stdout": out, "stderr": ""}
