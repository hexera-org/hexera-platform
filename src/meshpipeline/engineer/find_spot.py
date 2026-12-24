# Responsibility: THE PLACE A GMSH BUILD DIED OR HUNG AT, WHEN IT COULD NOT SAY (Areen, 22 Dec): the faces are meshed one at a time -
#   or, once the surface stood, the parts filled one at a time - in programs of their own, so the one a program ends on is the one.
# Owns: the search (find) and the program it runs (`python -m meshpipeline.engineer.find_spot <job.json>`).
# Boundaries: it changes nothing and decides nothing, and IT NEVER KEEPS A STOP FROM OPUS (22 Dec, an assembly of 86 parts: over
#   30 minutes of looking, and no stop had reached Opus): only the suspects the log names are looked at, in one round of
#   programs side by side, for no longer than the failed build itself ran. What was not looked at is said.
# Collaborates with: engineer/routes/gmsh_fea.py (the same setup as the build), engineer/spot.py (the stop it completes).
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

MODULE = "meshpipeline.engineer.find_spot"
#: the build's folder for it
FOLDER = "find"


def _room(cores: int) -> int:
    """How many programs run side by side: a core each, and the memory of the biggest one so far for each, of what the machine
    can still give (files the system keeps in memory are given back when a program asks, so they are free)."""
    import resource

    from meshpipeline.sandbox.liveness import memory_in_use
    each, held = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024, memory_in_use()
    return max(1, min(cores, (held[1] - held[0]) // each if each and held else cores))


def _said(text: str) -> list[tuple[int, str, str]]:
    """The child's own lines, "find: <tag> begins | meshed | failed: <why>", as (tag, what, why)."""
    out = []
    for line in text.splitlines():
        head, _, rest = line.partition("find: ")
        tag, _, said = rest.partition(" ")
        if not head and tag.isdigit():
            what, _, why = said.partition(":")
            out.append((int(tag), what.strip(), why.strip()))
    return out


class _Until:
    """Ends a program when the time to look is over, however busy it is (routes/base.run_watched reads it)."""

    pace = type("Pace", (), {"stop_due": staticmethod(lambda _now, _stall: True)})()

    def __init__(self, until: float) -> None:
        self.until = until

    def poll(self) -> None:
        return None

    def past_limit(self, now: float) -> bool:
        return now >= self.until


def _one(out: Path, job: dict[str, Any], dim: int, tags: list[int], n: int, stall_s: float,
         until: float) -> tuple[list[dict[str, Any]], list[int]]:
    """These faces (or parts) one at a time in one program, a new one after each that ends it: the ones that fail, and the ones
    not looked at when the time was over."""
    from meshpipeline.engineer.routes.base import STALLED, exit_words, run_child
    bad, left, turn = [], list(tags), 0
    while left and time.monotonic() < until:
        turn += 1
        f = out / f"{n}_{turn}.json"
        f.write_text(json.dumps({**job, "find_dim": dim, "find": left, "threads": 1, "machine_cpus": 1, "one_thread": True}),
                     encoding="utf-8")
        log = f.with_suffix(".log")
        code, _s, _tail = run_child(MODULE, [str(f)], stall_s=stall_s, log=log, reader=_Until(until))
        text = log.read_text(encoding="utf-8", errors="replace")
        said = _said(text)
        bad += [{"tag": t, "why": why, "kind": "surface" if dim == 2 else "volume"} for t, what, why in said if what == "failed"]
        begun = [t for t, what, _w in said if what == "begins"]
        ended = {t for t, what, _w in said if what != "begins"}
        on = next((t for t in reversed(begun) if t not in ended), None)
        if code == STALLED and time.monotonic() >= until:        # (ended by us: what it was on says nothing)
            return bad, [t for t in left if t not in ended]
        if on is None:
            if "find: all" not in text:         # (it did not even read the part: nothing is learnt here)
                return [*bad, {"tag": 0, "why": exit_words(code), "kind": "crash"}], left
            return bad, []
        bad.append({"tag": on, "why": "the mesher went quiet on it" if code == STALLED else exit_words(code),
                    "kind": "quiet" if code == STALLED else "crash"})
        left = left[left.index(on) + 1:]
    return bad, left


def _ran(folder: Path) -> float:
    """How long the failed build ran (s): from its job written to its log's last line."""
    try:
        return max(0.0, (folder / "build.log").stat().st_mtime - (folder / "job.json").stat().st_mtime)
    except OSError:
        return 0.0


def find(folder: Path, *, suspects: list[int], cores: int, stall_s: float) -> dict[str, Any] | None:
    """The suspects (faces, or parts when the build's surface was kept) that fail on their own: {"dim", "of", "bad", "left": the
    ones not looked at}; None when there is nothing to look among: no suspect, one only, or more than one round of programs
    holds."""
    from meshpipeline.engineer import spot as SPOT
    folder = Path(folder)
    try:
        job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
        scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError):
        return None
    dim = 3 if (folder / SPOT.SURFACE).exists() else 2
    every = SPOT.tags_of([f["id"] for f in scene.get("parts" if dim == 3 else "faces") or []])
    tags = [t for t in suspects if t in every]
    if len(tags) < 2 or len(tags) > _room(int(cores)):
        return None
    out = folder / FOLDER
    out.mkdir(exist_ok=True)
    job, until = {**job, "find_from": str(folder), "out": str(out)}, time.monotonic() + _ran(folder)
    with ThreadPoolExecutor(len(tags)) as pool:
        got = list(pool.map(lambda k: _one(out, job, dim, [tags[k]], k, stall_s, until), range(len(tags))))
    bad = [b for bs, _left in got for b in bs if b["tag"]]
    # (one that ends or hangs its program is what the build died on; one only left empty is told when none does)
    bad = [b for b in bad if b["kind"] in ("crash", "quiet")] or bad
    return {"dim": dim, "of": len(tags), "bad": sorted(bad, key=lambda b: b["tag"]),
            "left": sorted(t for _bad, left in got for t in left)}


def complete(stop, folder: Path, *, cores: int, stall_s: float):
    """A stop that names several suspects, with the ones among them that fail on their own; as it was when that could not be
    told (said, never waited for)."""
    from meshpipeline.contracts.stop_places import names, words
    from meshpipeline.engineer.spot import Stopped
    got = find(folder, suspects=list(stop.faces or stop.parts), cores=cores, stall_s=stall_s)
    if got is None:
        return stop
    what, letter = ("part", "P") if got["dim"] == 3 else ("face", "F")

    def of(tags: list[int]) -> str:
        return words([f"{letter}{t}" for t in tags])
    left = f". Not looked at on its own: {of(got['left'])}" if got["left"] else ""
    if not got["bad"]:
        if len(got["left"]) == got["of"]:
            return stop
        alone = f"{got['of'] - len(got['left'])} of these {what}s were meshed on their own and each one works"
        return Stopped(f"{stop}. Then {alone}{left}", stop.faces, stop.parts, stop.at, kind=stop.kind)
    tags = [b["tag"] for b in got["bad"]]
    if got["bad"][0]["kind"] not in ("crash", "quiet"):
        return Stopped(f"{stop}. Then these {what}s were meshed on their own: none ends the mesher alone, and "
                       f"{of(tags)} came out empty{left}", stop.faces, stop.parts, stop.at, kind=stop.kind)
    rows = "; ".join(map(str, names([f"{letter}{b['tag']}: {b['why']}" for b in got["bad"]])))
    return Stopped(f"found by meshing the {what}s it was on one at a time: {rows}{left}. The build itself: {stop}",
                   tags if got["dim"] == 2 else [], tags if got["dim"] == 3 else [], [], kind=got["bad"][0]["kind"],
                   count=len(tags))


def main(argv: list[str]) -> int:
    import gmsh

    from meshpipeline.engineer import spot as SPOT
    from meshpipeline.engineer.routes.gmsh_fea import _landing, _prepared
    job = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
    dim = int(job["find_dim"])
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 1)
    gmsh.option.setNumber("General.NumThreads", 1)
    _prepared(gmsh, job, list(job.get("controls") or []), scene, {"applied": [], "notes": []})
    if dim == 3 and not SPOT.restore(gmsh, Path(job["find_from"])):
        raise RuntimeError("the kept surface does not fit the part")
    gmsh.option.setNumber("Mesh.MeshSizeFactor", _landing(gmsh)[0])
    gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
    gmsh.option.setNumber("Mesh.MeshOnlyEmpty", 1)
    for t in job["find"]:
        gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
        gmsh.model.setVisibility([(dim, t)], 1, recursive=dim == 2)
        print(f"find: {t} begins", flush=True)
        try:
            gmsh.model.mesh.generate(dim)
            if not any(len(x) for x in gmsh.model.mesh.getElements(dim, t)[1]):
                raise RuntimeError("it was left empty")
            print(f"find: {t} meshed", flush=True)
        except Exception as exc:  # noqa: BLE001 - this one's failure is what is looked for
            print(f"find: {t} failed: {' '.join(str(exc).split())[:300]}", flush=True)
    print("find: all", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
