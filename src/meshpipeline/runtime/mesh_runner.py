# Responsibility: Serve the mesh image's entry point: run one mesh and report health.
# Boundaries: the only process that needs the native toolchains.
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from fastapi import FastAPI

app = FastAPI(title="mesh-runner")


@app.get("/health")
def health() -> dict:
    return {"ok": True}


#: How often the beacon looks at the mesher's logs and says which stage it is at.
BEACON_EVERY_S = 15.0
#: THE PULSE: the beacon is written again at least this often for as long as this runner lives -
#: while it meshes and while it hands the result back - so the waiting worker can tell a remote that
#: is still there from one that is gone (a VM deleted under it) without a clock. `progress_at` in it
#: says when the mesher's output last MOVED: that, not the pulse, is the job's progress
#: (contracts/progress_clock) - a mesher that is alive but stuck moves nothing, and its own
#: watchdog stops it.
BEACON_PULSE_S = 60.0
#: The stage said while the finished mesh is sent back (an upload of gigabytes takes minutes).
RETURNING = {"key": "returning", "label": "sending the mesh back"}


def _output_mark(ws: str) -> tuple:
    """What moves while the mesher works: the size and time of every log, and of the FEA step file."""
    root = Path(ws)
    out = []
    for p in sorted([*root.glob("*.log"), *root.glob("*/*.log"), *root.glob("fea_stage.json"),
                     *root.glob("mesh_stage.json")]):
        try:
            st = p.stat()
            out.append((p.name, st.st_size, st.st_mtime_ns))
        except OSError:
            continue
    return tuple(out)


def _life_watch():
    """A watch on this runner's whole process tree (the mesher is its child), or None."""
    try:
        import os

        from meshpipeline.sandbox.liveness import LivenessWatch
        return LivenessWatch(os.getpid(), ())
    except Exception:  # noqa: BLE001 - without it the beacon says output alone, as before
        return None


#: A shell run's beacon looks this often (its steps come seconds apart: the faces meshed, a first mesh, its passes)
SHELL_BEACON_EVERY_S = 3.0
#: the newest steps a beacon carries (engines/mesher_stage.read_steps): the worker reads it every few seconds, and
#: says each step once by its number (`seq`)
STEPS_KEPT = 40
#: an engineer's build is watched by its log on the worker (engines/build_machine): the beacon looks this often
BUILD_BEACON_EVERY_S = 2.0


def _build_said(ws: str, output_uri: str, told: dict) -> dict | None:
    """RUN-20: what an engineer's build has written since the last look, None when nothing new; and the worker's word to
    stop it, passed on to the child's watch. Never raises."""
    from meshpipeline.adapters.mesh_execution.gcs_exchange import download_exchange_bytes, split_gs
    from meshpipeline.artifact_keys import stop_key_beside
    from meshpipeline.engines import build_machine as BM
    try:
        bucket, key = split_gs(output_uri)
        if not told.get("stop") and download_exchange_bytes(stop_key_beside(key), bucket=bucket) is not None:
            told["stop"] = True
            (Path(ws) / BM.STOP_FILE).touch()
        said = BM.said(ws)
    except Exception:  # noqa: BLE001 - the next look tries again
        return None
    mark = (said["from"] + len(said["text"].encode()), said["moves"])
    if mark == told.get("mark"):
        return None
    told["mark"] = mark
    return said


def _beacon(ws: str, output_uri: str, stop, *, every_s: float | None = None,
            pulse_s: float | None = None, returning=None, build: bool = False) -> None:
    """THE MESHER'S STAGE AND ITS PROGRESS, said while the runner lives: every few seconds the newest
    log is read (engines/mesher_stage) and written beside the result for the waiting worker - when the
    stage has moved on, and at least every `pulse_s` regardless (the pulse). `progress_at` is when the
    mesher's output last moved; once `returning` is set (the mesh is being sent back) the stage is
    RETURNING and that counts as moving. Best effort: a write that fails is tried again at the next
    pulse, and the beacon never touches the mesh."""
    from meshpipeline.adapters.mesh_execution.gcs_exchange import upload_progress
    from meshpipeline.engines.mesher_stage import read_stage, read_steps

    every_s = BEACON_EVERY_S if every_s is None else every_s
    pulse_s = BEACON_PULSE_S if pulse_s is None else pulse_s
    said = None
    mark, moved_at, sent_at = _output_mark(ws), time.time(), 0.0
    # WORKING, NOT ONLY WRITING (RUN-4, 28 Oct): a mesher can work for an hour without a line of log -
    # gmsh's 3D fill of the 34 M-element cyclone did - and the waiting worker read that as no
    # progress, let the job's deadline pass, lost its lease and threw away 7 hours of meshing. So the
    # beacon also says when this runner's process tree last showed life (CPU, memory, output):
    # `alive_at`. A tree with none is stuck, and both stand still.
    watch = _life_watch()
    alive_at = time.time()
    # EVERY STEP A MESHER NOTES ITSELF (engines/mesher_stage.note: a shell run's), in order and numbered: the stage
    # alone is only the newest, and a run that notes three steps between two beacons would lose two
    steps: list[dict] = []
    steps_at, seq = 0, 0
    told: dict = {}
    while not stop.wait(every_s):
        now = time.time()
        handing_back = returning is not None and returning.is_set()
        cur = _output_mark(ws)
        if cur != mark or handing_back:
            mark, moved_at = cur, now
        stage = dict(RETURNING) if handing_back else read_stage(ws)
        new_stage = stage is not None and bool(stage) and stage.get("key") != said
        try:
            got, steps_at = read_steps(ws, steps_at)
        except Exception:  # noqa: BLE001 - a step not read is a line not said
            got = []
        for st in got:
            seq += 1
            steps.append({**st, "seq": seq})
        del steps[:-STEPS_KEPT]
        child = _build_said(ws, output_uri, told) if build else None
        if not (new_stage or got or child or now - sent_at >= pulse_s):
            continue
        try:
            # looked at once per beacon written, not at every glance at the logs: the process tree is
            # read from /proc, and a pulse a minute is all `alive_at` needs
            if handing_back or (watch is not None and watch.poll() is not None):
                alive_at = now
        except Exception:  # noqa: BLE001 - a look that fails says nothing either way
            pass
        try:
            upload_progress(output_uri, {**(stage or {}), **({"steps": list(steps)} if steps else {}),
                                         **({"build": child} if child else {}),
                                         "at": now, "progress_at": moved_at, "alive_at": alive_at})
            said = (stage or {}).get("key", said)
            sent_at = now
        except Exception:  # noqa: BLE001 - the live line is a courtesy; the next pulse tries again
            sent_at = now


def contract_refusal(contract: str) -> dict | None:
    """The result for a run sent by a worker speaking another exchange contract; None when it may
    run (the same contract, or a worker from before the contract was sent)."""
    from meshpipeline.contracts.mesh_execution import (
        MESH_EXCHANGE_VERSION,
        PLATFORM_UPDATING_KEY,
        PLATFORM_UPDATING_TAG,
        RC_INFRASTRUCTURE,
    )
    asked = str(contract or "").strip()
    if not asked or asked == str(MESH_EXCHANGE_VERSION):
        return None
    return {"rc": RC_INFRASTRUCTURE, "timed_out": False,
            PLATFORM_UPDATING_KEY: {"worker": asked, "mesh_job": str(MESH_EXCHANGE_VERSION)},
            "log_tail": (f"{PLATFORM_UPDATING_TAG} the worker speaks mesh exchange contract {asked} and "
                         f"this mesh job speaks {MESH_EXCHANGE_VERSION}: the platform is mid-update, "
                         "so nothing was meshed")}


def _broke(ws: str, exc: BaseException, step: str = "") -> dict:
    """THE PROGRAM BROKE, AND ITS RESULT SAYS ON WHAT (contracts/last_words): an error of ours ended the container with exit code 1
    and no result, its traceback went with it, and nobody knew what to do about the build. The files come home as they are."""
    import logging

    from meshpipeline.contracts import last_words
    from meshpipeline.engines.dispatch import returned_bytes
    from meshpipeline.engines.mesher_stage import read_stage
    logging.getLogger(__name__).error("the run broke", exc_info=exc)
    rec = last_words.of_error(exc, step=step or str((read_stage(ws) or {}).get("key") or ""))
    return {**last_words.result(rec), "returned_bytes": returned_bytes(ws)}


def _here(output_uri: str) -> None:
    """The first word, before the case is unpacked: the machine is up. A big case takes a while, and a run that ended in it had
    said nothing, so its machine could not be told from one that never came up, and was thrown away."""
    from meshpipeline.adapters.mesh_execution.gcs_exchange import upload_progress
    now = time.time()
    try:
        upload_progress(output_uri, {"key": "starting", "label": "starting", "at": now, "progress_at": now, "alive_at": now})
    except Exception:  # noqa: BLE001 - a courtesy, as every beacon is
        pass


def run(input_uri: str, output_uri: str, engine: str, timeout: int, contract: str = "") -> dict:
    from meshpipeline.adapters.mesh_execution.gcs_exchange import download_workspace, upload_result
    from meshpipeline.contracts.mesh_execution import RC_INFRASTRUCTURE, RUN_NOT_STARTED_TAG
    from meshpipeline.engines import inside_job
    from meshpipeline.engines.dispatch import returned_bytes, run_engine_local
    from meshpipeline.sandbox.safe_extract import WorkspaceExtractionError

    refused = contract_refusal(contract)
    # NOT MESHED: the worker that sent this speaks another exchange contract (the platform is
    # mid-update). Said in a result document like any run, so the worker waits and submits
    # again instead of reading a workspace this runner might misread.
    if refused is None:
        _here(output_uri)
        try:
            ws = download_workspace(input_uri)
        except WorkspaceExtractionError as exc:         # (said the same way, or the run ends with no word of why)
            refused = {"rc": RC_INFRASTRUCTURE, "timed_out": False,
                       "log_tail": f"{RUN_NOT_STARTED_TAG} {engine}: the mesh machine could not unpack the case: {exc}"}
    if refused is not None:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="mesh_refused_") as empty:
            upload_result(output_uri, empty, refused)
        return refused
    from meshpipeline.engines.build_machine import is_job as _is_build
    from meshpipeline.engines.shell_machine import is_job as _is_shell_job
    shell, build = _is_shell_job(ws), _is_build(ws)
    stop, returning = threading.Event(), threading.Event()
    beacon = threading.Thread(target=_beacon, args=(ws, output_uri, stop),
                              kwargs={"returning": returning,
                                      **({"every_s": BUILD_BEACON_EVERY_S, "build": True} if build else {}),
                                      **({"every_s": SHELL_BEACON_EVERY_S} if shell else {})}, daemon=True)
    beacon.start()
    try:
        try:
            result = (inside_job.run_job(ws) if inside_job.is_job(ws)
                      else run_engine_local(ws, engine=engine, timeout=int(timeout)))
        except (Exception, SystemExit) as exc:
            result = _broke(ws, exc)
        finally:
            # the mesher is done; the beacon goes on pulsing while the result is sent back, so the
            # waiting worker never takes a long upload for a remote that is gone
            returning.set()
        result.pop("workspace_tar", None)
        try:
            upload_result(output_uri, ws, result)
        except Exception as exc:  # noqa: BLE001 - its word goes home without its files, or nobody learns what became of them
            import tempfile
            with tempfile.TemporaryDirectory(prefix="mesh_broke_") as empty:
                result = {**_broke(ws, exc, RETURNING["key"]), "returned_bytes": returned_bytes(empty)}
                upload_result(output_uri, empty, result)
    finally:
        stop.set()
    return result


if __name__ == "__main__":
    from meshpipeline.runtime.retired_names import warn as _warn_retired
    _warn_retired("mesh job")
    from meshpipeline.runtime.mesh_invocation import from_environment
    _inv = from_environment()
    _r = run(_inv.input_uri, _inv.output_uri, _inv.engine, _inv.timeout_seconds, _inv.contract)
    print("mesh complete:", json.dumps({k: v for k, v in _r.items() if k != "log_tail"}))
