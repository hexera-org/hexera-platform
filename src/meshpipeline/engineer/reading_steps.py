# Responsibility: How long each step of a part's reading and of its check took, for the worker's log: our own names of the steps, the seconds, and how many bodies, faces and edges each had before it.
# Owns: the list a reading's program writes while it goes on (FILE), and what the log says of it (Told) and of steps taken in the worker itself (Steps).
# Boundaries: nothing of the part itself goes in: no name, no size, no place. What the page says while a part is read is gmsh_facts.say_step's.
# Collaborates with: engineer/routes/gmsh_fea.py (starts it), engineer/gmsh_facts.py and engineer/gmsh_prep.py (note their steps), application/engineer_part.py and application/geometry_progress.py (write the log).
from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path
from typing import Any

#: in the folder a scene is read into
FILE = "steps.log"
#: a step that goes on is told after this long (s), and each time it has gone on twice as long again
STILL_S = 30.0
#: a step quicker than this (s) is not worth a word
LEAST_S = 0.1

_into: tuple[Path, int] | None = None


def start(folder: Path | str) -> None:
    """From now on this program, and those it forks, note their steps in `folder`."""
    global _into
    _into = Path(folder) / FILE, os.getpid()


def step(name: str, **of: int) -> None:
    """`name` begins now, and the step before it is over; `of`: how many bodies, faces or edges it has before it. A forked program's
    steps are its own. "": nothing begins. Where nobody started a list, nothing is noted."""
    if _into is None:
        return
    row = {"at": time.time(), "step": name, "of": of, "beside": os.getpid() != _into[1]}
    with contextlib.suppress(OSError), _into[0].open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def beside_is_over() -> None:
    """What ran beside this program has ended with it, wherever it was."""
    if _into is not None:
        with contextlib.suppress(OSError), _into[0].open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": time.time(), "step": "", "beside": True}) + "\n")


class Steps:
    """Steps as they are taken, one after the other, and those of a program that goes on beside. `began`: when the first of them,
    `first`, began."""

    def __init__(self, began: float, first: str) -> None:
        self._now: dict[bool, dict[str, Any]] = {False: {"at": began, "step": first, "of": {}}}
        self._took: dict[tuple[bool, str], dict[str, Any]] = {}
        self._told: dict[bool, float] = {}

    def begins(self, name: str, at: float, of: dict[str, int] | None = None, *, beside: bool = False) -> None:
        """`name` begins, and the step before it is over; "": nothing begins."""
        was = self._now.get(beside)
        self._told.pop(beside, None)
        if was is not None and was["step"]:
            self._took[beside, was["step"]] = self._with(beside, was, at)
        self._now[beside] = {"at": at, "step": name, "of": of or {}}

    def _with(self, beside: bool, step: dict[str, Any], until: float) -> dict[str, Any]:
        was = self._took.get((beside, step["step"]), {"s": 0.0, "times": 0, "of": {}})
        return {"s": was["s"] + max(0.0, until - step["at"]), "times": was["times"] + 1,
                "of": {k: max(n, was["of"].get(k, 0)) for k, n in (step["of"] or was["of"]).items()}}

    def look(self, now: float | None = None) -> list[str]:
        """What is worth a line of the log by now: a step that goes on and on."""
        now, out = time.time() if now is None else now, []
        for beside, row in self._now.items():
            long = now - row["at"]
            if row["step"] and long >= self._told.get(beside, STILL_S):
                self._told[beside] = 2.0 * long
                out.append(f"still {row['step']}{_counts(row['of'])}{' (beside)' if beside else ''} after {long:.0f} s")
        return out

    def all(self, now: float | None = None) -> str:
        """Every step so far with its seconds, the one that goes on too."""
        now = time.time() if now is None else now
        rows = {**self._took, **{(b, row["step"]): self._with(b, row, now) for b, row in self._now.items() if row["step"]}}
        said = [", ".join(f"{name}{_counts(r['of'], r['times'])} {r['s']:.1f} s" for (b, name), r in rows.items() if b == beside and r["s"] >= LEAST_S)
                for beside in (False, True)]
        return "; beside it ".join(filter(None, said))


class Told(Steps):
    """A reading's steps as they are noted in `folder`. `began`: when the reading began, with the step `first`, which no program notes."""

    def __init__(self, folder: Path, began: float, first: str) -> None:
        super().__init__(began, first)
        self._file, self._at = Path(folder) / FILE, 0

    def _take(self) -> None:
        try:
            if self._file.stat().st_size < self._at:        # (read again from the start: another unit was said)
                self._at = 0
            with self._file.open("rb") as fh:
                fh.seek(self._at)
                got = fh.read()
        except OSError:
            return
        whole = got[:got.rfind(b"\n") + 1]
        self._at += len(whole)
        for row in map(json.loads, whole.splitlines()):
            self.begins(row["step"], row["at"], row.get("of"), beside=bool(row["beside"]))

    def look(self, now: float | None = None) -> list[str]:
        self._take()
        return super().look(now)

    def all(self, now: float | None = None) -> str:
        self._take()
        return super().all(now)


def _counts(of: dict[str, int], times: int = 1) -> str:
    said = [f"{n:,} {what if n != 1 else {'bodies': 'body'}.get(what, what[:-1])}" for what, n in of.items() if n]
    if times > 1:
        said.append(f"{times} times")
    return f" ({', '.join(said)})" if said else ""
