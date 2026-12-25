# Responsibility: Run OpenFOAM commands for the body-fitted route with a bounded, secret-scrubbed environment.
# Boundaries: every command runs under its progress watch (INT-tmp48: stopped on a stall or a crawl, never at a time),
# and parse-time code directives are refused before any mesher starts.
# ENGINE-LOCAL copy of engines/netgen/foam_exec.py (each OpenFOAM-family bundle owns its stack; divergence allowed).
# The body-fitted route hands over a finished polyMesh (gmshToFoam), so the delivery, quality and solvability
# machinery is the OpenFOAM family's; comments that tell another engine's history are kept as they were.
from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.engines.checkmesh_validity import (
    CheckUnfinished,
    fatal_defects,
    read_whole,
    stopped_words,
    with_faults,
)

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
    # the other cell kinds (the hex core's rows count cubes, band tetrahedra and layer prisms, LAD-cfd-24)
    "prisms": re.compile(r"\bprisms:\s+(\d+)"),
    "pyramids": re.compile(r"\bpyramids:\s+(\d+)"),
    "tetrahedra": re.compile(r"\btetrahedra:\s+(\d+)"),
    "max_non_ortho": re.compile(r"non-orthogonality Max:\s+([\d.eE+-]+)"),
    "max_skewness": re.compile(r"[Mm]ax skewness\s*=\s*([\d.eE+-]+)"),
    # checkMesh prints "N highly skew faces detected" ONLY when some exceed the threshold.
    # The COUNT (not the max) is what tells production-grade from broken: a handful of skewed
    # faces localized at a wing-body junction (out of millions) is normal + solvable; the single
    # worst value is not representative. Absent pattern ⇒ zero skewed faces.
    "skew_faces": re.compile(r"(\d+)\s+highly skew faces"),
}
#: INT-tmp48: checkMesh's watch - no healthy log of it was measured, so the longest measured window (progress_watch
#: "mesher"), said as the mesh check
CHECK_KIND = "mesher"
CHECK_PLAIN = "mesh check"
#: how often a checkMesh run is looked at (seconds): each run is a few seconds, so the watch's own 5 s
#: step was up to half of it (LAD-cfd-tmp96: a local rework checks the mesh after every area)
FOAM_POLL_S = 1.0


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
    from meshpipeline.engines.watched_step import run_captured
    log = ws / f"log.checkMesh{region and '.' + region}"
    try:
        # INT-tmp48: checkMesh runs to its end while its log moves (one section after another); no clock stops it
        with binary_twin(ws, bashrc=bashrc, region=region) as case:
            out = read_whole(run_captured(["bash", "-lc", cmd], CHECK_KIND, log_path=log, cwd=case, env=_foam_env(),
                                          plain=CHECK_PLAIN, poll_s=FOAM_POLL_S))
    except (CheckUnfinished, subprocess.TimeoutExpired) as exc:
        # THE MESH IS KEPT, AND NOBODY CALLS IT SOUND: a check that never ended judges nothing, so it is a fault every
        # reader of `fatal` stops at, in the words of how it ended
        words = str(exc) if isinstance(exc, CheckUnfinished) else stopped_words(
            exc, log.read_text(errors="replace") if log.is_file() else "")
        facts = getattr(getattr(exc, "record", None), "facts", lambda **_k: None)(then="so the mesh is not checked")
        return {"mesh_ok": False, "fatal": [words], "failed_checks": 1, "check_unmeasured": True, "check_words": words,
                "failed_check_names": ["the mesh check did not finish"], **({"check_watch": facts} if facts else {}),
                **({"check_ran_out": {k: float(getattr(exc, k, 0.0) or 0.0) for k in ("used_gib", "limit_gib")}}
                   if getattr(exc, "out_of_memory", False) else {}),
                "skew_faces": 0, "skew_fraction": 0.0}
    q: dict = {"mesh_ok": "Mesh OK" in out}
    for k, pat in _CM.items():
        m = pat.search(out)
        if m:
            v = m.group(1)
            q[k] = float(v) if any(c in v for c in ".eE") else int(v)
    q["fatal"] = fatal_defects(out)
    # how many of checkMesh's checks failed (route A is delivered only with none, LAD-cfd-17)
    mf = re.search(r"Failed\s+(\d+)\s+mesh\s+checks", out)
    q["failed_checks"] = int(mf.group(1)) if mf else 0
    # ...and which, in checkMesh's own words (its "***" lines, the number stripped off)
    names = []
    for line in out.splitlines():
        t = line.strip()
        if t.startswith("***"):
            w = re.split(r"[,:=]", t.lstrip("*").strip(), maxsplit=1)[0].strip()
            if w and w[:80] not in names:
                names.append(w[:80])
    if names:
        q["failed_check_names"] = names
    # faces past checkMesh's 70-degree line: a warning to checkMesh, a corrector to the solver (LAD-cfd-17 weighs it)
    # (it counts those past 90 in a line of their own and not here: both are past 70)
    q["severe_non_ortho_faces"] = sum(int(n) for n in re.findall(
        r"Number of (?:severely non-orthogonal \(> 70 degrees\) faces|non-orthogonality errors):\s*(\d+)", out))
    # skewness LOCALIZATION: fraction of faces flagged skewed. A production external-aero mesh has
    # a few skewed faces at the wing-body junction (a known limit of octree-hex+prism meshers) and
    # is fully solvable; this fraction - not the single worst value - is the honest quality signal.
    q.setdefault("skew_faces", 0)
    q["skew_fraction"] = (q["skew_faces"] / q["faces"]) if q.get("faces") else 0.0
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
