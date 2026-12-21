# Responsibility: THE BUILD'S TRACE AFTER EVERY BUILD (UI brief item 4): the run's trace written again as each engineer
#   build ends, so the pipeline canvas reads a finished build's mesher, steps and numbers while the run goes on.
# Boundaries: a hook only; the trace's shape and its storage are engineer/build_trace's. Never raises into the turn
#   (the registry logs and skips a hook that fails, and keep never raises).
# Collaborates with: engineer/ws_registry.py (the after_build hook point), engineer/build_trace.py.
from __future__ import annotations

import asyncio
from typing import Any

from meshpipeline.engineer import ws_registry as R


@R.hook("after_build")
async def keep_build_trace(session: Any, build: dict) -> None:
    if not str(build.get("job_id") or ""):
        return
    from meshpipeline.engineer.build_trace import keep
    await asyncio.to_thread(keep, session)
