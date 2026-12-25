# Responsibility: Run the CAD-fitted plan for an INTERNAL flow where the mesh is built (the mesh image): the surface on the fluid solid's faces, the cubes, the layers and the fill the one way the plan and Opus's fixes say, and an OpenFOAM case measured as every internal polyMesh engine's is (checkMesh, the passage measure, the layer census).
# Owns: the internal native run (LAD-cfd-25), its record and time; several separate spaces put side by side.
# Boundaries: no plan is chosen here (engines/bodyfit/internal.py, internal_plan.py); the way it is built is spot_fill.run's; gmsh runs in engines/bodyfit/internal_mesh.py, one stage per process.
# Collaborates with: engines/bodyfit/runner.py (hands an internal spec here; its OpenFOAM helpers are reused), engines/bodyfit/spot_fill.py (the steps after the wall), engines/passage.passage_of_polymesh (the resolution gate's measure), engines/layer_census.
"""LAD-cfd-25  THE INTERNAL WAY. Route iP grows the plan's layers on the wall as our own prism columns (each spot its own
            height, none on an opening's rim) and closes the fill on the cubes inside the wide passages; iA grows them
            with gmsh's own extrusion (the layer builder grown_on_wall, when asked); iB fills the bare wall when no
            layers are planned; iP1 fills with gmsh's Delaunay method (Opus's choice, fill_with).
LAD-cfd-21  EACH STEP IS BUILT ONCE. A step that makes no mesh, or that the memory guard or its progress watch stops
            (stalled or crawling, INT-tmp48: never a clock), stops the build there: the place, the reason and what is
            kept go to Opus (spot_fill._stop), and no other route is tried."""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import time
from pathlib import Path

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engines import region_size as RS
from meshpipeline.engines.bodyfit import count_again as CNT
from meshpipeline.engines.bodyfit import wall_told as WT
from meshpipeline.engines.checkmesh_validity import missed
from meshpipeline.engines.mesher_stage import note as note_stage

logger = logging.getLogger(__name__)

RULE_ROUTES = "LAD-cfd-25"
MODULE = "meshpipeline.engines.bodyfit.internal_mesh"
#: route P on an internal wall: HXT, then the same stack with gmsh's Delaunay filler when HXT gave no mesh
P_ROUTES = ("iP", "iP1")
#: the passage measure's budget (a tetrahedral wall carries many faces: Netgen's)
PASSAGE_BUDGET_S = 600.0
def _stage(ws: Path, stage: str, *, threads: int, extra: tuple[str, ...] = ()) -> tuple[int, dict]:
    """One internal native stage (runner._stage on this module's mesher): watched, never clocked (INT-tmp48)."""
    from meshpipeline.engines.bodyfit import runner as R
    # THE STEP IT STARTS WITH, for the run's live line: the wall, the layers (route iP fills after them), else the fill
    note_stage(ws, "wall" if stage == "isurface" else "layers" if stage in ("iP", "iP1") else "cells", stage)
    return R._stage(ws, stage, threads=threads, extra=extra, module=MODULE)


def _route(ws: Path, route: str, spec: dict, *, bashrc: str, threads: int, filler: str = "") -> dict:
    """One internal route (`_route_once`), with the cubes when `filler` is them; stopped by the memory guard or its
    progress watch (a stall, a crawl: INT-tmp48), its entry says so, with the watch's sentence. LAD-cfd-tmp72: a memory
    stop with a bigger machine left ends the run instead (hexcore_block.raise_if_out_of_memory)."""
    from meshpipeline.engines.bodyfit import hexcore_block as HB
    from meshpipeline.engines.bodyfit import runner as R
    t0 = time.monotonic()
    try:
        return _route_once(ws, route, spec, bashrc=bashrc, threads=threads, filler=filler)
    except subprocess.TimeoutExpired as exc:
        HB.raise_if_out_of_memory(ws, exc, f"route {route}")
        entry = R.stopped_entry(route, exc, time.monotonic() - t0)
        logger.warning("bodyfit internal: route %s %s", route, entry["why"])
        return entry


#: INT-tmp17: a space that gives no mesh is told while the others are delivered
RULE_KEEP_SOUND = "INT-tmp17"


def _route_once(ws: Path, route: str, spec: dict, *, bashrc: str, threads: int, filler: str = "") -> dict:
    from meshpipeline.engines.bodyfit import hexcore as HX
    from meshpipeline.engines.bodyfit import runner as R
    t0 = time.monotonic()
    entry: dict = {"route": route}
    mended = None
    cubes = filler == HX.CUBES and route in P_ROUTES
    rc, rec = _stage(ws, route, threads=threads, extra=("hexcore",) if cubes else ())
    entry.update({k: rec.get(k) for k in ("ok", "why", "cells", "elements3d", "volume_s", "algo3d", "notes",
                                          "layer_total_mm", "bl_scale_min",
                                          "bl_untangle_bad_left", "top_rim_loops", "port_surfaces",
                                          "join_triangles", "join_surfaces", "band_cells", "band_flat_tets")
                  if rec.get(k) is not None})
    msh = ws / f"bodyfit_{route}.msh"
    pm = ws / "constant" / "polyMesh"
    if route in P_ROUTES:
        # route iP writes its polyMesh itself (prisms + tetrahedra stitched, every patch typed)
        missing = [f for f in R._POLYMESH if not (pm / f).is_file() or (pm / f).stat().st_size == 0]
        if rc != 0 or missing:
            entry["why"] = entry.get("why") or R.ended_words(route, rc, rec.get("step") or "", [f"constant/polyMesh/{f}" for f in missing])
            entry["seconds"] = round(time.monotonic() - t0, 1)
            return entry
        if cubes:
            # INT-tmp22: the band of tetrahedra stitched to the cubes at the join (as external flow's, LAD-cfd-23)
            from meshpipeline.engines.bodyfit import hexcore_block as HB
            why, mended = HB.join_core(ws)
            if why:
                entry.update(why=f"hex core: {why}", seconds=round(time.monotonic() - t0, 1))
                return entry
    else:
        if rc != 0 or not msh.exists():
            entry["why"] = entry.get("why") or R.ended_words(route, rc, rec.get("step") or "", [msh.name])
            entry["seconds"] = round(time.monotonic() - t0, 1)
            return entry
        shutil.rmtree(pm, ignore_errors=True)
        (ws / "constant").mkdir(exist_ok=True)
        note_stage(ws, "joining", "joining the pieces")
        entry["at_step"] = "to_openfoam"
        why = R.foam_ended(ws, f"gmshToFoam {msh.name}", f"log.gmshToFoam.{route}", bashrc=bashrc)
        msh.unlink(missing_ok=True)
        if why:
            entry.update(why=why, seconds=round(time.monotonic() - t0, 1))
            return entry
        del entry["at_step"]
        R.retype_walls(pm, [spec["wall_name"]])
        R._drop_empty_default(pm)
    return R.weighed(ws, spec, entry, mended, bashrc=bashrc, t0=t0)


def run(ws: Path, spec: dict, *, bashrc: str) -> dict:
    """The internal native run (LAD-cfd-25); the same result shape as runner._run_bodyfit_local. A fluid of several
    separate spaces, each with its own inlet and outlet (the plan's "spaces", INS-53), is meshed space by space and the
    meshes put side by side in one (run_spaces)."""
    spaces = [sp for sp in spec.get("spaces") or [] if isinstance(sp, dict) and sp.get("openings")]
    if len(spaces) > 1:
        return run_spaces(ws, spec, spaces, bashrc=bashrc)
    return _run_one(ws, spec, bashrc=bashrc)


#: LAD-cfd-25, SEPARATE SPACES: each space's own case (its solid or wall, its caps, the plan's sizes), under the case
SPACES_DIR = "_spaces"


def space_spec(spec: dict, space: dict, weight: float) -> dict:
    """One space's plan: the case's, with only that space's openings, its own point inside and volume, and its share
    (`weight`, by volume) of the cell estimate."""
    names = set(space.get("openings") or [])
    sub = {k: v for k, v in spec.items() if k not in ("spaces", CNT.KEY)}      # (the count is all the spaces' together)
    sub["ports"] = [p for p in spec.get("ports") or [] if p.get("name") in names]
    if space.get("point"):
        sub["interior_point"] = [float(v) for v in space["point"]]
    if space.get("volume_m3"):
        sub["volume_m3"] = float(space["volume_m3"])
    for k in ("estimated_cells", "volume_cells"):
        if spec.get(k):
            sub[k] = max(1, int(float(spec[k]) * weight))
    return sub


def stage_space(ws: Path, sub: Path, spec: dict, space: dict, weight: float) -> dict:
    """One space's case in `sub`: its solid (bodyfit_fluid.brep) or its wrapped wall (fluid_boundary.stl), the fluid
    record with its caps alone, the plan's size file and its plan (space_spec). Returns the plan."""
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.bodyfit import spot_fill as SF
    if not (spec.get(SF.RESUME) and (sub / SF.KEPT).is_file()):      # (else its wall is kept)
        shutil.rmtree(sub, ignore_errors=True)
    sub.mkdir(parents=True, exist_ok=True)
    names = set(space.get("openings") or [])
    try:
        fl = json.loads((ws / "bodyfit_fluid.json").read_text())
    except (OSError, ValueError):
        fl = {}
    fl = {k: v for k, v in fl.items() if k != "spaces"}
    fl["caps"] = [c for c in fl.get("caps") or [] if c.get("name") in names]
    if space.get("volume_m3"):
        fl["volume_m3"] = float(space["volume_m3"])
    (sub / "bodyfit_fluid.json").write_text(json.dumps(fl, default=str))
    if space.get("brep"):
        shutil.copyfile(ws / str(space["brep"]), sub / "bodyfit_fluid.brep")
    if space.get("stl"):
        shutil.copyfile(ws / str(space["stl"]), sub / "fluid_boundary.stl")
    if spec.get("size_file") and (ws / spec["size_file"]).exists():
        shutil.copyfile(ws / spec["size_file"], sub / spec["size_file"])
    if (ws / RS.FILE).exists():
        shutil.copyfile(ws / RS.FILE, sub / RS.FILE)
    return P.write_spec(sub, space_spec(spec, space, weight))


#: a space already meshed on a build that stopped at a spot in another one
SPACE_DONE = "space_done.json"


def _space_on_hand(sub: Path, spec: dict) -> dict | None:
    from meshpipeline.engines.bodyfit import spot_fill as SF
    if not spec.get(SF.RESUME) or not (sub / "constant" / "polyMesh" / "owner").is_file():
        return None
    try:
        return json.loads((sub / SPACE_DONE).read_text())
    except (OSError, ValueError):
        return None


#: beside a build whose spaces were all meshed and that stopped after them: the fixes it was made with
SPACES_MADE = "spaces_made.json"


def _new_since_all_made(ws: Path, spec: dict) -> list[dict]:
    """The fixes Opus gave at a stop after every space was meshed; read once. []: the build it goes on from stopped before."""
    from meshpipeline.engines.bodyfit import spot_fill as SF
    try:
        had = json.loads((ws / SPACES_MADE).read_text())
    except (OSError, ValueError):
        return []
    (ws / SPACES_MADE).unlink(missing_ok=True)
    return [r for r in spec.get(SF.FIXES) or [] if r.get("id") not in had] if spec.get(SF.RESUME) else []


def _reaches(sub: Path, spec: dict, rows: list[dict]) -> bool:
    """Whether one of these fixes lies in this space, by the box round its wall (one with no place is made in all of them)."""
    import numpy as np

    from meshpipeline.engines.bodyfit import spot_fill as SF
    try:
        V = SF.wall_nodes(sub)[0]
    except (OSError, ValueError, KeyError):
        return True
    lo, hi = V.min(axis=0), V.max(axis=0)
    for r in rows:
        at = [*((p[:3], SF.reach(spec, p)) for p in r.get("places") or []), *((b[:3], b[3]) for b in r.get("balls") or []),
              *(((np.add(b[:3], b[3:6]) / 2).tolist(), np.subtract(b[3:6], b[:3]) / 2) for b in r.get("boxes") or [])]
        if r.get("faces") or not at or any(((np.asarray(c) + far >= lo) & (np.asarray(c) - far <= hi)).all() for c, far in at):
            return True
    return False


def _most_changed(rows: list[dict]) -> list[dict]:
    """One row for each layer fix, of the space it changed the most columns in: a fix is given to every space and lies in one."""
    best: dict = {}
    for r in rows:
        if r.get("id") not in best or int(r.get("columns") or 0) > int(best[r.get("id")].get("columns") or 0):
            best[r.get("id")] = r
    return list(best.values())


def run_spaces(ws: Path, spec: dict, spaces: list[dict], *, bashrc: str) -> dict:
    """LAD-cfd-25 ON SEPARATE SPACES (INS-53): each space is its own case under SPACES_DIR, run by the internal routes
    in turn (each to its end while it progresses, INT-tmp48), and the meshes are put side by side in the case's own
    mesh (mergeMeshes: a patch of one name on several spaces is one patch - the wall). A space that gives no mesh stops
    the build there, with its number, its openings and its places: its openings would come back with no faces. The
    merged mesh is measured as one (checkMesh, the passage measure, the layer census) and the spaces are recorded
    (fluid_passages.PASSAGES_FILE, its "spaces") so its checks hold each space on its own (one reference pressure each)."""
    from meshpipeline.cad.fluid_passages import PASSAGES_FILE
    from meshpipeline.engines.bodyfit import cell_join as CJ
    from meshpipeline.engines.bodyfit import runner as R
    from meshpipeline.sandbox.safe_exec import describe_native_result
    t0 = time.monotonic()
    vol = [max(float(sp.get("volume_m3") or 0.0), 0.0) for sp in spaces]
    weights = [v / sum(vol) for v in vol] if sum(vol) > 0 else [1.0 / len(spaces)] * len(spaces)
    record: dict = {"flow": "internal", "spaces": [], "routes": [],
                    "plan": {k: spec.get(k) for k in ("cells_across", "wall_m", "h_narrow_m", "h_max_m", "layers",
                                                      "first_m", "layer_growth", "estimated_cells")}}
    CNT.start(spec, record)
    timing: dict = {}
    log_lines: list[str] = [f"[bodyfit] {len(spaces)} separate spaces, each meshed on its own and put side by side"]
    subs: list[Path] = []
    failed, stop, memory = "", {}, {}
    stood: list[dict] = []
    from meshpipeline.engines.bodyfit import spot_fill as SF
    new = _new_since_all_made(ws, spec)
    for k, (sp, w) in enumerate(zip(spaces, weights, strict=True), start=1):
        sub = ws / SPACES_DIR / f"s{k}"
        if new and _reaches(sub, spec, new):
            (sub / SPACE_DONE).unlink(missing_ok=True)      # (made again on its kept wall; the others stay as they are)
        out = _space_on_hand(sub, spec)
        if out is None:
            sub_spec = stage_space(ws, sub, spec, sp, w)
            # INT-tmp48: each space's routes run to their end while they progress - no share of a clock per space
            out = _run_one(sub, sub_spec, bashrc=bashrc, finish=False)
            if (out.get("bodyfit") or {}).get("built"):
                (sub / SPACE_DONE).write_text(json.dumps({"bodyfit": out["bodyfit"]}, default=str))
        rec = out.get("bodyfit") or {}
        pick = rec.get("pick") or {}
        names = [str(n) for n in sp.get("openings") or []]
        entry = {"space": k, "openings": names, "route": pick.get("route"),
                 "why": pick.get("why"), "cells": (rec.get("built") or {}).get("cells"),
                 "seconds": (rec.get("timing") or {}).get("total_s"),
                 **({"surface": told} if (told := WT.kept(rec.get("surface"))) else {})}
        record["spaces"].append(entry)
        record["routes"] += [{**r, "space": k} for r in rec.get("routes") or [] if isinstance(r, dict)]
        record["layer_shapes"] = _most_changed([*(record.get("layer_shapes") or []), *(rec.get("layer_shapes") or [])])
        if FX.stands(rec.get("spot")):
            stood.append({**rec["spot"], "space": k, "openings": names})        # (its mesh is whole: the others are made too)
        elif rec.get("spot"):
            # (the engineer fixes this one; the spaces made before it are on hand for the build that goes on)
            record["spot"] = {**rec["spot"], "space": k, "openings": names}
            record["kept"] = rec.get("kept") or []
            failed = f"space {k} ({', '.join(names)}) stopped at the {rec['spot']['kind']}: {rec['spot']['why']}"
            break
        if int(out.get("rc") or 0) != 0 or not (sub / "constant" / "polyMesh" / "owner").exists():
            surf = rec.get("surface") or {}
            stop = {"ok": bool(surf.get("ok")), "space": k, "openings": names,
                    **({"spot": {**surf["spot"], "space": k, "openings": names}} if isinstance(surf.get("spot"), dict) else {})}
            memory = {m: out[m] for m in ("out_of_memory", "used_gib") if out.get(m)}
            failed = f"space {k} ({', '.join(names)}) gave no mesh: {surf.get('why') or pick.get('why') or 'no mesh came of it'}"
            break
        log_lines.append(f"[bodyfit] space {k} ({', '.join(names)}): route {entry['route']}, "
                         f"{entry['cells']} cells")
        subs.append(sub)
    rc = 1
    q: dict = {}
    pm = ws / "constant" / "polyMesh"
    if not failed:
        R._write_system(ws)
        shutil.rmtree(pm, ignore_errors=True)
        (ws / "constant").mkdir(exist_ok=True)
        shutil.copytree(subs[0] / "constant" / "polyMesh", pm)
        t = time.monotonic()
        for k, sub in enumerate(subs[1:], start=2):
            R._write_system(sub)
            rel = sub.relative_to(ws).as_posix()
            try:
                why = R.foam_ended(ws, f"mergeMeshes -overwrite . {rel}", f"log.mergeMeshes.s{k}", bashrc=bashrc, leaves=("owner",))
            except subprocess.TimeoutExpired as exc:
                failed = f"space {k} could not be put beside the others: {R._stopped_words(exc)}"
                break
            if why:
                failed = f"space {k} could not be put beside the others: {why}"
                break
        CJ.record_side_by_side(pm, [(sub / "constant" / "polyMesh", int(e.get("cells") or 0))
                                    for sub, e in zip(subs, record["spaces"], strict=True)])
        timing["merge_s"] = round(time.monotonic() - t, 1)
        if failed:
            SF._stop(ws, spec, record, "spaces", failed, [], log_lines)
    if not failed:
        q = R._check(ws, bashrc=bashrc)
        if q.get("fatal") or missed(q):
            SF._bad_cells(ws, spec, record, {"fatal": q.get("fatal"), "route": "spaces", "quality": q}, log_lines)
            if not FX.stands(record["spot"]):
                failed, q = f"the {len(subs)} spaces put side by side: {record['spot']['why']}", {}
            elif len(stood) == 1 and stood[0]["count"] == record["spot"]["count"]:
                record["spot"] = stood[0]               # (all of it lies in one space, whose own stop knows its layers too)
    if len(subs) == len(spaces) and record.get("spot"):
        record["spot"]["kept"] = ["wall", "the mesh of every space"]
        (ws / SPACES_MADE).write_text(json.dumps([r.get("id") for r in spec.get(SF.FIXES) or []]))
    if not failed:
        rc = 0
        t = time.monotonic()
        try:
            from meshpipeline.engines.passage import passage_of_polymesh
            q.update(passage_of_polymesh(ws, budget_s=PASSAGE_BUDGET_S))
        except Exception:  # noqa: BLE001 - evidence, not a verdict
            logger.warning("bodyfit internal: passage measure failed; omitted", exc_info=True)
        timing["passage_measure_s"] = round(time.monotonic() - t, 1)
        q.update(R._census(ws, spec))
        routes = [str(e["route"]) for e in record["spaces"]]
        route = max(dict.fromkeys(routes), key=routes.count)
        why = f"{len(routes)} separate spaces meshed one by one (routes {', '.join(routes)}) and put side by side"
        record["pick"] = {"route": route, "why": why, "rule": RULE_ROUTES, "space_routes": routes}
        q["bodyfit"] = {"route": route, "why": why, "flow": "internal", "spaces": record["spaces"]}
        (ws / R.QUALITY_FILE).write_text(json.dumps(q, default=str))
        # the case's passages record (cad/fluid_passages): no further surfaces ("runs"), its spaces side by side
        (ws / PASSAGES_FILE).write_text(json.dumps({"runs": [], "spaces": len(routes), "by": "bodyfit",
                                                    "openings": [e["openings"] for e in record["spaces"]]}))
        record["built"] = {"route": route, "cells": q.get("cells")}
        for sub in subs if not record.get("spot") else ():      # (a build that goes on from the stop puts them side by side again)
            shutil.rmtree(sub / "constant", ignore_errors=True)
    else:
        log_lines.append(f"[bodyfit] {failed}")
        if not record.get("spot"):
            record["surface"], record["pick"] = {"ok": False, **stop, "why": failed}, {"route": None, "why": failed}
        else:
            record["no_mesh_why"] = failed
    timing["total_s"] = round(time.monotonic() - t0, 1)
    record["timing"] = timing
    (ws / R.REPORT_FILE).write_text(json.dumps(record, indent=1, default=str))
    (ws / R.TIMING_FILE).write_text(json.dumps(timing))
    out = {**describe_native_result(returncode=rc, args=[MODULE], stage="bodyfit", output="\n".join(log_lines)), **memory}
    if q:
        out["quality"] = q
    out["timing"] = timing
    out["bodyfit"] = record
    return out


def cubes_inside(ws: Path, spec: dict, record: dict, *, threads: int) -> None:
    """INT-tmp22, ONCE PER RUN: the fluid's closed wall written for the core (internal_mesh.core_surface), then the hex
    core built inside it (hexcore_block.prepare, internal) - sets spec[HX.SPEC_KEY] when it is built, so route iP / iP1 fill with it (_route). record["hexcore"] says what happened."""
    from meshpipeline.engines.bodyfit import hexcore as HX
    from meshpipeline.engines.bodyfit import hexcore_block as HB
    from meshpipeline.engines.bodyfit import runner as R
    use, words = HX.choose_inside(spec, None)
    if not use:
        record["hexcore"] = {"ok": False, "why": HX.WHY_RULE, "words": words, "inside": True}
        return
    stop = {"ok": False, "inside": True, "words": "the cube fill could not be built for this part"}
    try:
        rc, rec = _stage(ws, "icore", threads=threads)
    except subprocess.TimeoutExpired as exc:
        record["hexcore"] = {**stop, "why": "the closed wall for the cubes " + R._stopped_words(exc)}
        return
    if rc != 0:
        record["hexcore"] = {**stop, "why": rec.get("why") or f"the closed wall for the cubes stopped (exit {rc})"}
        return
    HB.prepare(ws, spec, record, stage=R._stage, threads=threads, internal=True)


def cube_share(ws: Path, q: dict, record: dict, entry: dict | None) -> dict:
    """INT-tmp22 + 23, THE RESULT SAYS HOW MUCH IS CUBES: with the cubes planned (record["hexcore"]), the delivered
    mesh's census by kind - by count (checkMesh) and by volume - the cube share both ways (the join's cubes keep their
    shape as seven-face cells, counted as polyhedra: their number is said beside), and the fill's sentence
    (record["filler"], said with the result; q["bodyfit"]["filler"]). {} when no cubes were planned."""
    from meshpipeline.engines import cell_census as CC
    from meshpipeline.engines.bodyfit import hexcore as HX
    from meshpipeline.engines.bodyfit import hexcore_block as HB
    core = record.get("hexcore")
    if not core:
        # c07 (10 Dec): no cubes planned inside - the census still goes with the result, so the engine line names what
        # was built ("wall-layer prisms and tetrahedra (no cube core in this mesh)"), never "Hex core (... cube core)"
        try:
            cen = CC.census(q)
        except Exception:  # noqa: BLE001 - no census: the result's line falls back to the plan's words
            cen = {}
        return {"cell_census": cen, "cell_census_layered": True} if cen else {}
    out: dict = {"cell_census": CC.census(q), "cell_census_layered": True}
    try:
        from meshpipeline.engines.cfd_cell_measures import kind_volume_shares
        vol = kind_volume_shares(ws)
    except Exception:  # noqa: BLE001 - a share not measured is left out, never a lost mesh
        logger.warning("bodyfit internal: cell kinds by volume not measured", exc_info=True)
        vol = {}
    filler = (entry or {}).get("filler")
    c = out["cell_census"]
    jc = int(core.get("join_cubes") or 0) if filler == HX.CUBES else 0
    cells = sum(int((c.get(k) or {}).get("count") or 0) for k in CC.KINDS)
    poly = int((c.get("polyhedra") or {}).get("count") or 0)
    # the join's cubes are polyhedra to checkMesh: their share of the polyhedra's volume is taken as their share of
    # the polyhedra's count (the stitch's other polyhedra are few)
    vol_join = float(vol.get("polyhedra") or 0.0) * min(1.0, jc / poly) if vol and poly else 0.0
    if vol:
        # one figure wherever the share is said: the join's cubes are cubes with one face split
        out["cell_census_volume_pct"] = {**vol, "hexahedra": round(float(vol.get("hexahedra") or 0.0) + vol_join, 1),
                                         "polyhedra": round(float(vol.get("polyhedra") or 0.0) - vol_join, 1)} if jc else vol
    hexa = int((c.get("hexahedra") or {}).get("count") or 0)
    out["cube_share"] = {"count_pct": round(100.0 * (hexa + jc) / cells, 1) if cells else 0.0,
                         "volume_pct": round(float(vol.get("hexahedra") or 0.0) + vol_join, 1) if vol else None,
                         "hexahedra_pct": CC.pct(c, "hexahedra"), "join_cubes": jc,
                         "filler": filler or HX.TETS, "rule": HX.RULE_ROOM}
    if core.get("ok") and entry is not None and not filler:
        # the delivered mesh came from a route that builds no cubes (iA, iB): said so, never shown as the cube fill
        entry = {**entry, "filler": HX.TETS, "filler_why": HX.WHY_STOP,
                 "filler_words": "the mesh delivered came from a route that builds no cubes"}
    if filler == HX.CUBES:
        entry = {**(entry or {}), "cube_count_pct": out["cube_share"]["count_pct"],
                 "cube_volume_pct": out["cube_share"]["volume_pct"]}
    record["filler"] = HB.filler_record(record, entry)
    if isinstance(q.get("bodyfit"), dict):
        q["bodyfit"]["filler"] = record["filler"]
    return out


def _run_one(ws: Path, spec: dict, *, bashrc: str, finish: bool = True) -> dict:
    """One fluid's internal way (LAD-cfd-25). `finish` False (a space of several): the mesh and its checks only - the
    passage measure, the census and the export are made once, on the merged mesh. Each step runs to its end while it
    progresses (INT-tmp48); the step that fails stops the build there, with its place."""
    from meshpipeline.engines.bodyfit import hexcore as HX
    from meshpipeline.engines.bodyfit import runner as R
    from meshpipeline.sandbox.safe_exec import describe_native_result
    t0 = time.monotonic()
    from meshpipeline.engines import determinism as det
    threads = det.job_cpus()
    R._write_system(ws)
    record: dict = {"flow": "internal", "plan": {k: spec.get(k) for k in (
        "cells_across", "wall_m", "h_narrow_m", "h_max_m", "layers", "first_m", "layer_growth", "estimated_cells")},
        "routes": []}
    CNT.start(spec, record)
    timing: dict = {}
    log_lines: list[str] = []
    from meshpipeline.engines.bodyfit import spot_fill as SF
    on_hand = SF.kept_wall(ws, spec)
    if on_hand is None:
        (ws / SF.KEPT).unlink(missing_ok=True)      # (an earlier build's: never taken for this one's)
    try:
        rc_s, surf = (0, on_hand) if on_hand is not None else _stage(ws, "isurface", threads=threads)
    except subprocess.TimeoutExpired as exc:
        rc_s, surf = 1, {"ok": False, "why": "the fluid surface " + R._stopped_words(exc),
                         **{k: v for k, v in R.stopped_entry("isurface", exc, 0.0).items()
                            if k in ("stopped", "used_gib", "watch", "words")}}
    record["surface"] = surf
    timing["surface_s"] = surf.get("seconds")
    if rc_s == 0 and on_hand is None and (again := R.same_mesh(ws, spec, record, surf)):
        return again
    built = None
    spot_built: dict | None = None
    if rc_s == 0:
        # (kept from here on: the build after a stop, or on a bigger machine, goes on from this wall)
        if on_hand is None:
            (ws / SF.KEPT).write_text(json.dumps({"surface": surf}, default=float))
        # the plan's one way, once, and a stop with its place where a step fails (spot_fill)
        spot_built = SF.run(ws, spec, record, route_fn=_route, bashrc=bashrc, threads=threads, log_lines=log_lines,
                            prepare=lambda: cubes_inside(ws, spec, record, threads=threads))
        if spot_built is not None:
            built = {"route": spot_built["route"], "why": "the way the plan asked, built once"}
            record["pick"] = {**built, "rule": RULE_ROUTES}
            if not record.get("spot"):          # (a build with a stop keeps its cubes: the next one goes on from them)
                shutil.rmtree(ws / HX.CORE_DIR, ignore_errors=True)
                (ws / HX.JOIN_FILE).unlink(missing_ok=True)
    else:
        log_lines.append(f"[bodyfit] fluid surface: {surf.get('why') or 'failed'}")
    q: dict = {}
    rc = 1
    if built is None:
        # LAD-cfd-tmp70: no run ends without a reason
        record["no_mesh_why"] = (record.get("spot") or {}).get("why") or surf.get("why") or "no mesh was made"
    skew_words = R._skew_words([(spot_built or {}).get("skew_mend")]) if built is not None else ""
    if skew_words:
        record["pick"]["skew_words"] = skew_words
    if built is not None and not finish:
        rc = 0
        record["built"] = {"route": built["route"], "cells": ((spot_built or {}).get("quality") or {}).get("cells")}
    elif built is not None:
        rc = 0
        q = dict((spot_built or {}).get("quality") or {})
        t = time.monotonic()
        try:
            from meshpipeline.engines.passage import passage_of_polymesh
            q.update(passage_of_polymesh(ws, budget_s=PASSAGE_BUDGET_S))
        except Exception:  # noqa: BLE001 - evidence, not a verdict
            logger.warning("bodyfit internal: passage measure failed; omitted", exc_info=True)
        timing["passage_measure_s"] = round(time.monotonic() - t, 1)
        t = time.monotonic()
        q.update(R._census(ws, spec))
        timing["layer_census_s"] = round(time.monotonic() - t, 1)
        q["bodyfit"] = {"route": built["route"], "why": built["why"], "routes": record["routes"], "flow": "internal"}
        # INT-tmp22 + 23: with the cubes planned, the census by count and by volume, the cube share and the fill's words
        q.update(cube_share(ws, q, record, spot_built))
        (ws / R.QUALITY_FILE).write_text(json.dumps(q, default=str))
        record["built"] = {"route": built["route"], "cells": q.get("cells")}
    timing["total_s"] = round(time.monotonic() - t0, 1)
    record["timing"] = timing
    (ws / R.REPORT_FILE).write_text(json.dumps(record, indent=1, default=str))
    (ws / R.TIMING_FILE).write_text(json.dumps(timing))
    tail = ""
    if (ws / R.LOG_FILE).exists():
        tail = "\n".join((ws / R.LOG_FILE).read_text(errors="replace").splitlines()[-40:])
    out = describe_native_result(returncode=rc, args=[MODULE], stage="bodyfit",
                                 output="\n".join([*log_lines, tail]).strip())
    if q:
        out["quality"] = q
    mem = [r for r in [surf, *record["routes"]] if r.get("stopped") == "memory"]
    if built is None and mem:
        # nothing built and a step was stopped for memory: said, so the same case may run one machine up (RUN-3)
        out["out_of_memory"] = True
        out["used_gib"] = max(float(r.get("used_gib") or 0.0) for r in mem)
    out["timing"] = timing
    out["bodyfit"] = record
    return out


__all__ = ["RULE_ROUTES", "SPACES_DIR", "run", "run_spaces", "space_spec", "stage_space"]
