# Responsibility: Verify the event the run's live line adds - the mesher's own stage - says what it says in plain words
# (the engine's own line: tests/unit/engines/test_older_routes_cfd_typed_engine.py; the replay-only plan event:
# tests/unit/pipeline/test_ui_data_parity.py).
# Boundaries: the event constructor; no stream.
from __future__ import annotations

import meshpipeline.events as E


def test_the_mesher_stage_is_carried_as_it_was_said():
    ev = E.mesh_stage("builder", "layers", "adding wall layers").wire()
    assert (ev["type"], ev["key"], ev["label"]) == ("mesh_stage", "layers", "adding wall layers")
    assert E.MESH_STAGE in E.EVENT_TYPES and E.MESH_STAGE not in E.REPLAY_ONLY
