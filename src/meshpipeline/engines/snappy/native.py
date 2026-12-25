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
from meshpipeline.sandbox.safe_exec import (
    NativeOutcome,
    describe_native_result,
    run_guarded,
)

logger = logging.getLogger(__name__)

#: The FoamFile header a case dictionary opens with.
_HDR = ("FoamFile{{ version 2.0; format ascii; class {cls}; object {obj}; }}\n")

#: Wall seconds per native step (every stage, snappyHexMesh's own three phases, checkMesh, the
#: passage measure, total) and the rank count, written beside the mesh and carried in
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
    `out["quality"]` and mesh_quality.json beside it; seconds into `timing`. A check that did not finish is said
    (`out["not_checked"]`): the mesh stands and is not judged. Never raises."""
    # QUALITY IS MEASURED HERE, beside the mesh, and travels home in the result. The worker
    # carries no OpenFOAM, so a checkMesh there came back empty on every Cloud Run mesh (`cells=None`
    # in every log line, the reviewer refusing for missing `max_non_ortho` evidence after a mesh
    # had been built and paid for). The mesh is here, the binary is here.
    try:
        from meshpipeline.engines.snappy.foam_exec import check_mesh
        (ws / "mesh_quality.json").unlink(missing_ok=True)          # (what an earlier run here measured is not this mesh's)
        t1 = _time.monotonic()
        q = check_mesh(ws, bashrc=bashrc)
        timing["checkMesh_s"] = round(_time.monotonic() - t1, 1)
        if not q:
            raise RuntimeError("checkMesh said nothing of the mesh")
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
        # THE WALL LAYERS, counted on the mesh itself (engines/layer_walls), here where the mesh and the memory are
        from meshpipeline.engines.layer_walls import onto as layers_onto
        from meshpipeline.engines.workspace_facts import contract_patches
        t3 = _time.monotonic()
        layers_onto(q, ws, contract_patches(ws))
        timing["layer_census_s"] = round(_time.monotonic() - t3, 1)
        out["quality"] = q
        # Beside the mesh, not just in the return value: finalize, solvability and the judge
        # read it on the far side, and a file travels home with the mesh it describes.
        (ws / "mesh_quality.json").write_text(json.dumps(q, default=str))
    except Exception as exc:  # noqa: BLE001 - a measurement must never lose a finished mesh: a stop that keeps it
        logger.warning("checkMesh after meshing did not finish", exc_info=True)
        (ws / "mesh_quality.json").unlink(missing_ok=True)
        out["not_checked"] = str(exc) or type(exc).__name__
        if (ran_out := next((e for e in (exc, exc.__cause__) if getattr(e, "out_of_memory", False)), None)) is not None:
            out["check_ran_out_gib"] = float(getattr(ran_out, "used_gib", 0.0) or 0.0)


def run_snappy(workspace, *, context=None, bashrc: str = _DEFAULT_BASHRC,
               timeout: int = 1800) -> dict:
    reason = scan_case_dicts(workspace)
    if reason:
        return {"rc": -2, "timed_out": False, "log_tail": f"REJECTED: {reason}"}
    from meshpipeline.contracts.mesh_execution import run_mesh
    return run_mesh(workspace, engine="snappy", timeout=timeout)


def _snappy_result(ws: Path, rc: int, timed_out: bool, snappy_log: str,
                   *, stages: list | None = None, stage_note: str = "",
                   benign: dict | None = None) -> dict:
    tail = "\n".join((snappy_log or "").splitlines()[-30:]) if snappy_log else ""
    # The shared reading first, then this bundle's own facts on top. A signal is named
    # here exactly as it is for every other engine, because the seam does not know the engine.
    result = describe_native_result(
        returncode=rc, args=["bash", "-lc", "snappyHexMesh"],
        stage=stage_note or "snappyHexMesh", output=tail,
        outcome=NativeOutcome.timed_out if timed_out else None)
    result.update({"stages": [s.to_dict() if hasattr(s, "to_dict") else s for s in (stages or [])],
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


#: snappyHexMesh as a stage of the run: which of its own stages it stopped in is read from what it wrote
MESHER = "snappyHexMesh"


def _run_snappy_local(workspace, *, bashrc: str = _DEFAULT_BASHRC,
                      timeout: int = 1800) -> dict:
    from meshpipeline.contracts import mesh_machine as MM
    from meshpipeline.contracts.execution_guard import BuildStopped
    from meshpipeline.contracts.mesh_execution import RC_INFRASTRUCTURE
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
        if not ST.finished_back(ws, lies_there=bool(plan.get(ST.LIES_THERE))):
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
    how: dict[str, str] = {}   # by the stage's log: why it was stopped, when it did not end by itself

    # THE SIZE BRAKE (engines/size_brake): an external body's snappyHexMesh is stopped as
    # soon as its own log says the mesh is headed far past its cell budget - after castellation, or
    # after snapping and before the layer stage - and the driver re-plans the pass smaller
    oversize: list[dict] = []

    # A COUNT ASKED (engines/snappy/count_case): the sizes are set by it, corrected with the cells snappyHexMesh makes.
    # A build that goes on from a kept stage, or carries fixes, keeps the sizes of the build before it
    from meshpipeline.engines.snappy import count_case as CC
    from meshpipeline.engines.snappy import patch_names as PN

    def _as_this_run_needs(case: Path) -> None:
        """The case the count wrote again: its names as this run set them before."""
        PN.hide(case)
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
            how[logname] = f"the machine's memory was used up ({exc.used_gib:.0f} of {exc.limit_gib:.0f} GiB), so it was stopped"
        except StalledExpired as exc:
            rc, timed_out = -1, True
            stalled.append(name or cmd.split()[0])
            how[logname] = f"no sign of life for {exc.silence_s / 60:.0f} minutes, so it was stopped"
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
            out.update(rc=RC_INFRASTRUCTURE, log_tail=_launch)      # (the machine's fault: it says nothing of the case)
            shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)
            logger.error("snappy: %s", _launch)
        # quality is measured HERE, beside the mesh (see _measure)
        timing = stage_timing(stages, snap_log, ranks=nproc)
        # THE STAGES KEPT (engines/snappy/stages): the good stages go home with the run, for the build that fixes a spot of it
        made = (ws / "constant" / "polyMesh" / "owner").exists() and out.get("rc") in (0, None)
        if made:
            t_m = _time.monotonic()
            _measure(ws, bashrc, out, timing)
            timing["measure_wall_s"] = round(_time.monotonic() - t_m, 1)
        q = out.get("quality") or {}
        fatal, skewed = bool(q.get("fatal")), int(q.get("skew_faces") or 0)
        if (ws / ST.CLOSED).is_file():
            out["faces_closed"] = json.loads((ws / ST.CLOSED).read_text())
        t_k, fault, before = _time.monotonic(), "", 0
        if out.get("rc") not in (0, None):
            # TIME-tmp1: a stop with its good steps kept, never a mesh handed over without its layers
            # (the program that stopped, by its own log; snappyHexMesh by the stage it was making)
            stopped = next((s for s in stages if s.authoritative and not s.ok), None)
            if stopped is None:
                fault, out["said"] = "reconstructParMesh" if nproc >= 2 else MESHER, str(out.get("stage_note") or "")
            else:
                fault = next((s for s in todo if s not in whole), MESHER) if stopped.name == MESHER else stopped.name
                out["said"] = ST.said(ws / stopped.log, how.get(stopped.log, ""), rc=stopped.rc,
                                      missing=[p for p, there in stopped.outputs_present.items() if not there])
            # (what is left where a mesh lies is a background box or half a mesh; the good stages are kept beside it)
            shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)
        elif start == ST.FINISHED and not plan.get(ST.LIES_THERE):
            _was = ST.record_of(ws)
            fault, before = str(_was.get("fault") or ""), int(_was.get("skewed_before_layers") or 0)
        elif fatal or skewed:
            fault, before = ST.at_fault(ws, lambda c, l: _sh(c, l, name=ST.CHECK, authoritative=False).ok, fatal=fatal,
                                        skewed=skewed, last=str(plan.get(ST.LIES_THERE) or (whole or skipped)[-1]))
        # (kept whatever came of the run: a fix after this one, or after the reviewer's look, goes on from them)
        out["stages_kept"] = ST.pack(ws, ranks=nproc, fault=fault, skewed_before_layers=before)
        if fault:
            out["fault_stage"], out["skewed_before_layers"] = fault, before
        if out["stages_kept"] and out.get("rc") not in (0, None) and start != ST.FINISHED:
            # (the same run on a bigger machine starts from here: contracts/native_time.run_off_the_wall)
            last = out["stages_kept"][-1]
            out["goes_on_from"] = {"file": ST.PLAN, "plan": {**plan, "from": last}, "words": f"it went on from its {last} mesh"}
        elif made and "check_ran_out_gib" in out and MM.step_up(MM.read(ws)) is not None:
            # THE MESH IS MADE, AND ONLY ITS CHECK DID NOT FIT THIS MACHINE: checked on a bigger one, nothing made again. On
            # the largest there is it is told (not_checked), with the number
            out.update(out_of_memory=True, used_gib=out["check_ran_out_gib"], goes_on_from={
                "file": ST.PLAN, "plan": {
                    "areas": areas, "from": ST.FINISHED, ST.LIES_THERE: str(plan.get(ST.LIES_THERE) or (whole or skipped)[-1])},
                "words": "it went on from the finished mesh, which was still to be checked"})
        timing["keep_stages_s"] = round(_time.monotonic() - t_k, 1)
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

    def _merge_class_patches() -> bool:
        # The renderer authors system/createPatchDict only when the layer policy split the wall
        # into synthetic class regions (see render_snappy_case): fold them back into the declared
        # wall so the delivered boundary is exactly the one the user signed. Authoritative - a
        # merge that fails would leave the contract unmet, which is a failed run either way.
        return not (ws / "system" / "createPatchDict").exists() or _sh(
            "createPatch -overwrite", "createPatch.log", expected=("constant/polyMesh/boundary",)).ok

    # RUN-15 (engines/snappy/patch_names): a patch named like an OpenFOAM group (a body wall named `wall`) is meshed
    # under a private name - OpenFOAM erases a group that shares a patch's name, and snappyHexMesh's leak-path step
    # needs the group `wall` - and gets its own name back in _finish
    if areas and start != "layered":      # (a mesh kept with its layers is split into them: its own file puts them back)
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
        if not todo:                          # (the kept stage is the whole mesh: only what follows it is made again)
            ST.write_format(ws, "ascii")
            return ps.StageResult(name=MESHER, command="", log="snappyHexMesh.log", rc=0, timed_out=False, dt_s=0.0)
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
                    if stages[-1].ok:                          # (else createPatch itself stopped, and says so)
                        how["split.log"] = str(exc)
                        stages.append(ps.StageResult(name="split", command="split", log="split.log", rc=1,
                                                     timed_out=False, dt_s=0.0))
                    return stages[-1]
            if start or len(runs) > 1:
                ST.flags(ws, castellate="castellated" in ran, snap="snapped" in ran, layers="layered" in ran)
            before = log.read_text(errors="replace").count("Wrote mesh in") if k and log.exists() else 0
            last = _sh(cmd, "snappyHexMesh.log", name=MESHER, append=bool(k))
            wrote = log.read_text(errors="replace").count("Wrote mesh in") - before
            got, lost = ST.collect(ws, ran, len(ran) if last.ok else wrote, done=last.ok)
            whole.extend(got)
            if not last.ok:
                return last
            if got != ran:
                how["snappyHexMesh.log"] = f"it ended as if done and left no whole mesh of this step: {lost}"
                stages.append(ps.StageResult(name=MESHER, command=cmd, log="snappyHexMesh.log", rc=1,
                                             timed_out=False, dt_s=0.0))
                return stages[-1]
        ST.write_format(ws, "ascii")
        return last

    def _why_it_stopped(cmd: str, log: str) -> str:
        s = _sh(cmd, log, authoritative=False)
        return "" if s.ok else f"{s.name} did not finish: {ST.said(ws / log, how.get(log, ''), rc=s.rc)}"

    def _close() -> None:
        if plan.get("close"):
            ST.close_faces(ws, _why_it_stopped)

    def _background() -> ps.StageResult | None:
        """The background grid, cut for the ranks: the stage that failed, else None."""
        for old in () if start else (ws / "constant" / "polyMesh", *ws.glob("processor*")):
            shutil.rmtree(old, ignore_errors=True)            # (an earlier run's: never taken for this one's)
        for cmd, log, expected in ((() if start else (("blockMesh", "blockMesh.log", ("constant/polyMesh/points",)),))
                                   + ((("decomposePar -force", "decomposePar.log", ("processor0",)),) if nproc >= 2 and not start else ())):
            s = _sh(cmd, log, expected=expected)
            if not s.ok:
                return s
        return None

    def _not_this_one() -> None:
        """The cells just cut are another count's: what they left is gone, and nothing is judged on them."""
        stages[:] = [replace(s, authoritative=False, timed_out=False) for s in stages]
        for seen in (whole, stalled, oom, how):
            seen.clear()
        ST.drop(ws)
        for d in [*ws.glob("processor*"), *(ws / s for s in ("1", "2", "3"))]:
            shutil.rmtree(d, ignore_errors=True)

    def _hold_made() -> None:
        """The mesh of the last stage held as it stands: what comes after it can be made again without it."""
        last = (whole or skipped)[-1]
        if last not in skipped:
            ST.hold_current(ws, last)

    def _make() -> None:
        if start == ST.FINISHED:          # (nothing is made again: its flagged faces closed, or the mesh as it is)
            _close()
            return
        # background grid + feature edges (fast, serial). A pre-parallel failure short-circuits.
        ST.write_format(ws, "binary")
        if nproc >= 2:
            (ws / "system" / "decomposeParDict").write_text(
                _HDR.format(cls="dictionary", obj="decomposeParDict")
                + f"numberOfSubdomains {nproc}; method scotch;\n")
        # (every snappyHexMesh reads the sharp edges, whichever stages it runs: one that goes on from a kept stage too)
        for old in ST.edge_files(ws) if todo else ():
            (ws / old).unlink(missing_ok=True)                # (an earlier run's: never taken for this one's)
        if todo and not _sh("surfaceFeatureExtract", "surfaceFeatureExtract.log", expected=ST.edge_files(ws)).ok:
            return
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
        if sm is None or not sm.ok:
            return
        if nproc >= 2:
            shutil.rmtree(ws / "constant" / "polyMesh", ignore_errors=True)     # (the background grid: never taken for the mesh)
            if not _sh("reconstructParMesh -constant -mergeTol 1e-6", "reconstructParMesh.log",
                       expected=tuple(f"constant/polyMesh/{n}" for n in ps.REQUIRED_POLYMESH)).ok:
                _hold_made()
                return
        if not _merge_class_patches():
            _hold_made()
            return
        _close()

    try:
        _make()
    except BuildStopped:
        raise
    except Exception as exc:  # noqa: BLE001 - a step of our own that broke is a stop like any other, its good stages kept
        logger.exception("snappy: a step of the run broke")
        how["run.log"] = f"{type(exc).__name__}: {exc}"
        stages.append(ps.StageResult(name=ST.OWN, command="", log="run.log", rc=1, timed_out=False, dt_s=0.0))
    for pd in ws.glob("processor*"):                # keep the workspace / round-trip tar lean (the good stages are held)
        shutil.rmtree(pd, ignore_errors=True)
    return _finish()


__all__ = ["TIMING_FILE", "_foam_version", "_run_snappy_local", "_snappy_result", "run_snappy", "stage_timing"]
