"""INT-tmp7: an internal step-aside is the run's reason (never the empty case's "polyMesh is incomplete"), and its
sentence never promises another mesher (nothing meshes after Opus)."""
from __future__ import annotations

from meshpipeline.contracts.failure_cause import FailureCause
from meshpipeline.engines.bodyfit import fluid_solid as FS
from meshpipeline.engines.bodyfit import internal as I
from meshpipeline.engines.preflight import read_refusal

WHY = "inlet does not reach outlet: the inside of your part is 2 separate spaces (inlet; outlet)"


def test_the_step_aside_is_written_as_the_runs_refusal_with_its_own_words(tmp_path):
    words = f"{FS.ASIDE_LEAD}{WHY}."
    I.write_aside_record(tmp_path, "two_fluids", words)
    r = read_refusal(tmp_path)
    assert r is not None and r.cause == FailureCause.NOT_BUILT.value
    assert r.builder_text.endswith(words)
    assert r.facts["stepped_aside"] and r.facts["deterministic"] and r.facts["meshers_started"] == 0
    assert r.facts["reason"] == WHY and r.facts["code"] == "two_fluids"


def test_a_stop_on_the_engineers_route_never_promises_another_mesher():
    words = f"{FS.ASIDE_LEAD}{WHY}."
    said = I.plain_stop_words(words)
    assert FS.ASIDE_LEAD not in said and "standard mesher" not in said
    assert said == f"{WHY[:1].upper()}{WHY[1:]}. Nothing was meshed."
    # the step-aside's own sentence closes on its reason: it promises no other mesher
    assert FS.aside_words("too_few_ports").endswith(".") and "mesher" not in FS.aside_words("too_few_ports").lower()
    assert not hasattr(FS, "ASIDE_TAIL") and not hasattr(FS, "PINNED_TAIL")


def test_the_step_aside_record_carries_no_fixed_way_forward(tmp_path) -> None:
    from meshpipeline.engines.preflight import read_refusal
    I.write_aside_record(tmp_path, "two_fluids", "Hex core stepped aside: the inlet does not reach the outlet.")
    ref = read_refusal(tmp_path)
    assert ref is not None and ref.facts["stepped_aside"] is True and "way_forward" not in ref.facts
    I.write_aside_record(tmp_path, "not_cad", "Hex core stepped aside: no CAD.")
    assert "way_forward" not in read_refusal(tmp_path).facts             # type: ignore[union-attr]
