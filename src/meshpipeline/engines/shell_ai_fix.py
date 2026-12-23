# Responsibility: Where Opus is asked from inside a sheet's own run: the run is started where the model's key is held, with
# the router in its process; what the worker hands it (the job and its owner); and one round of the model, asked and read.
# Owns: the hand-over file (HAND_OVER), the entry the run is started through (ENTRY), the round's picture and answer forms.
# Boundaries: decides nothing about the mesh and knows no fix (engines/shell_spot does); never raises into a run.
# Collaborates with: engineer/routes/sheet_fea and engines/shell_machine (where the run is made), engines/shell_spot (asks),
# runtime/shell_ai_entry (the router in the run's process), engines/shell_ai_settings (the model's route).
"""OPUS IN A SHEET'S RUN (AILOOP-11).

THERE IS NO SWITCH (Areen, 22 Dec: Opus fixes the failed spot on every step of every mesher). Where the worker holds the
key of the model the run asks (no_key), the shell or surface run is made there (the mesh job is compute only and holds no
key), started through runtime/shell_ai_entry so its process has the model router and the decision cache. The worker writes
HAND_OVER into the workspace: the job and its owner - the decision cache keeps no ownerless answer.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: what the worker hands the run, in the workspace
HAND_OVER = "shell_ai_fix.json"
#: the entry a run is started through when Opus can be asked (runtime/shell_ai_entry)
ENTRY = "meshpipeline.runtime.shell_ai_entry"
#: the runs started so (a mixed run, the bodies and the analysis model routes are not yet)
MODULES = frozenset({"meshpipeline.engines.shell_run", "meshpipeline.engines.surface_run",
                     "meshpipeline.engineer.routes.sheet_fea"})
#: set by runtime/shell_ai_entry when the router could not be installed in this process: why
NOT_INSTALLED: list[str] = [""]
#: set by runtime/shell_ai_entry: this process was started so that Opus can be asked from it
ENTERED: list[bool] = [False]


def no_key() -> str:
    """"" when this process holds the key of the model a shell run asks, else why it cannot be asked. This alone decides
    whether Opus fixes a run's spots: without it the run goes on as it always did."""
    import meshpipeline.settings.providers as provcfg
    from meshpipeline.engines import shell_ai_settings as S
    prov = S.SHELL_FIXER_ROUTE.primary.provider
    env = provcfg.LLM_PROVIDER_KEY_ENV.get(prov)
    return f"no key for the {prov} provider" if env and not getattr(provcfg, env, "") else ""


def ready() -> bool:
    """Whether Opus can be asked from this process: started for it, with the router installed and the model's key held."""
    if not ENTERED[0] or NOT_INSTALLED[0]:
        return False
    from meshpipeline.contracts import model_inference as mi
    return mi.router_installed() and not no_key()


def placed(argv: list[str]) -> list[str] | None:
    """The run's argv started through ENTRY when Opus can be asked for it ([python, -m, ENTRY, module, args...]);
    None when it cannot, or the run is not one of MODULES (it is then placed as before)."""
    if len(argv) < 3 or argv[1] != "-m" or argv[2] not in MODULES or no_key():
        return None
    return [argv[0], "-m", ENTRY, *argv[2:]]


def hand_over(ws: Path | str, *, job_id: str = "", owner: str = "") -> None:
    """The worker's part: the job and its owner, for the run in `ws`. Never raises."""
    if no_key():
        return
    try:
        p = Path(ws) / HAND_OVER
        got = read(ws)
        got.update(job_id=str(job_id or ""), owner=str(owner or ""))
        p.write_text(json.dumps(got, indent=1))
    except Exception as exc:  # noqa: BLE001 - Opus is then asked with no owner: answered, never kept
        logger.warning("shell AI fix: the hand-over was not written (%s)", type(exc).__name__)


def read(ws: Path | str) -> dict:
    try:
        got = json.loads((Path(ws) / HAND_OVER).read_text())
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def asker():
    """The model's own route (ROUTE_MATRIX "shell_fixer"), through the installed router and its decision cache."""
    from meshpipeline.contracts import model_inference as llm_router
    return llm_router.call_shell_fixer


def image(png: bytes) -> dict:
    """A picture as a round carries it."""
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}}


def answer(r: Any, name: str) -> tuple[dict | None, str]:
    """The arguments of the model's call to `name` (or a JSON object in its text), and the raw text."""
    if r is None or not getattr(r, "ok", False):
        return None, ""
    for c in getattr(r, "tool_calls", ()) or ():
        if c.name == name:
            try:
                d = json.loads(c.arguments or "{}")
                return (d if isinstance(d, dict) else None), c.arguments
            except ValueError:
                return None, c.arguments
    text = getattr(r, "assistant_text", "") or ""
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            d = json.loads(m.group(0))
            return (d if isinstance(d, dict) else None), text
        except ValueError:
            pass
    return None, text


__all__ = ["ENTERED", "ENTRY", "HAND_OVER", "MODULES", "NOT_INSTALLED", "answer", "asker", "hand_over", "image", "no_key", "placed", "read",
           "ready"]
