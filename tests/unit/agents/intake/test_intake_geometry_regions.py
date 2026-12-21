# Responsibility: Verify admission never refuses on silence: no measured geometry facts is not a reading of none.
# Boundaries: the attribution seam; which combinations are impossible is the admission suite's proof.
from __future__ import annotations

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.agents.intake.executor import IntakeExecutionState, IntakeToolExecutor
from meshpipeline.agents.intake.validation import ADMIT_IMPOSSIBLE, preview_admission

_WALLS = [{"name": n, "type": "wall"} for n in ("fuselage", "wing", "horizontal_tail")] + \
         [{"name": "farfield", "type": "farfield"}]


# (wave 6 J: the refusals that named a file's regions - one unnamed region, fewer regions than walls, CAD parts a
# flattening engine merges - are gone with the rules: nothing measures a file's named regions before admission, so
# those facts never reached it outside these tests. The engine's own declaration still refuses: test_wall_patch_arity.)

def test_unknown_geometry_is_admitted_rather_than_refused_on_silence():
    # The engine can do this, and no facts were supplied. Refusing here would force a capability
    # off on no evidence - the failure this whole seam exists to avoid.
    r = preview_admission("snappy", "external_cfd", "body-surface", dimensionality="3D",
                          patches=_WALLS, geometry_facts=None)
    assert r["verdict"] != ADMIT_IMPOSSIBLE, r.get("safe_user_message")


# the facts actually reach admission

# (The executor reads no staged file: a chat turn never fetches the upload, API-NO-CAD, measured_choice.staged_upload
# is always "", so it hands admission no facts at all - None, "not measured" - never a reading of no regions: its
# _geometry_facts, which always said region_count 0, is gone, re-audit 4 PROGRESS L.)

def test_a_session_with_no_upload_supplies_nothing_and_raises_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(rtcfg, "JOBS_DIR", str(tmp_path))
    ex = IntakeToolExecutor(state=IntakeExecutionState(session_id="absent"), job_id="j",
                            implemented_engines=["snappy"], search_tool=None)
    assert not hasattr(ex, "_geometry_facts") and not hasattr(ex, "_staged_upload")
