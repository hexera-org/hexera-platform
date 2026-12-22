# Responsibility: Run blockMesh, surfaceFeatureExtract and snappyHexMesh and report the result.
# Boundaries: the native seam: it executes the real mesher and returns the shared result contract. It judges nothing.
from __future__ import annotations

import json
import logging
import os
import pathlib
import re
import shutil
import subprocess
import time as _time
from dataclasses import replace
from pathlib import Path

from meshpipeline.engines.mesher_cores import cores
from meshpipeline.engines.snappy.foam_exec import (
    _DEFAULT_BASHRC,
    _foam_env,
    scan_case_dicts,
)
from meshpipeline.engines.snappy_hexmesh import parse_layer_coverage
from meshpipeline.sandbox.safe_exec import (
    NativeOutcome,
    describe_native_result,
    run_guarded,
)

logger = logging.getLogger(__name__)

#: The FoamFile header a case dictionary opens with.
_HDR = ("FoamFile{{ version 2.0; format ascii; class {cls}; object {obj}; }}\n")

#: Wall seconds per native step (every stage, snappyHexMesh's own three phases, checkMesh, the
#: passage measure, foamToVTK, total) and the rank count, written beside the mesh and carried in
#: the result as `timing` - the record cfMesh and Netgen already keep under the same name.
TIMING_FILE = "mesh_timing.json"

#: snappyHexMesh's own clock for each phase, as its log prints it ("Mesh refined in = 12.3 s.").
_SNAPPY_PHASES = (("castellate_s", re.compile(r"Mesh refined in\s*=\s*([0-9.eE+-]+)\s*s")),
                  ("snap_s", re.compile(r"Mesh snapped in\s*=\s*([0-9.eE+-]+)\s*s")),
                  ("layers_s", re.compile(r"Layers added in\s*=\s*([0-9.eE+-]+)\s*s")))


def stage_timing(stages: list, snappy_log: str, *, ranks: int) -> dict:
    """{step: wall seconds} of one native run: each stage as it ran (a name run twice adds up),
    snappyHexMesh's castellate / snap / layer phases from its own log, and the rank count."""
    timing: dict = {"ranks": int(ranks)}
    for s in stages:
        name = getattr(s, "name", "") or "stage"
        words = str(getattr(s, "command", "")).split()
        if name == "mpirun" and "-np" in words and words.index("-np") + 2 < len(words):
            name = words[words.index("-np") + 2]       # `mpirun ... -np N <tool>`: the tool
        key = f"{name}_s"
        timing[key] = round(float(timing.get(key, 0.0)) + float(getattr(s, "dt_s", 0.0) or 0.0), 2)
    for key, pat in _SNAPPY_PHASES:
        hits = pat.findall(snappy_log or "")
        if hits:
            try:
                timing[key] = round(float(hits[-1]), 1)
            except ValueError:
                pass
    return timing


def _measure(ws: Path, bashrc: str, out: dict, timing: dict) -> None:
    """checkMesh (+ the passage measure on internal flow) on the finished mesh, into
    `out["quality"]` and mesh_quality.json beside it; seconds into `timing`. Never raises."""
    # QUALITY IS MEASURED HERE, beside the mesh, and travels home in the result. The worker
    # carries no OpenFOAM, so a checkMesh there came back empty on every Cloud Run mesh (`cells=None`
    # in every log line, the reviewer refusing for missing `max_non_ortho` evidence after a mesh
    # had been built and paid for). The mesh is here, the binary is here.
    try:
        from meshpipeline.engines.snappy.foam_exec import check_mesh
        t1 = _time.monotonic()
        q = check_mesh(ws, bashrc=bashrc)
        timing["checkMesh_s"] = round(_time.monotonic() - t1, 1)
        if not q:
            return
        # cells across the local passage at every wall point (internal flow):
        # flow_gates.resolution_floor holds 12 at the narrowest wall
        try:
            from meshpipeline.engines.passage import passage_of_polymesh
            from meshpipeline.engines.workspace_facts import read_flow_topology
            # the fact the driver ships in the payload (drivers.REMOTE_WORKSPACE_FACTS); read
            # through the one reader, so a workspace without it is "not internal" rather than a
            # traceback after every mesh
            if read_flow_topology(ws) == "internal":
                t2 = _time.monotonic()
                q.update(passage_of_polymesh(ws))
                timing["passage_measure_s"] = round(_time.monotonic() - t2, 1)
        except Exception:  # noqa: BLE001 - evidence, not a verdict
            logger.warning("passage measure after meshing failed; omitted", exc_info=True)
        out["quality"] = q
        # Beside the mesh, not just in the return value: finalize, solvability and the judge
        # read it on the far side, and a file travels home with the mesh it describes.
        (ws / "mesh_quality.json").write_text(json.dumps(q, default=str))
    except Exception:  # noqa: BLE001 - a measurement must never lose a finished mesh
        logger.warning("checkMesh after meshing failed; quality omitted", exc_info=True)


def _export_volume_timed(ws: Path, bashrc: str) -> float:
    """foamToVTK's volume export beside the mesh (the reviewer slices it; the worker has no
    OpenFOAM to write it); its wall seconds. Never raises."""
    t0 = _time.monotonic()
    try:
        from meshpipeline.engines.snappy.foam_exec import export_volume_vtk
        if export_volume_vtk(ws, bashrc=bashrc):
            logger.info("volume VTK exported beside the mesh for review")
    except Exception:  # noqa: BLE001 - an export must never lose a finished mesh
        logger.warning("foamToVTK after meshing failed; the reviewer will have no volume to "
                       "slice", exc_info=True)
    return round(_time.monotonic() - t0, 1)


def run_snappy(workspace, *, context=None, bashrc: str = _DEFAULT_BASHRC,
               timeout: int = 1800) -> dict:
    reason = scan_case_dicts(workspace)
    if reason:
        return {"rc": -2, "timed_out": False, "log_tail": f"REJECTED: {reason}",
                "layer_coverage": 0.0, "per_patch_layers": {}}
    from meshpipeline.contracts.mesh_execution import run_mesh
    result = run_mesh(workspace, engine="snappy", timeout=timeout)
    # A cloud FAILURE dict carries only {rc, timed_out, log_tail}; guarantee the layer keys
    # the snappy path reads so a dispatch failure degrades cleanly (no KeyError downstream).
    result.setdefault("layer_coverage", 0.0)
    result.setdefault("per_patch_layers", {})
    return result


def _snappy_result(ws: Path, rc: int, timed_out: bool, snappy_log: str,
                   *, stages: list | None = None, stage_note: str = "",
                   benign: dict | None = None) -> dict:
    tail = "\n".join((snappy_log or "").splitlines()[-30:]) if snappy_log else ""
    cov = parse_layer_coverage(snappy_log)
    # The shared reading first, then this bundle's own layer facts on top. A signal is named
    # here exactly as it is for every other engine, because the seam does not know the engine.
    result = describe_native_result(
        returncode=rc, args=["bash", "-lc", "snappyHexMesh"],
        stage=stage_note or "snappyHexMesh", output=tail,
        outcome=NativeOutcome.timed_out if timed_out else None)
    result.update({"layer_coverage": cov["overall_pct"], "per_patch_layers": cov["per_patch"],
                   "stages": [s.to_dict() if hasattr(s, "to_dict") else s for s in (stages or [])],
                   "stage_note": stage_note, "benign": benign})
    return result


def _foam_version(bashrc: str) -> str:
    try:
        out = subprocess.run(["bash", "-lc", f"source {bashrc} >/dev/null 2>&1 && "
                              "printf %s \"$WM_PROJECT_VERSION\""],
                             capture_output=True, text=True, timeout=30, env=_foam_env())
        return (out.stdout or "").strip()
    except Exception:  # noqa: BLE001 - version context is diagnostic, never fatal
        return ""


def _cgroup_value(path: str) -> str:
    try:
        return pathlib.Path(path).read_text().strip()
    except OSError:
        return ""


def _container_cpus(fallback: int) -> int:
    """CPUs this container may actually use, not the host's core count.

    cpu.max (v2) and cfs_quota_us (v1) express a QUOTA, which no affinity mask reflects:
    Cloud Run hands the process a wide mask and then throttles it. Reading the quota is
    the only way to see the limit the job was actually configured with.
    """
    raw = _cgroup_value("/sys/fs/cgroup/cpu.max")           # v2: "<quota> <period>" or "max ..."
    if raw:
        parts = raw.split()
        if len(parts) == 2 and parts[0] != "max":
            try:
                return max(1, int(float(parts[0]) / float(parts[1])))
            except (ValueError, ZeroDivisionError):
                pass
    quota = _cgroup_value("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")   # v1
    period = _cgroup_value("/sys/fs/cgroup/cpu/cpu.cfs_period_us")
    try:
        q, per = int(quota), int(period)
        if q > 0 and per > 0:
            return max(1, q // per)
    except ValueError:
        pass
    return fallback


def _container_mem_bytes() -> int:
    for path in ("/sys/fs/cgroup/memory.max",                      # v2
                 "/sys/fs/cgroup/memory/memory.limit_in_bytes"):   # v1
        raw = _cgroup_value(path)
        if raw and raw != "max":
            try:
                v = int(raw)
                # v1 reports a sentinel near 2**63 when unlimited.
                if 0 < v < (1 << 62):
                    return v
            except ValueError:
                pass
    return 0


#: TIME-tmp1, THE KEPT PASS: a snappyHexMesh run stopped by its time after it wrote its SNAPPED mesh (the castellated
#: cells snapped to the wall, no layers yet) hands that mesh back - a real, body-fitted mesh, its missing layers a note -
#: instead of nothing. The castellated mesh alone (a staircase wall) and blockMesh's background box are never kept.
#: Measured (fb8 lab, 4 Dec): both owner shapes' snapped meshes (4.28 M and 4.39 M cells) were on disk 10 and 15 min
#: before the clock stopped their layer stage, and both runs ended with no mesh.
RULE_KEPT_PASS = "TIME-tmp1"  # noqa: S105 - a rule id, not a password
#: the time the kept mesh's reassembly may take after the stop (reconstructParMesh of a few million cells: about a minute)
KEPT_PASS_S = 600


def kept_snapped_phase(ws: Path, log_text: str, *, ranks: int) -> dict | None:
    """The snapped mesh a stopped run left whole: {"time": where it is ("constant"), "cells": its
    count, "phase": "snapped"} - when the log says the snapped mesh was written in full (every "Writing mesh to time"
    has its "Wrote mesh in", and "Mesh snapped in" follows) and the layer stage did not finish. None otherwise."""
    import re
    if "Mesh snapped in" not in log_text or "Layers added in" in log_text:
        return None
    if log_text.count("Writing mesh to time") != log_text.count("Wrote mesh in"):
        return None                                  # stopped while a mesh was being written: nothing whole to keep
    m = re.findall(r"Snapped mesh : cells:(\d+)", log_text)
    cells = int(m[-1]) if m else 0
    if cells <= 0:
        return None
    # the last whole stage was moved to constant/ when the run ended (engines/snappy/stages.collect)
    first = ws / "processor0" if ranks >= 2 else ws
    if not (first / "constant" / "polyMesh" / "owner").exists():
        return None
    return {"rule": RULE_KEPT_PASS, "phase": "snapped", "time": "constant", "cells": cells}


def _rank_count(*, gib_per_rank: float = 3.0) -> int:
    """How many MPI ranks this container runs: one on each real core it has (RUN-21, engines/mesher_cores), fewer when
    its MEMORY holds fewer.

    Two bugs lived in the one-liner this replaces (`min(os.cpu_count() or 1, 12)`):

    os.cpu_count() reports the HOST's cores and ignores the cgroup quota entirely, so a
    4-vCPU Cloud Run job ran `-np 5` and an 8-vCPU job ran `-np 10` - every rank
    oversubscribed, with `--oversubscribe` hiding it rather than failing.

    And CPU was the wrong budget to begin with. Every snappy rank carries its own copy of
    the surface and its mesh partition, so total memory grows with rank count. Doubling
    the machine doubled the ranks and left memory-per-rank flat, which is why a 16 GiB job
    was OOM-killed at the same stage an 8 GiB one was. Ranks must be capped by memory or
    buying a bigger container buys nothing.
    """
    # REPEATABLE (engines/determinism.py): the rank count decides how snappy cuts the domain,
    # so it comes from the job's configuration (its CPU quota, or a pinned value), never from
    # the host it lands on; memory may only lower it, and the stamp says when it did.
    from meshpipeline.engines import determinism as det
    quota = _container_cpus(0) or None
    ranks, basis = det.snappy_ranks(quota, _container_mem_bytes(), gib_per_rank=gib_per_rank,
                                    hard_max=cores("snappy", quota or os.cpu_count() or 1),
                                    host_cpus=os.cpu_count())
    det.note_setting("snappy_ranks", ranks, basis)
    det.note_setting("snappy_decomposition", det.SNAPPY_DECOMPOSITION if ranks >= 2 else "serial")
    return ranks


def _run_snappy_local(workspace, *, bashrc: str = _DEFAULT_BASHRC,
                      timeout: int = 1800) -> dict:
    from meshpipeline.contracts.native_time import STALL_WINDOW_S
    from meshpipeline.engines.snappy import parallel_stages as ps
    from meshpipeline.engines.snappy import stages as ST
    from meshpipeline.sandbox.safe_exec import MemoryExpired, StalledExpired, StoppedByWatch

    ws = Path(workspace)
    nproc = _rank_count()
    attempt_started = _time.time()          # (before a kept mesh is put back: that mesh is this run's then)
    # GO ON FROM A KEPT STAGE (engines/snappy/stages): a case that carries a plan starts from the mesh a build before it
    # kept, on the ranks that mesh was cut for; without that mesh here it is made from the start, said
    plan = ST.plan_of(ws)
    start, areas = str(plan.get("from") or ""), list(plan.get("areas") or [])
    stage_words = ""
    if start == ST.FINISHED:
        if not ST.finished_back(ws):
            stage_words, start = "the finished mesh of the build before was not here, so this one was made from the start", ""
    elif start:
        _r = ST.put_back(ws, start)
        if _r:
            nproc = _r
        else:
            stage_words = f"the {start} mesh of the build before was not here, so this one was made from the start"
            start = ""
    stages: list[ps.StageResult] = []
    # NO GUESSED TIME LIMIT (contracts/native_time): `timeout` is the WALL of the machine this runs
    # on, for the whole run - every stage shares it - and each stage is WATCHED: stopped only when
    # its log has not grown for the stall window. A slow snappy that is still refining, snapping or
    # adding layers is never cut (it was, at 2,400 s, and then re-planned smaller).
    wall_at = _time.monotonic() + float(timeout)
    stalled: list[str] = []
    oom: list[float] = []      # stopped before the machine ran out of memory (GiB in use then)
    kept_pass: list[dict] = []  # TIME-tmp1: the snapped mesh a run stopped by its time handed back

    # THE SIZE BRAKE (engines/size_brake): an external body's snappyHexMesh is stopped as
    # soon as its own log says the mesh is headed far past its cell budget - after castellation, or
    # after snapping and before the layer stage - and the driver re-plans the pass smaller
    oversize: list[dict] = []

    # A COUNT ASKED (engines/snappy/count_case): the sizes are set by it, corrected with the cells snappyHexMesh makes.
    # A build that goes on from a kept stage, or carries fixes, keeps the sizes of the build before it
    from meshpipeline.engines.snappy import count_case as CC
    from meshpipeline.engines.snappy import patch_names as PN

    def _as_this_run_needs(case: Path) -> None:
        """The case the count wrote again: its names and its layer record as this run set them before."""
        PN.hide(case)
        if "layered" in todo:
            ST.write_fields(case, True)
    count = None if start or plan else CC.drive(ws, written=_as_this_run_needs)

    def _brake_for(logname: str):
        if not logname.startswith("snappyHexMesh"):
            return None
        if count is not None:
            return count.watch(ws / logname)
        from meshpipeline.engines.size_brake import SizeBrake, case_budget, layer_counts_of
        from meshpipeline.engines.workspace_facts import read_flow_topology
        budget = case_budget(ws)
        if not budget or read_flow_topology(ws) == "internal":
            return None
        # RUN-12: judged again at castellation's end, on the castellated wall's own faces
        return SizeBrake(ws / logname, budget, case_dir=ws, layers=layer_counts_of(ws))

    def _sh(cmd: str, logname: str, *, name: str = "", authoritative: bool = True,
            expected: tuple[str, ...] = (), append: bool = False) -> ps.StageResult:
        full = f"source {bashrc} >/dev/null 2>&1 && {cmd}"
        t0 = _time.time()
        rc, timed_out = 0, False
        brake = _brake_for(logname)
        try:
            with (ws / logname).open("a" if append else "w") as fh:
                proc = run_guarded(["bash", "-lc", full], cwd=str(ws), env=_foam_env(),
                                   stdout=fh, stderr=subprocess.STDOUT,
                                   timeout=max(1.0, wall_at - _time.monotonic()),
                                   stall_s=STALL_WINDOW_S, watch=brake)
            rc = proc.returncode
        except StoppedByWatch:
            rc = -1
            if brake is not None and brake.tripped:
                oversize.append(dict(brake.tripped))
        except MemoryExpired as exc:
            rc, timed_out = -1, False
            oom.append(float(exc.used_gib))
        except StalledExpired:
            rc, timed_out = -1, True
            stalled.append(name or cmd.split()[0])
        except subprocess.TimeoutExpired:
            rc, timed_out = -1, True
        present = {p: (ws / p).exists() and (ws / p).stat().st_size > 0 for p in expected}
        s = ps.StageResult(name=name or cmd.split()[0], command=cmd, log=logname, rc=rc,
                           timed_out=timed_out, dt_s=round(_time.time() - t0, 2),
                           authoritative=authoritative, expected_outputs=expected,
                           outputs_present=present)
        stages.append(s)
        return s

    def _finish() -> dict:
        ST.write_format(ws, "ascii")
        ST.write_fields(ws, False)
        if authored:                      # (the case is left asking for the whole mesh, as it was written)
            (ws / "system" / "snappyHexMeshDict").write_text(authored)
        # RUN-15: the patches named like OpenFOAM groups get their own names back before anything reads the mesh
        PN.show(ws)
        log = ws / "snappyHexMesh.log"
        snap_log = log.read_text(errors="replace") if log.exists() else ""
        verdict = ps.classify(ws, stages, foam_version=_foam_version(bashrc),
                              attempt_started=attempt_started)
        out = _snappy_result(ws, verdict["rc"], verdict["timed_out"], snap_log,
                             stages=stages, stage_note=verdict["note"],
                             benign=verdict["benign"])
        # STUCK, not slow: the stage that made no progress for the stall window (the driver's
        # re-plan-smaller lever answers only this; a run stopped at the machine's wall still
        # working moves to a bigger machine instead - contracts/mesh_machine.off_the_wall)
        if stalled:
            out["stalled"] = True
            out["stalled_stage"] = stalled[-1]
        if oom:
            # OUT OF MEMORY, stopped cleanly (sandbox/safe_exec.MemoryExpired): one machine up
            out.update(out_of_memory=True, timed_out=False, used_gib=oom[-1])
        if oversize:
            # STOPPED BY THE SIZE BRAKE: headed far past the budget (its count, stage and ratio)
            out["oversize"] = oversize[-1]
        _launch = ps.launch_failure(snap_log) if out.get("rc") not in (0, None) else None
        if _launch:
            # THE PARALLEL RUN NEVER STARTED (OpenMPI's own words): no snappyHexMesh ran, so constant/polyMesh is
            # blockMesh's background box - never sent home as a mesh to be judged ("the wall came out with no
            # faces", job c06bb745), and the driver ends the attempt on this reason instead of re-planning it
            out["launch_failed"] = _launch
            shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)
            logger.error("snappy: %s", _launch)
        if kept_pass:
            # TIME-tmp1: the run was stopped by its time, and its snapped mesh is the mesh it hands back - a finished
            # run for every reader after this (no guard trip, no replay), its missing layers said by `kept_pass`
            out.update(kept_pass=dict(kept_pass[-1]), timed_out=False, rc=0, stopped_by_time=True)
        # quality and the volume export are measured HERE, beside the mesh (see _measure)
        timing = stage_timing(stages, snap_log, ranks=nproc)
        # THE STAGES KEPT (engines/snappy/stages): of a run that failed or came out with invalid cells, the good stages go
        # home for the build that fixes the spot; a sound mesh takes none with it
        made = (ws / "constant" / "polyMesh" / "owner").exists()
        if made:
            # THE VOLUME EXPORT RUNS BESIDE THE MEASUREMENT, not after it: foamToVTK and
            # checkMesh are both serial readers of the same finished mesh and write to
            # different places (VTK/ and constant/polyMesh/sets), so the slower one sets the
            # wall instead of the two adding up - 34 s + 34 s on a 3.5 M-cell car at 8 ranks.
            # The MEASURE stays on this thread: the passage measure's guard is a SIGALRM, which
            # only arms on the main thread (engines/passage.measure_deadline).
            from concurrent.futures import ThreadPoolExecutor
            t_m = _time.monotonic()
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="snappy-vtk") as pool:
                vtk = pool.submit(_export_volume_timed, ws, bashrc)
                _measure(ws, bashrc, out, timing)
                timing["foamToVTK_s"] = vtk.result()
            timing["measure_wall_s"] = round(_time.monotonic() - t_m, 1)
        q = out.get("quality") or {}
        fatal, skewed = bool(q.get("fatal")), int(q.get("skew_faces") or 0)
        if (ws / ST.CLOSED).is_file():
            out["faces_closed"] = json.loads((ws / ST.CLOSED).read_text())
        if fatal or skewed or out.get("rc") not in (0, None):
            t_k = _time.monotonic()
            if out.get("rc") not in (0, None):
                fault, before = next((s for s in ST.STAGES if s not in whole and s not in skipped), ""), 0
            elif start == ST.FINISHED:
                _was = ST.record_of(ws)
                fault, before = str(_was.get("fault") or "layered"), int(_was.get("skewed_before_layers") or 0)
            else:
                fault, before = ST.at_fault(ws, lambda c, l: _sh(c, l, authoritative=False).ok, fatal=fatal,
                                            skewed=skewed)
            out["stages_kept"] = ST.pack(ws, ranks=nproc, fault=fault, skewed_before_layers=before)
            out["fault_stage"], out["skewed_before_layers"] = fault, before
            if out.get("rc") not in (0, None) and start != ST.FINISHED:
                out["said"] = ST.last_words(snap_log)
            timing["keep_stages_s"] = round(_time.monotonic() - t_k, 1)
        else:
            ST.drop(ws)
        if stage_words:
            out["stage_words"] = stage_words
        timing["total_s"] = round(_time.time() - attempt_started, 1)
        out["timing"] = timing
        try:
            (ws / TIMING_FILE).write_text(json.dumps(timing))
        except OSError:
            pass
        logger.info("snappy native steps (s): %s", timing)
        return out

    def _merge_class_patches():
        # The renderer authors system/createPatchDict only when the layer policy split the wall
        # into synthetic class regions (see render_snappy_case): fold them back into the declared
        # wall so the delivered boundary is exactly the one the user signed. Authoritative - a
        # merge that fails would leave the contract unmet, which is a failed run either way.
        if (ws / "system" / "createPatchDict").exists():
            _sh("createPatch -overwrite", "createPatch.log",
                expected=("constant/polyMesh/boundary",))

    # RUN-15 (engines/snappy/patch_names): a patch named like an OpenFOAM group (a body wall named `wall`) is meshed
    # under a private name - OpenFOAM erases a group that shares a patch's name, and snappyHexMesh's leak-path step
    # needs the group `wall` - and gets its own name back in _finish
    if areas:
        (ws / "system" / "createPatchDict").unlink(missing_ok=True)
    PN.hide(ws)
    _d = ws / "system" / "snappyHexMeshDict"
    authored = _d.read_text() if _d.exists() and (start or areas) else ""
    whole: list[str] = []                 # the stages made whole by this run
    skipped = (list(ST.STAGES) if start == ST.FINISHED else list(ST.STAGES[:ST.STAGES.index(start) + 1]) if start else [])
    todo = [s for s in ST.STAGES if s not in skipped]
    if "layered" in todo and not ST.wants_layers(ws) and not any(int(a.get("layers") or 0) for a in areas):
        todo.remove("layered")

    def _snappy() -> ps.StageResult:
        """The stages still to make, each written to a time of its own; the wall split into the areas with their own
        layers between snapping and layers when the plan has them."""
        runs = ([[s for s in todo if s != "layered"], ["layered"]] if areas and "layered" in todo else [todo])
        cmd = "snappyHexMesh"
        if nproc >= 2:
            cmd = f"mpirun --allow-run-as-root --oversubscribe -np {nproc} snappyHexMesh -parallel"
        log, last = ws / "snappyHexMesh.log", None
        for k, ran in enumerate(r for r in runs if r):
            if ran == ["layered"] and areas:
                if start != "snapped":
                    ST.hold_current(ws, "snapped")
                try:
                    out_areas = ST.split(ws, areas, lambda c, l: _sh(c, l).ok)
                    logger.info("snappy: the wall split into areas with their own layers: %s", out_areas)
                except Exception as exc:  # noqa: BLE001 - said with the build
                    with (ws / "snappyHexMesh.log").open("a") as fh:
                        fh.write(f"\n{exc}\n")
                    stages.append(ps.StageResult(name="split", command="split", log="snappyHexMesh.log", rc=1,
                                                 timed_out=False, dt_s=0.0))
                    return stages[-1]
            if start or len(runs) > 1:
                ST.flags(ws, castellate="castellated" in ran, snap="snapped" in ran, layers="layered" in ran)
            before = log.read_text(errors="replace").count("Wrote mesh in") if k and log.exists() else 0
            last = _sh(cmd, "snappyHexMesh.log", append=bool(k))
            wrote = log.read_text(errors="replace").count("Wrote mesh in") - before
            got = ST.collect(ws, ran, len(ran) if last.ok else wrote, done=last.ok)
            whole.extend(got)
            if not last.ok:
                return last
            if got != ran:
                stages.append(ps.StageResult(name="snappyHexMesh", command=cmd, log="snappyHexMesh.log", rc=1,
                                             timed_out=False, dt_s=0.0))
                return stages[-1]
        ST.write_format(ws, "ascii")
        return last

    def _close() -> None:
        if plan.get("close"):
            ST.close_faces(ws, lambda c, l: _sh(c, l, authoritative=False).ok)

    if start == ST.FINISHED:              # (nothing is made again: its flagged faces closed, or the mesh as it is)
        _close()
        (ws / "mesh_quality.json").unlink(missing_ok=True)          # (measured again, on what is handed over)
        return _finish()
    # background grid + feature edges (fast, serial). A pre-parallel failure short-circuits.
    ST.write_format(ws, "binary")
    if "layered" in todo:
        ST.write_fields(ws, True)

    def _background() -> ps.StageResult | None:
        """The background grid, cut for the ranks: the stage that failed, else None."""
        for cmd, log, expected in ((() if start else (("blockMesh", "blockMesh.log", ("constant/polyMesh/points",)),))
                                   + ((("decomposePar -force", "decomposePar.log", ("processor0",)),) if nproc >= 2 and not start else ())):
            s = _sh(cmd, log, expected=expected)
            if not s.ok:
                return s
        return None

    def _not_this_one() -> None:
        """The cells just cut are another count's: what they left is gone, and nothing is judged on them."""
        stages[:] = [replace(s, authoritative=False, timed_out=False) for s in stages]
        for seen in (whole, stalled, oom):
            seen.clear()
        ST.drop(ws)
        for d in [*ws.glob("processor*"), *(ws / s for s in ("1", "2", "3"))]:
            shutil.rmtree(d, ignore_errors=True)

    if nproc >= 2:
        (ws / "system" / "decomposeParDict").write_text(
            _HDR.format(cls="dictionary", obj="decomposeParDict")
            + f"numberOfSubdomains {nproc}; method scotch;\n")
    if not _sh("surfaceFeatureExtract", "surfaceFeatureExtract.log").ok:
        return _finish()
    if count is not None and count.look_first():
        if _background() is None:
            ST.flags(ws, castellate=True, snap=False, layers=False)
            _sh(f"mpirun --allow-run-as-root --oversubscribe -np {nproc} snappyHexMesh -parallel" if nproc >= 2
                else "snappyHexMesh", "firstLook.log", name="first_look", authoritative=False)
        count.looked(ws / "firstLook.log")
        _not_this_one()
    while True:
        bad, sm = _background(), None
        if bad is None:
            sm = _snappy()
        if count is None or not count.off_count:
            break
        count.set_again()
        _not_this_one()
    if nproc >= 2:
        timed_out = bool(bad is not None and bad.timed_out)
        if sm is not None:
            timed_out = timed_out or sm.timed_out
            if sm.ok:
                rp = _sh("reconstructParMesh -constant -mergeTol 1e-6",
                         "reconstructParMesh.log",
                         expected=("constant/polyMesh/owner", "constant/polyMesh/boundary"))
                timed_out = timed_out or rp.timed_out
                if rp.ok:
                    _merge_class_patches()
                    _close()
            elif sm.timed_out and not oversize and not oom:
                # TIME-tmp1, THE KEPT PASS: stopped by its time with its snapped mesh written whole - that mesh is
                # put together and handed back (no layers, said), given KEPT_PASS_S past the stop to do it
                _log = ws / "snappyHexMesh.log"
                _kp = kept_snapped_phase(ws, _log.read_text(errors="replace") if _log.exists() else "",
                                         ranks=nproc)
                if _kp is not None:
                    ST.write_format(ws, "ascii")
                    wall_at = max(wall_at, _time.monotonic() + KEPT_PASS_S)
                    rp = _sh("reconstructParMesh -constant -mergeTol 1e-6", "reconstructParMesh.log", name="kept_pass", authoritative=False,
                             expected=("constant/polyMesh/owner", "constant/polyMesh/boundary"))
                    if rp.ok:
                        _merge_class_patches()
                        kept_pass.append(_kp)
                        logger.warning("snappy: stopped by its time after the snapped mesh was written - the snapped "
                                       "mesh (%d cells, no layers) is kept (%s)", _kp["cells"], RULE_KEPT_PASS)
        if not timed_out:                                   # keep the workspace / round-trip tar lean
            for pd in ws.glob("processor*"):                # (preserve processor dirs on timeout as evidence)
                shutil.rmtree(pd, ignore_errors=True)
    elif sm is not None and sm.ok:
        _merge_class_patches()
        _close()

    return _finish()


__all__ = ["TIMING_FILE", "_foam_version", "_run_snappy_local", "_snappy_result", "run_snappy", "stage_timing"]
