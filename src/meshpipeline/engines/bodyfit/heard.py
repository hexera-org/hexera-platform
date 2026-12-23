# Responsibility: Let gmsh say what it does while it fills or improves a volume: its lines go to the stage's log as they come (the watcher's and the user's signs of life), and the caller reads them back when it stops.
# Boundaries: output only, the mesh is the same; which place a stop's words name is the caller's to read (engines/bodyfit/bodyfit_mesh.py).
# Collaborates with: engines/progress_watch.py (a new line is a sign of life), engines/bodyfit/bodyfit_mesh.py, hexcore_band.py and internal_mesh.py (the fills).
from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

#: gmsh's verbosity while it fills: its information lines (each round of points put in, each improving pass)
FILL_VERBOSITY = 4

#: what a line of gmsh's means for the user, both fillers' (HXT and Delaunay); the last one said is what it does now
_DOES = [(re.compile(r"(?:Tetrahedrizing (\d+) nodes|Recover(?:ing|\w*) .*(?:facet|boundary|Delaunay))"),
          "Fitting the fill to the layers and the outer cells"),
         (re.compile(r"It\. \d+ - ([1-9]\d*) nodes created"), "Filling the volume: {:,} points placed"),
         (re.compile(r"Delaunay of +\d+ points .*mesh\.nvert: *(\d{2,})"), "Filling the volume: {:,} points placed"),
         (re.compile(r"Improving +(\d+) tet"), "Improving the fill: {:,} cells to look at"),
         (re.compile(r"Optimizing (?:volume|mesh)|edge swaps"), "Improving the fill's cells")]
#: a new line for the user at most this often: a line to follow, not a counter
TELL_EVERY_S = 10.0
#: who is told (the stage sets it: bodyfit_mesh.main, internal_mesh.main); None: only the log
tells: Callable[[str], None] | None = None


def doing(text: str) -> str:
    """What gmsh is doing at the end of `text`, in the user's words; "" when no line of it says."""
    best, at = "", -1
    for rx, words in _DOES:
        for m in rx.finditer(text):
            if m.start() > at:
                best, at = words.format(int(m.group(1))) if "{" in words else words, m.start()
    return best


class Said:
    """What was printed so far."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def add(self, b: bytes) -> None:
        self._parts.append(b)

    @property
    def text(self) -> str:
        return b"".join(self._parts).decode(errors="replace")


def _verbosity(gmsh, level, at_least: bool = True):
    """gmsh's verbosity set (raised only, with `at_least`); what it was. None, and nothing set, where it has none."""
    try:
        was = float(gmsh.option.getNumber("General.Verbosity"))
        if level is not None and (not at_least or was < level):
            gmsh.option.setNumber("General.Verbosity", float(level))
        return was
    except Exception:  # noqa: BLE001 - how much it says is no reason to stop a fill
        return None


@contextmanager
def heard(gmsh) -> Iterator[Said]:
    """Within it, everything this process prints reaches its log at once and is kept in the Said it gives. `said.text` is
    whole once the block has ended; `drain` waits for what is on its way."""
    sys.stdout.flush()
    sys.stderr.flush()
    said = Said()
    kept = os.dup(1), os.dup(2)
    end_r, end_w = os.pipe()

    def carry() -> None:
        told, last = "", -TELL_EVERY_S
        while b := os.read(end_r, 1 << 16):
            said.add(b)
            if tells is not None and time.monotonic() - last >= TELL_EVERY_S \
                    and (now := doing(b.decode(errors="replace"))) not in ("", told):
                told, last = now, time.monotonic()
                tells(now)
            try:
                os.write(kept[0], b)
            except OSError:         # (a log that takes no more: the fill goes on)
                pass
    t = threading.Thread(target=carry, daemon=True)
    t.start()
    os.dup2(end_w, 1)
    os.dup2(end_w, 2)
    os.close(end_w)
    was = _verbosity(gmsh, FILL_VERBOSITY)
    try:
        yield said
    finally:
        _verbosity(gmsh, was, at_least=False)
        sys.stdout.flush()
        sys.stderr.flush()
        os.dup2(kept[0], 1)         # (the last end of the pipe to write to is closed: the thread reads the rest and ends)
        os.dup2(kept[1], 2)
        t.join()
        for fd in (*kept, end_r):
            os.close(fd)


__all__ = ["FILL_VERBOSITY", "Said", "doing", "heard"]
