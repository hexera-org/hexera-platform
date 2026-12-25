# Responsibility: THE PLACE A GMSH BUILD DIED OR HUNG AT, WHEN IT COULD NOT SAY (Areen, 22 Dec): the faces are meshed one at a time -
#   or, once the surface stood, the parts filled one at a time - in programs of their own, so the one a program ends on is the one.
# Owns: the search (find) and the program it runs (`python -m meshpipeline.engineer.find_spot <job.json>`).
# Boundaries: it changes nothing and decides nothing. The suspects the log names go first; the rest of the part only when
#   they are all sound. Every face or part that fails is found, not only the first.
# Collaborates with: engineer/routes/gmsh_fea.py (the same setup as the build), engineer/spot.py (the stop it completes).
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

MODULE = "meshpipeline.engineer.find_spot"
#: the build's folder for it
FOLDER = "find"


def _room(cores: int) -> int:
    """How many programs run side by side: a core each, and the memory of the biggest one so far for each."""
    import os
    import resource
    each = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * 1024
    try:
        free = os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError):
        return max(1, cores)
    return max(1, min(cores, int(free / each) if each else cores))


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


def _one(out: Path, job: dict[str, Any], dim: int, tags: list[int], n: int, stall_s: float) -> list[dict[str, Any]]:
    """These faces (or parts) one at a time in one program, a new one after each that ends it; the ones that fail."""
    from meshpipeline.engineer.routes.base import STALLED, exit_words, run_child
    bad, left, turn = [], list(tags), 0
    while left:
        turn += 1
        f = out / f"{n}_{turn}.json"
        f.write_text(json.dumps({**job, "find_dim": dim, "find": left, "threads": 1, "machine_cpus": 1, "one_thread": True}),
                     encoding="utf-8")
        log = f.with_suffix(".log")
        code, _s, _tail = run_child(MODULE, [str(f)], stall_s=stall_s, log=log)
        text = log.read_text(encoding="utf-8", errors="replace")
        said = _said(text)
        bad += [{"tag": t, "why": why, "kind": "surface" if dim == 2 else "volume"} for t, what, why in said if what == "failed"]
        begun = [t for t, what, _w in said if what == "begins"]
        ended = {t for t, what, _w in said if what != "begins"}
        on = next((t for t in reversed(begun) if t not in ended), None)
        if on is None:
            if "find: all" not in text:         # (it did not even read the part: nothing is learnt here)
                return bad + [{"tag": 0, "why": exit_words(code), "kind": "crash"}]
            break
        bad.append({"tag": on, "why": "the mesher went quiet on it" if code == STALLED else exit_words(code),
                    "kind": "quiet" if code == STALLED else "crash"})
        left = left[left.index(on) + 1:]
    return bad


def find(folder: Path, *, suspects: list[int], cores: int, stall_s: float) -> dict[str, Any] | None:
    """The faces (or, when the build's surface was kept, the parts) that fail on their own: {"dim", "tried", "of", "bad"};
    None when the build left no job to go on."""
    from meshpipeline.engineer import spot as SPOT
    folder = Path(folder)
    try:
        job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
        scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError):
        return None
    dim = 3 if (folder / SPOT.SURFACE).exists() else 2
    key = "parts" if dim == 3 else "faces"
    every = SPOT.tags_of([f["id"] for f in scene.get(key) or []])
    if len(every) < 2:          # (the one there is, is the one)
        return None
    out = folder / FOLDER
    out.mkdir(exist_ok=True)
    job = {**job, "find_from": str(folder), "out": str(out)}
    first = [t for t in suspects if t in every]
    tried, empty = 0, []
    for tags in (first, [t for t in every if t not in first]):
        if not tags:
            continue
        n = min(_room(int(cores)), len(tags))
        with ThreadPoolExecutor(n) as pool:
            runs = [pool.submit(_one, out, job, dim, tags[k::n], k + tried, stall_s) for k in range(n)]
        got = [b for r in runs for b in r.result()]
        tried += len(tags)
        got = [b for b in got if b["tag"]]
        # (one that ends or hangs its program is what the build died on; one only left empty is told when none does)
        got = [b for b in got if b["kind"] in ("crash", "quiet")] or got
        if any(b["kind"] in ("crash", "quiet") for b in got) or (got and tried == len(every)):
            return {"dim": dim, "tried": tried, "of": len(every), "bad": sorted(got, key=lambda b: b["tag"])}
        empty += got
    return {"dim": dim, "tried": tried, "of": len(every), "bad": sorted(empty, key=lambda b: b["tag"])}


def complete(stop, folder: Path, *, cores: int, stall_s: float):
    """A stop that names no face, or only suspects, with the place found; as it was when nothing fails on its own (said)."""
    from meshpipeline.engineer.spot import Stopped
    got = find(folder, suspects=list(stop.faces or stop.parts), cores=cores, stall_s=stall_s)
    if got is None or not got["tried"]:
        return stop
    what, letter = ("part", "P") if got["dim"] == 3 else ("face", "F")
    if not got["bad"]:
        return Stopped(f"{stop}. Then every one of its {got['of']} {what}s was meshed on its own, and each one works: it "
                       "fails only when they are meshed together", stop.faces, stop.parts, stop.at, kind=stop.kind)
    tags = [b["tag"] for b in got["bad"]]
    if got["bad"][0]["kind"] not in ("crash", "quiet"):
        return Stopped(f"{stop}. Then every {what} was meshed on its own: none ends the mesher alone, and "
                       + ", ".join(f"{letter}{t}" for t in tags[:12]) + " came out empty", stop.faces, stop.parts, stop.at, kind=stop.kind)
    rows = "; ".join(f"{letter}{b['tag']}: {b['why']}" for b in got["bad"][:6])
    return Stopped(f"found by meshing the {what}s one at a time ({got['tried']} of {got['of']}): {rows}. The build itself: {stop}",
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
