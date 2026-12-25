# Responsibility: THE TRIAL SOLVE OF A FINISHED FLOW MESH AS A PROGRAM OF ITS OWN: beside the worker or on the machine the job holds,
#   never inside the process that carries the run.
# Owns: what of a case the solve reads (lay), the job file, the answer it leaves (ANSWER) and what is said when it was not made.
# Boundaries: the solve is each mesher's own (engines/<name>/solvability). It judges nothing: a solve that could not be made is told as
#   that, with why, and is no solve that failed.
# Collaborates with: pipeline/delivery_checks.py (which starts it and reads its answer), engines/build_machine.py (the machine),
#   engines/child_says.py (its steps, its end by memory).
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from meshpipeline.engines import child_says

MODULE = "meshpipeline.engines.solve_job"
VERB = "solve"
#: beside the job file: {"ok": True, False or None, "said", "metrics", "why"}
ANSWER = "solve.json"
CASE = "case"
#: the step as the user reads it (contracts/narration)
STEP = "trial_solve"


def _link(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def lay(workspace: Path, case: Path) -> None:
    """What the solve reads of a case, in `case`: which cells touch, how many passages it was meshed as, and checkMesh's own record.
    A case without that record is checked there, so it goes whole."""
    from meshpipeline.cad.fluid_passages import PASSAGES_FILE
    mesh = workspace / "constant" / "polyMesh"
    names = ["owner", "neighbour"] if (workspace / "mesh_quality.json").is_file() else [p.name for p in mesh.iterdir()]
    for f in [*(mesh / n for n in names), workspace / "mesh_quality.json", workspace / PASSAGES_FILE,
              *(p for p in (workspace / "system").glob("*"))]:
        if f.is_file():
            _link(f, case / f.relative_to(workspace))


def not_made(why: str, **more: Any) -> dict[str, Any]:
    """The answer of a check that was not made."""
    return {"ok": None, "said": "", "metrics": {}, "why": why, **more}


def solve(case: Path, engine: str) -> dict[str, Any]:
    """The mesher's own last check on a case. A solve on its cells that has no memory gives way to counting the pieces they hang together
    in: that is all it can find, and it needs a fifth of the memory. With too little for that too, this program ends by it."""
    from meshpipeline.engines.runtime import get_engine
    metrics: dict[str, Any] = {}
    child_says.say(STEP)
    try:
        got = get_engine(engine).check_solvability(case, metrics)
        # (a mesher's own solve reads any error of its solver as its answer: one of memory says nothing about the mesh)
        full = got is not None and not got[0] and "MemoryError" in str(got[1])
    except MemoryError:
        full = True
    if full:
        from meshpipeline.engines import one_piece
        metrics = {}
        got = one_piece.check(case, lambda _ws: {}, metrics)
    if got is None:
        return not_made("its cells could not be read for it", metrics=metrics)
    return {"ok": bool(got[0]), "said": str(got[1] or ""), "metrics": metrics, "why": ""}


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] != VERB:
        return 2
    path = Path(argv[2])
    job = json.loads(path.read_text(encoding="utf-8"))
    answer = solve(Path(job["case"]), str(job["engine"]))
    (path.parent / ANSWER).write_text(json.dumps(answer, default=float), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(child_says.run(lambda: main(sys.argv)))


__all__ = ["ANSWER", "CASE", "MODULE", "STEP", "VERB", "lay", "main", "not_made", "solve"]
