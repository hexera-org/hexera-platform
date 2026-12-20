# Planner capture identity: every real model round of one node execution gets its own op_id
# (the driver run's plan-call index), and a rebuilt BuilderDriverRun regenerates the same
# sequence - so crash-resume replays dedupe while genuine disagreements still quarantine.
# The old spelling gave drive()'s initial call and the repair loop's re-plan the SAME op_id,
# which fail-opened as a CONFLICTING replay quarantine on a healthy tugboat run.
from types import SimpleNamespace

from meshpipeline.agents.builder.driver_run import BuilderDriverRun


def _run():
    return BuilderDriverRun(job_id="j", engine="snappy", mode="initial")


def test_plan_call_index_advances_only_on_real_rounds():
    run = _run()
    assert run.plan_call_index == 1
    run.note_plan_round(None)                      # no model call happened
    assert run.plan_call_index == 1
    run.note_plan_round(_round())
    assert run.plan_call_index == 2
    run.note_plan_round(_round())
    assert run.plan_call_index == 3


def test_reexecuted_node_reproduces_identical_indices():
    seq1 = _replay()
    seq2 = _replay()                               # a rebuilt run = a re-executed node
    assert seq1 == seq2 == [1, 2, 3]


def _replay():
    run = _run()
    out = []
    for _ in range(3):
        out.append(run.plan_call_index)
        run.note_plan_round(_round())
    return out


def _round(marker=""):
    return SimpleNamespace(failure_marker=marker, assistant_text="", input_tokens=1,
                           cached_input_tokens=0, output_tokens=1, tool_calls=[],
                           finish_reason="stop", provider=SimpleNamespace(attempts=1))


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
