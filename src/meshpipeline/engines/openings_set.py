# Responsibility: OPUS CORRECTS A RUN'S OPENINGS (Areen, 22 Dec: when the air space is not sealed Opus adds, removes or
#   corrects an opening and the build carries on): the fluid found again at other openings, in a folder of its own, and
#   taken into the run only when it stands - else the run is as it was.
# Owns: OPENINGS_SET (the openings the run is on since, beside the run), the try, what of an earlier staging is dropped.
# Boundaries: decides no opening; the finding is the engine's own (engines/bodyfit/internal.stage_fluid, or a passage
#   mesher's stage_declared). The user's file is never changed.
# Collaborates with: engineer/ws_tools/openings.py (fix_openings), pipeline/executor.py (the gates read the run's openings
#   from here), engines/bodyfit/leak_close.py (the holes it closed for the run).
from __future__ import annotations

import json
import logging
import math
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

OPENINGS_SET = "openings_set.json"


def read(ws) -> list[dict[str, Any]] | None:
    """The openings Opus put this run on, None while it is on the ones it started with."""
    try:
        got = json.loads((Path(ws) / OPENINGS_SET).read_text(encoding="utf-8"))["patches"]
    except (OSError, TypeError, ValueError, KeyError):
        return None
    return [dict(p) for p in got if isinstance(p, dict)] if isinstance(got, list) else None


def _earlier(ws: Path) -> set[str]:
    """The files an earlier staging of this run left: none is an input of the next."""
    from meshpipeline.cad.alpha_wrap.inside_stage import REPORT_FILE
    from meshpipeline.cad.internal_surface import LEFT_AS_WALL_FILE
    from meshpipeline.engineer.routes.hexcore import NOT_INPUTS
    from meshpipeline.engines.bodyfit import internal as I
    from meshpipeline.engines.bodyfit import leak_close as LC
    from meshpipeline.engines.preflight import PREFLIGHT_RECORD
    return {*((I.read_staged(ws) or {}).get("made") or []), *NOT_INPUTS, REPORT_FILE, LEFT_AS_WALL_FILE, I.STAGED_FLUID,
            I.STAGING_STOP, I.STAGING_FACT, I.FLUID_BOUNDARY, I.STAGED_DIR, LC.CHOICE_FILE, LC.CLOSED_FILE,
            LC.WRAP_REPORT_BEFORE, PREFLIGHT_RECORD, OPENINGS_SET}


def _holes(ws: Path, patches: list[dict], close: list[dict]) -> list[dict]:
    """The holes to lid: the run's own, less any that is an opening now, and those Opus closes."""
    from meshpipeline.engines.workspace_facts import read_closed_holes

    def on(h: dict, p: dict) -> bool:
        a, b = h.get("near_mm"), p.get("near_mm")
        size = max(float(q.get(k) or 0) for q in (h, p) for k in ("diameter_mm", "width_mm", "height_mm"))
        if not (a and b):
            return False
        return math.dist(a, b) <= 0.5 * size
    kept = [h for h in read_closed_holes(ws) if not any(on(h, p) for p in patches)]
    return [*kept, *({"name": f"closed_{len(kept) + i + 1}", "near_mm": [float(v) for v in c["at_mm"]],
                      "diameter_mm": float(c["diameter_mm"])} for i, c in enumerate(close))]


async def move(ws, state, patches: list[dict[str, Any]], *, close: Sequence[dict[str, Any]] = (), engine: str = "",
               job_id: str = "", staged_record: str = "") -> dict[str, Any]:
    """Find the fluid at `patches` and put the run on it. {"ok": True} (the run's folder holds the new staging), or
    {"ok": False, "why", "at_mm", "gap_mm"} with the run untouched. `staged_record`: a passage mesher's own record (its
    `engine` stages it); empty for the hex core and the OpenFOAM meshers."""
    from meshpipeline.engines.workspace_facts import CLOSED_HOLES_FILE
    ws = Path(ws)
    gone = _earlier(ws) | ({staged_record} if staged_record else set())
    trial = Path(tempfile.mkdtemp(prefix="openings_"))
    try:
        for f in ws.iterdir():
            if f.is_file() and f.name not in gone and not f.name.endswith(".log"):
                shutil.copy2(f, trial / f.name)
        (trial / CLOSED_HOLES_FILE).unlink(missing_ok=True)
        if holes := _holes(ws, patches, list(close)):
            (trial / CLOSED_HOLES_FILE).write_text(json.dumps(holes), encoding="utf-8")
        (trial / "port_declaration.json").write_text(json.dumps(patches), encoding="utf-8")
        before = {f.name for f in trial.iterdir()}
        state = {**dict(state or {}), "intake_patches": patches}
        if staged_record:
            import asyncio

            from meshpipeline.cad.internal_surface import staging_failure
            from meshpipeline.engines.cfd_engineer import _stage_for
            await asyncio.to_thread(_stage_for, trial, state, engine)
            why = staging_failure(trial)
            if why or not (trial / staged_record).exists():
                return {"ok": False, "why": why or "no fluid was found at these openings"}
        else:
            from meshpipeline.engines.bodyfit.internal import stage_fluid
            from meshpipeline.engines.bodyfit.staging import read_cad_record
            try:
                source = str(trial / read_cad_record(trial)["file"])
            except Exception:  # noqa: BLE001 - a triangle file: its staged surface
                source = str(trial / "input.stl")
            got = await stage_fluid(trial, state, job_id=job_id, publish=None, source_path=source)
            if not got.get("ok"):
                from meshpipeline.engines.bodyfit.leak_close import CHOICE_FILE
                try:
                    c = json.loads((trial / CHOICE_FILE).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    c = {}
                return {"ok": False, "why": str(got.get("words") or "no fluid was found at these openings"),
                        **({"at_mm": c["at_mm"], "gap_mm": c.get("width_mm")} if c.get("at_mm") else {})}
        for name in (*gone, CLOSED_HOLES_FILE):
            p = ws / name
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        for p in trial.iterdir():
            if p.is_dir():
                shutil.copytree(p, ws / p.name, dirs_exist_ok=True)
            elif p.name not in before or p.name in (CLOSED_HOLES_FILE, "port_declaration.json", "leak_closing.json"):
                shutil.copy2(p, ws / p.name)
        (ws / OPENINGS_SET).write_text(json.dumps({"patches": patches}), encoding="utf-8")
        return {"ok": True}
    finally:
        shutil.rmtree(trial, ignore_errors=True)


__all__ = ["OPENINGS_SET", "move", "read"]
