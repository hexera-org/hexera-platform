# Responsibility: Leave a mark each time a mesher stage's own code gets somewhere it has not been yet, so its watcher tells a quiet step that works from one that is stuck within minutes.
# Boundaries: it only looks (a thread that reads where the stage's code stands, a few times a minute). Our own code that computes says so once a minute, however long it goes round the same lines: our loops end by themselves. gmsh, which can go round for ever, is told by its own lines alone (heard.py). What a silence means is the watcher's (engines/progress_watch.py).
# Collaborates with: engines/bodyfit/internal_mesh.py and bodyfit_mesh.py (the stages), engines/bodyfit/runner.py (watches the file), engines/bodyfit/heard.py (gmsh's own lines, the marks while gmsh works).
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

#: beside the case: a line for each mark
FILE = "signs_of_life.log"
#: a look this often: well under the watcher's own (5 s), too seldom to cost the stage anything
EVERY_S = 2.0
#: our own code computes on lines it has stood on before: said this often
STILL_EVERY_S = 60.0
#: ...while it had at least this share of one core since it last said so (as sandbox/liveness)
WORKS_SHARE = 0.05


def in_gmsh(frame) -> bool:
    """Whether this stack stands in a call of gmsh's: only gmsh's own lines tell whether that gets on."""
    while frame is not None:
        if frame.f_code.co_filename.replace("\\", "/").endswith("/gmsh.py"):
            return True
        frame = frame.f_back
    return False


def new_places(frame, seen: set[tuple[str, int]]) -> list[str]:
    """The lines of our own code this stack stands on that no look has seen yet (added to `seen`), outermost first."""
    out = []
    while frame is not None:
        name = frame.f_code.co_filename.replace("\\", "/")
        at = (name, int(frame.f_lineno or 0))
        if "/meshpipeline/" in name and at not in seen:
            seen.add(at)
            out.append(f"{name.rsplit('/', 1)[1]} {frame.f_code.co_name}:{at[1]}")
        frame = frame.f_back
    return out[::-1]


def _worked() -> float:
    """Processor seconds of this process and of what it runs."""
    from meshpipeline.sandbox.liveness import sample_tree
    s = sample_tree(os.getpid())
    return float(s.cpu_s) if s is not None else sum(os.times()[:4])


def leave_marks(ws: str | Path, stage: str, *, every_s: float = EVERY_S, still_s: float = STILL_EVERY_S) -> threading.Event:
    """Marks of the calling thread's work in ws/FILE until the process ends (or the event given back is set)."""
    who, stop, seen = threading.get_ident(), threading.Event(), set()
    begun = (time.monotonic(), _worked())

    def look() -> None:
        said, (since, had), at = begun[0], begun, ""
        while not stop.wait(every_s):
            frame, now = sys._current_frames().get(who), time.monotonic()
            if new := new_places(frame, seen):
                at = new[-1]
                _write(Path(ws), stage, " > ".join(new))
            elif not in_gmsh(frame):
                if now - said < still_s:
                    continue
                have = _worked() - time.thread_time()                # (without what these looks cost)
                if (worked := have - had) >= WORKS_SHARE * (now - since):
                    _write(Path(ws), stage, f"still computing after {at}: {worked:.0f} s of processor time in {now - since:.0f} s")
                since, had = now, have
            said = now
    threading.Thread(target=look, daemon=True, name="signs-of-life").start()
    return stop


def _write(ws: Path, stage: str, words: str) -> None:
    try:
        with open(ws / FILE, "a", encoding="utf-8") as fh:
            fh.write(f"{time.time():.0f} {stage} {words}\n")
    except OSError:         # (a full disk is the stage's own to say)
        pass


def note_silence(ws: str | Path, stage: str, seconds: float, after: str) -> None:
    """The longest silence of a stage that ended, for the windows to be measured from (progress_watch)."""
    try:
        with open(Path(ws) / FILE, "a", encoding="utf-8") as fh:
            fh.write(f"{time.time():.0f} {stage} ended; longest silence {seconds:.0f} s, after: {after}\n")
    except OSError:
        pass


__all__ = ["EVERY_S", "FILE", "STILL_EVERY_S", "in_gmsh", "leave_marks", "new_places", "note_silence"]
