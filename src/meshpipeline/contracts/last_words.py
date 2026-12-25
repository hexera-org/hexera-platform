# Responsibility: THE LAST WORDS OF A MESHING PROGRAM THAT ENDED WITH NO RESULT, on every route: the step it was in, the error it ended on
#   and where in its code, and the end of what it wrote.
# Owns: the record (KEY) in a run's result, whoever writes it: the program itself when it can still speak (runtime/mesh_runner), else
#   the worker, from its machine's log (adapters/mesh_execution/cloud_run_client); and its words for the engineer.
# Boundaries: text only, and only what is known: no cause is guessed and no way on is named. The user never reads these words.
# Collaborates with: engineer/routes/stands (a build that ended so), engineer/session (its stop), engines/build_machine.
from __future__ import annotations

import json
import re
import traceback
from collections.abc import Mapping
from pathlib import Path
from typing import Any

#: the record's name in a run's result
KEY = "ended_with_no_result"
#: the most of a log that is kept: a traceback and what came before it
MOST = 4000
#: a frame of a traceback, and how a dump of a program that crashed starts and names the thread that did it
_FRAME = re.compile(r'File "([^"]+)", line (\d+),? in (\S+)')
_CRASH = re.compile(r"^(?:Fatal Python error|Windows fatal exception): .*$", re.M)
_CURRENT = re.compile(r"^Current thread .*$", re.M)


def _place(frames: list[tuple[Any, ...]]) -> str:
    """The innermost of these frames (the last) in our own code, else the last: file, line and function."""
    own = [f for f in frames if "meshpipeline/" in f[0]] or frames
    if not own:
        return ""
    path, line, name = own[-1]
    return f"{path.rpartition('meshpipeline/')[2] or path}:{line} in {name}"


def said(log: str, *, step: str = "", end: str = "") -> dict[str, str]:
    """The record: `step` the key of the step it was in (contracts/narration.STAGES), "" when it never named one; `end`: how it
    ended, as its machine tells it (an exit code, a signal, the memory)."""
    from meshpipeline.contracts.own_words import own_words
    text = own_words(str(log or "")).rstrip()
    rows = [ln.strip() for ln in text.splitlines() if ln.strip()]
    crash = _CRASH.search(text)
    if crash:           # (a dump tells the newest frame first, the thread that crashed under its own name)
        at = _CURRENT.search(text, crash.end())
        stack = text[at.end() if at else crash.end():].strip("\n").split("\n\n")[0]
        frames, error = [m.groups() for m in _FRAME.finditer(stack)][::-1], crash.group(0)
    else:
        frames, error = [m.groups() for m in _FRAME.finditer(text)], (rows or [""])[-1]
    out = {"step": str(step or ""), "end": str(end or ""), "error": error[:600], "at": _place(frames), "log": text[-MOST:]}
    return {k: v for k, v in out.items() if v}


def of_error(exc: BaseException, *, step: str = "") -> dict[str, str]:
    """The record of a program that can still say what broke it."""
    rec = said("".join(traceback.format_exception(exc)), step=step)
    return {**rec, "error": " ".join("".join(traceback.format_exception_only(exc)).split())[:600]}


def result(rec: Mapping[str, str]) -> dict[str, Any]:
    """A run's result document for a program that broke."""
    return {"rc": 1, "timed_out": False, "log_tail": words(rec), KEY: dict(rec)}


def of(ran: Any) -> dict[str, str]:
    """The record in a run's result; {} for a run that ended with a word of its mesher's own."""
    got = ran.get(KEY) if isinstance(ran, Mapping) else None
    return dict(got) if isinstance(got, Mapping) else {}


def of_build(folder: Path | str) -> dict[str, str]:
    """The same, of a build's folder (what the machine said is kept beside it, native.json)."""
    try:
        return of(json.loads((Path(folder) / "native.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def words(rec: Mapping[str, str]) -> str:
    """The record for the engineer: the first line has the step, the error and its place, then the end of what it wrote."""
    from meshpipeline.contracts.narration import STAGES
    step = str(rec.get("step") or "")
    where = f'in the step "{STAGES[step][1] if step in STAGES else step}"' if step else "at a step it had not named"
    how = "; ".join(x for x in (rec.get("end"), rec.get("error")) if x) or "it wrote nothing"
    first = f"the meshing program ended {where} and left no result: {how}" + (f" ({rec['at']})" if rec.get("at") else "")
    log = str(rec.get("log") or "")
    return first + (f"\nThe end of what it wrote:\n{log}" if "\n" in log else "")


__all__ = ["KEY", "MOST", "of", "of_build", "of_error", "result", "said", "words"]
