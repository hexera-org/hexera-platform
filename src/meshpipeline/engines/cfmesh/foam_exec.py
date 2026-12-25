# Responsibility: Run OpenFOAM commands for cfMesh with a bounded, secret-scrubbed environment.
# Boundaries: checkMesh is stopped on no sign of life, never at a time, and parse-time code directives are refused before any mesher starts.
from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.contracts.native_time import STALL_WINDOW_S
from meshpipeline.engines import check_stops
from meshpipeline.engines.checkmesh_validity import (
    CheckUnfinished,
    fatal_defects,
    read_whole,
    stopped_words,
    with_faults,
)
from meshpipeline.sandbox.safe_exec import run_guarded

logger = logging.getLogger(__name__)

_DEFAULT_BASHRC = rtcfg.OPENFOAM_BASHRC   # single source of truth (env-overridable there)

# The pre-execution guard is ONE authoritative implementation (sandbox.foam_case_guard) shared by
# every OpenFOAM-family bundle, so a security check can never drift between engines. It scans BOTH
# system/ and constant/ and refuses every executable/include/library-loading construct (#codeStream,
# #calc, #system, #include*, libs, dynamicCode …). This bundle re-exports it under the name every
# runner + dispatch already call, so there is no second copy of the logic here.
from meshpipeline.sandbox.foam_case_guard import scan_case_dicts  # noqa: F401  (bundle re-export)


def _foam_env() -> dict:
    from meshpipeline.sandbox.safe_exec import scrubbed_subprocess_env
    return scrubbed_subprocess_env()


# #
# checkMesh  (native - quality report + fatal-only verdict)
# #
_CM = {
    "cells": re.compile(r"cells:\s+(\d+)"),
    "faces": re.compile(r"faces:\s+(\d+)"),
    "hexahedra": re.compile(r"hexahedra:\s+(\d+)"),
    "polyhedra": re.compile(r"polyhedra:\s+(\d+)"),
    "max_non_ortho": re.compile(r"non-orthogonality Max:\s+([\d.]+)"),
    "max_skewness": re.compile(r"[Mm]ax skewness\s*=\s*([\d.eE+-]+)"),
    # checkMesh prints "N highly skew faces detected" ONLY when some exceed the threshold.
    # The COUNT (not the max) is what tells production-grade from broken: a handful of skewed
    # faces localized at a wing-body junction (out of millions) is normal + solvable; the single
    # worst value is not representative. Absent pattern ⇒ zero skewed faces.
    "skew_faces": re.compile(r"(\d+)\s+highly skew faces"),
}


def check_mesh(workspace, *, bashrc: str = _DEFAULT_BASHRC, region: str = "") -> dict:
    ws = Path(workspace)
    # A measurement taken WHERE THE MESH WAS BUILT wins, because here it may be impossible:
    # on the Cloud Run path the mesh is built in a container that has checkMesh and read back
    # by a worker that does not. native._run_cartesian_mesh_local writes this file next to the
    # polyMesh it measured; it arrives with it (same contract as engines/snappy/foam_exec).
    if not region:
        cached = ws / "mesh_quality.json"
        if cached.is_file():
            try:
                measured = json.loads(cached.read_text())
                if isinstance(measured, dict) and measured:
                    return with_faults(measured)
            except (OSError, ValueError):
                logger.warning("mesh_quality.json unreadable; measuring locally instead")
    reason = scan_case_dicts(ws)
    if reason:
        return {"mesh_ok": False, "fatal": [f"case dicts rejected: {reason}"],
                "skew_faces": 0, "skew_fraction": 0.0}
    _reg = f" -region {region}" if region else ""
    cmd = f"source {bashrc} >/dev/null 2>&1 && checkMesh -constant{_reg}"
    from meshpipeline.engines.binary_twin import binary_twin
    log = ws / f"log.checkMesh{region and '.' + region}"
    log.unlink(missing_ok=True)
    try:
        # (it runs while it gives a sign of life: a clock of ours would throw the check of a big mesh away)
        with binary_twin(ws, bashrc=bashrc, region=region) as case:
            proc = run_guarded(["bash", "-lc", cmd], cwd=str(case), env=_foam_env(),
                               capture_output=True, text=True, stall_s=STALL_WINDOW_S)
        log.write_text((proc.stdout or "") + (proc.stderr or ""), encoding="utf-8")
        out = read_whole(proc)
    except (CheckUnfinished, subprocess.TimeoutExpired, OSError) as exc:
        # THE MESH STANDS AND ITS CHECK IS WHAT FAILED: said as that, with how it ended, never as a mesh without fault
        if isinstance(exc, subprocess.TimeoutExpired):
            log.write_text(str(exc.output or ""), encoding="utf-8")
            words = stopped_words(exc)
        else:
            words = str(exc) if isinstance(exc, CheckUnfinished) else f"checkMesh could not be started: {exc}"
        logger.warning("check_mesh: %s", words)
        return check_stops.unfinished(words)
    q: dict = {"mesh_ok": "Mesh OK" in out}
    for k, pat in _CM.items():
        m = pat.search(out)
        if m:
            v = m.group(1)
            q[k] = float(v) if any(c in v for c in ".eE") else int(v)
    q["fatal"] = fatal_defects(out)
    # skewness LOCALIZATION: fraction of faces flagged skewed. A production external-aero mesh has
    # a few skewed faces at the wing-body junction (a known limit of octree-hex+prism meshers) and
    # is fully solvable; this fraction - not the single worst value - is the honest quality signal.
    q.setdefault("skew_faces", 0)
    q["skew_fraction"] = (q["skew_faces"] / q["faces"]) if q.get("faces") else 0.0
    if not region:
        # every check it failed with its places (the spots Opus fixes): evidence, never a verdict
        check_stops.tell(q, ws, out, bashrc=bashrc)
    mr = re.search(r"Number of regions:\s*(\d+)", out)
    if mr:
        # Region count is INFORMATION, not a hard gate. A disconnected region is a defect
        # for single-region flow, but LEGITIMATE for multi-region simulations (conjugate
        # heat transfer = solid + fluid regions by design). Whether 2+ regions is wrong
        # depends on the user's request - that's the reviewer's judgment, not a blind gate.
        # The fatal gate stays reserved for universally-invalid defects.
        q["regions"] = int(mr.group(1))
    mb = re.search(r"Overall domain bounding box \(([-\d.eE+\s]+?)\)\s*\(([-\d.eE+\s]+?)\)", out)
    if mb:
        try:
            mn = [float(x) for x in mb.group(1).split()]
            mx = [float(x) for x in mb.group(2).split()]
            if len(mn) == 3 and len(mx) == 3:
                q["bounds"] = mn + mx  # [xmin,ymin,zmin,xmax,ymax,zmax] of the ACTUAL mesh
        except Exception:
            pass
    return q


def export_volume_vtk(workspace, *, bashrc: str = _DEFAULT_BASHRC) -> str:
    """The volume file of a finished mesh, from foamToVTK. CheckUnfinished, with how it ended, when it left none."""
    from meshpipeline.contracts.native_time import STALL_WINDOW_S, wall_for
    from meshpipeline.engines.checkmesh_validity import ended_words
    ws = Path(workspace)
    reason = scan_case_dicts(ws)
    if reason:
        raise CheckUnfinished(f"foamToVTK was not started: {reason}")
    cmd = f"source {bashrc} >/dev/null 2>&1 && foamToVTK -constant -noFaceZones"
    try:
        proc = run_guarded(["bash", "-lc", cmd], cwd=str(ws), env=_foam_env(),
                           capture_output=True, text=True, timeout=wall_for(ws), stall_s=STALL_WINDOW_S)
    except subprocess.TimeoutExpired as exc:
        raise CheckUnfinished(stopped_words(exc, tool="foamToVTK")) from exc
    hits = sorted(ws.glob("VTK/**/internal.vtu"))
    if proc.returncode != 0 or not hits:
        raise CheckUnfinished(ended_words(proc, "foamToVTK") + ("" if hits else "; it left no volume file"))
    return str(hits[0].relative_to(ws))
