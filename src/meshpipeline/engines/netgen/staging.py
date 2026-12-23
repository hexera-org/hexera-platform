# Responsibility: Stage an internal-flow upload for Netgen: the closed fluid boundary with every patch under its declared name, the openings recorded for the port gate, and the measured passage field the plan sizes from.
# Boundaries: worker-side geometry; the staging itself is the shared one every internal engine reads (cad/internal_surface.stage_internal) - nothing here re-derives a port or a wall.
# Collaborates with: agents/builder/attempt._stage_declared (calls stage_declared), engines/netgen/plan.py, engines/region_check.record_port_openings.
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

#: the staged boundary Netgen meshes: one named ASCII solid per patch, metres
FLUID_BOUNDARY = "fluid_boundary.stl"
#: the staging record (openings, interior point, the patch files) beside it
STAGING_FACT = "netgen_staging.json"
STAGED_DIR = "_internal_stls"


def stage_declared(workspace, *, geometry_path, prepared, intake_patches: list,
                   input_kind: str = "") -> dict | None:
    """Stage the fluid boundary for any source - a CAD solid on its B-rep (a fluid domain, or a
    part whose cavity is the fluid), any triangle upload as the staged metre surface - through the
    one internal-flow staging, and record it. None when nothing is declared to open."""
    from meshpipeline.cad.internal_surface import stage_internal
    from meshpipeline.engines.port_binding import declaration_targets
    from meshpipeline.engines.region_check import record_port_openings
    ws = Path(workspace)
    ports = [p for p in (intake_patches or []) if isinstance(p, dict)
             and str(p.get("type") or "").strip() in ("inlet", "outlet")]
    if not ports:
        return None
    from meshpipeline.cad.internal_surface import is_cad, stage_wall_around_fluid
    fluid_solid = str(input_kind or "").strip() == "fluid-domain"
    t = None
    if fluid_solid or not is_cad(geometry_path):
        # a CAD solid that IS the fluid, on its B-rep; any triangle upload, on the staged surface
        t = stage_internal(geometry_path, ws, prepared=prepared, intake_patches=intake_patches or [],
                           input_kind=input_kind, out_name=STAGED_DIR,
                           declared_ports=declaration_targets(intake_patches or []))
    if t is None or not t.get("wall_bounds_fluid", True):
        # A CAD PART AROUND THE FLUID (a pipe, a housing): its B-rep tessellation is the METAL skin -
        # bore, outer skin and ring end faces - and Netgen fills whatever a closed surface bounds, so
        # it would mesh the metal. This staging takes the fluid side of the wall, closed at the confirmed
        # openings (as engines/gmsh/gmsh_runner.stage_declared does).
        t = stage_wall_around_fluid(geometry_path, ws, prepared=prepared, intake_patches=intake_patches,
                                    input_kind=input_kind, out_name=STAGED_DIR)
    # THE USER'S NAMES, as every carving engine binds them (engines/port_binding.bind_intake): the
    # B-rep path stages engine-canonical keys (inlet, outlet_1, ...), the surface path the declared
    # ones - one binding re-keys both, and folds a blind opening into the wall
    bore = str(input_kind or "").strip() != "fluid-domain"
    from meshpipeline.cad.alpha_wrap.inside_stage import bind
    t, wall_name, note = bind(t, intake_patches or [], bore=bore)
    t, told = fed_passages(ws, t, wall_name, intake_patches or [])
    write_fluid_boundary(ws / FLUID_BOUNDARY, t, wall_name)
    record_port_openings(ws, t["openings"], bore=bore, intake_patches=intake_patches or [])
    keep = {k: t.get(k) for k in ("openings", "interior_point", "bbox_min", "bbox_max",
                                  "wall_bounds_fluid", "sealed", "source")}
    keep["wall_name"] = wall_name
    keep["binding_note"] = note
    keep["stls"] = {("wall" if k == wall_name else k): _relative(Path(v), ws)
                    for k, v in (t.get("stls") or {}).items()}
    keep["patches"] = (t.get("facts") or {}).get("patches")
    keep["told"] = told
    (ws / STAGING_FACT).write_text(json.dumps(keep, indent=1, default=str))
    return {"ports": list(t.get("openings") or {}), **keep}


#: the staged boundary with only the passages a flow can pass, one STL per patch: inside the staged folder, so
#: whatever carries that folder to a build carries it (engines/cad_fidelity holds the mesh to it too)
FED_DIR = f"{STAGED_DIR}/fed"
#: the wall of one build with its crevices shut (close_crevices)
SHUT_DIR = f"{STAGED_DIR}/shut"


def fed_passages(ws: Path, t: dict, wall_name: str, patches: list) -> tuple[dict, list[str]]:
    """(the staging record with only the passages a flow can pass, what to tell the user). NETGEN FILLS WHATEVER A
    CLOSED SURFACE BOUNDS, WITH NO SEED TO SAY WHICH (mesh hunt, 22 Dec): on a pneumatic shaper it filled three closed
    pieces no opening touches beside the passage, 175,000 cells no flow reaches; on a duct whose two openings were marked
    on a seal groove and on a flange hole it filled the two pieces, joined to nothing, and called it the passage. The
    pieces are read as every other mesher here reads them (cad/fluid_passages). Raises with the user's words when an
    opening opens into nothing, or when no piece holds an inlet and an outlet."""
    from meshpipeline.cad.fluid_passages import passage_surfaces, plan_staged, write_passage
    from meshpipeline.cad.internal_surface import InternalSurfaceError
    from meshpipeline.engines.spaces_apart import unfed_spaces

    folded = [str(p) for p in (t.get("folded_stls") or {}).values()]
    srcs = {k: [str(v), *folded] if k == wall_name and folded else str(v) for k, v in (t.get("stls") or {}).items()}
    if wall_name not in srcs:
        return t, []
    plan = plan_staged(ws, srcs, wall_name, patches)
    if plan is None or not plan.reading.read or not plan.meshed:
        return t, []
    if why := plan.refusal():
        raise InternalSurfaceError(why)
    roles = {str(p.get("name")): str(p.get("type") or "") for p in patches if isinstance(p, dict)}
    unfed = unfed_spaces({"spaces": [{"openings": list(p.ports), "volume_m3": float(p.volume)} for p in plan.meshed]},
                         {"roles": roles})
    if unfed is not None:
        raise InternalSurfaceError(str(unfed["problem"]["words"]))
    if not plan.left_out and not plan.no_inlet:
        return t, plan.notes()
    joined: dict[str, list] = {}
    for g in passage_surfaces(plan):
        for name, tris in g.items():
            joined.setdefault(name, []).extend(tris)
    kept = {n for p in plan.meshed for n in p.ports}
    return {**t, "stls": write_passage(joined, ws / FED_DIR), "folded_stls": {},
            "openings": {k: v for k, v in (t.get("openings") or {}).items() if k in kept},
            "bbox_min": [min(p.bbox[0][i] for p in plan.meshed) for i in range(3)],
            "bbox_max": [max(p.bbox[1][i] for p in plan.meshed) for i in range(3)]}, plan.notes()


def close_crevices(ws: Path, width_m: float = 0.0) -> str:
    """THE SLITS OF ONE BUILD'S FLUID SHUT where they open into the passage (cad/crevices), the rest of its wall as it is: what
    was shut, in words. Only when Opus asks for it: a slit is the user's shape, and a cut wall is not. `width_m`: what a
    crevice is under; 0 takes the fiftieth of the narrowest opening. Raises with why when nothing was."""
    import importlib.util

    from meshpipeline.cad import crevices
    from meshpipeline.cad.fluid_passages import write_passage
    from meshpipeline.engines.netgen.netgen_mesh import welded
    if importlib.util.find_spec("manifold3d") is None:
        raise RuntimeError("no crevice was shut: the program that cuts them (manifold3d) is not on this machine")
    rec = read_staging(ws)
    wall = str(rec.get("wall_name") or "wall")
    widths = [w for o in (rec.get("openings") or {}).values() if isinstance(o, dict)
              and (w := 2.0 * float(np.sqrt(float(o.get("flow_area") or o.get("area") or 0.0) / np.pi))) > 0.0]
    solids = staged_triangles(ws)[0]
    if not widths or wall not in solids:
        raise RuntimeError("no crevice was shut: the fluid has no wall and openings to measure them by")
    under = max(min(widths) * crevices.CREVICE_SHARE, float(width_m))
    got = crevices.shut(solids, wall, min(widths), width=float(width_m))
    if got is None:
        raise RuntimeError(f"no crevice was shut: none under {under * 1e3:.3g} mm wide can be without closing part of the "
                           "passage itself. A larger width_mm takes in wider ones")
    names = list(got["solids"])
    # (a film the cut left thinner than Netgen's weld would open the skin there: 24 edges on a pneumatic shaper, 22 Dec)
    was, now = (welded(np.concatenate([s[k] for k in names]), np.concatenate([np.full(len(s[k]), i) for i, k in enumerate(names)])
                       )[2]["edges_not_of_two"] for s in (solids, got["solids"]))
    if now > was:
        raise RuntimeError(f"no crevice was shut: with the {got['count']} found shut, {now} edges of the wall would not join "
                           f"two triangles ({was} now)")
    stls = write_passage(got["solids"], ws / SHUT_DIR)
    write_fluid_boundary(ws / FLUID_BOUNDARY, {"stls": dict(stls)}, wall)
    rec["stls"] = {("wall" if k == wall else k): _relative(Path(v), ws) for k, v in stls.items()}
    (ws / STAGING_FACT).write_text(json.dumps(rec, indent=1, default=str))
    n, at = got["count"], ", ".join(f"{1e3 * float(x):.4g}" for x in got["at"])
    return (f"{n} crevice{'s' if n != 1 else ''} at most {got['width'] * 1e3:.2g} mm wide shut where "
            f"{'they open' if n != 1 else 'it opens'} into the passage, {'the largest ' if n != 1 else ''}near ({at}) mm: "
            f"{100.0 * got['volume_share']:.2g}% of the fluid; the rest of the wall is as it was")


def _relative(p: Path, ws: Path) -> str:
    """A staged file inside the workspace by its workspace-relative path (an attempt's workspace is
    carried forward to the next one), anything else as it is."""
    try:
        return p.resolve().relative_to(ws.resolve()).as_posix()
    except ValueError:
        return str(p)


def write_fluid_boundary(path: Path, t: dict, wall_name: str) -> dict[str, int]:
    """ONE ASCII STL, every patch a named solid: the wall (with any opening folded into it) under
    the declared wall name, then each bound opening under its declared name. Returns the triangle
    count per patch."""
    from meshpipeline.cad.stl_io import _write_solid, read_stl_triangles
    stls = dict(t.get("stls") or {})
    wall = list(read_stl_triangles(Path(stls.pop(wall_name))))
    for p in (t.get("folded_stls") or {}).values():
        wall += list(read_stl_triangles(Path(p)))
    counts = {wall_name: len(wall)}
    with open(path, "w", encoding="utf-8") as fh:
        _write_solid(fh, wall_name, wall)
        for name in sorted(stls):
            tris = list(read_stl_triangles(Path(stls[name])))
            if not tris:
                continue
            _write_solid(fh, name, tris)
            counts[name] = len(tris)
    return counts


def read_staging(workspace) -> dict:
    p = Path(workspace) / STAGING_FACT
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def staged_patch_files(workspace, record: dict) -> dict:
    """patch name -> its staged STL (absolute), the wall under "wall"."""
    ws = Path(workspace)
    out = {}
    for k, v in (record.get("stls") or {}).items():
        p = Path(v)
        out[k] = p if p.is_absolute() else ws / p
    return out


def staged_triangles(workspace) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """The staged boundary by patch, and all its triangles."""
    from meshpipeline.cad.stl_io import read_stl_solids
    solids = read_stl_solids(Path(workspace) / FLUID_BOUNDARY)
    arrs = {k: np.asarray(v, float).reshape(-1, 3, 3) for k, v in solids.items() if len(v)}
    allt = np.concatenate(list(arrs.values())) if arrs else np.zeros((0, 3, 3))
    return arrs, allt
