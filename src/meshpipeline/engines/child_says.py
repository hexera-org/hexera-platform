# Responsibility: What a program that works on a whole finished mesh says while it works (its step and how far it is), and how it
#   ends when its machine has no memory left for it.
# Owns: the lines it writes for that (MARK), the reader that hands them to the run's live line, and the room it may take.
# Boundaries: measures nothing and decides nothing. A program that nobody started as one (run) says nothing.
# Collaborates with: engineer/routes/hexcore.py, foam_cfd.py and engines/solve_job.py (programs of their own beside the worker or
#   on the mesh machine), engineer/routes/stands.py and pipeline/delivery_checks.py (which read them), contracts/mesh_progress.
"""A STEP THAT COMPUTES SAYS SO, AND ITS END IS NEVER THE RUN'S. Measuring a mesh of 20 million cells held 9 GB for eleven
minutes without a line, and trying a solver on it 12 GB, in the very process that carried the run: when the machine had no
more to give, the finished mesh went with it. Such a step is a program of its own. It takes no more memory than is free, so
it is this program that ends, in words, and not whatever the machine picks."""
from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: how a line that says a step begins, in the program's own log
MARK = "[step] "
#: the exit code of a program whose machine had no memory left for it
NO_ROOM = 73
#: ... and of one that no machine was to be had for
NO_MACHINE = 74
#: what its last line starts with then
NO_ROOM_SAID = "out of memory:"
#: how often a count inside one step is said again
EVERY_S = 5.0

_lock = threading.Lock()
_speaks = False
_last: tuple[str, float] = ("", 0.0)


def say(key: str, words: str = "", *, n: int | None = None, of: int | None = None, unit: str = "") -> None:
    """This program is at the step `key` (contracts/narration words it, or `words` does), `n` of `of` through it."""
    global _last
    if not _speaks:
        return
    with _lock:
        now, ident = time.monotonic(), f"{key}|{words}"
        if ident == _last[0] and now - _last[1] < EVERY_S and not (n is not None and n == of):
            return
        _last = (ident, now)
        row = {"key": key, "label": key, "words": words, "n": n, "of": of, "unit": unit}
        print(MARK + json.dumps({k: v for k, v in row.items() if v not in (None, "")}), flush=True)


def _held_gib() -> float:
    try:
        rows = dict(ln.split(":", 1) for ln in Path("/proc/self/status").read_text().splitlines() if ":" in ln)
        return float(rows["VmHWM"].split()[0]) / 2 ** 20
    except (OSError, KeyError, ValueError, IndexError):
        return 0.0


def _take_only_what_is_free() -> float:
    """No more memory than the machine has free now (all but the runner's share), so that this program is told it has none left.
    What that is, in GiB; 0 where it cannot be set."""
    try:
        import resource

        from meshpipeline.cad.fork_map import limits
        from meshpipeline.sandbox.liveness import MEMORY_GUARD_SHARE
        free = float(limits()["free_mb"]) * 2 ** 20 * MEMORY_GUARD_SHARE
        if not 0 < free < float("inf"):
            return 0.0
        held = int(Path("/proc/self/statm").read_text().split()[5]) * resource.getpagesize()
        _soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
        most = int(held + free)
        if hard != resource.RLIM_INFINITY:
            most = min(most, hard)
        resource.setrlimit(resource.RLIMIT_DATA, (most, hard))
        return free / 2 ** 30
    except (ImportError, OSError, ValueError, IndexError):
        return 0.0


def run(work: Callable[[], int]) -> int:
    """The program: `work` with its steps said, and an end by memory told as its last line. Returns its exit code."""
    global _speaks
    _speaks = True
    room = _take_only_what_is_free()
    try:
        return work()
    except MemoryError:
        logger.exception("this program had no memory left")
        print(no_room_words(room), flush=True)
        return NO_ROOM


def no_room_words(room: float = 0.0) -> str:
    held = _held_gib()
    return NO_ROOM_SAID + (f" it held {held:.1f} GiB and needed more" if held else " it needed more than there was") + (
        f", and its machine had {room:.1f} GiB free when it began" if room else "")


def had_no_room(code: int) -> bool:
    """Whether such a program ended for want of memory: it said so, or its machine's kernel ended it (nothing else sends it that)."""
    return code in (NO_ROOM, -9)


def ended_words(code: int, tail: str) -> str:
    """How such a program ended, in words, from its exit code and the last lines of its log ("" when it ended well)."""
    from meshpipeline.engineer.routes.base import exit_words
    if code == 0:
        return ""
    rows = [ln.strip() for ln in tail.splitlines() if ln.strip() and not ln.startswith(MARK)]
    if code == NO_ROOM:
        return rows[-1] if rows and rows[-1].startswith(NO_ROOM_SAID) else f"{NO_ROOM_SAID} its machine had no more"
    if code == NO_MACHINE:
        return "the machine this step needs was not to be had just now"
    seen = str(getattr(code, "seen", "") or "")
    return ": ".join([exit_words(code), *([seen] if seen else []), *rows[-1:]])


class _Pace:
    """No pace of its own: quiet for as long as the caller allows is a stall (routes/base.run_watched)."""

    @staticmethod
    def stop_due(_now: float, _stall_s: float) -> bool:
        return True


class Reader:
    """Reads a program's log as it grows and hands each step it says to the run's live line (contracts/mesh_progress). Never
    raises."""

    #: how often a step with nothing new to say is said to go on
    BEAT_S = 120.0

    def __init__(self, log: Path) -> None:
        self.log, self.pace, self.pid = Path(log), _Pace(), None
        self.anew(time.monotonic())

    def anew(self, now: float) -> None:
        self.pos, self.buf, self.at = 0, "", now
        self.said: dict[str, Any] = {}

    def poll(self, now: float | None = None) -> None:
        from meshpipeline.contracts import mesh_progress
        now = time.monotonic() if now is None else now
        try:
            with open(self.log, encoding="utf-8", errors="replace") as fh:
                fh.seek(self.pos)
                self.buf += fh.read()
                self.pos = fh.tell()
        except OSError:
            return
        *lines, self.buf = self.buf.split("\n")
        for line in lines:
            if not line.startswith(MARK):
                continue
            try:
                self.said = dict(json.loads(line[len(MARK):]))
            except (TypeError, ValueError):
                continue
            mesh_progress.report(self.said)
            self.at = now
        if self.pid is not None and self.said and now - self.at >= self.BEAT_S:
            # (one beside this process: on its machine, the exchange says it)
            mesh_progress.beat()
            self.at = now


__all__ = ["MARK", "NO_MACHINE", "NO_ROOM", "NO_ROOM_SAID", "Reader", "ended_words", "had_no_room", "no_room_words", "run", "say"]
