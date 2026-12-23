# Responsibility: WHERE AN FEA SOLID RUN'S TIME WENT (RUN-11): every step the run notes - the driver's (measuring, planning, each pass, delivering) and the mesher's own (engines/gmsh/fea_adapter.note_stage: sizes, surfaces, the fill, the improving passes, curving, the solver files) - kept as one line each in the workspace, then summed per step for the run's record, the report's "Where the time went" table and, when one step took most of the run, one line in the closing message.
# Boundaries: plain files and arithmetic; never fails a run (a line that cannot be kept is lost). The clock is the one the stage file already carries (`at`, engines/gmsh/fea_adapter.note_stage): no step is timed twice. quality.json carries no time (the same mesh gives the same record): the times live in their own file.
# Collaborates with: engines/gmsh/fea_adapter.py (notes the mesher's steps and the fill / improving details), engines/fea_driver.py (its own steps, and the summary at the end of the run), engines/fea_results.py (the `times` block), render/mesh_report.py (the table), contracts/user_notes.record_remark (the closing line).
"""THE RUN'S STEP LOG, AND WHAT IT SUMS TO.

Each line of LOG_FILE is {"key", "label", "at"} (a step began at `at`, epoch seconds), or {"key": "detail", ...}
(what a step did: the fill's algorithm and threads, each improving pass with its seconds and what it changed). A
step lasts until the next one begins; the last until the run's end. A "comparison" line (MESH-24: the pass meshed
again with its short edges as drawn) or a "refill" line (MESH-25: the fill failed and the pass is filled again the
other way) makes every step after it, up to the next pass, part of that one step."""
from __future__ import annotations

import json
import time
from pathlib import Path

# (the pure part - the names, the log's reading, the sums and the report's rows - is engines/step_times.py)
from meshpipeline.engines.step_times import (  # noqa: F401 - imported back for callers
    _PHASES,
    FILLS,
    NAMES,
    RULE,
    _duration,
    rows_of,
    summary,
    table_rows,
)

LOG_FILE = "fea_stage_log.jsonl"
TIMES_FILE = "fea_times.json"
_LAST: dict[str, str] = {}


def log(ws, key: str, label: str = "", at: float | None = None, **detail) -> None:
    """One step's line (a repeat of the step just logged is not a new step: the stage file is re-noted while a
    step runs). Best effort."""
    try:
        path = Path(ws) / LOG_FILE
        if key != "detail" and _LAST.get(str(path)) == key:
            return
        row: dict = {"key": key, **({"label": label} if label else {}),
                     "at": round(float(time.time() if at is None else at), 2)}
        row.update(detail)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
        if key != "detail":
            _LAST[str(path)] = key
    except (OSError, TypeError, ValueError):
        pass


def start(ws) -> None:
    """A run's first step: the log begins again (an earlier attempt's lines in the same workspace are not this
    run's), with measuring."""
    path = Path(ws) / LOG_FILE
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    _LAST.pop(str(path), None)
    log(ws, "measuring", "measuring the part")


def read(ws) -> list[dict]:
    """The log's lines, in order (a line that cannot be read is skipped)."""
    try:
        text = (Path(ws) / LOG_FILE).read_text(encoding="utf-8")
    except OSError:
        return []
    return rows_of(text)


def write(ws, end_at: float | None = None) -> dict | None:
    """The run's summary into TIMES_FILE (and returned)."""
    s = summary(read(ws), time.time() if end_at is None else float(end_at))
    if s is not None:
        try:
            (Path(ws) / TIMES_FILE).write_text(json.dumps(s, indent=1))
        except OSError:
            pass
    return s


def load(ws) -> dict | None:
    try:
        s = json.loads((Path(ws) / TIMES_FILE).read_text())
    except (OSError, ValueError):
        return None
    return s if isinstance(s, dict) else None


__all__ = ["FILLS", "LOG_FILE", "NAMES", "RULE", "TIMES_FILE", "load", "log", "read",
           "summary", "table_rows", "write"]
