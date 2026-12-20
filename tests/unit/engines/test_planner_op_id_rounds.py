# Planner capture identity: one occurrence arriving twice with two payloads is quarantined; a byte-identical replay
# deduplicates.


def test_the_same_occurrence_with_a_revised_payload_is_still_quarantined(capture_authority,
                                                                         monkeypatch):
    # Fail-closed is untouched: ONE occurrence arriving twice with two payloads is
    # nondeterminism or a real replay disagreement, and neither payload may be exported -
    # while a byte-identical replay stays a plain duplicate.
    from tests.capture_authority import CAPTURE_OWNER
    from tests.product_modes import set_modes

    from meshpipeline.capture.logger import TrainingLogger

    set_modes(monkeypatch, collection=True)
    TrainingLogger("j-q").log("planner_run", {"plan": 1}, attempt=1, op_id="planner:1:3:3")
    TrainingLogger("j-q").log("planner_run", {"plan": 1}, attempt=1, op_id="planner:1:3:3")
    (row,) = capture_authority.trusted_operations(owner_id=CAPTURE_OWNER, job_id="j-q")
    assert row["payload"] == {"plan": 1}, "an exact replay deduplicates"

    TrainingLogger("j-q").log("planner_run", {"plan": 2}, attempt=1, op_id="planner:1:3:3")
    assert capture_authority.trusted_operations(owner_id=CAPTURE_OWNER, job_id="j-q") == []
    (conflict,) = capture_authority.conflicted_operations(owner_id=CAPTURE_OWNER, job_id="j-q")
    assert conflict["conflict_evidence"], "the competing digest is kept as evidence"
