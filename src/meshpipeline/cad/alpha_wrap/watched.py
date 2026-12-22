# Responsibility: WATCH-1 for the wall stage - the one place the wrap's programs and the wall's own loops meet the
# progress watch (engines/progress_watch): a child program run until it ends or is stuck, an in-process loop ticked
# until it ends or is stuck, and the longest quiet each kind showed (information for the window table only).
# Owns: which stage kind each step is watched as, the wrap program's progress counter, the quiet bookkeeping.
# Boundaries: never sizes, counts or branches anything; a step it finds stuck fails alone and its caller takes its next
# planned step (said with the record's sentence). No clock of its own.
# Collaborates with: engines/progress_watch.py (frozen API), cad/alpha_wrap/wrap.py, remesh.py, local.py, gate.py,
# graft.py, features.py, inside.py.
"""WATCH-1 IN THE WALL STAGE: every step of the wall runs until it is done or the progress watch finds it stuck.

* the wrap program (hexera-alphawrap 3 and later) prints a line every WRAP_TICK_GATES gates it treats, at each of its
  phases and when it writes: kind "wrap_fine" (a short window). An older program prints only at its end: kind "wrap"
  (the long window it was measured with), never the short one.
* the surface re-mesher prints its passes (verbosity REMESH_VERBOSITY): kind "remesh".
* the wall's own loops (the gate's moves, the stitching, the sharp edges, the inside corners) tick per move or round:
  kind "wall".
QUIET keeps the longest quiet each kind showed in this process - information only (it goes to the record's
"watch_quiet_s", never into the wall), read to set the window table's rows (tools: hexwall_lab/quiet.py).

THE STAGE'S OWN LOG CARRIES THE TICKS (WALL-tmp28): whoever watches the wall stage as one child (the runner, on the stage's
log) sees the same progress - each child program's newest line is echoed to the stage's output ("[wrap_fine] [aw]
gates ..."), at most one a look, and each loop says its count ("[wall] the gate: 4096") at most every SAY_EVERY_S.
Output only: what is said never changes the wall."""
from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: the wrap program's progress line: "[aw] gates <n> steiner <m>" every WRAP_TICK_GATES gates (alphawrap.cpp)
WRAP_COUNTER = {"gates": r"^\[aw\] gates (\d+)"}
#: ...and the Steiner points it has placed so far (WALL-tmp29: the count a wrap heading far past its plan is judged by)
WRAP_STEINER = r"^\[aw\] gates \d+ steiner (\d+)"
#: a pass of the re-mesher: "66758 splitted,      108 collapsed,    13457 swapped"
REMESH_CHANGES = r"(\d+) (?:splitted|collapsed|swapped)"
#: the program version from which it prints progress lines
WRAP_TICKS_FROM = 3
#: the re-mesher's verbosity under the watch: its passes are printed (output only, the mesh is the same)
REMESH_VERBOSITY = "5"
#: the longest quiet each kind showed in this process (s) - information only
QUIET: dict[str, float] = {}
_VERSION: dict[str, int] = {}
#: WALL-tmp28: a loop says its count on the stage's output at most this often (output only; the wall never depends on it)
SAY_EVERY_S = 5.0
#: ... and an echoed line is cut to this many characters
SAY_CHARS = 200
#: a pass is going round when this many times its own list's length of tries, and at least so many, took nothing off it
ROUND_TIMES = 3
ROUND_LEAST = 5000


def say(line: str) -> None:
    """One progress line on the stage's own output (WALL-tmp28) - what the stage's watcher reads as a token."""
    print(f"[wall] {line}"[:SAY_CHARS], flush=True)


#: the workspace the wall stage notes its steps in (bodyfit_mesh.wrap sets it); None: nothing is noted
NOTE_IN: list[Path | None] = [None]
_DOING: dict[str, Any] = {}


def doing(words: str, n: int | None = None, unit: str = "") -> None:
    """THE STEP THE WRAP IS ON, FOR THE USER, with a count that moves only when the work does ("Cleaning the wall",
    12,400 "thin triangles left"): the run's live line. Never raises, never changes the wall."""
    from meshpipeline.engines.mesher_stage import note
    now = time.monotonic()
    if words == _DOING.get("words") and (n == _DOING.get("n") or now - float(_DOING.get("at") or 0.0) < SAY_EVERY_S):
        return
    _DOING.update(words=words, n=n, at=now)
    if NOTE_IN[0] is not None:
        note(NOTE_IN[0], "wrap", words, n=n, unit=unit, words=words)


def _newest_line(path: Path, start: int) -> tuple[str, int]:
    """(the newest complete line written to `path` since byte `start`, the offset after it) - ('', start) if none."""
    try:
        with open(path, "rb") as fh:
            fh.seek(start)
            chunk = fh.read()
    except OSError:
        return "", start
    end = chunk.rfind(b"\n")
    if end < 0:
        return "", start
    lines = [ln for ln in chunk[:end].split(b"\n") if ln.strip()]
    return (lines[-1].decode("utf-8", "replace").strip() if lines else ""), start + end + 1


def _note(kind: str, quiet_s: float) -> None:
    if quiet_s > QUIET.get(kind, 0.0):
        QUIET[kind] = round(float(quiet_s), 1)


def program_version(exe: str) -> int:
    """The wrap program's own version number (`--version`: "hexera-alphawrap N ..."), 0 when it cannot be read."""
    if exe in _VERSION:
        return _VERSION[exe]
    v = 0
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60, check=False)
        parts = (r.stdout or "").split()
        if len(parts) >= 2 and parts[0] == "hexera-alphawrap" and parts[1].isdigit():
            v = int(parts[1])
    except (OSError, subprocess.SubprocessError):
        v = 0
    _VERSION[exe] = v
    return v


def wrap_kind(exe: str) -> tuple[str, dict[str, str] | None, str | None]:
    """(stage kind, counters, total counter) the wrap program is watched with: the short window only for a program that
    prints its progress."""
    if program_version(exe) >= WRAP_TICKS_FROM:
        return "wrap_fine", WRAP_COUNTER, "gates"
    return "wrap", None, None


#: WALL-tmp29, A WRAP HEADING FAR PAST ITS PLAN TAKES THE NEXT PLANNED SIZE: the rule the count cap is said under
RULE_BEYOND = "WALL-tmp29"


@dataclass
class Beyond:
    """A child stopped by its count cap (WALL-tmp29): it was heading far past what its plan counted. `facts` is the
    record's watch facts (rule, verdict "beyond_plan", the plain sentence)."""
    returncode: int | None
    facts: dict
    command: list[str] = field(default_factory=list)
    stopped: bool = True


def run_child(cmd: Sequence[str], kind: str, *, log_path: Path, cwd: str | os.PathLike | None = None,
              outputs: Sequence[str | os.PathLike] = (), counters: Mapping[str, str] | None = None,
              total_counter: str | None = None, plain: str = "", poll_s: float = 2.0,
              cap: tuple[str, float, str] | None = None,
              popen: Callable[..., subprocess.Popen] = subprocess.Popen,
              sleep: Callable[[float], None] = time.sleep) -> Any:
    """progress_watch.ChildWatch's loop, the longest quiet kept (QUIET): runs `cmd` (stdout and stderr to `log_path`)
    until it ends or is stalled / crawling (then its whole group is stopped). Returns progress_watch.ChildOutcome.
    `cap` (WALL-tmp29) = (a pattern whose first group is a count the child prints, the count it may reach, the plain
    sentence): past it the child is stopped as heading far past its plan - a count, never a clock - and a Beyond is
    returned."""
    from meshpipeline.engines import progress_watch as PW
    capped = re.compile(cap[0]) if cap else None
    with open(log_path, "ab") as fh:
        start = start_0 = fh.tell()
        proc = popen(list(cmd), cwd=None if cwd is None else str(cwd), stdout=fh, stderr=subprocess.STDOUT,
                     **PW.new_group())
        w = PW.ChildWatch(proc.pid, kind, logs=[log_path], counters=counters, outputs=outputs,
                          total_counter=total_counter, plain=plain,
                          watched=os.path.basename(str(cmd[0])) if cmd else "child")
        while proc.poll() is None:
            verdict = w.poll()
            _note(kind, w.watch.quiet_s())
            # WALL-tmp28: the child's newest line on the stage's own output
            line, start = _newest_line(Path(log_path), start)
            if line:
                print(f"[{kind}] {line}"[:SAY_CHARS], flush=True)
                placed = re.search(WRAP_STEINER, line)
                if placed:
                    doing("Wrapping the part in a closed skin", int(placed.group(1)), "points placed")
                elif len(changed := re.findall(REMESH_CHANGES, line)) >= 2:
                    # (its passes change less and less until the wall is done)
                    doing("Making the wall's triangles", sum(int(c) for c in changed), "changes in the last pass")
            m = capped.search(line) if (capped is not None and cap is not None and line) else None
            if m is not None and cap is not None and float(m.group(1)) > float(cap[1]):
                PW.kill_group(proc, sleep=sleep)
                return Beyond(proc.returncode, {"rule": RULE_BEYOND, "verdict": "beyond_plan", "words": cap[2],
                                                "count": int(float(m.group(1))), "cap": int(cap[1])}, list(cmd))
            if verdict is not None:
                stopped = PW.kill_group(proc, sleep=sleep)
                return PW.ChildOutcome(proc.returncode, w.record(stopped=stopped), list(cmd))
            sleep(poll_s)
        w.poll()
    if capped is not None and cap is not None:
        # REPEATABLE: a child that passed its cap and ended between two looks is judged by the count it printed, the
        # same as one caught running - never by when the look fell
        try:
            text = Path(log_path).read_bytes()[start_0:].decode("utf-8", "replace")
        except OSError:
            text = ""
        counts = [float(m.group(1)) for m in (capped.search(ln.strip()) for ln in text.splitlines()) if m]
        if counts and max(counts) > float(cap[1]):
            return Beyond(proc.returncode, {"rule": RULE_BEYOND, "verdict": "beyond_plan", "words": cap[2],
                                            "count": int(max(counts)), "cap": int(cap[1])}, list(cmd))
    return PW.ChildOutcome(proc.returncode, w.record(), list(cmd))


class Loop:
    """An in-process loop of the wall under the watch (kind "wall"): tick(done) at each move or round; stuck() is the
    verdict (None while it moves). Off (never stuck) when the stage is not watched."""

    def __init__(self, what: str, *, total: float | None = None, kind: str = "wall", plain: str = "",
                 every: int = 1) -> None:
        from meshpipeline.engines import progress_watch as PW
        self.kind = kind
        self.w = PW.Watch(kind, total=total, watched=what, plain=plain)
        # a fast loop (the gate's moves) hands on only every `every`-th tick: the watch keeps a pace entry per count
        self.every = max(1, int(every))
        self._n = 0
        self.verdict: Any = None
        self.what = what
        self._said = time.monotonic()
        self._words, self._unit = "", ""
        self._low: float | None = None
        self._first = self._idle = 0
        #: the passes stopped for going round without getting anywhere (`left` never lower), each in plain words
        self.rounds: list[str] = []

    def begin(self, words: str, unit: str, left: int) -> None:
        """A pass that works down a list starts: `left` items on it. Its progress is that number going down."""
        self._words, self._unit = words, unit
        self._low, self._first, self._idle = float(left), int(left), 0
        doing(words, int(left), unit)

    def round_and_round(self, left: int, show: int | None = None) -> bool:
        """REAL PROGRESS, not movement: True once the list has not been shorter than its shortest for several times
        its own length (a count of tries, never a clock) - each move makes as much new work as it takes away. `show`: what the user reads as
        left, when the pass ends by a count before its list does."""
        if self._low is None:
            return False
        if left < self._low:
            self._low, self._idle = float(left), 0
        else:
            self._idle += 1
        if self._n % self.every == 0:
            doing(self._words, int(self._low if show is None else show), self._unit)
        if self._idle <= max(ROUND_LEAST, ROUND_TIMES * self._first):
            return False
        self.rounds.append(f"{self._words.lower()} stopped getting anywhere at {int(self._low):,} {self._unit} "
                           f"({self._idle:,} more tries took none away)")
        say(self.rounds[-1])
        self._low = None
        return True

    def tick(self, done: float | None = None) -> bool:
        """Report progress; True once the loop is stuck (stop it, take the next planned step)."""
        if self.w is None:
            return False
        self._n += 1
        if self._n % self.every:
            return False
        # judged BEFORE the tick: the move or round since the last one took past the window (stalled), or the pace says
        # it will never end (crawling) - an in-process step cannot be judged while it runs
        if self.stuck():
            return True
        self.w.tick(done)
        now = time.monotonic()
        if now - self._said >= SAY_EVERY_S:
            # WALL-tmp28: the count on the stage's own output (output only)
            self._said = now
            say(f"{self.what}: {self._n if done is None else done}")
        return False

    def stuck(self) -> bool:
        if self.w is None:
            return False
        _note(self.kind, self.w.quiet_s())
        self.verdict = self.w.stuck()
        return self.verdict is not None

    def done(self) -> None:
        """The loop ended: its last quiet noted."""
        if self.w is not None:
            _note(self.kind, self.w.quiet_s())

    def facts(self, then: str) -> dict | None:
        """The stopped step's record (rule, verdict, the plain sentence); None while it was healthy."""
        if self.w is None or self.verdict is None:
            return None
        return self.w.record().facts(then=then)


__all__ = ["QUIET", "REMESH_VERBOSITY", "RULE_BEYOND", "SAY_EVERY_S", "WRAP_COUNTER", "WRAP_STEINER", "Beyond", "Loop",
           "doing", "program_version", "run_child", "say", "wrap_kind"]
