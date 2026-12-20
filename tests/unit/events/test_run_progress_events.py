# Responsibility: Verify the two events the run's live line adds - the plan and the mesher's own
# stage - say what they say in plain words (the engine's own line: tests/unit/engines/test_older_routes_cfd_typed_engine.py).
# Boundaries: the event constructors, the plan's refinement words and the engine sentence; no stream.
from __future__ import annotations

import meshpipeline.events as E


def test_the_mesher_stage_is_carried_as_it_was_said():
    ev = E.mesh_stage("builder", "layers", "adding wall layers").wire()
    assert (ev["type"], ev["key"], ev["label"]) == ("mesh_stage", "layers", "adding wall layers")
    assert {"plan", "mesh_stage"} <= E.EVENT_TYPES
