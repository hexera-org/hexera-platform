# Responsibility: Read a running gmsh build's own log as it grows - which stage it is in (edges, surfaces, volume,
# improving, curving, writing) and the element count once gmsh says one - and judge, against this build's own pace,
# whether it has gone quiet for longer than it ever has.
# Boundaries: reads the log file only, decides nothing about the build. What it reads goes to the run box through
# contracts/mesh_progress.report (nowhere when nobody relays) and to a small progress.json beside the log, which the
# engineer's running talk reads (engineer/session). Never raises into the build.
# Collaborates with: engineer/routes/base.run_watched (polls it), engineer/routes/gmsh_fea (gives it the build log),
# contracts/narration.STAGES (the stage words), engines/fea_engineer.drive_with (relays the reports).
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

#: gmsh's own stage lines (General.Terminal 1 writes them to the build log) -> the narration stage key
#: (contracts/narration.STAGES). Checked in order; the first match wins.
STAGE_LINES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Meshing order \d"), "curving"),
    (re.compile(r"Optimizing high-order mesh|HighOrder|high-order optimi", re.I), "curving"),
    (re.compile(r"Meshing 1D"), "edges"),
    (re.compile(r"Meshing 2D"), "surface"),
    (re.compile(r"Meshing 3D"), "volume"),
    (re.compile(r"Optimizing mesh|Optimizing volume"), "optimising"),
    (re.compile(r"Writing '"), "writing"),
)
#: gmsh's count lines: "803457 tetrahedra created in 3.2 sec", "Meshing 3D ... 123 elements", "It. 500 - 500 nodes created"
#: (only a "created" count: the optimiser's quality table lines "0.00 < quality < 0.10 : 12 elements" are buckets)
_TETS = re.compile(r"(\d[\d,]*)\s+(?:tetrahedra|elements)\s+created", re.I)
_NODES = re.compile(r"It\.\s*\d+\s*-\s*(\d+)\s+nodes created", re.I)
_PCT = re.compile(r"\[\s*(\d{1,3})%\]")
#: gmsh's own closing line of a stage, with the wall time it measured for it: "Done meshing 2D (Wall 0.0017s, CPU ...)"
#: -> (the stage key, its seconds). The pipeline canvas shows the mesher's own time beside the step's.
_DONE = re.compile(r"Done (meshing 1D|meshing 2D|meshing 3D|optimizing mesh|meshing order \d)\s*\(Wall ([0-9.eE+-]+)s")
_DONE_KEY = {"meshing 1D": "edges", "meshing 2D": "surface", "meshing 3D": "volume", "optimizing mesh": "optimising"}

#: THE STALL FACT (Areen, 20 Dec: "Opus is told, and can act, when there has been no progress for a stretch measured
#: against the part's own stage times. No fixed wall-clock limit"). A build is QUIET when its log has written nothing
#: new. Its PACE is the longest it has already gone between two lines, or spent on one whole stage, or took to read the
#: part before its first stage - all measured on this build, so a big dirty part that is slow everywhere earns a long
#: allowance and a small clean one a short one. gmsh's slowest single stage (the 3D fill) is typically 2-4x the 2D
#: stage on a tet mesh (about five tets per surface triangle, each costlier to place); a quiet stretch FOUR times the
#: slowest this build has had is beyond that spread, so it is said - to the user in the run box and to Opus as a fact.
TELL_MULTIPLE = 4.0
#: ...and the build is stopped only past a much longer stretch, so one slow step is never cut short: twelve times its
#: own slowest, and never sooner than the watcher's own no-output rule (engineer/routes/base.STALL_S) - the relative
#: rule only ever waits LONGER than that for a slow part, never shorter.
STOP_MULTIPLE = 12.0
#: the file the reader keeps beside the log for whoever wants the build's progress now (engineer/session)
PROGRESS_FILE = "progress.json"


def _int(text: str) -> int | None:
    try:
        return int(text.replace(",", ""))
    except ValueError:
        return None


def parse_line(line: str) -> dict[str, Any]:
    """What one gmsh log line says: {"stage"?, "pct"?, "elements"?, "nodes"?} (empty when it says none of them)."""
    out: dict[str, Any] = {}
    for rx, key in STAGE_LINES:
        # (gmsh's closing lines say "Done meshing 2D": lower case, so they never match a stage line)
        if rx.search(line):
            out["stage"] = key
            break
    if m := _PCT.search(line):
        out["pct"] = min(100, int(m.group(1)))
    if m := _TETS.search(line):
        n = _int(m.group(1))
        if n:
            out["elements"] = n
    if m := _NODES.search(line):
        n = _int(m.group(1))
        if n is not None:
            out["nodes"] = n
    if m := _DONE.search(line):
        try:
            out["done"] = (_DONE_KEY.get(m.group(1), "curving"), round(float(m.group(2)), 3))
        except ValueError:
            pass
    return out


class Pace:
    """This build's own pace and the stall judgement on it (TELL_MULTIPLE / STOP_MULTIPLE). Times are monotonic
    seconds; pure, so the rule is tested without a mesher."""

    def __init__(self, t0: float) -> None:
        self.t0 = t0
        self.last = t0              # the last moment the log moved
        self.slowest_gap = 0.0      # the longest stretch between two log moves so far
        self.stage: str | None = None
        self.stage_t0 = t0
        self.stage_times: dict[str, float] = {}
        self.first_stage_at: float | None = None
        self.told: dict[str, Any] | None = None

    def moved(self, now: float, stage: str | None = None) -> None:
        self.slowest_gap = max(self.slowest_gap, now - self.last)
        self.last = now
        if stage and stage != self.stage:
            if self.stage is not None:
                self.stage_times[self.stage] = self.stage_times.get(self.stage, 0.0) + (now - self.stage_t0)
            elif self.first_stage_at is None:
                self.first_stage_at = now
            self.stage, self.stage_t0 = stage, now
        # moving again ends a told stall: a later quiet stretch is judged afresh
        self.told = None

    def reference(self) -> float:
        """The slowest this build has already been, in seconds: 0 until it has shown any pace."""
        lead = (self.first_stage_at - self.t0) if self.first_stage_at is not None else 0.0
        return max(self.slowest_gap, max(self.stage_times.values(), default=0.0), lead)

    def quiet(self, now: float) -> float:
        return max(0.0, now - self.last)

    def stall(self, now: float) -> dict[str, Any] | None:
        """The stall fact when the build has been quiet TELL_MULTIPLE times its own slowest, else None."""
        ref = self.reference()
        q = self.quiet(now)
        if ref <= 0 or q < TELL_MULTIPLE * ref:
            return None
        return {"stage": self.stage, "quiet_s": round(q, 1), "slowest_s": round(ref, 1),
                "times": round(q / ref, 1), "stage_times_s": {k: round(v, 1) for k, v in self.stage_times.items()}}

    def stop_due(self, now: float, floor_s: float) -> bool:
        """Whether the build should be stopped: quiet past the floor AND past STOP_MULTIPLE times its own slowest."""
        q = self.quiet(now)
        return q > float(floor_s) and q >= STOP_MULTIPLE * self.reference()


def stall_words(fact: dict[str, Any]) -> str:
    """The stall fact in the user's words (no mesher names): "No progress for 14 min, 5x the slowest step so far"."""
    return (f"No progress for {_dur(fact['quiet_s'])}, {fact['times']:g}x the slowest step of this build so far "
            f"({_dur(fact['slowest_s'])})")


def _dur(s: float) -> str:
    s = int(round(float(s)))
    if s < 60:
        return f"{s} s"
    m, sec = divmod(s, 60)
    if m < 60:
        return f"{m} min {sec} s" if sec and m < 10 else f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} h {m} min"


def opus_fact(fact: dict[str, Any]) -> str:
    """The stall fact as Opus reads it: measured numbers it can act on (another volume mesher, coarser sizes, a
    bigger machine, or wait)."""
    stage = fact.get("stage") or "before its first stage"
    times = ", ".join(f"{k} {v:g} s" for k, v in (fact.get("stage_times_s") or {}).items()) or "none finished"
    return (f"[THE RUNNING BUILD HAS STALLED: no new mesher output for {fact['quiet_s']:g} s in the {stage} stage - "
            f"{fact['times']:g}x the slowest stretch this build has had ({fact['slowest_s']:g} s). Finished stages: "
            f"{times}. It is stopped only past {STOP_MULTIPLE:g}x. Decide from these numbers.]")


class GmshLogReader:
    """Reads a gmsh build log as it grows (poll), keeps the build's Pace, reports each new stage and count to the run
    box (contracts/mesh_progress.report) and keeps progress.json beside the log. Never raises."""

    def __init__(self, log: Path, *, now: float | None = None, unit: str = "elements") -> None:
        self.log = Path(log)
        self.pos = 0
        self.buf = ""
        self.pace = Pace(time.monotonic() if now is None else now)
        self.unit = unit
        self.elements: int | None = None
        self.pct: int | None = None
        self.said: tuple | None = None
        #: every stall told in this build (a build can go quiet, move on, and go quiet again)
        self.stalls: list[dict[str, Any]] = []

    def poll(self, now: float | None = None) -> dict[str, Any] | None:
        """Read what the log gained since the last poll; returns the stall fact the first time it holds, else None."""
        now = time.monotonic() if now is None else now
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
            for line in lines:
                self._line(line, now)
            self.pace.moved(now)
            self._report()
        fact = None
        if self.pace.told is None:
            fact = self.pace.stall(now)
            if fact is not None:
                self.pace.told = fact
                self.stalls.append(fact)
                self._report(stall=fact)
        self._keep(now)
        return fact

    def _line(self, line: str, now: float) -> None:
        got = parse_line(line)
        if "stage" in got and got["stage"] != self.pace.stage:
            self.pace.moved(now, got["stage"])
            self.pct = None
            # (every stage the log shows is said, even one that began and ended between two polls: the build's
            # timeline keeps each - contracts/mesh_progress.Timeline)
            self._report()
        if "pct" in got:
            self.pct = got["pct"]
        if "elements" in got:
            self.elements = got["elements"]
        if "done" in got:
            from meshpipeline.contracts import mesh_progress
            key, wall = got["done"]
            mesh_progress.report({"key": key, "label": key, "mesher_s": wall})

    def _report(self, stall: dict[str, Any] | None = None) -> None:
        from meshpipeline.contracts import mesh_progress
        if self.pace.stage is None:
            return
        if stall is not None:
            mesh_progress.report({"key": self.pace.stage, "label": self.pace.stage, "words": stall_words(stall)})
            return
        n = self.elements if self.pace.stage in ("volume", "optimising", "curving", "writing") else None
        sig = (self.pace.stage, n)
        if sig == self.said:
            return
        self.said = sig
        rep: dict[str, Any] = {"key": self.pace.stage, "label": self.pace.stage}
        if n:
            rep.update(n=n, unit=self.unit)
        mesh_progress.report(rep)

    def _keep(self, now: float) -> None:
        try:
            _write_json(self.log.parent / PROGRESS_FILE, {
                "stage": self.pace.stage, "pct": self.pct, "elements": self.elements,
                "quiet_s": round(self.pace.quiet(now), 1), "slowest_s": round(self.pace.reference(), 1),
                "elapsed_s": round(now - self.pace.t0, 1), "stall": self.pace.told, "at": time.time()})
        except Exception:  # noqa: BLE001 - the progress file is a courtesy
            pass


def _write_json(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, default=str), encoding="utf-8")
    tmp.replace(path)


def read_progress(build_dir: Path) -> dict[str, Any] | None:
    """The progress a running build last kept (progress.json), or None."""
    try:
        return json.loads((Path(build_dir) / PROGRESS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def progress_fact(build_dir: Path) -> str:
    """The running build's progress as one line Opus reads during a run ('' when there is none)."""
    p = read_progress(build_dir)
    if not p or (Path(build_dir) / "result.json").exists():      # (a finished build has its result instead)
        return ""
    if p.get("stall"):
        return opus_fact(p["stall"])
    n = f", {int(p['elements']):,} elements so far" if p.get("elements") else ""
    return (f"[THE RUNNING BUILD: {p.get('stage') or 'starting'} stage{n}; {p.get('elapsed_s', 0):g} s in; its last "
            f"output {p.get('quiet_s', 0):g} s ago; the slowest stretch so far {p.get('slowest_s', 0):g} s.]")


# ------------------------------------------------------------------------------ what a gmsh build's log says it met ---
#: gmsh starting on one surface: its number, its kind and the algorithm; the surface stage's start and end; the curves'
SURFACE_LINE = re.compile(r"Meshing surface (\d+)\s*\(([^)]*)\)")
SURFACES_START = re.compile(r"Meshing 2D")
SURFACES_DONE = re.compile(r"Done meshing 2D")
CURVES_START = re.compile(r"Meshing 1D\.\.\.")
#: the volume stage's start and end; Delaunay's count while it fills: the points it tried, the points that stayed
VOLUME_START = re.compile(r"Meshing 3D\.\.\.")
VOLUME_DONE = re.compile(r"Done meshing 3D")
POINTS_TRIED = re.compile(r"It\. (\d+) - (\d+) nodes created")


def crossings_left(text: str) -> int:
    """How many places a surface mesh still crossed itself at after its last mend (engineer/surface_cross says it)."""
    left = re.findall(r"^surface_cross: \d+ crossing\(s\) -> (\d+)", text, re.M)
    return int(left[-1]) if left else 0


def mend_failed(log: Path) -> bool:
    """Whether the bodies of this build still crossed themselves after its mend. False when some of the crossings left
    were between two bodies: those are gone when each part is meshed on its own, and the rest can be mended then."""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    between = re.findall(r"^surface_cross: .* (\d+) of them between two bodies", text, re.M)
    return crossings_left(text) > 0 and not (between and int(between[-1]))


def stopped_at(log: Path) -> list[float] | None:
    """The point where the volume mesher found two pieces of its surface meeting, as it says it, or None."""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    n = r"\s*(-?[\d.]+(?:[eE][-+]?\d+)?)\s*"
    hit = re.findall(rf"intersect at point \({n},{n},{n}\)", text)
    return [float(x) for x in hit[-1]] if hit else None


def split_race(log: Path) -> bool:
    """Whether this build's log ends in the surface step after gmsh split edges of a face whose outline crosses itself."""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    last = text[max(text.rfind("Meshing 2D..."), 0):]
    return "Splitting those edges and trying again" in last and "Done meshing 2D" not in last
