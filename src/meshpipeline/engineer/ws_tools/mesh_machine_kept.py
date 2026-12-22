# Responsibility: A CONVERSATION KEEPS ITS MESH MACHINE READY (RUN-20; Areen, 22 Dec): each turn of it, before a run,
#   starts its machine or renews it. Ten minutes after the last turn it ends itself.
# Boundaries: asks only (contracts/mesh_execution.warm_for_session, on a thread of its own); adds nothing to the turn,
#   never holds it up, never fails it.
# Collaborates with: application/pipeline_run.py (the job takes the machine over), adapters/mesh_execution/gce_vm.py
#   (the machine).
from __future__ import annotations

from typing import Any

from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.engineer import ws_registry as REG


def _keep(session: Any) -> None:
    if bool((getattr(session, "t", None) or {}).get("running")) \
            or str(getattr(session, "job_id", "") or ""):
        return
    ME.warm_for_session(getattr(session, "session_id", ""))


@REG.hook("turn_context")
def keep_at_start(session: Any) -> str | None:
    _keep(session)
    return None


@REG.hook("turn_end")
def keep_at_end(session: Any, outcome: Any = None) -> None:
    _keep(session)
