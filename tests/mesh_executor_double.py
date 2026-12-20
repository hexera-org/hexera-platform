# Responsibility: Satisfy the mesh-execution contract by running the engine in this process, for the tests.
# Boundaries: a test double - production binds the Cloud Run executor (runtime/composition); the native matrix and
# the executor-contract tests run against this one. Moved out of src/meshpipeline/adapters (clean-out, 20 Dec).
from __future__ import annotations

from typing import Any

from meshpipeline.contracts.mesh_execution import MeshExecutor
from meshpipeline.engines import dispatch


class LocalMeshExecutor(MeshExecutor):
    def run(self, workspace: Any, *, engine: str, timeout: int,
            operation_key: str = "") -> dict:
        # A local run exchanges nothing, so the operation identity has nowhere to go here.
        # It is accepted so this executor satisfies the same inner contract as the remote one.
        return dispatch.run_engine_local(workspace, engine=engine, timeout=timeout)
