# Responsibility: THE FLUID INSIDE A PART FOUND ANOTHER WAY, BECAUSE OPUS CHOSE IT at a stop: the inside wrapped, the closed
#   triangles staged from the CAD's faces, the part's own triangles closed at the openings, or the CAD kernel's solid as it is.
# Owns: the command's meaning (engines/workspace_facts.FLUID_WAYS), the folder one such fluid is kept in, its row on a build.
# Boundaries: it chooses nothing and tries nothing else: the way named is the way taken, and what stops it is told. How each
#   is made is the staging's (engines/bodyfit/internal.stage_fluid).
# Collaborates with: engineer/routes/hexcore_internal.on_fluid (every mesher that starts from the staged fluid),
#   engineer/cfd_wall.py (the command), engineer/script_fluid.py (the fluid Opus's own script makes).
from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from meshpipeline.engineer.script_fluid import NOTE


def of(controls: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The way the fluid is found, the last one asked for; None for the CAD's own faces."""
    from meshpipeline.engines.workspace_facts import FLUID_WAYS
    return next((c for c in reversed(controls or []) if c.get("op") == "fix_wall"
                 and (c.get("how") == "wrap" or (c.get("how") == "again" and c.get("by") in FLUID_WAYS))), None)


def way(c: dict[str, Any]) -> dict[str, Any]:
    """The command as the staging reads it (engines/workspace_facts.read_fluid_way)."""
    how = "wrap" if c.get("how") == "wrap" else str(c.get("by"))
    return {"how": how, **({"size_mm": float(c["size_mm"])} if how == "wrap" and c.get("size_mm") else {})}


def folder(run_dir: Path, c: dict[str, Any], patches: list[Any]) -> Path:
    """Where this fluid is kept: one folder for one way at one set of openings, so that taking it back takes its fluid back."""
    key = json.dumps([way(c), patches], sort_keys=True, default=str)
    return Path(run_dir) / f"fluid_{way(c)['how']}_{hashlib.sha256(key.encode()).hexdigest()[:12]}"


def based(run_dir: Path, base: Path | None, c: dict[str, Any], *, state: dict[str, Any], job_id: str,
          inputs: Callable[[Path | None, Path], None], source: Callable[[Path], str]) -> str:
    """The workspace with this fluid, made once from the run's own inputs. RuntimeError with why there is none."""
    from meshpipeline.engines.bodyfit.internal import read_staged, stage_fluid, staged_facts
    from meshpipeline.engines.workspace_facts import FLUID_WAY_FILE
    at = folder(run_dir, c, list(state.get("intake_patches") or []))
    if read_staged(at) is None:
        shutil.rmtree(at, ignore_errors=True)
        at.mkdir(parents=True)
        inputs(base, at)
        (at / FLUID_WAY_FILE).write_text(json.dumps(way(c)), encoding="utf-8")
        got = asyncio.run(stage_fluid(at, state, job_id=job_id, publish=None, source_path=source(at)))
        if not got.get("ok"):
            raise RuntimeError(str(got.get("words") or "no fluid came of it").removesuffix(" Nothing was meshed."))
        facts = staged_facts(at)
        wrap = facts.get("inside_wrap") or {}
        said = f"the fluid is {facts['fluid_built_as']}" + "".join(
            f", {v:.5g} {unit}" for v, unit in ((facts.get("fluid_volume_cm3"), "cm3"), (wrap.get("alpha_mm"), "mm wrap size")) if v)
        (at / NOTE).write_text(json.dumps({"note": said}), encoding="utf-8")
    return str(at)


__all__ = ["based", "folder", "of", "way"]
