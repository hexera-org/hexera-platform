"""The per-surface no-progress watchdog (mesh hunt H1/H4), for any gmsh-based route.

gmsh meshes the surfaces one by one and says so in its log ("Meshing surface 15 (Discrete surface, MeshAdapt)"). A
surface that never finishes leaves the log quiet on that line, and nothing inside gmsh can be stopped from Python, so
the build ran into the job's wall (21 Dec, real FIND Mixer_1_stage.stl, 1268 triangles: one discrete surface in
MeshAdapt past 1800 s). This module watches the log from the parent process, says which surfaces were being meshed
when it went quiet; the build then stops there and Opus is asked (engineer/spot).

How a route uses it (engineer/routes/gmsh_fea): ``watch = SurfaceWatch(log, threads=n)``, wrapped round the route's own log
reader with ``WatchedReader(reader, watch, floor_s)`` and the build run with ``stall_s=watch.quiet_s``; when the child is
stopped, ``watch.fired`` lists the quiet surfaces.

OUTSIDE THE FACE BY FACE STEP (22 Dec: a build that went quiet while it read the part, spaced the edges, filled a volume or
curved its elements was stopped by nothing) the rule is the one the CFD fill has (engines/progress_watch, signs_of_life): a
new line in the log, memory that grows, or our own code getting to a line it had not been at is movement; none of them for
the window measured on healthy builds, and for STOP_MULTIPLE times this build's own longest silence so far (a big assembly is
slow at everything), is a build that is stuck. No clock: what moves runs on.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from meshpipeline.engines.gmsh.gmsh_log import unrolled
from meshpipeline.engines.mesher_log import (
    AT_ONCE,
    STOP_MULTIPLE,
    SURFACE_LINE,
    SURFACES_DONE,
    SURFACES_START,
    VOLUME_DONE,
    VOLUME_START,
)
from meshpipeline.engines.progress_watch import STAGE_KINDS
from meshpipeline.engines.signs_of_life import FILE as MARKS

#: the kind of step a solid's build is outside its faces, with its window (progress_watch.LONGEST_HEALTHY_QUIET_S)
KIND = "solid"

#: how long one surface may go with nothing moving, neither gmsh's log nor its memory, before it is judged stuck. Measured
#: 21 Dec on the pinned FEA FIND baseline: the WHOLE surface stage ("Done meshing 2D (Wall ...)") took at most 25.5 s over
#: 211 builds that reached it, so 300 s on one surface is past 10x the slowest whole surface stage seen
SURFACE_QUIET_S = 300.0
#: gmsh writes no line while it fills one face, however long (22 Dec: a plate of one face, 1,000 mm at 0.35 mm, still
#: going at 495 s), but every point it adds is kept: memory that grew by this share since it last moved is movement (that
#: plate never went 15 s without). Then it swaps and smooths what it made, and nothing grows: 190 s after 95 s of growing
#: by MeshAdapt, over 150 s after 345 s by Delaunay. So a face that grew that long is given that much longer, by the
#: multiple of its own pace every other stage is stopped at (engines/mesher_log.STOP_MULTIPLE)
GROWS = 0.01



class SurfaceWatch:
    """Reads a gmsh log as it grows and says, once the surface stage has been quiet for `quiet_s`, which surfaces were
    being meshed (the last `threads` started: gmsh meshes that many at once). Pure on its input lines, so it is tested
    without a mesher."""

    def __init__(self, log: Path | None = None, *, quiet_s: float = SURFACE_QUIET_S, threads: int = 1,
                 now: float | None = None) -> None:
        self.log = Path(log) if log is not None else None
        self.quiet_s = float(quiet_s)
        self.threads = max(1, int(threads))
        self.pos = 0
        self.buf = ""
        self.in_2d = False
        self.started: list[tuple[int, str]] = []
        self.copies: dict[int, int] = {}
        self.last = time.monotonic() if now is None else now
        #: the mesher's process, and the memory it held (MB) when it last moved
        self.pid: int | None = None
        self.held = 0.0
        #: when the log last had a new line, and which
        self.lined = self.last
        self.said = ""
        #: how much our own code had written of where it stands (signs_of_life)
        self.marked = 0
        #: outside the faces: the longest silence so far and the line before it; the line before the one that stopped it
        self.longest: tuple[float, str] = (0.0, "")
        self.silent_after: str | None = None
        #: the quiet surfaces, as (tag, algorithm name), once the watch has fired
        self.fired: list[tuple[int, str]] = []
        self.quiet_for = 0.0
        self.volume_began: float | None = None

    def anew(self, now: float | None = None) -> None:
        """The build began again from its start, its log with it."""
        vars(self).update(vars(SurfaceWatch(self.log, quiet_s=self.quiet_s, threads=self.threads, now=now)))

    def line(self, text: str, now: float) -> None:
        self._moved(now)
        self.lined, self.held = now, 0.0
        if m := AT_ONCE.match(text):
            self.threads = max(1, int(m.group(1)))
            return
        self.said = text.strip() or self.said
        if VOLUME_START.search(text):
            self.volume_began = now
        if VOLUME_DONE.search(text):
            self.volume_began = None
        if SURFACES_DONE.search(text):
            self.in_2d = False
            return
        if SURFACES_START.search(text):
            self.in_2d = True
        self.copies.update(unrolled(text))
        m = SURFACE_LINE.search(text)
        if m:
            self.in_2d = True
            alg = m.group(2).split(",")[-1].strip()
            tag = self.copies.get(int(m.group(1)), int(m.group(1)))
            self.started = [s for s in self.started if s[0] != tag] + [(tag, alg)]

    def _moved(self, now: float) -> None:
        if not (self.in_2d and self.started) and now - self.last > self.longest[0]:
            self.longest = (now - self.last, self.said)
        self.last = now

    def stopped(self) -> str:
        """Why the watch stopped a build that was on no face, for Opus; "" when it was a face, or nothing."""
        if self.silent_after is not None:
            return (f"nothing moved for {self.quiet_for:g} s (no new line in its log, no more memory, none of our own code "
                    f"getting any further) after: {self.silent_after[:160] or 'its start'}")
        return ""

    def poll(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if self.log is not None:
            try:
                with open(self.log, encoding="utf-8", errors="replace") as fh:
                    fh.seek(self.pos)
                    got = fh.read()
                    self.pos = fh.tell()
            except OSError:
                got = ""
            if got:
                self.buf += got
                *lines, self.buf = self.buf.split("\n")
                for ln in lines:
                    self.line(ln, now)
            try:
                size = (self.log.parent / MARKS).stat().st_size
            except OSError:
                size = 0
            if size > self.marked:
                self.marked = size
                self._moved(now)
        self.memory(_held_mb(self.pid), now)

    def memory(self, mb: float, now: float) -> None:
        """What the mesher holds now: grown by GROWS since the last movement, it is still filling its surface."""
        if not self.held:
            self.held = mb
        elif mb > self.held * (1.0 + GROWS):
            self.held = mb
            self._moved(now)

    def due(self, now: float | None = None) -> bool:
        """Whether nothing has moved on a surface past quiet_s, and past STOP_MULTIPLE times as long as it took to fill
        it (and so the build should be stopped); records which. Nothing that moves is stopped, by a clock or by a count: HXT
        improved one volume for 15 minutes, its counts going up and down, and then delivered it (22 Dec, 350,286 elements)."""
        now = time.monotonic() if now is None else now
        if self.fired:
            return True
        window = (max(self.quiet_s, STOP_MULTIPLE * (self.last - self.lined)) if self.in_2d and self.started else
                  max(STAGE_KINDS[KIND].window_s, STOP_MULTIPLE * self.longest[0]))
        if now - self.last < window:
            return False
        self.silent(now)
        return True

    def silent(self, now: float) -> None:
        """What was going on when the build was stopped for its silence, by this watch or by routes/base.run_watched (a program
        that does nothing at all is stopped sooner)."""
        if self.fired:
            return
        self.quiet_for = round(now - self.last, 1)
        if self.in_2d and self.started:
            self.fired = list(self.started[-self.threads:])
        else:
            self.fired, self.silent_after = [(0, "its " + self.stage())], self.said

    def stage(self) -> str:
        """Where a build that is on no face is, in a word: its volume, or the step before or after the mesh."""
        return "volume" if self.volume_began is not None else "step"


def _held_mb(pid: int | None) -> float:
    """The memory a process holds (MB), 0 when it cannot be read (no such process, no /proc)."""
    if pid is None:
        return 0.0
    try:
        with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as fh:
            return next((float(ln.split()[1]) / 1024.0 for ln in fh if ln.startswith("VmRSS:")), 0.0)
    except (OSError, ValueError, IndexError):
        return 0.0


class _Pace:
    def __init__(self, owner: WatchedReader) -> None:
        self.owner = owner

    def __getattr__(self, name: str) -> Any:
        return getattr(self.owner.inner.pace, name)

    def stop_due(self, now: float, floor_s: float) -> bool:
        # (a build that is quiet but busy is stopped by the watch alone; one in which nothing moves, in any step, by
        # routes/base.run_watched)
        return self.owner.watch.due(now)


class WatchedReader:
    """A route's log reader (engines/mesher_log.GmshLogReader) with the surface watch beside it, as
    routes/base.run_watched takes a reader: the build is stopped when a surface is quiet past the watch's limit (the
    reader's stall is still told, as before). Run it with ``stall_s=watch.quiet_s`` and ``watch=None``."""

    def __init__(self, inner: Any, watch: SurfaceWatch, floor_s: float) -> None:
        self.inner = inner
        self.watch = watch
        self.floor_s = float(floor_s)
        self.pace = _Pace(self)
        #: the mesher's process, told by routes/base.run_watched once it runs
        self.pid: int | None = None

    def poll(self, now: float | None = None) -> Any:
        now = time.monotonic() if now is None else now
        self.watch.pid = self.pid
        self.watch.poll(now)
        return self.inner.poll(now)

    def silent(self, now: float) -> None:
        self.watch.silent(now)

    def anew(self, now: float | None = None) -> None:
        self.watch.anew(now)
        self.inner.anew(now)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)
