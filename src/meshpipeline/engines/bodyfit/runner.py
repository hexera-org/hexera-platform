# Responsibility: Run a body-fitted plan where the mesh is built (the mesh image): the closed-solid test and wall surface (or the wrap), the cubes, the layers and the fill the one way the plan asks, a stop where a step fails, and an OpenFOAM case measured the way every polyMesh engine is measured; and give the pipeline the engine's runtime names.
# Owns: the native run (bodyfit_mesh.py stages, gmshToFoam, the wall retype, checkMesh, the layer census, the volume export), its time and its record.
# Boundaries: no plan is chosen here (engines/bodyfit/plan.py); the OpenFOAM-family finalize, quality reading and solvability are this bundle's engine-local copies of cfMesh's.
# Collaborates with: engines/dispatch.py (_run_bodyfit_local), engines/bodyfit/adapter.py (forwards here), engines/bodyfit/finalize.py (calls back by name: check_mesh, write_manifest, read_stl_solids, inspect_stl, build_review_msh, review_geometry_stls).
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from meshpipeline.cad.cad_tessellate import tessellate_to_stl as _cad_tessellate_to_stl

# THE ENGINE'S DECLARED NAMESPACE (as in engines/cfmesh/cfmesh_runner.py): the finalize resolves these by name
# off the engine it is handed, so each import below is used at run time.
from meshpipeline.cad.stl_io import inspect_stl, read_stl_solids  # noqa: F401
from meshpipeline.engines.bodyfit import count_again as CNT
from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import hexcore_block as HB
from meshpipeline.engines.bodyfit import plan as P
from meshpipeline.engines.bodyfit import spot_fill as SF
from meshpipeline.engines.bodyfit.finalize import finalize  # noqa: F401  (engine-adapter seam)
from meshpipeline.engines.bodyfit.foam_exec import (  # noqa: F401
    _DEFAULT_BASHRC,
    _foam_env,
    check_mesh,
)
from meshpipeline.engines.bodyfit.solvability import check_solvability  # noqa: F401  (engine-adapter seam)
from meshpipeline.engines.bodyfit.staging import stage_cad, stage_part
from meshpipeline.engines.cfd_cell_measures import read_once
from meshpipeline.engines.manifest import write_manifest  # noqa: F401
from meshpipeline.engines.mesher_stage import note as note_stage
from meshpipeline.engines.signs_of_life import FILE as LIFE
from meshpipeline.engines.signs_of_life import note_silence
from meshpipeline.render.review_artifacts import build_review_msh  # noqa: F401
from meshpipeline.sandbox.safe_exec import scrubbed_subprocess_env

logger = logging.getLogger(__name__)

name = "bodyfit"

REVIEW_STL = "bodyfit_review.stl"
REPORT_FILE = "bodyfit_report.json"
QUALITY_FILE = "mesh_quality.json"
TIMING_FILE = "mesh_timing.json"
LOG_FILE = "log.bodyfit"
MODULE = "meshpipeline.engines.bodyfit.bodyfit_mesh"
NOT_CLOSED_RC = 3
#: the cell kinds checkMesh counts, carried on every route's record (LAD-cfd-24's rows)
CELL_TYPES = ("hexahedra", "prisms", "pyramids", "tetrahedra", "polyhedra")
#: WALL-tmp1, THE WALL STAGE ON THE CAD NEVER ENDS THE RUN BY RAISING: stopped by its progress watch (stalled or crawling -
#: INT-tmp48: no share of the run's time; or the memory guard), or stopped on the file as drawn (the kernel or the mesher
#: raised, the step died on a signal), it hands back an exit and a record that say so. Made once, as asked
#: the surface stage's exit when its watch (or a guard) stopped it: no such exit comes from the stage
WALL_STOPPED_RC = 124
#: INT-tmp48: THE KIND OF EACH NATIVE STAGE for the progress watch (engines/progress_watch.STAGE_KINDS, whose windows
#: were measured on these stages' healthy logs): the wall, the layer routes' plan-and-fill, the plain fills, the layers
STAGE_KIND = {"surface": "cad_surface", "isurface": "cad_surface", "icore": "cad_surface", "wrap": "wrap",
              "P": "plan", "P1": "plan", "iP": "plan", "iP1": "plan", "A": "fill", "A2": "fill", "iA": "fill",
              "iB": "layers", "T": "fill", "T1": "fill"}
#: INT-tmp48 / WATCH-1: THE STAGES WHOSE PROGRAM IS WATCHED INSIDE THEM - the wrap stage runs the wrap program under its
#: own watch (cad/alpha_wrap/wrap.run_alphawrap, kind "wrap": a stuck size takes the next planned coarser one, said).
#: ONE WATCH DECIDES: this stage's outer watch counts the program's own log and skin files (the stage's work dir) as
#: tokens, reads no idle CPU, and its window is the longest measured one (progress_watch.LONGEST_WINDOW_S) - so it never
#: stops the stage before the inner watch has stopped the program; it stops only a stage silent past that window
INNER_WATCHED = {"wrap": "_wrap"}
#: INT-tmp48: the OpenFOAM tools by what they do (a tool with no measured healthy log gets the longest window,
#: progress_watch "mesher"), and the step in plain words for the user's sentence
FOAM_KIND = {"snappyHexMesh": ("cubes", "cutting of the cubes")}
FOAM_PLAIN = {"gmshToFoam": "conversion of the mesh", "mergeMeshes": "joining of the meshes",
              "checkMesh": "mesh check"}
_POLYMESH = ("points", "faces", "owner", "neighbour", "boundary")


def _fix_window(ws: Path) -> float | None:
    """The stall window of a wall step that only meshes some faces of a kept wall again: silent for as long as the whole
    wall took (never under the shortest window), it is stuck on one. None = the step's own window."""
    from meshpipeline.engines import progress_watch as PW
    from meshpipeline.engines.bodyfit import wall_spot as WSP
    try:
        spec = P.read_spec(ws)
    except (OSError, ValueError):
        return None
    whole = float(spec.get(WSP.WHOLE_S) or 0.0)
    if not (spec.get(WSP.RESUMED) and whole > 0):
        return None
    return min(max(PW.FLOOR_S, whole), PW.STAGE_KINDS[STAGE_KIND["surface"]].window_s)


def _surface_step(ws: Path, *, threads: int) -> tuple[int, dict]:
    """WALL-tmp1: the CAD wall stage, once: (exit, record) - WALL_STOPPED_RC with record["stopped"] when its progress
    watch or the memory guard stopped it (INT-tmp48: no clock does), the signal in the record when it died on one."""
    t = time.monotonic()
    # a step that dies writes no record: the one before it is never read as its own
    (Path(ws) / "bodyfit_surface.json").unlink(missing_ok=True)
    try:
        rc, rec = _stage(ws, "surface", threads=threads, window_s=_fix_window(ws))
    except subprocess.TimeoutExpired as exc:
        HB.raise_if_out_of_memory(ws, exc, "the wall")
        return WALL_STOPPED_RC, {"stage": "surface", "ok": False, "why": _stopped_words(exc),
                                 **{k: v for k, v in stopped_entry("surface", exc, 0.0).items()
                                    if k in ("stopped", "used_gib", "watch", "words")},
                                 "seconds": round(time.monotonic() - t, 1)}
    if rc < 0:
        said = str(rec.get("why") or "").partition(WROTE)
        rec = {**rec, "why": f"the wall step stopped on the file as drawn (signal {-rc})" + said[1] + said[2], "signal": -rc}
    return rc, rec


_HDR = "FoamFile\n{{\n    version 2.0; format ascii; class dictionary; object {obj};\n}}\n"


def tessellate_to_stl(geom_path, out_stl, *, context=None, prepared=None,
                      stage_timeout_s: float | None = None):
    """The engine seam's tessellation: stage_part, and the shared OCC tessellation in metres beside it."""
    out_stl = Path(out_stl)
    stage_cad(geom_path, out_stl.parent, prepared)
    return _cad_tessellate_to_stl(Path(geom_path), out_stl, prepared=prepared)


def review_geometry_stls(workspace, internal_flow: bool = False) -> list:
    """The surface the reviewer navigates by: the body under its wall name and the far-field box (written with
    the plan), else the staged surface."""
    ws = Path(workspace)
    if internal_flow and (ws / "fluid_boundary.stl").exists():
        # INTERNAL (bodyfit-internal): the staged fluid boundary, every patch a solid (as Netgen's)
        return [ws / "fluid_boundary.stl"]
    return [ws / REVIEW_STL] if (ws / REVIEW_STL).exists() else [ws / "input.stl"]


def run_cartesian_mesh(workspace, *, timeout: int, context=None) -> dict:
    """The uniform run seam: to the mesh executor (the mesh image runs _run_bodyfit_local)."""
    from meshpipeline.contracts.mesh_execution import run_mesh
    return run_mesh(workspace, engine="bodyfit", timeout=timeout)


def retype_walls(polymesh: Path, walls: list[str]) -> list[str]:
    """gmshToFoam writes every patch as `type patch`; the wall becomes `type wall`."""
    b = polymesh / "boundary"
    text = b.read_text()
    changed: list[str] = []
    for w in walls:
        pat = re.compile(r"(^\s*" + re.escape(w) + r"\s*\n\s*\{[^}]*?)\btype\s+\w+\s*;", re.M)
        new, n = pat.subn(r"\1type            wall;", text)
        if n:
            text, changed = new, [*changed, w]
    text = re.sub(r"^\s*physicalType\s+\w+\s*;\s*\n", "", text, flags=re.M)
    b.write_text(text)
    return changed


def _drop_empty_default(polymesh: Path) -> None:
    b = polymesh / "boundary"
    text = b.read_text()
    m = re.search(r"^\s*defaultFaces\s*\n\s*\{([^}]*)\}\s*\n", text, re.M)
    if not m or not re.search(r"nFaces\s+0\s*;", m.group(1)):
        return
    text = text[:m.start()] + text[m.end():]
    count = re.search(r"^(\d+)\s*\n\(", text, re.M)
    if count:
        text = text[:count.start(1)] + str(int(count.group(1)) - 1) + text[count.end(1):]
    b.write_text(text)


from meshpipeline.engines.bodyfit.deliverable import no_mesh_why  # noqa: E402,F401


def foam_kind(cmd: str) -> tuple[str, str]:
    """INT-tmp48: an OpenFOAM command's stage kind and plain words (FOAM_KIND, FOAM_PLAIN; "mesher" - the longest
    measured window - for a tool with no measured healthy log)."""
    words = cmd.split()
    tool = next((w for w in words if w in FOAM_KIND or w in FOAM_PLAIN), words[0] if words else "")
    kind, plain = FOAM_KIND.get(tool, ("mesher", FOAM_PLAIN.get(tool, "meshing step")))
    return kind, plain


def _foam(ws: Path, cmd: str, log: str, *, bashrc: str, kind: str = "", plain: str = "",
          timeout: float | None = None) -> int:
    """One OpenFOAM command in `ws`, its output in `log`. INT-tmp48: it runs to its end while its log moves (a new
    line, an iteration) and is stopped only on a stall or a crawl (watched_step.StepStopped) or by the memory guard -
    never at a time of ours (LAD-cfd-tmp69 too: `timeout`, a caller's old limit, is never read)."""
    from meshpipeline.engines.cfd_cell_measures import let_go
    from meshpipeline.engines.watched_step import run_step
    let_go()
    k, p = foam_kind(cmd)
    proc = run_step(["bash", "-lc", f"source {bashrc} >/dev/null 2>&1 && {cmd}"], kind or k, cwd=ws, env=_foam_env(),
                    log_path=ws / log, log_mode="w", plain=plain or p)
    return int(proc.returncode)


def foam_ended(ws: Path, cmd: str, log: str, *, bashrc: str, leaves: tuple[str, ...] = _POLYMESH) -> str:
    """One OpenFOAM program that writes the mesh: "" when it did, else how it ended, in its own words, and which of its files
    (`leaves`) are not there. One that gives no sign of life is stopped as any step is (_foam)."""
    from types import SimpleNamespace

    from meshpipeline.engines.checkmesh_validity import ended_words
    pm = ws / "constant" / "polyMesh"
    rc = _foam(ws, cmd, log, bashrc=bashrc)
    missing = [f for f in leaves if not (pm / f).is_file() or (pm / f).stat().st_size == 0]
    if rc == 0 and not missing:
        return ""
    said = (ws / log).read_text(errors="replace") if (ws / log).is_file() else ""
    return ended_words(SimpleNamespace(returncode=rc, stdout=said, stderr=""), cmd.split()[0]) + (
        f"; it left no {', '.join(missing)}" if missing else "")


#: THE STEP A NATIVE STAGE STARTS WITH, for the run's live line (engines/mesher_stage.note; the user reads the step's
#: words from contracts/narration.STAGES). A fill notes its own steps (bodyfit_mesh.volume: the layers, then the fill)
_STAGE_STEP = {"surface": "wall", "isurface": "wall", "wrap": "wrap"}


#: the stages whose record alone says what they made (a route is looked for by its mesh files)
_BEFORE_LAYERS = ("surface", "isurface", "wrap", "icore", HB.STAGE)
#: the step (contracts/narration.STAGES) a native stage starts with, said where it ended before it noted one of its own; a
#: stage not named here starts with the wall layers
_FIRST_STEP = {"surface": "wall", "isurface": "wall", "wrap": "wrap", "icore": "cubes", "T": "cells", "T1": "cells", "iB": "cells"}


def ended_words(stage: str, rc: int, step: str = "", missing: list[str] | None = None) -> str:
    """What is known of a native stage that ended with no word of its own: the step it was on (`step`, the last it noted), by
    the name the run's line and the card give it, its program's exit, and the mesh files it did not write. No cause is claimed."""
    from meshpipeline.contracts.narration import stage_words
    said = f'the step "{stage_words(step or _FIRST_STEP.get(stage, "layers"))[1]}"'
    if rc != 0:
        return f"{said} stopped (exit {rc})"
    return (f"{said} ended as if done (exit 0) and wrote no mesh" + (f": {', '.join(missing)} missing" if missing else "")
            + ". Its program is the hex core's own, with gmsh running inside it")


def stage_outputs(ws: Path, stage: str) -> list[Path]:
    """INT-tmp48: what a native stage writes as it goes (its tokens beside its log lines): its mesh file, its record
    and the polyMesh a layer route writes itself."""
    inner = [ws / INNER_WATCHED[stage]] if stage in INNER_WATCHED else []      # the inner program's log and skins
    return [ws / f"bodyfit_{stage}.msh", ws / f"bodyfit_{stage}.json", ws / "constant" / "polyMesh", ws / LIFE,
            *inner]


def _stage(ws: Path, stage: str, *, threads: int, extra: tuple[str, ...] = (), module: str = MODULE,
           timeout: float | None = None, window_s: float | None = None) -> tuple[int, dict]:
    """One native stage in its own process, its output appended to LOG_FILE. INT-tmp48 / LAD-cfd-tmp69 / WATCH-1: it
    runs to its end while it gives progress tokens (a new line in its log, its outputs growing) and is stopped only on a
    stall or a crawl (watched_step.StepStopped, its stage kind's window: STAGE_KIND) or by the memory guard - never by a
    clock. `timeout` (a caller's old limit) is accepted and never read: the platform's run wall owns the job's end.
    `window_s`: a shorter stall window this part's own record gives (a wall fix: _fix_window)."""
    from meshpipeline.engines import progress_watch as PW
    from meshpipeline.engines.cfd_cell_measures import let_go
    from meshpipeline.engines.mesher_stage import read_steps
    from meshpipeline.engines.watched_step import run_step
    let_go()
    if stage in _STAGE_STEP:
        note_stage(ws, _STAGE_STEP[stage], stage)
    said_from = (ws / LOG_FILE).stat().st_size if (ws / LOG_FILE).is_file() else 0
    mark = read_steps(ws)[1]
    # (a step that dies or leaves nothing: what an earlier one left in the folder is never read as its own)
    for old in (f"bodyfit_{stage}.json", *(() if stage in _BEFORE_LAYERS else (f"bodyfit_{stage}.msh",))):
        (ws / old).unlink(missing_ok=True)
    inner = stage in INNER_WATCHED          # one watch decides: the inner one (INNER_WATCHED)
    proc = run_step([sys.executable, "-u", "-m", module, str(ws), stage, str(int(threads)), *extra],
                    STAGE_KIND.get(stage, "mesher"), cwd=ws,
                    env=scrubbed_subprocess_env({"OMP_NUM_THREADS": str(threads)}), log_path=ws / LOG_FILE,
                    outputs=stage_outputs(ws, stage), window_s=PW.LONGEST_WINDOW_S if inner else window_s,
                    idle=not inner)
    quiet = float(getattr(proc, "quiet_s", 0.0)), str(getattr(proc, "quiet_after", ""))
    logger.info("[bodyfit] stage %s ended; its longest silence was %.0f s (after: %s)", stage, *quiet)
    note_silence(ws, stage, *quiet)
    try:
        rec = json.loads((ws / f"bodyfit_{stage}.json").read_text())
    except (OSError, ValueError):
        rec = None
    rc, none, rec = int(proc.returncode), rec is None, rec or {"ok": False}
    # (the last step it noted itself, for whoever has to say where it ended)
    rec["step"] = next((str(s["key"]) for s in reversed(read_steps(ws, mark)[0])), "")
    if rc != 0 and not rec.get("why"):
        rec["why"] = ended_words(stage, rc, rec["step"]) + _last_said(ws / LOG_FILE, said_from)
    if rc == 0 and none and stage in _BEFORE_LAYERS:
        # (never taken for done: the steps after it would start on nothing. Whoever runs a route looks for its mesh files itself)
        rc, rec["why"] = 1, ended_words(stage, 0, rec["step"], [f"bodyfit_{stage}.json"]) + _last_said(ws / LOG_FILE, said_from)
    return rc, rec


#: what stands before a step's own last line in the reason it stopped
WROTE = "; the last it wrote: "


def _last_said(log: Path, start: int) -> str:
    """The last line a step wrote in the run's log, which holds the steps before it up to `start`; "" when it wrote none."""
    from meshpipeline.contracts.own_words import own_words
    try:
        with log.open("rb") as fh:
            fh.seek(start)
            lines = own_words(fh.read().decode(errors="replace")).splitlines()
    except OSError:
        return ""
    last = next((x.strip()[:300] for x in reversed(lines) if x.strip()), "")
    return WROTE + last if last else ""


def _write_system(ws: Path) -> None:
    (ws / "system").mkdir(exist_ok=True)
    if not (ws / "system" / "controlDict").exists():
        from meshpipeline.engines.bodyfit.case_scaffold import write_case_skeleton
        write_case_skeleton(ws)


def _check(ws: Path, *, bashrc: str) -> dict:
    """checkMesh's own report of the mesh as it is now. What is measured from the mesh next (its volumes, its cells by
    kind, its worst fill cell, the wall layers) is worked out while checkMesh runs, for whoever holds the read
    (cfd_cell_measures.read_once)."""
    from concurrent.futures import ThreadPoolExecutor

    from meshpipeline.engines import cfd_cell_measures as CM
    note_stage(ws, "checking", "checking the cells")
    (ws / QUALITY_FILE).unlink(missing_ok=True)
    shutil.rmtree(ws / "constant" / "polyMesh" / "sets", ignore_errors=True)       # (another mesh's, if any)

    def measured() -> None:
        m = CM.read(ws) if CM.fits(ws)[0] else None
        if m is not None:
            CM.measure_read(m)
            CM.kind_of_cells(m)
    with ThreadPoolExecutor(1) as beside:
        if CM.holding():
            beside.submit(measured)
        return HB.raise_if_check_ran_out(ws, check_mesh(ws, bashrc=bashrc))


def _check_mended(ws: Path, *, bashrc: str, mended: dict | None = None) -> tuple[dict, dict]:
    """checkMesh, with LAD-cfd-tmp83's mend of the highly skewed faces where they are (engines/bodyfit/skew_mend): before
    it when the mesh was still in memory (`mended`, the join's record), else after a check that found such faces on a
    sound mesh, and the mesh checked again. (the check, the mend's record or {})."""
    from meshpipeline.engines.bodyfit import skew_mend as SM

    def again() -> dict:
        shutil.rmtree(ws / "constant" / "polyMesh" / "sets", ignore_errors=True)
        return _check(ws, bashrc=bashrc)

    def fails(q: dict) -> tuple[bool, int]:
        return bool(q.get("fatal")), int(q.get("failed_checks") or 0)
    t = time.monotonic()
    built: dict | None = None
    if mended is not None:
        rec, q = mended, again()
    else:
        built = q = _check(ws, bashrc=bashrc)
        if built.get("fatal") or not int(built.get("skew_faces") or 0):
            return _band_mended(ws, built, {}, bashrc=bashrc)
        # (tried however many and however skewed they are: it goes on while it squares them and stops itself when it
        # does not)
        rec = SM.mend(ws)
        if rec.get("changed"):
            q = again()
    if rec.get("changed"):
        if built is None and fails(q) > (False, int(bool(q.get("skew_faces")))):
            # more than skewness is missed: the mesh as it was built is checked too
            SM.swap(ws)
            try:
                built = again()
            finally:
                SM.swap(ws)
        if built is not None and fails(q) > fails(built):
            # never expected (every moved cell is checked the right way out): the mesh as built is put back
            logger.warning("bodyfit: the skew mend did not pass the check; the mesh as built is kept")
            SM.swap(ws)
            q = again()
            rec.update(changed=False, undone=True, put_back="the check came back worse after it")
        else:
            if built is not None:
                rec.update(skew_faces_before=int(built.get("skew_faces") or 0),
                           max_skewness_before=built.get("max_skewness"))
            rec.update(skew_faces_after=int(q.get("skew_faces") or 0), max_skewness_after=q.get("max_skewness"))
        SM.drop_backup(ws)
    if rec:
        rec["seconds"] = round(time.monotonic() - t, 1)
    return _band_mended(ws, q, rec, bashrc=bashrc)


#: the band mend's record beside the case, for the engineer's limits row (engineer/routes/hexcore._limits_built)
BAND_MEND_FILE = "band_mend.json"


def _band_mended(ws: Path, q: dict, rec: dict, *, bashrc: str) -> tuple[dict, dict]:
    """LAD-cfd-tmp95: a sound mesh past the non-orthogonality limit asked (the engineer's set_quality_limits
    max_non_ortho), else past the check's own (contracts/quality_limits), has its band faces past it squared where they
    are (engines/bodyfit/band_mend: cells joined, points moved) and is checked again; a check that comes back worse puts
    the mesh back.
    Never raises; the record goes into `rec["band_mend"]` and beside the case."""
    whole = False                               # (the mesh from before it is kept whole beside this one)
    try:
        from meshpipeline.contracts.quality_limits import NON_ORTHO_LIMIT
        lim = (_spec_of(ws).get("_limits") or {}).get("max_non_ortho") or NON_ORTHO_LIMIT
        if q.get("fatal") or q.get("max_non_ortho") is None or float(q["max_non_ortho"]) <= float(lim):
            return q, rec
        from meshpipeline.engines.bodyfit import band_mend as BM
        pm = ws / "constant" / "polyMesh"
        backup = ws / "before_band_mend" / "polyMesh"     # (by this name the case's own check reads it as mesh data, not a dictionary)
        shutil.rmtree(backup.parent, ignore_errors=True)
        shutil.copytree(pm, backup, ignore=shutil.ignore_patterns("sets"))
        whole = True
        bm = BM.mend_non_ortho(ws, float(lim))
        if bm.get("changed"):
            shutil.rmtree(ws / "constant" / "polyMesh" / "sets", ignore_errors=True)
            again = _check(ws, bashrc=bashrc)
            if again.get("fatal") or int(again.get("failed_checks") or 0) > int(q.get("failed_checks") or 0):
                logger.warning("bodyfit: the band mend did not pass the check; the mesh as built is kept")
                shutil.rmtree(pm)
                shutil.copytree(backup, pm)
                again = _check(ws, bashrc=bashrc)
                bm.update(changed=False, undone=True, put_back="the check came back worse after it",
                          why="the check came back worse after the mend; put back")
            else:
                bm.update(max_non_ortho_checkmesh_before=q.get("max_non_ortho"),
                          max_non_ortho_checkmesh_after=again.get("max_non_ortho"))
            q = again
        whole = False
        shutil.rmtree(backup.parent, ignore_errors=True)
        bm["words"] = BM.words(bm)
        (ws / BAND_MEND_FILE).write_text(json.dumps(bm, indent=1, default=float))
        rec = {**rec, "band_mend": bm}
    except Exception as exc:  # noqa: BLE001 - the mesh as built stands; the mend is a refinement of it
        if whole:                               # (it broke after it began: the mesh it began with is put back, and is the one checked)
            pm, backup = ws / "constant" / "polyMesh", ws / "before_band_mend" / "polyMesh"
            shutil.rmtree(pm, ignore_errors=True)
            shutil.move(str(backup), str(pm))
        if isinstance(exc, HB.OutOfMemoryStop):
            shutil.rmtree(ws / "before_band_mend", ignore_errors=True)
            raise                               # (the check of it did not fit this machine: the whole of it on the next one)
        logger.warning("bodyfit: the band mend could not run (%s)", exc)
        why = f"{type(exc).__name__}: {exc}"[:300]
        if whole:
            q = _check(ws, bashrc=bashrc)
        shutil.rmtree(ws / "before_band_mend", ignore_errors=True)
        rec = {**rec, "band_mend": {"changed": False, "why": why, "put_back": why}}
    return q, rec


def _skew_words(recs: list) -> str:
    """LAD-cfd-tmp83: one sentence for the skew mends a delivered mesh went through (a route's, the rooms cut's)."""
    from meshpipeline.engines.bodyfit import skew_mend as SM
    done = [r for r in recs if isinstance(r, dict) and r.get("changed") and r.get("faces_mended")]
    if not done:
        return ""
    return SM.words({"changed": True, "faces_mended": sum(int(r["faces_mended"]) for r in done),
                     "faces_left": int(done[-1].get("skew_faces_after") or 0),
                     "moved_max_mm": max(float(r.get("moved_max_mm") or 0.0) for r in done),
                     "layers_moved": any(r.get("layers_moved") for r in done),
                     "places_mm": [p for r in done for p in (r.get("places_mm") or [])]})


def _census(ws: Path, spec: dict) -> dict:
    """The layers of the mesh as built, against the stack the plan asked for (engines/layer_walls.record)."""
    from meshpipeline.engines import layer_walls as LW
    return LW.record({Path(ws) / LW.POLYMESH: [spec["wall_name"]]}, int(spec.get("layers") or 0), first_m=spec.get("first_m"),
                     growth=spec.get("layer_growth"), visc_m=spec.get("wall_visc_m"))


def _spec_of(ws: Path) -> dict:
    """The plan the run was given (bodyfit_spec.json), {} when it cannot be read."""
    try:
        got = json.loads((Path(ws) / "bodyfit_spec.json").read_text())
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _during(exc: subprocess.TimeoutExpired) -> str:
    """Which program was at work when it was stopped, as the user and Opus know it; "" when its command does not say."""
    cmd = [str(x) for x in exc.cmd] if isinstance(exc.cmd, list | tuple) else []
    if "-lc" in cmd:
        return f" during the {foam_kind(cmd[-1].rsplit('&& ', 1)[-1])[1]}"
    return f" during the {cmd[cmd.index('-m') + 3]} step" if "-m" in cmd and len(cmd) > cmd.index("-m") + 3 else ""


def _stopped_words(exc: subprocess.TimeoutExpired) -> str:
    """Why a route's step was stopped, in plain words (the guard's own reason; INT-tmp48: the watch's sentence)."""
    if getattr(exc, "out_of_memory", False):
        return (f"stopped by the memory guard ({float(getattr(exc, 'used_gib', 0.0)):.1f} GB of "
                f"{float(getattr(exc, 'limit_gib', 0.0)):.1f} GB in use)" + _during(exc))
    from meshpipeline.engines.watched_step import stop_words
    return stop_words(exc, then="so this route was stopped")


def stopped_entry(route: str, exc: subprocess.TimeoutExpired, seconds: float) -> dict:
    """INT-tmp48: a route whose step was stopped (memory, stall, crawl, the user's limit): its record - why in plain
    words, the watch's facts (rule, verdict, the sentence). The build stops there (spot_fill.run)."""
    from meshpipeline.engines.watched_step import stopped_kind
    entry: dict = {"route": route, "why": _stopped_words(exc), "seconds": round(seconds, 1),
                   "stopped": stopped_kind(exc) or "stall"}
    if getattr(exc, "out_of_memory", False):
        entry["used_gib"] = float(getattr(exc, "used_gib", 0.0))
    rec = getattr(exc, "record", None)
    facts = rec.facts(then="so the build was stopped there") if rec is not None else None
    if facts:
        entry["watch"] = facts
        entry["words"] = facts["words"]
    return entry


def _route(ws: Path, route: str, spec: dict, *, bashrc: str, threads: int, filler: str) -> dict:
    """One route (`_route_once`) with the filler named; a step of it stopped by its progress watch (stalled, crawling:
    INT-tmp48), or by the memory guard on the largest machine, is its record - why, how much memory - and the build stops
    there (spot_fill.run). LAD-cfd-tmp72: out of memory with a bigger machine left ends the run, the plan kept."""
    t0 = time.monotonic()
    try:
        return _route_once(ws, route, spec, bashrc=bashrc, threads=threads, filler=filler)
    except subprocess.TimeoutExpired as exc:
        HB.raise_if_out_of_memory(ws, exc, f"route {route}")
        entry = stopped_entry(route, exc, time.monotonic() - t0)
        logger.warning("bodyfit: route %s %s", route, entry["why"])
        return entry


def _route_once(ws: Path, route: str, spec: dict, *, bashrc: str, threads: int, filler: str) -> dict:
    """One route, from the wall surface to a checked polyMesh in constant/polyMesh."""
    cubes = filler == HX.CUBES
    t0 = time.monotonic()
    entry: dict = {"route": route}
    rc, rec = _stage(ws, route, threads=threads, extra=("hexcore",) if cubes else ())
    entry.update({k: rec.get(k) for k in ("ok", "why", "cells", "elements3d", "volume_s", "layer_total_mm",
                                          "bl_scale_min", "bl_untangle_bad_left",
                                          "wall_collapsed_share", "stack_layers_asked", "stack_layers_built",
                                          "layers_said", "fewer_layers", "a2_nodes_collapsed", "a2_factor", "wall_bare_share",
                                          "nodes_without_direction", "stitch_faces_shared_by_3_or_more",
                                          "stitch_boundary_faces_off_every_patch", "prisms", "step_bands",
                                          "wall_share_lowered_flat_top", "lowered_flat_top_to", "nodes_lowered_top_shape", "slot_rule",
                                          "wall_slot_thinned_share", "wall_slot_bare_share", "slot_scale_min",
                                          "slot_first_layer_min_mm", "slot_gap_max_mm", "first_cells",
                                          "nodes_bare_asked", "plan_scale_min", "plan_scale_p50",
                                          "first_short", "spread_nodes", "lean_back_nodes", "lean_back_faces_left", "lean_most_deg",
                                          "filler_crossings_not_the_stack",
                                          "p_stitch_estimate_gb", "p_stitch_room_gb", "p_stitch_cells",
                                          "fill_points_mm", "band_flat_lowered", "sharp_edge_nodes",
                                          "sharp_edge_mm", "sharp_edge_places_mm", "sharp_edge_words")
                  if rec.get(k) is not None})
    pm = ws / "constant" / "polyMesh"
    if route in ("P", "P1"):
        # route P writes its polyMesh itself (prisms + tetrahedra stitched, engines/bodyfit/prism_layers)
        missing = [f for f in _POLYMESH if not (pm / f).is_file() or (pm / f).stat().st_size == 0]
        if rc != 0 or missing:
            entry["why"] = entry.get("why") or ended_words(route, rc, rec.get("step") or "", [f"constant/polyMesh/{f}" for f in missing])
            entry["seconds"] = round(time.monotonic() - t0, 1)
            return entry
    else:
        msh = ws / f"bodyfit_{route}.msh"
        if rc != 0 or not msh.exists():
            entry["why"] = entry.get("why") or ended_words(route, rc, rec.get("step") or "", [msh.name])
            entry["seconds"] = round(time.monotonic() - t0, 1)
            return entry
        shutil.rmtree(pm, ignore_errors=True)
        (ws / "constant").mkdir(exist_ok=True)
        note_stage(ws, "joining", "joining the pieces")
        entry["at_step"] = "to_openfoam"
        why = foam_ended(ws, f"gmshToFoam {msh.name}", f"log.gmshToFoam.{route}", bashrc=bashrc)
        msh.unlink(missing_ok=True)
        if why:
            entry.update(why=why, seconds=round(time.monotonic() - t0, 1))
            return entry
        del entry["at_step"]
        retype_walls(pm, [spec["wall_name"], *([str(spec["ground"]["name"])] if spec.get("ground") else [])])
        _drop_empty_default(pm)
    mended = None
    if cubes:
        # LAD-cfd-23: the band of tetrahedra stitched to the cubes at the join
        why, mended = HB.join_core(ws)
        if why:
            entry.update(why=f"hex core: {why}", seconds=round(time.monotonic() - t0, 1))
            return entry
    return weighed(ws, spec, entry, mended, bashrc=bashrc, t0=t0)


def weighed(ws: Path, spec: dict, entry: dict, mended: dict | None, *, bashrc: str, t0: float) -> dict:
    """The mesh in constant/polyMesh checked, mended where it is skewed, and measured: `entry` with what a route is picked
    and told by. `mended`: the join's own record of that mend, None when nothing was joined."""
    # LAD-cfd-tmp83: the highly skewed faces are mended where they are before the route is weighed
    CNT.filled(spec, ws)
    try:
        q, mended = _check_mended(ws, bashrc=bashrc, mended=mended)
    except HB.OutOfMemoryStop as stop:
        # (it stands: the bigger machine checks it, and makes nothing again)
        stop.made = (ws, json.loads(json.dumps({"entry": entry, "mended": mended}, default=float)))
        raise
    if mended:
        entry["skew_mend"] = mended
    entry["mesh_ok"] = bool(q.get("mesh_ok"))
    entry["fatal"] = list(q.get("fatal") or [])
    entry["failed_checks"] = int(q.get("failed_checks") or (0 if q.get("mesh_ok") else 1))
    entry["severe_non_ortho_faces"] = int(q.get("severe_non_ortho_faces") or 0)
    entry["cells"] = q.get("cells") or entry.get("cells")
    # which of checkMesh's checks it missed, in its own words (LAD-cfd-17 weighs the count)
    if q.get("failed_check_names"):
        entry["failed_check_names"] = list(q["failed_check_names"])
    entry["faces"] = q.get("faces")     # LAD-cfd-17's cover lead weighs the faces past 70 as a share of these
    entry["max_non_ortho"] = q.get("max_non_ortho")
    entry["max_skewness"] = q.get("max_skewness")
    entry["cell_types"] = {k: q[k] for k in CELL_TYPES if q.get(k) is not None}
    entry["quality"] = q
    if not entry["fatal"]:
        # every sound route is weighed by its layer cover too (LAD-cfd-17: a clean route kept its stack)
        entry.update({k: v for k, v in _census(ws, spec).items()
                      if k in ("layer_area_any_pct", "layer_area_full_pct")})
        if spec.get("layer_groups"):
            # CFDREQ-64: layers on chosen faces are weighed where they were asked, each against its own count (the
            # whole wall against the largest count read a 5-on-the-top, 3-on-the-bottom stack as lost)
            from meshpipeline.engines.bodyfit.bodyfit_mesh import group_cover
            entry.update({k: v for k, v in group_cover(ws, spec).items()
                          if k in ("layer_area_any_pct", "layer_area_full_pct")})
    entry["seconds"] = round(time.monotonic() - t0, 1)
    return entry


def _floor_words(n: int) -> str:
    """LAD-cfd-tmp61's sentence: wall faces lying flat on the floor taken out."""
    return (f"{n} small wall face{'s' if n != 1 else ''} lying flat on the floor under the body "
            f"{'were' if n != 1 else 'was'} taken out (the floor covers {'them' if n != 1 else 'it'}).")


def _floor_mend(ws: Path, spec: dict, record: dict) -> None:
    """LAD-cfd-tmp61 before the core and the routes: a grounded wall's faces lying in the floor taken out, said with the
    mesh (record["floor_mend"]); a mend that cannot finish leaves the wall as it was."""
    from meshpipeline.engines.bodyfit import wall_spot_mend as WM
    try:
        got = WM.floor_contact(ws, spec)
    except Exception as exc:  # noqa: BLE001 - a mend never ends the run
        got = {"rule": WM.RULE, "changed": False, "why": f"{type(exc).__name__}: {str(exc)[:160]}"}
    if got:
        if got.get("changed"):
            got["words"] = _floor_words(int(got.get("triangles_taken_out") or 0))
        record["floor_mend"] = got
    # LAD-cfd-tmp76: the wall's slivers and pairs folded flat mended where they are (the wall stage's second net)
    try:
        folds = WM.fold_mend(ws, spec)
    except Exception as exc:  # noqa: BLE001 - a mend never ends the run
        folds = {"rule": WM.RULE_FOLD, "changed": False, "why": f"{type(exc).__name__}: {str(exc)[:160]}"}
    if folds:
        if folds.get("changed"):
            folds["words"] = WM.fold_words(folds)
            fm = record.setdefault("floor_mend", {})
            fm["words"] = " ".join(w for w in (fm.get("words"), folds["words"]) if w)
        record["fold_mend"] = folds


def _narrow_rooms(ws: Path, spec: dict, wrap_rec: dict | None = None) -> dict:
    """LAD-cfd-tmp63 on a finished external mesh: the rooms the air reaches only through narrow openings, measured and told
    (engines/bodyfit/enclosed_air.measure; they stay meshed). {} when there is none. Never a lost mesh: a reading that
    stops is said."""
    from meshpipeline.engines.bodyfit import enclosed_air as EA
    try:
        got = EA.measure(ws, spec, wrap_rec)
    except Exception as exc:  # noqa: BLE001 - a figure not taken is said, never a lost mesh
        logger.warning("bodyfit: the rooms behind narrow openings were not measured", exc_info=True)
        return {"rule": EA.RULE, "why": f"the rooms behind narrow openings were not measured: {type(exc).__name__}: {str(exc)[:160]}"}
    return got if got["rooms"] else {}


def _run_bodyfit_local(workspace, *, timeout: int = 3600, bashrc: str = _DEFAULT_BASHRC, **_ignored) -> dict:
    """One hex core run (_run_bodyfit_once).
    INT-tmp48: `timeout` is the platform's wall for this run (contracts/native_time.run_off_the_wall's cap, which the
    platform keeps); no step of the hex core is ended or skipped on it - each stops only on a stall or a crawl."""
    ws = Path(workspace)
    from meshpipeline.engines.bodyfit import local_rework as LRW
    if (ws / LRW.REWORK_FILE).is_file() and (ws / "constant" / "polyMesh" / "owner").is_file():
        # LAD-cfd-tmp96: a build that reworks areas of its base build's mesh - only those areas change
        def run() -> dict:
            return LRW.run_reworks(ws, bashrc=bashrc)
    else:
        def run() -> dict:
            return _run_counted(ws, timeout=timeout, bashrc=bashrc)
    try:
        return run()
    except HB.OutOfMemoryStop as stop:
        return _out_of_memory(ws, stop)


def goes_on_from(ws: Path, made: dict | None = None) -> dict | None:
    """Where the same plan goes on from after a run that was cut off (out of memory, the machine's own time limit): the
    wall, and the cubes once they were cut - written down as each is done (spot_fill.KEPT). {"file", "plan", "words"}:
    the file to write beside the case before the next run, what it says, and the step gone on from in plain words. `made`:
    the mesh itself is made and lies in the case, only its check is to come (spot_fill.CHECK_NEXT). None when nothing is
    kept: the run starts over."""
    ws = Path(ws)
    try:
        spec, kept = P.read_spec(ws), json.loads((ws / SF.KEPT).read_text())
    except (OSError, ValueError):
        return None
    if not spec or not kept.get("surface") or not (ws / SF.wall_file(spec)).is_file():
        return None
    if made is not None:
        return {"file": P.SPEC_FILE, "plan": {**spec, SF.RESUME: True, SF.CHECK_NEXT: made},
                "words": "it went on from the finished mesh, which was still to be checked"}
    cubes = bool((kept.get("hexcore") or {}).get("ok")) and (ws / HX.JOIN_FILE).is_file()
    return {"file": P.SPEC_FILE, "plan": {**spec, SF.RESUME: True},
            "words": "it went on from the finished wall" + (" and cubes" if cubes else "")}


def _out_of_memory(ws: Path, stop: HB.OutOfMemoryStop) -> dict:
    """LAD-cfd-tmp72: the run ended out of memory on a box smaller than its plan's machine - nothing delivered, the wall
    and the cubes it had made kept (and the mesh, when it was made and only its check or a change to it ran out), the reason
    said as memory, and `out_of_memory` set so the product runs the same plan one machine up (contracts/native_time RUN-3),
    from what is kept (`goes_on_from`)."""
    from meshpipeline.sandbox.safe_exec import describe_native_result
    made = stop.made[1] if stop.made is not None and stop.made[0] == ws else None
    kept = stop.goes_on or goes_on_from(ws, made)
    if stop.goes_on is None and (made is None or kept is None):
        shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)
    from meshpipeline.engines.bodyfit.deliverable import plain
    words = (f"This machine ran out of memory while building {plain(stop.step)} ({stop.used_gib:.1f} GB in use), so "
             "nothing was made coarser: the same plan runs again on a bigger machine.") if stop.step != HB.CHECKING else (
             f"This machine ran out of memory while checking the finished mesh ({stop.used_gib:.1f} GB in use). The mesh is "
             "kept as it is, and is checked on a bigger machine.")
    try:
        record = json.loads((ws / REPORT_FILE).read_text())
    except (OSError, ValueError):
        record = {}
    record.update(out_of_memory={"rule": HB.RULE_OOM, "step": stop.step, "used_gib": round(stop.used_gib, 2),
                                 "limit_gib": round(stop.limit_gib, 2)}, no_mesh_why=words)
    (ws / REPORT_FILE).write_text(json.dumps(record, indent=1, default=str))
    out = describe_native_result(returncode=1, args=[MODULE], stage="bodyfit", output=f"[BODYFIT_NO_MESH] {words}")
    out.update(out_of_memory=True, used_gib=stop.used_gib, bodyfit=record)
    if kept:
        out["goes_on_from"] = kept
    logger.warning("bodyfit: %s", words)
    return out


def _run_counted(ws: Path, *, timeout: int, bashrc: str) -> dict:
    """One hex core run, started over at another wall cell while the count asked is worth another try (count_again)."""
    from meshpipeline.engines.bodyfit import internal_plan as IP
    spec = P.read_spec(ws)
    f = ws / str(spec.get("size_file") or "-")
    first, wall = (f.read_text(encoding="utf-8") if spec.get(CNT.KEY) and f.is_file() else ""), float(spec.get("wall_m") or 0.0)
    while True:
        try:
            return _run_bodyfit_once(ws, timeout=timeout, bashrc=bashrc)
        except CNT.SizesAgain as again:
            logger.info("bodyfit: the count asked: %s", again)
            P.write_spec(ws, CNT.set_again(P.read_spec(ws), again))
            if first:                                   # (from the plan's own file: a run may refine it on its way)
                f.write_text(IP.scaled(first, again.wall_m / wall), encoding="utf-8")


def _wall_stopped(ws: Path, spec: dict, record: dict, surf: dict) -> dict:
    """THE BUILD STOPS AT ITS WALL (Opus drives it: wall_spot): what failed and where, the surface kept, nothing wrapped
    and nothing filled. A step that died or went quiet names the faces it was on."""
    from meshpipeline.engines.bodyfit import wall_spot as WSP
    from meshpipeline.sandbox.safe_exec import describe_native_result
    spot = surf.get("spot")
    if not isinstance(spot, dict):
        spot = WSP.from_record(surf)
    if spot is None:
        faces = WSP.suspects(ws / LOG_FILE)
        spot = WSP.spot("slow" if surf.get("stopped") else "died", str(surf.get("why") or "the wall step stopped"), [],
                        suspects=faces, surface_kept=False)
        if spec.get("ground"):
            spot[WSP.IN_ONE_GO] = True
    record["wall_stop"] = spot
    (ws / REPORT_FILE).write_text(json.dumps(record, indent=1, default=str))
    out = describe_native_result(returncode=NOT_CLOSED_RC, args=[MODULE], stage="bodyfit",
                                 output=f"[BODYFIT_WALL_STOPPED] {spot['why']}")
    out["bodyfit"] = record
    return out


def _not_wrapped(ws: Path, spec: dict, record: dict) -> dict:
    """THE BUILD STOPS AT THE WRAP (a triangle file, or Opus chose it): no wall was made, and none is made another way.
    The wrap stage's own stop where it named its places, else what it said (wall_spot.no_wrap). WALL-tmp38: out of
    memory with a bigger machine left, the same plan runs there instead."""
    from meshpipeline.engines.bodyfit import wall_spot as WSP
    from meshpipeline.engines.bodyfit import wrapped_run as WRP
    from meshpipeline.sandbox.safe_exec import describe_native_result
    said = WSP.read(ws, "bodyfit_wrap.json")
    if said.get("spot"):
        return _wall_stopped(ws, spec, record, said)
    wrap = record["wrap"]
    oom = wrap.get("out_of_memory") or {}
    if not oom.get("plan_kept"):
        record["wall_stop"] = WSP.no_wrap(ws, WRP.refused_output(record), wrap)
    (ws / REPORT_FILE).write_text(json.dumps(record, indent=1, default=str))
    out = describe_native_result(returncode=1, args=[MODULE], stage="bodyfit",
                                 output=f"[BODYFIT_WRAP_REFUSED] {WRP.refused_output(record)}")
    if oom.get("plan_kept"):
        out.update(out_of_memory=True, used_gib=float(oom.get("used_gib") or 0.0))
    out["bodyfit"] = record
    return out


def same_mesh(ws: Path, spec: dict, record: dict, surf: dict) -> dict | None:
    """THE SAME MESH IS NOT BUILT TWICE: a wall that came out as a finished build's, with nothing after it asked to differ
    (size_rules.same), stops the build here. None when it is another wall, or a fix goes on from here."""
    from meshpipeline.engines.bodyfit import size_rules as SR
    from meshpipeline.sandbox.safe_exec import describe_native_result
    again = None if spec.get(SF.FIXES) or spec.get(SF.RESUME) else SR.same(spec, surf)
    if again is None:
        return None
    record[SR.SAME_AS] = again
    (ws / REPORT_FILE).write_text(json.dumps(record, indent=1, default=str))
    out = describe_native_result(returncode=1, args=[MODULE], stage="bodyfit",
                                 output=f"[BODYFIT_SAME_MESH] the wall came out as {again['build']}'s")
    out["bodyfit"] = record
    return out


@read_once()
def _run_bodyfit_once(workspace, *, timeout: int = 3600, bashrc: str = _DEFAULT_BASHRC, **_ignored) -> dict:
    """One hex core run, one way: the wall (from the CAD's faces, or the wrap for a triangle file or where it was chosen),
    the cubes, the layers and the fill, each built as the plan and Opus's fixes say (spot_fill.run). A step that fails
    stops the build there, said with its place, its reason and what is kept. INT-tmp48: each step runs while it
    progresses; `timeout` is the platform's own and stops none of them."""
    from meshpipeline.sandbox.safe_exec import describe_native_result
    ws = Path(workspace)
    t0 = time.monotonic()
    spec = P.read_spec(ws)
    if spec.get("flow") == "internal":
        # INTERNAL (bodyfit-internal): the fluid solid's own run (engines/bodyfit/internal_run.py, LAD-cfd-25)
        # (a wall of triangles - the inside wrap's, INS-54, or a triangle file's, INT-tmp1 - needs no fluid solid)
        if not (ws / "bodyfit_fluid.brep").exists() and not spec.get("inside_wrap") and not spec.get("triangle_wall"):
            return {"rc": 1, "timed_out": False,
                    "log_tail": "bodyfit: no fluid solid (bodyfit_fluid.brep) - the mesher was not started"}
        from meshpipeline.engines.bodyfit.internal_run import run as run_internal
        return run_internal(ws, spec, bashrc=bashrc)
    from meshpipeline.engines.bodyfit import wall_spot as WSP
    from meshpipeline.engines.bodyfit import wrapped_run as WRP
    # LAD-cfd-30: a triangle file in external flow has no CAD faces to mesh - its triangles are the wall, or are wrapped
    tri_file = (spec.get("wrap") or {}).get("reason") == WRP.REASON_STL and (ws / "input.stl").exists()
    if not spec or not ((ws / "bodyfit_cad.json").exists() or tri_file):
        return {"rc": 1, "timed_out": False,
                "log_tail": "bodyfit: no plan (bodyfit_spec.json) or no staged CAD - the mesher was not started"}
    # (the machine's cores, up to the measured best: engines/mesher_cores)
    from meshpipeline.engines.bodyfit.bodyfit_mesh import tier_cpus
    threads = tier_cpus(spec)
    _write_system(ws)
    record: dict = {"plan": {k: spec.get(k) for k in ("wall_m", "far_m", "layers", "first_m", "layer_growth",
                                                      "estimated_cells")}, "routes": []}
    CNT.start(spec, record)
    timing: dict = {}
    log_lines: list[str] = []
    kept = None if tri_file else SF.kept_wall(ws, spec)
    wrap_kept = SF.kept_wrap(ws, spec) if kept is not None else None
    wrapped = bool(wrap_kept) if kept is not None else tri_file or WSP.chosen(spec)
    if kept is None:
        (ws / SF.KEPT).unlink(missing_ok=True)      # (an earlier build's: never taken for this one's)
    surf: dict
    if kept is not None:
        rc_s, surf = 0, kept
    elif wrapped:
        # (a triangle file, or Opus chose the wrap: no CAD face is meshed)
        rc_s, surf = 0, {"why": "a triangle file" if tri_file else "wrapped, as chosen", "seconds": 0.0}
    else:
        # WALL-tmp1: the CAD wall, once; any stop of it (its progress watch, the memory guard, the file as drawn) comes
        # back as its exit and record (INT-tmp48: no share of the run's time stops it)
        rc_s, surf = _surface_step(ws, threads=threads)
    record["surface"] = surf
    timing["surface_s"] = surf.get("seconds")
    if rc_s != 0:
        return _wall_stopped(ws, spec, record, surf)
    if kept is None and not wrapped and (again := same_mesh(ws, spec, record, surf)):
        return again
    if wrap_kept:
        record["wrap"] = wrap_kept
        spec["wrapped"] = True
        P.write_spec(ws, spec)
    elif wrapped:
        # LAD-cfd-30: the file is wrapped into one clean wall, once, at the size asked
        WRP.wrap(ws, spec, record, stage=_stage, threads=threads, log_lines=log_lines)
        timing["wrapped_s"] = record["wrap"].get("stage_seconds")
        if record["wrap"].get("refused"):
            return _not_wrapped(ws, spec, record)
    if kept is None:
        # (kept from here on: the build after a stop, or on a bigger machine, goes on from this wall)
        (ws / SF.KEPT).write_text(json.dumps({"surface": surf, "wrap": record.get("wrap")}, default=float))

    def _core() -> None:
        _floor_mend(ws, spec, record)
        HB.prepare(ws, spec, record, stage=_stage, threads=threads)
        if not wrapped:
            CNT.check(spec, record)
    p = None
    if not (wrapped and WRP.past_limit(ws, spec, record, log_lines)):
        p = SF.run(ws, spec, record, route_fn=_route, prepare=_core, bashrc=bashrc, threads=threads, log_lines=log_lines)
    timing["hexcore_s"] = (record.get("hexcore") or {}).get("seconds")
    built = {"route": p["route"], "why": "the way the plan asked, built once"} if p is not None else None
    record["pick"] = dict(built) if built else {"route": None, "why": None}
    if built is not None and (record.get("floor_mend") or {}).get("words"):
        record["pick"]["floor_mend_words"] = record["floor_mend"]["words"]
    if not record.get("spot"):                  # (a build with a stop keeps its cubes: the next one goes on from them)
        shutil.rmtree(ws / HX.CORE_DIR, ignore_errors=True)
        for f in (HX.JOIN_FILE, SF.KEPT, WSP.JOINED, WSP.KEPT):
            (ws / f).unlink(missing_ok=True)
    if record.get("hexcore"):
        # LAD-cfd-24: which filler delivered the mesh and why, with its cells by type (the run's row)
        record["filler"] = HB.filler_record(record, p)
    q: dict = {}
    rc = 1
    if p is not None and built is not None:
        rc = 0
        q = dict(p["quality"]) if isinstance(p.get("quality"), dict) else {}
        # LAD-cfd-tmp63: rooms inside the body behind openings a few cells wide - measured and told, never cut out
        rooms = _narrow_rooms(ws, spec, record.get("wrap"))
        if rooms:
            record["enclosed_air"] = rooms
        # LAD-cfd-tmp83: the skewed faces squared up where they were, said with the mesh
        mended = p.get("skew_mend")
        skew_words = _skew_words([mended])
        got_steep = mended.get("band_mend") if isinstance(mended, dict) else None
        steep: dict = got_steep if isinstance(got_steep, dict) else {}
        skew_words = " ".join(w for w in (skew_words, steep.get("words") if steep.get("changed") else "") if w)
        if skew_words:
            record["pick"]["skew_words"] = skew_words
        if p.get("sharp_edge_words"):
            # LAD-cfd-tmp84: where the layers end before a sharp edge, said with the mesh
            record["pick"]["sharp_edge_words"] = str(p["sharp_edge_words"])
        if spec.get("box_patches"):
            # LAD-cfd-912: the box's inlet, outlet, sides and top in place of the one far-field patch
            from meshpipeline.engines.bodyfit.box_patches import split_far_patch
            record["box"] = split_far_patch(ws / "constant" / "polyMesh", spec)
        t = time.monotonic()
        q.update(_census(ws, spec))
        if spec.get("layer_groups"):
            # CFDREQ-64: the delivered mesh's stack told where it was asked (the gates and the words read these)
            from meshpipeline.engines.bodyfit.bodyfit_mesh import group_cover
            q.update(group_cover(ws, spec))
        # CFDREQ-908: what the mesh is made of, by cell kind
        from meshpipeline.engines import cell_census as CC
        q["cell_census"] = CC.census(q)
        # LAD-cfd-tmp11: the kinds by volume too (the band's many small cells make a share by count mislead)
        from meshpipeline.engines.cfd_cell_measures import kind_volume_shares
        vshare = kind_volume_shares(ws)
        if vshare:
            q["cell_census_volume_pct"] = vshare
            if isinstance(record.get("filler"), dict):
                # LAD-cfd-tmp23: the filler's line says the cubes' share of the volume first
                record["filler"]["volume_pct"] = dict(vshare)
                record["filler"]["sentence"] = HX.filler_words(record["filler"])
        # its prisms are the wall layers and its cubes the fill: the result's line and engine name say so (CC.line)
        q["cell_census_layered"] = True
        timing["layer_census_s"] = round(time.monotonic() - t, 1)
        bare = P.no_layer_words(q.get("layer_area_any_pct"))
        record["pick"]["no_layer_words"] = bare
        # LAD-cfd-tmp39: a stack built thin over most of the wall is said as a problem to fix, never only as a figure
        thin = P.thin_layers_words(q.get("layer_built"))
        if spec.get("layer_groups"):
            # CFDREQ-64: layers on chosen faces are judged per group, on its own faces against its own stack
            from meshpipeline.engines.bodyfit.bodyfit_mesh import group_thin_words
            thin, q["layer_built_groups"] = group_thin_words(ws, spec)
        if thin:
            record["pick"]["thin_layers_words"] = thin
        from meshpipeline.engines.layer_census import y_plus_words
        if str(spec.get("layer_treatment") or "") == "functions" and (told := y_plus_words(q.get("layer_y_plus") or {})):
            # LAD-cfd-tmp11: a wall-function stack whose first cell is in the band on too little of the wall: told with the
            # result, never a refusal
            record["pick"]["y_plus_words"] = told
        q["bodyfit"] = {"route": built["route"], "why": built["why"], "no_layer_words": bare,
                        "routes": record["routes"], "filler": record.get("filler"),
                        # ENG-14: what the wall stage mended (triangles, the largest move in mm and in wall cells)
                        "wall_mend": (record.get("surface") or {}).get("wall_clean")}
        if wrapped:
            if isinstance(p.get("first_cells"), dict):
                # CFDREQ-56: the first cells and the layers as built on this wall, against the ask
                record["wrap"]["first_cells"] = p["first_cells"]
            # WRAP-6: a mesh built on a wrapped wall says so, with its own numbers, wherever the mesh's record goes
            q["wrap"] = WRP.delivered(record)
        # (a count asked sets the sizes itself, and its own row says what came of it)
        past = {} if spec.get(CNT.KEY) else P.past_ceiling(spec, q.get("cells"))
        if past:
            record["past_cell_ceiling"] = q["bodyfit"]["past_cell_ceiling"] = past
        (ws / QUALITY_FILE).write_text(json.dumps(q, default=str))
        record["built"] = {"route": built["route"], "cells": q.get("cells")}
    timing["total_s"] = round(time.monotonic() - t0, 1)
    record["timing"] = timing
    if built is None:
        # LAD-cfd-tmp70: NO RUN ENDS WITHOUT A REASON - with no mesh written, each route's own why goes first in the
        # builder's output (it read only "constant/polyMesh is incomplete" before: 55 sweep runs left no reason)
        record["no_mesh_why"] = (record.get("spot") or {}).get("why") or no_mesh_why(record)
        log_lines.insert(0, f"[BODYFIT_NO_MESH] {record['no_mesh_why']}")
    (ws / REPORT_FILE).write_text(json.dumps(record, indent=1, default=str))
    (ws / TIMING_FILE).write_text(json.dumps(timing))
    tail = ""
    if (ws / LOG_FILE).exists():
        tail = "\n".join((ws / LOG_FILE).read_text(errors="replace").splitlines()[-40:])
    out = describe_native_result(returncode=rc, args=[MODULE], stage="bodyfit",
                                 output="\n".join([*log_lines, tail]).strip())
    if q:
        out["quality"] = q
    mem = [r for r in record["routes"] if r.get("stopped") == "memory"]
    if built is None and mem:
        # nothing built and a route was stopped for memory: the run says so, so the same case may run one machine up
        # (contracts/native_time RUN-3)
        out["out_of_memory"] = True
        out["used_gib"] = max(float(r.get("used_gib") or 0.0) for r in mem)
    out["timing"] = timing
    out["bodyfit"] = record
    return out


__all__ = ["REVIEW_STL", "REPORT_FILE", "retype_walls", "review_geometry_stls", "run_cartesian_mesh",
           "stage_part", "tessellate_to_stl"]
