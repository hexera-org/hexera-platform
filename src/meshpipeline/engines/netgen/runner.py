# Responsibility: Run a Netgen plan once where the mesh is built (the mesh image) and deliver an OpenFOAM case measured the way every polyMesh engine is measured; and give the pipeline the engine's runtime names.
# Owns: the native run (netgen_mesh.py under the netgen interpreter, gmshToFoam, the wall retype, checkMesh, the passage measure, the layer census, the volume export), its time and its record.
# Boundaries: no plan is chosen here (engines/netgen/plan.py), nothing is staged here (engines/netgen/staging.py); the OpenFOAM-family finalize, quality reading and solvability are the bundle's engine-local copies of cfMesh's.
# Collaborates with: engines/dispatch.py (_run_netgen_local), engines/netgen/adapter.py (forwards here), engines/netgen/finalize.py (cfMesh's, engine-local; calls back by name: check_mesh, write_manifest, read_stl_solids, inspect_stl, build_review_msh, review_geometry_stls).
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
from pathlib import Path

from meshpipeline.cad.cad_tessellate import tessellate_to_stl as _cad_tessellate_to_stl

# THE ENGINE'S DECLARED NAMESPACE (as in engines/cfmesh/cfmesh_runner.py): the finalize resolves
# these by name off the engine it is handed, so each import below is used at run time.
from meshpipeline.cad.stl_io import inspect_stl, read_stl_solids  # noqa: F401
from meshpipeline.engines.manifest import write_manifest  # noqa: F401
from meshpipeline.engines.netgen.finalize import finalize  # noqa: F401  (engine-adapter seam)
from meshpipeline.engines.netgen.foam_exec import (  # noqa: F401
    _DEFAULT_BASHRC,
    _foam_env,
    check_mesh,
)
from meshpipeline.engines.netgen.netgen_mesh import RUN_FILE
from meshpipeline.engines.netgen.solvability import check_solvability  # noqa: F401  (engine-adapter seam)
from meshpipeline.engines.netgen.staging import FLUID_BOUNDARY, stage_declared  # noqa: F401
from meshpipeline.render.review_artifacts import build_review_msh  # noqa: F401
from meshpipeline.sandbox.safe_exec import run_guarded, scrubbed_subprocess_env

logger = logging.getLogger(__name__)

name = "netgen"

#: the volume file netgen_mesh.py writes and gmshToFoam reads
VOLUME_MSH = "mesh_volume.msh"
#: beside the mesh: the native run's record (the plan, how far it came, the stop, the times)
REPORT_FILE = "netgen_report.json"
QUALITY_FILE = "mesh_quality.json"
TIMING_FILE = "mesh_timing.json"
LOG_FILE = "log.netgen"
#: the interpreter that has netgen (the mesh image's isolated env, Dockerfile), else the
#: netgen-python shim on PATH
NETGEN_PYTHON = "/opt/netgen-env/bin/python"
SCRIPT = Path(__file__).with_name("netgen_mesh.py")
#: the passage measure's budget: a tetrahedral wall carries more faces than a hex mesher's, and the
#: default budget abandoned the carotid's measure at 31 s
PASSAGE_BUDGET_S = 600.0
_POLYMESH = ("points", "faces", "owner", "neighbour", "boundary")


def stage_part(geom_path, ws, *, prepared, stage_timeout_s: float | None = None) -> None:
    """The CAD as uploaded beside the case, and as every flow run keeps it (cad/flow_cad: with its unit)."""
    from meshpipeline.cad.flow_cad import stage_cad
    shutil.copy2(geom_path, Path(ws) / "geometry.step")
    stage_cad(geom_path, ws, prepared)


def tessellate_to_stl(geom_path, out_stl, *, context=None, prepared=None,
                      stage_timeout_s: float | None = None):
    """The engine seam's tessellation (engines/base.EngineBundle.tessellate_to_stl): every keyword the seam
    passes is accepted. `stage_timeout_s` is accepted and ignored, as cad_tessellate's own is - the staging
    that calls this already runs under its own clock (dev-areen 11 Nov, job ae3a6f47: without it every Netgen
    run stopped in staging with a TypeError, before any plan)."""
    from meshpipeline.contracts.intake_formats import is_cad
    geom_path, out_stl = Path(geom_path), Path(out_stl)
    if is_cad(geom_path):
        shutil.copy2(geom_path, out_stl.parent / "geometry.step")
    return _cad_tessellate_to_stl(geom_path, out_stl, prepared=prepared)


def review_geometry_stls(workspace, internal_flow: bool = False) -> list:
    """The surface the reviewer navigates by: the staged fluid boundary, every patch a solid."""
    return [Path(workspace) / FLUID_BOUNDARY]


def netgen_python() -> str:
    if Path(NETGEN_PYTHON).exists():
        return NETGEN_PYTHON
    found = shutil.which("netgen-python")
    return found or NETGEN_PYTHON


def available() -> bool:
    """Whether this machine can run Netgen (the mesh image after the Dockerfile change)."""
    return Path(netgen_python()).exists()


def retype_walls(polymesh: Path, walls: list[str]) -> list[str]:
    """gmshToFoam writes every patch as `type patch`; the walls the plan names become `type wall`
    (the boundary_types gate holds them to it). Returns the patches changed."""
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
    """gmshToFoam adds a `defaultFaces` patch for faces no physical named; with none it is empty,
    and an empty patch nobody declared is noise in the contract - removed when it holds no faces."""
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


def _convert(ws: Path, *, bashrc: str, deadline: float) -> tuple[int, dict, str]:
    """Netgen's volume as an OpenFOAM mesh: (exit code, what cut it short, why there is no mesh or "")."""
    (ws / "constant").mkdir(exist_ok=True)
    log = ws / "log.gmshToFoam"
    log.unlink(missing_ok=True)
    rc, end = _run_to_its_end(["bash", "-lc", f"source {bashrc} >/dev/null 2>&1 && gmshToFoam {VOLUME_MSH}"], ws, log,
                              deadline=deadline, env=_foam_env())
    pm = ws / "constant" / "polyMesh"
    missing = [f for f in _POLYMESH if not (pm / f).is_file() or (pm / f).stat().st_size == 0]
    if rc == 0 and not missing:
        return 0, {}, ""
    why = str(end.get("why") or f"it ended with exit {rc}" + (f" and no {', '.join(missing)}" if missing else ""))
    return rc or 1, end, f"gmshToFoam, turning Netgen's cells into an OpenFOAM mesh: {why}" + _foam_said(log)


def _foam_said(log: Path) -> str:
    """What OpenFOAM stopped on, in its own words (the lines after FOAM FATAL ...), else the last it wrote; '' when it wrote none."""
    lines = [line.strip() for line in log.read_text(errors="replace").splitlines()]
    at = next((i for i, line in enumerate(lines) if "FOAM FATAL" in line), None)
    said = [line for line in lines[at + 1:at + 6] if line] if at is not None else []
    last = "" if said else _last_line(log)
    return f": {said[0][:300]}" if said else f"; the last it wrote: {last}" if last not in ("", "End") else ""     # (End: it was through)


def _measure(ws: Path, *, bashrc: str, walls: list[str], layers: int, timing: dict) -> dict:
    """checkMesh, the passage measure and the layer census, beside the mesh (as cfMesh's run does:
    the worker that finalizes has no OpenFOAM). A measure that could not be made is told, and the others still are."""
    t = time.monotonic()
    q = check_mesh(ws, bashrc=bashrc)
    timing["checkMesh_s"] = round(time.monotonic() - t, 1)
    told: list[str] = [str(x) for x in q.get("told") or []]
    try:
        from meshpipeline.engines.passage import passage_of_polymesh
        t = time.monotonic()
        q.update(passage_of_polymesh(ws, budget_s=PASSAGE_BUDGET_S))
        timing["passage_measure_s"] = round(time.monotonic() - t, 1)
    except Exception as exc:  # noqa: BLE001 - evidence, not a verdict
        logger.warning("netgen: passage measure failed; omitted", exc_info=True)
        told.append(f"The cells across the passages could not be counted ({type(exc).__name__}: {exc})"[:300])
    try:
        from meshpipeline.engines.layer_walls import of_case
        t = time.monotonic()
        q.update(of_case(ws, [{"name": w, "type": "wall"} for w in walls]))
        timing["layer_census_s"] = round(time.monotonic() - t, 1)
    except Exception as exc:  # noqa: BLE001
        logger.warning("netgen: layer census failed; omitted", exc_info=True)
        told.append(f"The layers on the wall could not be counted ({type(exc).__name__}: {exc})"[:300])
    return {**q, **({"told": told} if told else {})}




def run_cartesian_mesh(workspace, *, timeout: int, context=None) -> dict:
    """The uniform run seam: to the mesh executor (the mesh image runs _run_netgen_local, where
    Netgen and OpenFOAM are)."""
    from meshpipeline.contracts.mesh_execution import run_mesh
    return run_mesh(workspace, engine="netgen", timeout=timeout)


#: what Netgen prints when two triangles it holds for neighbours share no edge. It goes on from there without an end: 9 of
#: 9 runs that said it gave no mesh, the longest after 45 minutes (mesh hunt, 22 Dec)
LOST_LINE = b"Get neighbourpoints failed"


def _lost_on_the_surface(log: Path):
    """The watch of a run: a reason to stop as soon as its own part of the log holds LOST_LINE."""
    start = log.stat().st_size if log.exists() else 0

    def look(*_a, **_k) -> str | None:
        try:
            with open(log, "rb") as fh:
                fh.seek(start)
                return "it lost its way on the surface (two triangles it holds for neighbours share no edge) and was stopped there" if LOST_LINE in fh.read() else None
        except OSError:
            return None
    return look


def _run_to_its_end(cmd: list[str], ws: Path, log: Path, *, deadline: float, env: dict, watch=None) -> tuple[int, dict]:
    """One program, run to its end: (its exit code, {} or what cut it short: `why` in words, and the machine's own fields,
    stalled / timed_out / out_of_memory with used_gib and limit_gib). It has no clock of its own: silence for the stall
    window ends it, and the machine's own wall (`deadline`)."""
    from meshpipeline.contracts.native_time import STALL_WINDOW_S
    from meshpipeline.sandbox.safe_exec import MemoryExpired, StalledExpired, StoppedByWatch
    try:
        with log.open("a") as fh:
            rc = run_guarded(cmd, cwd=str(ws), env=env, stdout=fh, stderr=subprocess.STDOUT, stall_s=STALL_WINDOW_S,
                             timeout=max(30.0, deadline - time.monotonic()), **({"watch": watch} if watch else {})).returncode
    except StoppedByWatch as exc:
        return -1, {"why": exc.reason}
    except StalledExpired as exc:
        return -1, {"why": f"it printed nothing for {exc.silence_s / 60:.0f} minutes and was stopped", "stalled": True,
                    "timed_out": True}
    except MemoryExpired as exc:
        return -1, {"why": f"its machine was about to run out of memory ({exc.used_gib:.0f} of {exc.limit_gib:.0f} GiB in use)",
                    "out_of_memory": True, "used_gib": exc.used_gib, "limit_gib": exc.limit_gib}
    except subprocess.TimeoutExpired:
        return -1, {"why": "it was still at work when its machine's time was over", "timed_out": True}
    return rc, {"why": f"its process died (signal {-rc})", "signalled": True} if rc < 0 else {}


#: the steps of a run as the stop names them
SURFACE, VOLUME, CONVERT = "surface", "layers and volume", "to OpenFOAM"


def _netgen_said(log: Path) -> str:
    """The errors Netgen itself printed, each once, in its own words; "" when it printed none."""
    lines = log.read_text(errors="replace").splitlines() if log.exists() else []
    said = dict.fromkeys(line.strip() for line in lines if re.search(r"\berror\b", line, re.I))
    return "; ".join(list(said)[-4:])[:400]


def _run_netgen_local(workspace, *, timeout: int = 3600, bashrc: str = _DEFAULT_BASHRC,
                      **_ignored) -> dict:
    """THE PLAN BUILT ONCE (plan.py NG-5). A run that makes no mesh comes back with `stop`: the step, why and where; a mesh
    with invalid cells is kept, with the places of them in its quality file. What is done about either is Opus's."""
    from meshpipeline.sandbox.safe_exec import NativeOutcome, describe_native_result
    ws = Path(workspace)
    t0 = time.monotonic()
    deadline = t0 + float(timeout)
    timing: dict = {}
    spec_path = ws / "netgen_spec.json"
    if not spec_path.exists() or not (ws / FLUID_BOUNDARY).exists():
        return {"rc": 1, "timed_out": False,
                "log_tail": "netgen: no plan (netgen_spec.json) or no staged fluid boundary - "
                            "netgen was not started"}
    if not available():
        return {"rc": 127, "timed_out": False,
                "log_tail": f"netgen: {netgen_python()} is not in this mesh image - rebuild the mesh "
                            "image (Dockerfile: the netgen env)"}
    spec = json.loads(spec_path.read_text())
    walls = list(spec.get("walls") or ["wall"])
    for old in (RUN_FILE, QUALITY_FILE, VOLUME_MSH):
        (ws / old).unlink(missing_ok=True)
    shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)
    rc, end = _run_to_its_end([netgen_python(), str(SCRIPT), str(ws)], ws, ws / LOG_FILE, deadline=deadline,
                              env=scrubbed_subprocess_env({"OMP_NUM_THREADS": "1"}), watch=_lost_on_the_surface(ws / LOG_FILE))
    timing["netgen_s"] = round(time.monotonic() - t0, 1)
    ran = _said_of_the_run(ws)
    stop: dict = {}
    if rc == 0 and not (ws / VOLUME_MSH).exists():
        rc, end = 1, {"why": "it ended without an error and left no mesh"}
    if rc != 0:
        step = VOLUME if ran.get("step") == "volume" else SURFACE
        last = "" if ran.get("why") else _last_line(ws / LOG_FILE)
        why = str(end.get("why") or ran.get("why") or f"it ended by itself (exit {rc})" + ("" if last else " and said nothing"))
        why += f"; the last it wrote: {last}" if last else ""
        if end:
            why = f"Netgen, making {_MAKING[step]}: {why}"
        elif said := _netgen_said(ws / LOG_FILE):
            why += f"; Netgen said: {said}"
        if step == SURFACE:
            why += f"; the edge angle was {float(spec.get('feature_angle') or 30.0):g} degrees"
        if n := int(ran.get("edges_not_of_two") or 0):
            why += (f"; {n} edges of its surface do not join exactly two triangles, so it encloses no one space")
        stop = {"step": step, "why": why, "at_mm": [[1e3 * float(v) for v in p] for p in ran.get("at_m") or []]}
    else:
        t = time.monotonic()
        rc, end, why = _convert(ws, bashrc=bashrc, deadline=deadline)
        timing["gmshToFoam_s"] = round(time.monotonic() - t, 1)
        if why:
            stop = {"step": CONVERT, "why": why, "at_mm": []}
    q: dict = {}
    if not stop:
        retype_walls(ws / "constant" / "polyMesh", walls)
        _drop_empty_default(ws / "constant" / "polyMesh")
        q = _measure(ws, bashrc=bashrc, walls=walls, layers=int(spec.get("layers") or 0), timing=timing)
        q["netgen"] = {k: ran.get(k) for k in ("layers", "cells", "by_type")}
        q["told"] = [*(q.get("told") or []), *_surface_told(ran)]
        (ws / QUALITY_FILE).write_text(json.dumps(q, default=str))
    timing["total_s"] = round(time.monotonic() - t0, 1)
    record: dict = {"plan": {k: spec.get(k) for k in ("cells_across", "estimated_cells", "maxh_m", "h_narrow_m", "layers",
                                                      "first_layer_m", "layer_stack_m", "feature_angle", "notes")},
                    "run": {k: v for k, v in ran.items() if k != "at_m"}, "timing": timing, **({"stop": stop} if stop else {})}
    (ws / REPORT_FILE).write_text(json.dumps(record, indent=1, default=str))
    (ws / TIMING_FILE).write_text(json.dumps(timing))
    tail = "\n".join((ws / LOG_FILE).read_text(errors="replace").splitlines()[-60:]) if (ws / LOG_FILE).exists() else ""
    out = describe_native_result(
        returncode=rc, args=[netgen_python(), str(SCRIPT)], stage="netgen",
        output=(f"[netgen] stopped at {stop['step']}: {stop['why']}\n{tail}" if stop else tail).strip(),
        outcome=NativeOutcome.timed_out if end.get("timed_out") else
        NativeOutcome.failed if end and not end.get("signalled") else None)
    out.update({k: end[k] for k in ("stalled", "out_of_memory", "used_gib", "limit_gib") if k in end})
    if stop:
        out["stop"] = stop
        out["cells_planned"] = spec.get("estimated_cells")
    if q:
        out["quality"] = q
    out["timing"] = timing
    out["netgen"] = record
    return out


_MAKING = {SURFACE: "the surface's triangles", VOLUME: "the layers and the volume"}


def _last_line(log: Path) -> str:
    """The last line Netgen wrote, '' when it wrote none."""
    from meshpipeline.contracts.own_words import own_words
    try:
        return next((x.strip()[:300] for x in reversed(own_words(log.read_text(errors="replace")).splitlines()) if x.strip()), "")
    except OSError:
        return ""


def _said_of_the_run(ws: Path) -> dict:
    """What netgen_mesh.py wrote as it went (its RUN_FILE), {} when it never came to write."""
    try:
        return dict(json.loads((ws / RUN_FILE).read_text()))
    except (OSError, ValueError):
        return {}


def _surface_told(ran: dict) -> list[str]:
    """What was done to the triangles before Netgen read them, for the user: nothing when nothing was."""
    weld = dict((ran.get("naming") or {}).get("weld") or {})
    did = [f"{int(weld[k]):,} {words}" for k, words in (
        ("joined", f"corners closer than {1e3 * float(weld.get('joined_within_m') or 0.0):.2g} mm to another joined to it"),
        ("flat", "triangles with no height taken out, their neighbours closed over them"),
        ("dropped", "triangles written twice or with no area left out"),
        ("parted", "corners where two sheets of the wall touched set apart")) if int(weld.get(k) or 0)]
    return ["The surface Netgen read is the part's own but for: " + "; ".join(did)] if did else []


__all__ = ["FLUID_BOUNDARY", "REPORT_FILE", "VOLUME_MSH", "available", "retype_walls",
           "review_geometry_stls", "run_cartesian_mesh", "stage_declared"]
