# Responsibility: Leave a mark each time a mesher stage's own code gets somewhere it has not been yet, so its watcher tells a quiet step that works from one that is stuck within minutes.
# Boundaries: it only looks (a thread that reads where the stage's code stands, a few times a minute); a loop going round the same lines, or a library that never comes back, leaves no mark. What a silence means is the watcher's (engines/progress_watch.py).
# Collaborates with: engines/bodyfit/internal_mesh.py and bodyfit_mesh.py (the stages), engines/bodyfit/runner.py (watches the file), engines/bodyfit/heard.py (gmsh's own lines, the marks while gmsh works).
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

#: beside the case: a line for each mark
FILE = "signs_of_life.log"
#: a look this often: well under the watcher's own (5 s), too seldom to cost the stage anything
EVERY_S = 2.0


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


def leave_marks(ws: str | Path, stage: str, *, every_s: float = EVERY_S) -> threading.Event:
    """Marks of the calling thread's work in ws/FILE until the process ends (or the event given back is set)."""
    who, stop = threading.get_ident(), threading.Event()
    seen: set[tuple[str, int]] = set()

    def look() -> None:
        while not stop.wait(every_s):
            new = new_places(sys._current_frames().get(who), seen)
            if not new:
                continue
            try:
                with open(Path(ws) / FILE, "a", encoding="utf-8") as fh:
                    fh.write(f"{time.time():.0f} {stage} {' > '.join(new)}\n")
            except OSError:         # (a full disk is the stage's own to say)
                pass
    threading.Thread(target=look, daemon=True, name="signs-of-life").start()
    return stop


def note_silence(ws: str | Path, stage: str, seconds: float, after: str) -> None:
    """The longest silence of a stage that ended, for the windows to be measured from (progress_watch)."""
    try:
        with open(Path(ws) / FILE, "a", encoding="utf-8") as fh:
            fh.write(f"{time.time():.0f} {stage} ended; longest silence {seconds:.0f} s, after: {after}\n")
    except OSError:
        pass


__all__ = ["EVERY_S", "FILE", "leave_marks", "new_places", "note_silence"]
