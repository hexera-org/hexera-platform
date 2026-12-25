# Responsibility: What every route gives the engineer - its scene facts, a build from commands, and the build's measured facts - and the one way a route's gmsh work runs (a child process, so a mesher crash costs one build, never the run).
# Boundaries: no decisions; a route that cannot carry a command out says so in the build's `applied` list.
# Collaborates with: engineer/routes/gmsh_fea.py, engineer/routes/hexcore.py, engineer/routes/foam_cfd.py, engineer/routes/passage_cfd.py, engineer/session.py.
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from meshpipeline.contracts import build_stop
from meshpipeline.contracts.build_stop import STOPPED, STOPPED_BY_USER
from meshpipeline.sandbox import liveness
from meshpipeline.sandbox.liveness import STALLED
from meshpipeline.sandbox.safe_exec import signal_name

logger = logging.getLogger(__name__)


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
    #: a fault of ours that stopped it (a machine that did not run, a measuring that broke): it says nothing about the
    #: commands, so they are never refused, dropped or counted for it (routes/stands)
    ours: bool = False
    #: the fixes Opus made at stops inside this one build (engines/shell_spot), each with its words and what came of it
    inside: list[dict[str, Any]] = field(default_factory=list)

    _KEYS = ("build_id", "ok", "seconds", "mesh_path", "facts_path", "arrays_path", "elements", "applied", "error",
             "engine", "notes", "speed", "surface", "tool", "steps", "started_at", "ended_at", "ours", "inside")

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


#: how much of its own last lines a program that raised is told with
LAST_WORDS = 600


def exit_words(code: int) -> str:
    """How a child ended, in words: only what its exit code says."""
    if code == STOPPED:
        return STOPPED_BY_USER
    by = -code if code < 0 else code - 128 if code > 128 else 0         # (a shell gives a signal as 128 and its number)
    if not by:
        return f"ended with exit code {code}"
    return f"ended by signal {by} ({signal_name(-by)})"


class Ended(int):
    """An exit code, with what was last seen of the memory (`seen`, in words; "" where nothing was read)."""
    seen: str

    def __new__(cls, code: int, seen: str = "") -> Ended:
        made = super().__new__(cls, code)
        made.seen = seen
        return made


def _memory(most: int, last: tuple[float, tuple[int, int] | None]) -> str:
    """The memory in words: the most the program and all it started held, and what its machine had in use of how much."""
    at, room = last
    gib = 1024.0 ** 3
    return "; ".join([*([f"it held {most / gib:.3g} GiB of memory at most"] if most else []),
                      *([f"its machine had {room[0] / gib:.3g} of {room[1] / gib:.3g} GiB in use {time.monotonic() - at:.0f} s before "
                         "the end"] if room else [])])


def last_words(text: str, most: int = 0) -> str:
    """The last whole line of a log, or as many whole lines as `most` letters hold. A program that is ended in the middle of a
    line leaves a piece of one, which is told only when there is nothing else."""
    from meshpipeline.contracts.own_words import own_words
    text = own_words(text)
    rows = [ln.strip() for ln in text.splitlines(keepends=True) if ln.endswith("\n") and ln.strip()] or \
        [ln.strip() for ln in text.splitlines() if ln.strip()][-1:]
    take = 1
    while take < len(rows) and sum(map(len, rows[-take - 1:])) <= most:
        take += 1
    return " | ".join(rows[-take:])


def ended(who: str, code: int, log: Path, *, step: str = "") -> str:
    """A CHILD THAT DID NOT END BY ITSELF, FOR OPUS, THE SAME ON EVERY ROUTE: which program, in which step, how it ended or how
    long it was silent, the memory it had of how much, and the last it wrote. Nothing is said of why: that is not known here."""
    try:
        text, quiet = log.read_text(encoding="utf-8", errors="replace"), time.time() - log.stat().st_mtime
    except OSError:
        text, quiet = "", None
    where = f" in its {step} step" if step else ""
    how = (f"{who} was silent{f' for {quiet:.0f} s' if quiet is not None else ''}{where} (nothing new in its log), so it was stopped"
           if code == STALLED else f"{who} {exit_words(code)}{where}")
    # (one that raised says why in its last lines; one that was ended from outside was in the middle of something)
    last = last_words(text, LAST_WORDS if 0 < code <= 128 else 0)
    seen = getattr(code, "seen", "")
    return f"{how}. " + (f"{seen[0].upper()}{seen[1:]}. " if seen else "") + (f"The last of its log: {last}" if last else
                                                                          "Its log holds only warnings of the libraries it uses" if text.strip()
                                                                          else "Its log is empty")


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
              poll_s: float = 2.0, reader: Any = None, on: dict[str, Any] | None = None) -> tuple[int, float, str]:
    """Run `python -m module args...` until it ends - however long that is, while it makes progress (its log or its
    `watch` folder changing). Returns (exit code, seconds, last lines of its log); exit code STALLED means it showed
    no progress for `stall_s` and was stopped. `reader`: see run_watched. `on`: the machine it needs (a contracts/
    mesh_machine decision), there or not at all."""
    from meshpipeline.contracts import mesh_machine as MM
    from meshpipeline.engines import build_machine as BM
    argv, env = [sys.executable, "-m", module, *args], _child_env()
    machine = "" if on else BM.machine_for(module, args)      # RUN-20: the machine the job holds, when it is up now

    def there() -> Any:
        return BM.MachineChild(module, args, on=on or MM.held(machine), log=log, watch=watch is not None,
                               here=None if on else lambda: _here(argv, log, env=env, mode="a"))
    return run_watched(argv, log=log, env=env, stall_s=stall_s, watch=watch, poll_s=poll_s, reader=reader,
                       start=there if on or machine else None)


def run_where_it_fits(module: str, args: list[str], *, mesh: Path, log: Path, watch: Path, reader: Any,
                      stall_s: float = STALL_S) -> tuple[int, float, str]:
    """A PROGRAM THAT READS A FINISHED MESH, ON A MACHINE THAT HOLDS THE MESH (RUN-3): it begins where run_child begins it, and
    when there was no memory left for it there, the same program runs one machine up, until it ends in another way, ran on the
    largest, or that machine was not to be had. `mesh`: the folder of the mesh it reads, whose files the machine carries too."""
    from meshpipeline.cad.fork_map import limits
    from meshpipeline.contracts import mesh_execution as ME
    from meshpipeline.contracts import mesh_machine as MM
    from meshpipeline.contracts import mesh_progress
    from meshpipeline.engines import build_machine as BM
    from meshpipeline.engines import child_says
    t0, free = time.monotonic(), float(limits()["free_mb"]) / 1024
    held = BM.machine_for(module, args)
    on = MM.held(held) if held else None
    code, _s, tail = run_child(module, args, log=log, stall_s=stall_s, watch=watch, reader=reader)
    while child_says.had_no_room(code) and ME.mesh_executor_bound():
        files = sum(p.stat().st_size for p in mesh.rglob("*") if p.is_file()) / 2 ** 30
        up = MM.step_up(on) if on else MM.choose(process_gib=free, workspace_gib=files, why="out_of_memory")
        if up is None:
            break
        logger.warning("%s had no memory left on %s (%s): it runs again on %s", module, (on or {}).get("machine") or (on or {}).get(
            "where") or "the worker", child_says.ended_words(code, tail), up["machine"] or up["where"])
        mesh_progress.report({"key": "shell_local", "label": "shell_local", "words":
                              f"This step goes on on a bigger machine ({up['memory_gib']:.0f} GB). Your mesh is safe"})
        reader.anew(time.monotonic())
        on = up
        code, _s, tail = run_child(module, args, log=log, stall_s=stall_s, watch=watch, reader=reader, on=on)
    return code, time.monotonic() - t0, tail


def _here(argv: list[str], log: Path, *, cwd: Path | None = None, env: dict[str, str] | None = None, mode: str = "w"):
    with open(log, mode, encoding="utf-8") as fh:       # (the child keeps its own handle)
        return subprocess.Popen(argv, stdout=fh, stderr=subprocess.STDOUT, cwd=cwd, env=env,
                                start_new_session=(os.name != "nt"))


def _end(proc: Any) -> None:
    """The program and everything it started ended, a tool in a group of its own too (an MPI rank). One on another
    machine (engines/build_machine.MachineChild) is ended there; `local` is the one it runs here instead, when it does."""
    from meshpipeline.engines.progress_watch import kill_group
    own = getattr(proc, "local", proc)
    if own is not None:
        kill_group(own)
    if own is not proc:
        proc.kill()
        proc.wait()


def run_watched(argv: list[str], *, log: Path, cwd: Path | None = None, env: dict[str, str] | None = None,
                stall_s: float = STALL_S, watch: Path | None = None,
                poll_s: float = 2.0, reader: Any = None, start: Any = None) -> tuple[int, float, str]:
    """Run a program until it ends, its output in `log`: stopped only when neither its log nor its `watch` folder
    has changed for `stall_s` (exit code STALLED), or when the user takes a mesh that is ready (contracts/build_stop:
    exit code STOPPED; nothing is started once it was asked). Returns (exit code, seconds, last lines of its log).
    A program in which NOTHING moves - no line, no file, no processor time in it or in anything it started - is stopped
    after liveness.STILL_S whatever step it is in and whatever its pace was; on another machine that machine looks.
    `reader` (engines/mesher_log.GmshLogReader): read on every poll - the mesher's stage and count go to the run box,
    and a build with a pace of its own is stopped only once it is also quiet past its own STOP_MULTIPLE (a slow part
    gets longer than `stall_s`, never less). A reader with a `past_limit` ends the run when that says so, however busy
    the log is; one with a `pid` is told the process. `start`: what starts it when it runs on another machine
    (engines/build_machine.MachineChild), watched the same. Once its job was cancelled or handed on (contracts/
    mesh_execution.job_given_up, asked before it starts and at every poll) it is stopped the same way: JobGivenUp."""
    from meshpipeline.contracts.execution_guard import JobGivenUp
    from meshpipeline.contracts.mesh_execution import job_given_up
    t0 = time.monotonic()
    log.parent.mkdir(parents=True, exist_ok=True)
    if build_stop.asked():
        return STOPPED, 0.0, STOPPED_BY_USER
    gone = job_given_up()
    if gone:
        raise JobGivenUp(log.stem, gone)
    if start is not None:
        log.write_text("", encoding="utf-8")
    proc = start() if start is not None else _here(argv, log, cwd=cwd, env=env)
    if hasattr(reader, "pid"):
        reader.pid = getattr(proc, "pid", None)     # (it reads more than the log: engineer/surface_watch)
    last, moved = (*_progress(log, watch), 0), time.monotonic()
    still = liveness.Stillness(min(float(stall_s), liveness.STILL_S))
    room: tuple[float, tuple[int, int] | None] = (t0, None)
    again = 0
    while True:
        try:
            code = proc.wait(timeout=max(0.01, float(poll_s)))
            break
        except subprocess.TimeoutExpired:
            pass
        if build_stop.asked():
            _end(proc)
            code = STOPPED
            break
        gone = job_given_up()
        if gone:
            _end(proc)
            raise JobGivenUp(log.stem, gone)
        now = (*_progress(log, watch), getattr(proc, "moves", 0))
        if getattr(proc, "again", 0) != again:
            # (its machine was lost: it began anew on another, its log with it, and what the reader had seen is of the other run)
            again = proc.again
            if (anew := getattr(reader, "anew", None)) is not None:
                anew(time.monotonic())
        if reader is not None:
            try:
                reader.poll()
            except Exception:  # noqa: BLE001 - reading the log is a courtesy, never a reason to stop
                reader = None
        over = getattr(reader, "past_limit", None)
        if over is not None and over(time.monotonic()):      # (busy or not: its log never went quiet)
            _end(proc)
            code = STALLED
            break
        dead = still.over(getattr(getattr(proc, "local", proc), "pid", None))
        room = (time.monotonic(), liveness.memory_in_use() if getattr(proc, "local", proc) is not None else None)
        if now != last or getattr(proc, "waiting", False):
            last, moved = now, time.monotonic()
        elif (dead and time.monotonic() - moved > still.limit_s) or (time.monotonic() - moved > float(stall_s) and (
                reader is None or reader.pace.stop_due(time.monotonic(), stall_s))):
            if (told := getattr(reader, "silent", None)) is not None:       # (what was going on then: engineer/surface_watch)
                told(time.monotonic())
            _end(proc)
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
    if code < 0 or code > 128:
        code = Ended(code, getattr(proc, "ended", "") or _memory(still.most_bytes, room))
    return code, time.monotonic() - t0, tail


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)
