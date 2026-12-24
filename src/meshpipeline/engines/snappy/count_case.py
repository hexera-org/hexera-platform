# Responsibility: THE COUNT ASKED SETS THE SIZES on snappyHexMesh, round a body and through a part: the wall cell whose mesh comes to the count, by the case's own estimate corrected with what snappyHexMesh makes.
# Owns: the case's count record (FILE: the count, what the case is written from, the sizes tried and what each made), the case written again at another wall cell, the watch that stops a castellation headed for another count.
# Boundaries: writes the case only through snappy_runner's own writers and runs nothing: engines/snappy/native runs the mesher and asks here what follows.
# Collaborates with: engines/count_aim.py (the solving, the band), engineer/routes/foam_cfd.py (the count, an earlier build's), engines/size_brake.py (the counts read off a castellation).
"""snappyHexMesh has no setting for a count: maxGlobalCells only stops it early. Its cells follow the wall cell, and the
estimate of them is within about 45 % (castellated_estimate). So:

  1. the case is written at the wall cell its own estimate says makes the count;
  2. the mesh machine castellates it once at twice that size - a quarter of the cells or fewer, no snapping - and counts:
     the castellated cells and one cell per wall face per layer. That sets the estimate right for this part;
  3. the mesh is built at the size this gives. Its own castellation is counted too: outside the band the size is set
     again, once, and it starts over, before any snapping or layers.

A build after it in the same run starts from what this one measured: no first look, and the same count keeps the same size.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from meshpipeline.engines import count_aim as CA

FILE = "snappy_count.json"
#: the first look castellates at this many times the size the estimate gives: one level less of everything
LOOK = 2.0
#: a case estimated within this share of an earlier build's at the same wall cell is that build's case: its size stands
SAME_CASE = 0.01
_CELLS = re.compile(r"(?m)^\s*Refined mesh\s*:\s*cells:\s*([0-9.eE+]+)")
_DONE = re.compile(r"(?m)^\s*Mesh refined in\s*=")


def read(ws: str | Path) -> dict[str, Any]:
    try:
        got = json.loads((Path(ws) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) and got.get("asked") else {}


def _write(ws: Path, rec: dict[str, Any]) -> None:
    (Path(ws) / FILE).write_text(json.dumps(rec, default=float), encoding="utf-8")


def case_at(ws: Path, rec: dict[str, Any], wall_m: float) -> dict[str, Any]:
    """The case written with wall cells of `wall_m`: snappy_runner's own summary of it."""
    from meshpipeline.engines.snappy import snappy_runner as R
    at = R.internal_at if rec["flow"] == "internal" else R.external_at
    got = at(Path(ws), rec["case"], wall_m)
    if not got.get("estimated_cells") or not got.get("wall_cell_m"):
        raise RuntimeError("the cells of this case could not be estimated, so no size can be set from a count")
    return got


def plan(ws: str | Path, *, flow: str, case: dict[str, Any], asked: int, quote: str = "", start_m: float, finest_m: float = 0.0,
         coarsest_m: float = math.inf, known: dict[str, Any] | None = None) -> dict[str, Any]:
    """The case written at the wall cell `asked` cells come to. `known`: what an earlier build of this run measured
    ({"ratio": built over estimated, "wall_m", "asked", "cells"}); with "hold" (a build carrying fixes for that one) its
    wall cell stands as it is. The writer's summary, with "count": this record's gist."""
    ws, known = Path(ws), dict(known or {})
    ratio = float(known.get("ratio") or 1.0)
    rec: dict[str, Any] = {"flow": flow, "asked": int(asked), "quote": quote, "case": json.loads(json.dumps(case, default=_plain)),
                           "ratio": ratio, "known": bool(known), "finest_m": finest_m,
                           "coarsest_m": coarsest_m if math.isfinite(coarsest_m) else None, "tries": []}
    (ws / FILE).unlink(missing_ok=True)
    wall = float(known.get("wall_m") or 0.0)
    if known.get("hold") and wall and int(known.get("asked") or 0) == int(asked):
        return _kept(ws, rec, case_at(ws, rec, wall))
    if not (wall and int(known.get("asked") or 0) == int(asked) and CA.met(float(known.get("cells") or 0), asked, quote)
            and abs(case_at(ws, rec, wall)["estimated_cells"] / float(known.get("estimated") or 1.0) - 1.0) < SAME_CASE):
        wall, _n = CA.solve(lambda h: ratio * case_at(ws, rec, h)["estimated_cells"], asked, wall or start_m,
                            finest=finest_m, coarsest=coarsest_m)
    got = case_at(ws, rec, wall)
    est = ratio * float(got["estimated_cells"])
    if not CA.met(est, asked, quote) and CA.off(est, asked) > CA.off(1.0 + CA.band(quote), 1.0) * (1.0 if known else 2.0):
        # (an estimate not yet set right by a count is only trusted to about twice the band)
        return {"success": False, "error": CA.CLASH + _clash(asked, est, got, coarse=est > asked)}
    return _kept(ws, rec, got)


def _plain(v: Any) -> Any:
    import dataclasses
    return dataclasses.asdict(v) if dataclasses.is_dataclass(v) and not isinstance(v, type) else (
        v.tolist() if hasattr(v, "tolist") else float(v))


def _clash(asked: int, est: float, got: dict[str, Any], *, coarse: bool) -> str:
    mm = float(got["wall_cell_m"]) * 1e3
    parts = ", ".join(f"about {int(n):,} {what}" for what, n in (got.get("estimated_parts") or {}).items() if n >= 0.05 * est)
    if coarse:
        return (f"about {asked:,} cells were asked, and with the coarsest wall cells that still hold this part "
                f"({mm:.3g} mm) the mesh comes to about {int(est):,}" + (f" ({parts})" if parts else ""))
    return (f"about {asked:,} cells were asked, and with the finest wall cells this mesher can cut here ({mm:.3g} mm) "
            f"the mesh comes to about {int(est):,}")


def _kept(ws: Path, rec: dict[str, Any], got: dict[str, Any]) -> dict[str, Any]:
    rec.update(wall_m=float(got["wall_cell_m"]), estimated=float(got["estimated_cells"]), written=got)
    _write(ws, rec)
    return {**got, "max_cells": int(rec["asked"]), "count": {k: rec[k] for k in ("asked", "ratio", "wall_m", "estimated")}}


def counted(ws: str | Path, log_text: str) -> int | None:
    """The cells the finished mesh comes to, once castellation has ended: its cells, and one per wall face per layer."""
    from meshpipeline.engines.size_brake import castellated_layer_cells, layer_counts_of
    if not _DONE.search(log_text):
        return None
    cells = _CELLS.findall(log_text)
    if not cells:
        return None
    lay = castellated_layer_cells(ws, layer_counts_of(ws))
    return int(float(cells[-1])) + (lay[1] if lay else 0)


class Drive:
    """The count's part in one run of the mesher (engines/snappy/native)."""

    def __init__(self, ws: Path, rec: dict[str, Any], written: Callable[[Path], Any] | None = None):
        self.ws, self.rec = Path(ws), rec
        self.written = written                      # (called with the case each time it is written again)
        self.off_count = False                      # (the castellation just watched is headed for another count)

    def look_first(self) -> bool:
        """The coarse case written for the first look; False when an earlier build measured this part already."""
        wall = float(self.rec["wall_m"])
        if self.rec["known"] or self.rec["tries"]:
            return False
        try:
            self._size(LOOK * wall)
        except Exception as exc:  # noqa: BLE001 - told; the mesh's own castellation is counted all the same
            self.rec["not_looked"] = f"its case could not be written ({type(exc).__name__}: {exc})"[:300]
            self._size(wall)
            return False
        return True

    def looked(self, log: Path) -> None:
        """The first look counted, and the case written at the size it gives."""
        text = log.read_text(errors="replace") if log.exists() else ""
        got, wall = counted(self.ws, text), float(self.rec["wall_m"]) / LOOK
        if got:
            self._take(got, look=True)
            wall = self._wall()
        else:
            from meshpipeline.contracts.own_words import own_words
            last = next((x.strip() for x in reversed(own_words(text).splitlines()) if x.strip()), "")
            self.rec["not_looked"] = "it did not finish; " + (f"the last it wrote: {last[:200]}" if last else "it wrote nothing")
        self._size(wall)

    def watch(self, log: Path):
        """A run watch: stops the mesher when its castellation is headed for another count and a try more is worth it."""
        self.off_count, said = False, {"why": ""}

        def look() -> str | None:
            if said["why"] or "done" in said:
                return said["why"] or None
            got = counted(self.ws, log.read_text(errors="replace") if log.exists() else "")
            if got is None:
                return None
            said["done"] = "yes"
            self._take(got)
            mine = [t["cells"] for t in self.rec["tries"] if not t["look"]]
            # (the sizes are set again once by the mesher itself, told; what is still off after that is told as built)
            if len(mine) == 1 and CA.again(mine, self.rec["asked"], self.rec["quote"]):
                self.off_count, said["why"] = True, f"headed for {got:,} cells, {int(self.rec['asked']):,} asked: the sizes are set again"
                return said["why"]
            return None
        look.tripped = None                         # type: ignore[attr-defined]
        return look

    def set_again(self) -> None:
        self._size(self._wall())

    def _take(self, cells: int, *, look: bool = False) -> None:
        self.rec["tries"].append({"wall_m": self.rec["wall_m"], "estimated": self.rec["estimated"], "cells": int(cells), "look": look})
        self.rec["ratio"] = float(cells) / float(self.rec["estimated"])
        _write(self.ws, self.rec)

    def _wall(self) -> float:
        r = self.rec
        return CA.solve(lambda h: r["ratio"] * case_at(self.ws, r, h)["estimated_cells"], r["asked"], float(r["wall_m"]),
                        finest=r["finest_m"], coarsest=r["coarsest_m"] or math.inf)[0]

    def _size(self, wall_m: float) -> None:
        _kept(self.ws, self.rec, case_at(self.ws, self.rec, wall_m))
        if self.written is not None:
            self.written(self.ws)


def earlier(run_dir: str | Path, *, hold: bool = False) -> dict[str, Any]:
    """What the last build of this run that was counted measured, for the next one's sizes (plan's `known`); {} for none.
    `hold`: this build fixes a place in the last one, so that one's sizes stand, counted or not."""
    found: list[tuple[float, dict[str, Any]]] = []
    for f in (Path(run_dir) / "builds").glob("*/plan.json"):
        try:
            got = (json.loads(f.read_text(encoding="utf-8")).get("configured") or {}).get("count") or {}
        except (OSError, ValueError, AttributeError):
            continue
        if (got.get("cells") or hold) and got.get("wall_m"):
            found.append((f.stat().st_mtime, got))
    return {**max(found, key=lambda x: x[0])[1], **({"hold": True} if hold else {})} if found else {}


def words(got: dict[str, Any]) -> str:
    """How the count was turned into a size, for its row."""
    c = got.get("count") or {}
    tries = [f"{t['cells']:,} at {t['wall_m'] * 1e3:.3g} mm" + (" (a first coarse cut)" if t.get("look") else "") for t in c.get("tries") or []]
    return (f"wall cells of {float(c.get('wall_m') or 0) * 1e3:.3g} mm, the size this count comes to here"
            + (f"; snappyHexMesh's own cells, counted once cut and with the layers asked: {', '.join(tries)}" if tries else "")
            + (f"; the first coarse cut that sets this size gave no count, so it began from the estimate: {c['not_looked']}"
               if c.get("not_looked") else ""))


def drive(ws: str | Path, written: Callable[[Path], Any] | None = None) -> Drive | None:
    rec = read(ws)
    return Drive(Path(ws), rec, written) if rec else None


def outcome(ws: str | Path) -> dict[str, Any]:
    """What the run made of the case, for the build's record: the summary of the case as it was meshed, and the count's
    own ({"asked", "ratio", "wall_m", "cells": projected, "tries"}); {} without a count."""
    rec = read(ws)
    if not rec:
        return {}
    last: dict[str, Any] = next((t for t in reversed(rec["tries"]) if not t["look"]), {})
    return {**(rec.get("written") or {}), "max_cells": rec["asked"],
            "count": {"asked": rec["asked"], "ratio": rec["ratio"], "wall_m": rec["wall_m"], "estimated": rec["estimated"],
                      "tries": [{k: t[k] for k in ("wall_m", "cells", "look")} for t in rec["tries"]],
                      **({"cells": last["cells"]} if last else {}),
                      **({"not_looked": rec["not_looked"]} if rec.get("not_looked") else {})}}


__all__ = ["Drive", "FILE", "LOOK", "case_at", "counted", "drive", "earlier", "outcome", "plan", "read", "words"]
