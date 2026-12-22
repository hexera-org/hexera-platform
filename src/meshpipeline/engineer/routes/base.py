# Responsibility: What every route gives the engineer - its scene facts, a build from commands, and the build's measured facts - and the one way a route's gmsh work runs (a child process, so a mesher crash costs one build, never the run).
# Boundaries: no decisions; a route that cannot carry a command out says so in the build's `applied` list.
# Collaborates with: engineer/routes/gmsh_fea.py, engineer/routes/hexcore.py, engineer/routes/foam_cfd.py, engineer/routes/passage_cfd.py, engineer/session.py.
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class BuildResult:
    """One build: whether the mesher made a mesh, the mesh file, its measured facts, and what became of every
    command (carried out, or not and why)."""

    build_id: str
    ok: bool
    seconds: float
    mesh_path: str = ""
    facts_path: str = ""
    arrays_path: str = ""
    elements: int = 0
    applied: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""
    engine: str = ""
    notes: list[str] = field(default_factory=list)
    #: the speed table's sample (engineer/mesher_speed): mesher, threads, mesh_seconds, elements; {} when not logged
    speed: dict[str, Any] = field(default_factory=dict)
    #: the build's own surface mesh ({triangles, quads, area_mm2}), {} when the route does not say
    surface: dict[str, Any] = field(default_factory=dict)
    #: THE MESHER ITSELF as the build ran it ({name, version, ...}: the child reads its own version - gmsh.__version__ -
    #: and the volume mesher it set), {} when the route does not say (the pipeline canvas shows nothing then)
    tool: dict[str, Any] = field(default_factory=dict)
    #: the mesher's own steps with their wall-clock times (contracts/mesh_progress.Timeline), [] when none was reported
    steps: list[dict[str, Any]] = field(default_factory=list)
    #: the build's wall-clock start and end (epoch seconds, the server's clock), None when not timed
    started_at: float | None = None
    ended_at: float | None = None

    _KEYS = ("build_id", "ok", "seconds", "mesh_path", "facts_path", "arrays_path", "elements", "applied", "error",
             "engine", "notes", "speed", "surface", "tool", "steps", "started_at", "ended_at")

    def to_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self._KEYS}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> BuildResult:
        return cls(**{k: d.get(k) for k in cls._KEYS if k in d})  # type: ignore[arg-type]


def _child_env() -> dict[str, str]:
    """The build child's environment: this process's, forwarded whole by the one place that does so for a mesh run
    (fea_driver.shell_env, hash order pinned while determinism is on), plus this checkout's package root."""
    from meshpipeline.engines.fea_driver import shell_env
    env = shell_env()
    here = Path(__file__).resolve().parents[3]          # .../src
    env["PYTHONPATH"] = os.pathsep.join([str(here), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    return env


#: NO CLOCK ON A BUILD THAT MOVES (Areen, 14 Dec: big meshes can take hours): a build is stopped only when it shows no
#: progress - no new line in its log, no new or growing file in its folder - for this long. Then it is a failed build:
#: the engineer is told and tries something else, and the best mesh so far stands.
STALL_S = 20 * 60.0
#: the exit code of a build stopped on a stall: no signal's number (it was -9, what a child killed for memory ends with,
#: so every build that ran out of memory was told as "no progress": mesh hunt, 22 Dec)
STALLED = -1009


def exit_words(code: int) -> str:
    """How a child ended, in words: a kill from outside is its machine's memory limit."""
    return "exit -9: it was killed, which is what running out of memory looks like" if code == -9 else f"exit {code}"


def _progress(log: Path, watch: Path | None) -> tuple:
    """What a running build has written so far: each file's size and time (its log, and its folder's files)."""
    files = [log, *(sorted(p for p in watch.rglob("*") if p.is_file()) if watch is not None and watch.exists() else [])]
    sig = []
    for p in files:
        try:
            st = p.stat()
        except OSError:
            continue
        sig.append((str(p), st.st_size, st.st_mtime_ns))
    return tuple(sig)


def run_child(module: str, args: list[str], *, log: Path, stall_s: float = STALL_S, watch: Path | None = None,
              poll_s: float = 2.0, reader: Any = None) -> tuple[int, float, str]:
    """Run `python -m module args...` until it ends - however long that is, while it makes progress (its log or its
    `watch` folder changing). Returns (exit code, seconds, last lines of its log); exit code STALLED means it showed
    no progress for `stall_s` and was stopped. `reader`: see run_watched."""
    return run_watched([sys.executable, "-m", module, *args], log=log, env=_child_env(), stall_s=stall_s,
                       watch=watch, poll_s=poll_s, reader=reader)


def run_watched(argv: list[str], *, log: Path, cwd: Path | None = None, env: dict[str, str] | None = None,
                stall_s: float = STALL_S, watch: Path | None = None,
                poll_s: float = 2.0, reader: Any = None) -> tuple[int, float, str]:
    """Run a program until it ends, its output in `log`: stopped only when neither its log nor its `watch` folder
    has changed for `stall_s` (exit code STALLED). Returns (exit code, seconds, last lines of its log).
    `reader` (engines/mesher_log.GmshLogReader): read on every poll - the mesher's stage and count go to the run box,
    and a build with a pace of its own is stopped only once it is also quiet past its own STOP_MULTIPLE (a slow part
    gets longer than `stall_s`, never less).
    Its job is asked about before it starts and at every poll (contracts/mesh_execution.abandonment_reason): once the
    job was cancelled or handed on, the program and everything it started is stopped (JobGivenUp)."""
    from meshpipeline.contracts.execution_guard import JobGivenUp
    from meshpipeline.contracts.mesh_execution import abandonment_reason
    from meshpipeline.engines.progress_watch import kill_group
    t0 = time.monotonic()
    log.parent.mkdir(parents=True, exist_ok=True)
    gone = abandonment_reason()
    if gone:
        raise JobGivenUp(log.stem, gone)
    with open(log, "w", encoding="utf-8") as fh:
        proc = subprocess.Popen(argv, stdout=fh, stderr=subprocess.STDOUT, cwd=cwd, env=env,
                                start_new_session=(os.name != "nt"))
        last, moved = _progress(log, watch), time.monotonic()
        while True:
            try:
                code = proc.wait(timeout=max(0.01, float(poll_s)))
                break
            except subprocess.TimeoutExpired:
                pass
            gone = abandonment_reason()
            if gone:
                kill_group(proc)
                raise JobGivenUp(log.stem, gone)
            now = _progress(log, watch)
            if reader is not None:
                try:
                    reader.poll()
                except Exception:  # noqa: BLE001 - reading the log is a courtesy, never a reason to stop
                    reader = None
            if now != last:
                last, moved = now, time.monotonic()
            elif time.monotonic() - moved > float(stall_s) and (
                    reader is None or reader.pace.stop_due(time.monotonic(), stall_s)):
                proc.kill()
                proc.wait()
                code = STALLED
                break
    if reader is not None:
        try:
            reader.poll()          # (its last lines: the closing stage and count)
        except Exception:  # noqa: BLE001
            pass
    tail = ""
    try:
        tail = "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-15:])
    except OSError:
        pass
    return code, time.monotonic() - t0, tail


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)
