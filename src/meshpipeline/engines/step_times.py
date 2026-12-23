# Responsibility: The pure part of an FEA run's step times (RUN-11; text moved unchanged out of engines/fea_times.py,
#   which imports it back): the step names, the log's lines read from its text, what they sum to, the report's rows,
#   and the summary a job's end reads from a log with no times kept (application/build_ledger_db.workspace_record).
# Owns: RULE, NAMES, FILLS, rows_of, summary, ended, table_rows, _duration.
# Boundaries: values in, values out; no file, no clock (fea_times reads and writes the workspace's files).
# Collaborates with: engines/fea_times.py (the files), application/build_ledger_db.py (the ledger's job end),
#   rust/step-times-rs (its Rust port).
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

RULE = "RUN-11"
#: the steps in plain words (the report's table), in the order a run takes them
NAMES: dict[str, str] = {
    "measuring": "Measuring the part",
    "planning": "Planning the element sizes",
    "sizing": "Setting the element sizes",
    "surface": "Meshing the surfaces",
    "volume": "Filling the solid with elements",
    "optimising": "Improving the elements (smoothing and swapping)",
    "quality_pass": "Improving the elements (the quality pass)",
    "curving": "Curving the elements onto the surface",
    "settling": "Checking the curved elements",
    "writing": "Measuring the elements and writing the solver files",
    "comparison": "A second mesh to compare, short edges as drawn",
    "refill": "Filling the solid again another way",
    "delivering": "Checking and delivering the mesh",
}
#: steps that hold every step after them, up to the next pass
_PHASES = ("comparison", "refill")
#: the fill's algorithm in plain words (no mesher's name reaches the user)
FILLS = {"hxt": "the fast fill, on {threads} threads", "delaunay": "the standard fill, on one thread"}


def rows_of(text: str) -> list[dict]:
    """The log's lines in its text, in order (a line that cannot be read is skipped): fea_times.read's reading."""
    out: list[dict] = []
    for ln in text.splitlines():
        try:
            row = json.loads(ln)
        except ValueError:
            continue
        if isinstance(row, dict) and "at" in row:
            out.append(row)
    return out


def summary(rows: Sequence[Mapping], end_at: float) -> dict | None:
    """The run's times: {rule, total_s, passes, stages: [{key, name, seconds}], fill?, improving?}; None with no
    step logged."""
    steps = [r for r in rows if r.get("key") != "detail"]
    if not steps:
        return None
    steps = sorted(steps, key=lambda r: float(r["at"]))
    secs: dict[str, float] = {}
    phase = ""
    passes = 0
    for i, r in enumerate(steps):
        key = str(r["key"])
        nxt = float(steps[i + 1]["at"]) if i + 1 < len(steps) else float(end_at)
        if key == "pass":
            passes += 1
            phase = ""
            continue
        if key in _PHASES:
            phase = key
        elif key in ("delivering", "measuring", "planning"):
            phase = ""
        name = phase or key
        secs[name] = secs.get(name, 0.0) + max(0.0, nxt - float(r["at"]))
    # a pass's own line takes no time of its own: its time is its steps'
    total = max(0.0, float(end_at) - float(steps[0]["at"]))
    out: dict = {"rule": RULE, "total_s": round(total, 1), "passes": passes,
                 "stages": [{"key": k, "name": NAMES.get(k, k.replace("_", " ").capitalize()),
                             "seconds": round(s, 1)} for k, s in secs.items()]}
    details = [r for r in rows if r.get("key") == "detail"]
    fill = next((r["fill"] for r in reversed(details) if r.get("fill")), None)
    if fill:
        out["fill"] = dict(fill)
    improving = next((r["improving"] for r in reversed(details) if r.get("improving") is not None), None)
    if improving:
        out["improving"] = list(improving)
    return out


def ended(rows: Sequence[Mapping]) -> dict | None:
    """The times of a run that kept no summary, from its log's lines: summed up to its last line (the job's end reads
    them so, application/build_ledger_db.workspace_record); None with no line."""
    return summary(rows, max([float(r.get("at") or 0) for r in rows] or [0])) if rows else None


def table_rows(s: Mapping | None) -> list[list[str]]:
    """The report's rows: [step, time] - the fill with how it ran, each improving pass with what it did."""
    if not s:
        return []
    rows: list[list[str]] = []
    fill = s.get("fill") or {}
    for r in s.get("stages") or []:
        name = str(r["name"])
        if r["key"] == "volume" and fill.get("algorithm") in FILLS:
            name += f" ({FILLS[str(fill['algorithm'])].format(threads=int(fill.get('threads') or 1))})"
        said = [str(p.get("changed") or "") for p in s.get("improving") or [] if p.get("stage") == r["key"]]
        if said and said[0]:
            name += f": {said[0]}"
        rows.append([name, _duration(float(r["seconds"]))])
    rows.append(["The whole run", _duration(float(s.get("total_s") or 0.0))])
    return rows


def _duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f} s"
    return f"{int(seconds // 60)} min {int(round(seconds % 60)):02d} s"


__all__ = ["FILLS", "NAMES", "RULE", "_duration", "ended", "rows_of", "summary", "table_rows"]
