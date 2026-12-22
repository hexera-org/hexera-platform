"""The per-surface no-progress watchdog (mesh hunt H1/H4), for any gmsh-based route.

gmsh meshes the surfaces one by one and says so in its log ("Meshing surface 15 (Discrete surface, MeshAdapt)"). A
surface that never finishes leaves the log quiet on that line, and nothing inside gmsh can be stopped from Python, so
the build ran into the job's wall (21 Dec, real FIND Mixer_1_stage.stl, 1268 triangles: one discrete surface in
MeshAdapt past 1800 s). This module watches the log from the parent process, says which surfaces were being meshed
when it went quiet, and gives each of those surfaces the next step of a short ladder for the build that follows:

1. ``refine``    - its boundary curves get twice the nodes they had (a coarse loop is the usual trap in MeshAdapt);
2. ``algorithm`` - it is meshed with another 2D algorithm (Delaunay for a surface stuck in MeshAdapt or
                   Frontal-Delaunay, Frontal-Delaunay for one stuck in Delaunay);
3. ``compound``  - it is meshed as one compound with the surfaces that share a curve with it (gmsh reparametrizes
                   the patch and meshes it whole).

The ladder is bounded: each surface gets each step at most once, and a build gets at most MAX_REBUILDS rebuilds from
here; past that the build fails with what was tried. Only the quiet surfaces get a step; every other surface is meshed
as before.

How a route uses it (engineer/routes/gmsh_fea is the first caller):

* parent: ``watch = SurfaceWatch(log, threads=n)``, wrapped round the route's own log reader with
  ``WatchedReader(reader, watch, floor_s)`` and the build run with ``stall_s=watch.quiet_s``; when the child is
  stopped, ``watch.fired`` lists the quiet surfaces and ``next_steps(done, watch.fired)`` the steps for the next build
  (None: the ladder is used up), passed to the child in its job;
* child: ``apply(gmsh, steps)`` after the part is set up and before the mesh is generated;
* Opus: ``words(steps, quiet_s)`` is the one line said with the build.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from meshpipeline.engines.mesher_log import END_2D_LINE, START_2D_LINE, SURFACE_LINE

#: how long one surface may keep gmsh's log quiet before it is judged stuck. Measured 21 Dec on the pinned FEA FIND
#: baseline: the WHOLE surface stage ("Done meshing 2D (Wall ...)") took at most 25.5 s over 211 builds that reached
#: it, so 300 s on one surface is past 10x the slowest whole surface stage seen
SURFACE_QUIET_S = 300.0
#: the most rebuilds the ladder gives one build
MAX_REBUILDS = 3
STEPS = ("refine", "algorithm", "compound")

#: gmsh's 2D algorithm numbers by the name its log gives them
ALGORITHMS = {"MeshAdapt": 1, "Automatic": 2, "Delaunay": 5, "Frontal-Delaunay": 6, "BAMG": 7,
              "Frontal-Delaunay for Quads": 8, "Packing of Parallelograms": 9, "Quasi-structured Quad": 11}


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
        self.last = time.monotonic() if now is None else now
        #: the quiet surfaces, as (tag, algorithm name), once the watch has fired
        self.fired: list[tuple[int, str]] = []
        self.quiet_for = 0.0

    def line(self, text: str, now: float) -> None:
        self.last = now
        if END_2D_LINE.search(text):
            self.in_2d = False
            return
        if START_2D_LINE.search(text):
            self.in_2d = True
        m = SURFACE_LINE.search(text)
        if m:
            self.in_2d = True
            alg = m.group(2).split(",")[-1].strip()
            tag = int(m.group(1))
            self.started = [s for s in self.started if s[0] != tag] + [(tag, alg)]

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

    def due(self, now: float | None = None) -> bool:
        """Whether a surface has kept the log quiet past quiet_s (and so the build should be stopped); records which."""
        now = time.monotonic() if now is None else now
        if self.fired:
            return True
        if not self.in_2d or not self.started or now - self.last < self.quiet_s:
            return False
        self.fired = list(self.started[-self.threads:])
        self.quiet_for = round(now - self.last, 1)
        return True


class _Pace:
    def __init__(self, owner: WatchedReader) -> None:
        self.owner = owner

    def __getattr__(self, name: str) -> Any:
        return getattr(self.owner.inner.pace, name)

    def stop_due(self, now: float, floor_s: float) -> bool:
        # only the watch stops the build here. (The route's own stall rule never stopped a gmsh build with a reader:
        # the reader rewrites progress.json in the watched build folder on every poll, so the folder never looked
        # quiet - measured 21 Dec, a child asleep 30 s under stall_s=5 ran to its end. Turning that rule on is a
        # change of its own, not made here.)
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

    def poll(self, now: float | None = None) -> Any:
        now = time.monotonic() if now is None else now
        self.watch.poll(now)
        return self.inner.poll(now)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def next_steps(done: dict[int, dict[str, Any]], quiet: list[tuple[int, str]]) -> dict[int, dict[str, Any]] | None:
    """The steps for the next build: each quiet surface gets the next ladder step it has not had. `done` is kept by
    the caller across rebuilds and updated here ({surface: {"steps": [...], "stuck_in": algorithm name}}). Returns
    every surface's steps so far (a surface keeps the steps it had), or None when no quiet surface has a step left -
    the ladder is used up and the build is not made again."""
    new = False
    for tag, alg in quiet:
        row = done.setdefault(int(tag), {"steps": [], "stuck_in": alg})
        step = next((s for s in STEPS if s not in row["steps"]), None)
        if step is None:
            continue
        if step == "algorithm":
            row["stuck_in"] = alg          # (the algorithm it was stuck in this time)
        row["steps"].append(step)
        new = True
    if not new:
        return None
    return {t: {"steps": list(r["steps"]), "stuck_in": r["stuck_in"]} for t, r in done.items()}


def _other_algorithm(stuck_in: str) -> int:
    return 6 if ALGORITHMS.get(stuck_in) == 5 else 5


def _neighbours(gmsh, tag: int) -> list[int]:
    curves = {abs(int(c)) for _d, c in gmsh.model.getBoundary([(2, tag)], oriented=False)}
    out = []
    for _d, s in gmsh.model.getEntities(2):
        if s != tag and curves & {abs(int(c)) for _d2, c in gmsh.model.getBoundary([(2, s)], oriented=False)}:
            out.append(int(s))
    return out


def _curve_nodes(gmsh) -> dict[int, int]:
    """How many nodes each curve gets with the build's own sizes: a 1D pass, then cleared."""
    gmsh.model.mesh.generate(1)
    got = {}
    for _d, c in gmsh.model.getEntities(1):
        got[int(c)] = len(gmsh.model.mesh.getNodes(1, c, includeBoundary=True)[0])
    gmsh.model.mesh.clear([(1, c) for _d, c in gmsh.model.getEntities(1)] + list(gmsh.model.getEntities(0)))
    return got


def apply(gmsh, steps: dict[Any, dict[str, Any]] | None) -> list[str]:
    """In the child, after the part is set up and before generate: each surface's steps set as gmsh controls on that
    surface alone. Returns what was done, one phrase per surface. Never raises: a step gmsh refuses is said."""
    if not steps:
        return []
    said = []
    counts: dict[int, int] | None = None
    for key, row in steps.items():
        tag = int(key)
        done = []
        for step in row.get("steps") or []:
            try:
                if step == "refine":
                    if counts is None:
                        counts = _curve_nodes(gmsh)
                    for _d, c in gmsh.model.getBoundary([(2, tag)], oriented=False):
                        n = counts.get(abs(int(c)), 2)
                        gmsh.model.mesh.setTransfiniteCurve(abs(int(c)), max(3, 2 * (n - 1) + 1))
                    done.append("its curves refined x2")
                elif step == "algorithm":
                    alg = _other_algorithm(str(row.get("stuck_in") or ""))
                    gmsh.model.mesh.setAlgorithm(2, tag, alg)
                    done.append("meshed with " + next(k for k, v in ALGORITHMS.items() if v == alg))
                elif step == "compound":
                    group = [tag, *_neighbours(gmsh, tag)]
                    gmsh.model.mesh.setCompound(2, group)
                    done.append(f"meshed as one compound with surfaces {', '.join(map(str, group[1:])) or 'none'}")
            except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the step is said as not taken
                done.append(f"{step} not taken ({type(exc).__name__}: {str(exc)[:80]})")
        said.append(f"surface {tag}: {', '.join(done)}")
    return said


def words(steps: dict[Any, dict[str, Any]], quiet_s: float, stuck: list[tuple[int, str]] | None = None) -> str:
    """The one line Opus reads with a build the watch stopped and rebuilt."""
    where = ", ".join(f"{t} ({a})" for t, a in (stuck or [])) or ", ".join(map(str, steps))
    last = "; ".join(f"surface {t}: {r['steps'][-1]}" for t, r in steps.items())
    return (f"the surface mesher went quiet for {quiet_s:g} s on surface {where}, so that build was stopped and built "
            f"again with only those surfaces changed ({last}); every other surface as before")

