# Responsibility: Run one engineer's build child (an FEA solid, a thin sheet) on the machine its job holds instead of
#   beside the worker (RUN-20): the same child program, its files back in the build's folder, its log as it is written.
# Owns: the job file the worker writes (JOB_FILE), the child's stand-in the build loop watches (MachineChild), and the
#   machine's side (run_job).
# Boundaries: decides nothing about the mesh. Which cores a mesher runs on is engines/mesher_cores'. The exchange is the
#   mesh executor's (contracts/mesh_execution). A machine that is not ready, or that fails to run it: the child runs here.
# Collaborates with: engineer/routes/base.run_child (asks for it), engines/gmsh/gmsh_runner._run_gmsh_local and
#   runtime/mesh_runner (the machine's side), adapters/mesh_execution/cloud_run_client (the log on its way, the stop).
from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from meshpipeline.sandbox import liveness

logger = logging.getLogger(__name__)

#: its presence in a workspace makes a gmsh native run a build child's
JOB_FILE = "engineer_build.json"
#: written beside it on the machine when the worker asks the child to stop
STOP_FILE = "engineer_build.stop"
#: the programs a job file may start, each with the argument its job file follows; nothing else is ever run from one
PROGRAMS: dict[str, tuple[str, ...]] = {"meshpipeline.engineer.routes.gmsh_fea": ("build",),
                                        "meshpipeline.engineer.routes.sheet_fea": ()}
#: the run's folder, and a file outside it, inside the workspace
RUN, OUTSIDE = "run", "outside"
#: the workspace in the job's paths, written for the machine it runs on
WS_MARK = "@ws"
#: pass numbers of these runs, apart from the platform's (1, 2, ...) and the hex core's (1000 and up)
PASS_BASE = 500_000
#: a machine that has said nothing for this long (it writes its sign of life every minute: runtime/mesh_runner.BEACON_PULSE_S) is
#: silent itself, so its child's silence says nothing about the child
MACHINE_QUIET_S = 180.0
#: how often the machine looks whether the child has ended or is to stop
LOOK_S = 0.5
#: how much of the log's end travels at once; a longer burst comes home with the files
LOG_PIECE = 256 * 1024

_count_lock = threading.Lock()
_count = [0]


def _next_pass() -> int:
    with _count_lock:
        _count[0] += 1
        # (a worker that restarts has a new generation of the job, so its numbers never meet these)
        return PASS_BASE + _count[0]


class MachineLost(RuntimeError):
    """The machines a build ran on were lost, not its mesher: nothing is known against the part, the mesh or the commands."""


def job_path(module: str, args: list[str]) -> Path | None:
    """The build's job file when `module args` is a build that may go to the machine, else None."""
    verb = PROGRAMS.get(module)
    if verb is None or tuple(args[:-1]) != verb or not args:
        return None
    return Path(args[-1])


def machine_for(module: str, args: list[str]) -> str:
    """The machine this child runs on: the one its job holds, when it is up now; "" = here. Never waited for: a build
    begins here at once rather than wait for a machine to start. But a job that had one and lost it gets one like it again:
    its builds were made for that size."""
    from meshpipeline.contracts import mesh_execution as ME
    if job_path(module, args) is None or not ME.mesh_executor_bound():
        return ""
    machine = ME.machine_up_now() or ME.machine_had()
    if not machine:
        ME.goes_without()
    return machine


def _named_builds(text: str, builds: Path) -> list[Path]:
    """The build folders the job names (the build a rework starts from): the others stay here."""
    if not builds.is_dir():
        return []
    said = set(re.findall(r"[A-Za-z0-9_.\-]+", text))
    return [d for d in sorted(builds.iterdir()) if d.is_dir() and d.name in said]


def _link(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _put(src: Path, dst: Path) -> None:
    if src.is_dir():
        for p in src.rglob("*"):
            if p.is_file():
                _link(p, dst / p.relative_to(src))
    elif src.is_file():
        _link(src, dst)


def _moved(value: Any, change: Callable[[str], str]) -> Any:
    if isinstance(value, dict):
        return {k: _moved(v, change) for k, v in value.items()}
    if isinstance(value, list):
        return [_moved(v, change) for v in value]
    return change(value) if isinstance(value, str) else value


def pack(ws: Path, module: str, args: list[str], *, watch: bool) -> Path:
    """The build put in `ws` for the machine: the run's folder (its scene, this build, the builds it names, any other file of it
    the job names) and each file it reads from elsewhere. Returns the run's folder here."""
    from meshpipeline.cad.opened_shape import NAMES, SHAPE
    path = job_path(module, args)
    assert path is not None
    job = json.loads(path.read_text(encoding="utf-8"))
    out = path.parent.resolve()
    run = out.parent.parent
    _put(run / "scene", ws / RUN / "scene")
    for d in {out, *_named_builds(json.dumps(job), run / "builds")}:
        _put(d, ws / RUN / "builds" / d.name)
    outside: dict[str, str] = {}

    def brought(p: Path, dst: Path) -> None:
        """What the job names, and with a CAD file the shape the kernel opened of it, kept beside it (cad/opened_shape)."""
        _put(p, dst)
        for end in (SHAPE, NAMES):
            _put(p.with_name(p.name + end), dst.with_name(dst.name + end))

    def change(s: str) -> str:
        if not os.path.isabs(s):
            return s
        p = Path(s)
        for root in (run, path.parent.parent.parent):
            if p == root or root in p.parents:
                at = f"{RUN}/{p.relative_to(root).as_posix()}".rstrip("/")
                if p.is_file() and not (ws / at).exists():
                    # (the part itself: kept_reading.behind_the_card and part_input.opened leave it in the run's folder)
                    brought(p, ws / at)
                return f"{WS_MARK}/{at}"
        if not p.exists():
            return s
        if s not in outside:
            outside[s] = f"{OUTSIDE}/{len(outside)}/{p.name}"
            brought(p, ws / outside[s])
        return f"{WS_MARK}/{outside[s]}"

    moved = _moved(job, change)
    for key in ("cad", "scene"):                # (what every build opens first: without it nothing is sent, and it runs here)
        if moved.get(key) and not (ws / str(moved[key]).removeprefix(f"{WS_MARK}/")).is_file():
            raise FileNotFoundError(f"what the build names as its {key} is not in what is sent: {job[key]}")
    (ws / RUN / "builds" / out.name / path.name).unlink(missing_ok=True)       # (a link to the worker's own)
    (ws / RUN / "builds" / out.name / path.name).write_text(json.dumps(moved), encoding="utf-8")
    (ws / JOB_FILE).write_text(json.dumps({
        "module": module, "job": f"{RUN}/builds/{out.name}/{path.name}", "watch": bool(watch),
        "outside": {there: here for here, there in outside.items()}}), encoding="utf-8")
    return run


def bring_home(ws: Path, run: Path, build: str) -> None:
    """The build's files from the machine, in the build's folder here, their paths this machine's."""
    src, dst = ws / RUN / "builds" / build, run / "builds" / build
    job = json.loads((ws / JOB_FILE).read_text(encoding="utf-8"))
    there, names = str(job.get("root") or ""), job.get("outside") or {}
    for p in src.rglob("*"):
        if not p.is_file() or p.name == "job.json":
            continue
        to = dst / p.relative_to(src)
        to.parent.mkdir(parents=True, exist_ok=True)
        # (not the log: whoever reads it as it grows keeps a place in it, and the machine's paths there are only words)
        if there and p.suffix in (".json", ".txt"):
            text = p.read_text(encoding="utf-8", errors="replace")
            for there_path, here_path in names.items():
                text = text.replace(f"{there}/{there_path}", here_path)
            text = text.replace(f"{there}/{RUN}", str(run))
            p.write_text(text, encoding="utf-8")
        os.replace(p, to) if p.stat().st_dev == to.parent.stat().st_dev else shutil.copy2(p, to)


def _noted(result: Path, words: str) -> None:
    """What the build's result says of where it ran, among its notes. Never raises."""
    try:
        res = json.loads(result.read_text(encoding="utf-8"))
        result.write_text(json.dumps({**res, "notes": [*(res.get("notes") or []), words]}), encoding="utf-8")
    except (OSError, ValueError):
        logger.info("a build's result took no note of its machine")


class MachineChild:
    """The child as run_watched sees one (subprocess.Popen's wait and kill), running on the machine. `waiting`: it has
    not started yet, or its machine itself is silent, so its quiet is not a stall. `moves`: what it wrote that the log does
    not show. `again`: how often it began anew, its log with it, because its machine was lost."""

    def __init__(self, module: str, args: list[str], *, machine: str, log: Path, watch: bool, here: Callable[[], Any]):
        self.log, self.here = log, here
        self.moves = self.again = 0
        self.local: Any = None
        self.code: int | None = None
        self.gone = ""                                          # (why no machine ran it to its end)
        self._spoke: float | None = None                        # (when its machine last gave a sign of life)
        self._at = 0
        self._stop = threading.Event()
        self._run = (module, list(args), machine, watch)
        ctx = contextvars.copy_context()
        self._thread = threading.Thread(target=ctx.run, args=(self._go,), name="engineer-build", daemon=True)
        self._thread.start()

    # -- what the build loop asks
    def wait(self, timeout: float | None = None) -> int:
        if self.local is None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                raise subprocess.TimeoutExpired("the build on its machine", float(timeout or 0.0))
            if self.code is not None:
                return self.code
            if self._stop.is_set():
                return -9
            if self.gone:
                raise MachineLost(self.gone)
            # THE MACHINE DID NOT RUN IT (refused, none to be had, its files not back): the same child, here, and the user knows
            self._say_here()
            self.local = self.here()
        return int(self.local.wait(timeout=timeout))

    def kill(self) -> None:
        self._stop.set()
        if self.local is not None:
            self.local.kill()

    @staticmethod
    def _say_here() -> None:
        from meshpipeline.contracts import mesh_progress
        n = os.cpu_count() or 1
        mesh_progress.report({"key": "shell_local", "label": "shell_local",
                              "words": "The mesh machine could not run this build, so it is built on this machine "
                                       f"({n} core{'' if n == 1 else 's'})"})

    @property
    def waiting(self) -> bool:
        return self.local is None and (self._spoke is None or time.monotonic() - self._spoke > MACHINE_QUIET_S)

    # -- the machine's word, as it comes
    def stopping(self) -> bool:
        return self._stop.is_set()

    def spoke(self) -> None:
        """Its machine gave a sign of life, whatever it said."""
        self._spoke = time.monotonic()

    def lost(self) -> None:
        """ITS MACHINE IS GONE, and the build goes again from its start on another: what the lost one had written is no part of
        it, and the silence while the new one starts is no stall."""
        self._spoke, self._at, self.moves = None, 0, 0
        self.log.write_bytes(b"")
        self.again += 1

    def heard(self, doc: dict[str, Any]) -> None:
        """The child's log and signs of life from the machine's beacon."""
        self.spoke()
        self.moves = int(doc.get("moves") or 0)
        start, text = int(doc.get("from") or 0), str(doc.get("text") or "")
        raw = text.encode("utf-8")
        if start + len(raw) > self._at:
            new = raw[max(0, self._at - start):]
            with open(self.log, "ab") as fh:
                fh.write(new)
            self._at = start + len(raw)

    def _go(self) -> None:
        from meshpipeline.contracts import mesh_execution as ME
        from meshpipeline.contracts import mesh_machine as MM
        from meshpipeline.contracts.native_time import wall_s
        module, args, machine, watch = self._run
        path = job_path(module, args)
        assert path is not None
        try:
            with tempfile.TemporaryDirectory(prefix="engineer_build_", dir=str(path.resolve().parents[2])) as tmp:
                ws = Path(tmp)
                run = pack(ws, module, args, watch=watch)
                MM.write(ws, MM.held(machine))
                ME.note_native_pass(ws, _next_pass())
                with ME.build_child(self):
                    got = ME.run_mesh(ws, engine="gmsh", timeout=wall_s(MM.held(machine)))
                child = got.get("engineer_build") if isinstance(got, dict) else None
                if not isinstance(child, dict) and isinstance(got, dict):
                    if ME.abandonment_reason() or "ABANDONED]" in str(got.get("log_tail")):
                        self.code, self.ended = -9, "its job was taken from this worker"          # (nothing is started for it here)
                        return
                    if (got.get("vm_ended") or {}).get("why") == "out_of_memory" or got.get("out_of_memory"):
                        self.code, self.ended = -9, "its machine reported that it ran out of memory"    # (this one has less)
                        return
                    if got.get(ME.MACHINE_LOST_KEY):
                        self.gone = str(got.get("log_tail") or "")[:300]
                        return
                if not isinstance(child, dict):
                    logger.warning("a build was not run on its machine (%s): it runs here",
                                   str((got or {}).get("log_tail"))[:300])
                    return
                bring_home(ws, run, path.parent.name)
                if got.get("stage_words"):
                    _noted(path.parent / "result.json", str(got["stage_words"]))
                self.code = int(child["code"])
        except Exception as exc:  # noqa: BLE001 - then it runs here
            logger.warning("a build was not run on its machine (%s: %s): it runs here", type(exc).__name__, str(exc)[:300])


# # the machine's side

def is_job(ws: str | Path) -> bool:
    return (Path(ws) / JOB_FILE).is_file()


def _read(ws: Path) -> tuple[dict[str, Any], Path]:
    job = json.loads((ws / JOB_FILE).read_text(encoding="utf-8"))
    path = ws / str(job.get("job"))
    if job.get("module") not in PROGRAMS or ".." in Path(str(job.get("job"))).parts or not path.is_file():
        raise ValueError("not a build child's job")
    return job, path


def run_job(ws: str | Path) -> dict[str, Any]:
    """ON THE MACHINE: the build child in `ws`, on this machine's cores, until it ends or is asked to stop."""
    from meshpipeline.engines.determinism import job_cpus
    from meshpipeline.engines.fea_driver import shell_env
    ws = Path(ws).resolve()
    try:
        job, path = _read(ws)
    except (OSError, ValueError) as exc:
        return {"rc": 2, "timed_out": False, "log_tail": f"[ENGINEER_BUILD] unreadable: {exc}"}
    given = json.loads(path.read_text(encoding="utf-8"))
    build = _moved(given, lambda s: s.replace(WS_MARK, str(ws), 1) if s == WS_MARK or s.startswith(WS_MARK + "/") else s)
    if any(c.get("code") for c in build.get("controls") or [] if isinstance(c, dict)):
        # OPUS'S OWN SCRIPT RUNS LOCKED IN OR NOT AT ALL: a machine whose kernel cannot lock it in gives the build back
        # (no result here: the worker's side runs it beside itself, MachineChild.wait)
        from meshpipeline.sandbox import picture_jail
        locks, why = picture_jail.available()
        if not locks:
            return {"rc": 2, "timed_out": False,
                    "log_tail": f"[ENGINEER_BUILD] this machine cannot lock a script in ({why}): given back"}
    if "machine_cpus" in build:
        build["machine_cpus"] = job_cpus()
    path.write_text(json.dumps(build), encoding="utf-8")
    (ws / JOB_FILE).write_text(json.dumps({**job, "root": str(ws)}), encoding="utf-8")
    log, stop, t0 = path.parent / "build.log", ws / STOP_FILE, time.monotonic()
    still = liveness.Stillness(liveness.STILL_S, [log])
    log.unlink(missing_ok=True)
    with open(log, "w", encoding="utf-8") as fh:
        proc = subprocess.Popen([sys.executable, "-m", job["module"], *PROGRAMS[job["module"]], str(path)], stdout=fh,
                                stderr=subprocess.STDOUT, env=shell_env(), start_new_session=True)
        while True:
            try:
                code = proc.wait(timeout=LOOK_S)
                break
            except subprocess.TimeoutExpired:
                if stop.exists():
                    proc.kill()
                    code = proc.wait()
                    break
                if still.over(proc.pid):
                    # (nothing moves in it: only here can that be seen; the worker reads it as any stall)
                    liveness.end_tree(proc.pid)
                    proc.wait()
                    code = liveness.STALLED
                    break
    return {"rc": 0, "timed_out": False, "log_tail": "",
            "engineer_build": {"code": int(code), "seconds": round(time.monotonic() - t0, 1), "cpus": job_cpus()}}


def said(ws: str | Path) -> dict[str, Any]:
    """The child's log so far (its last LOG_PIECE bytes, and where they start) and how many files it has written, for the
    beacon. Cut at a whole line, so a character is never split."""
    root = Path(ws)
    job, path = _read(root)
    log = path.parent / "build.log"
    with open(log, "rb") as fh:
        size = fh.seek(0, os.SEEK_END)
        start = max(0, size - LOG_PIECE)
        fh.seek(start)
        raw = fh.read()
    raw = raw[:raw.rfind(b"\n") + 1]
    if start:
        cut = raw.find(b"\n") + 1
        start, raw = start + cut, raw[cut:]
    text = raw.decode("utf-8", "replace")
    if text.encode("utf-8") != raw:
        text = raw.decode("latin-1").encode("ascii", "replace").decode("ascii")
    moves = 0
    if job.get("watch"):
        for p in path.parent.rglob("*"):
            try:
                moves += int(p.stat().st_mtime_ns // 1_000_000) + int(p.stat().st_size)
            except OSError:
                continue
    return {"from": start, "text": text, "moves": moves}


__all__ = ["JOB_FILE", "MachineChild", "PROGRAMS", "STOP_FILE", "bring_home", "is_job", "job_path", "machine_for", "pack",
           "run_job", "said"]
