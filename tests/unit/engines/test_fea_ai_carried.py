"""AI-fea-10: a change on a delivered mesh keeps the AI's zone choices that mesh was built with."""

from meshpipeline.engines import fea_ai as FA


def _used(zones, features=None, **extra):
    d = {"analysis": "static", "matters": "", "zones": zones, "features": features or {}, "joints": [], "words": [],
         **extra}
    return FA.section(d, [], status="used", key="k")


def test_previous_refines_kept_when_the_change_run_answers_for_the_mark_alone():
    # dev 10 Dec: the base run refined both holes; the change run's answer named no zone, the holes went 1.12 -> 1.87 mm
    prev = _used({"H3": {"priority": "refine", "reason": "hole"}, "H4": {"priority": "refine", "reason": "hole"}})
    now = _used({}, notes_remark="refined the marked face")
    got = FA.carried(now, prev, zone_ids={"H3", "H4", "F9"})
    assert got["decision"]["zones"]["H3"]["priority"] == "refine"
    assert got["decision"]["zones"]["H4"]["priority"] == "refine"
    assert got["carried"] == ["H3", "H4"]
    assert got["decision"]["notes_remark"] == "refined the marked face"   # this run's own words stay


def test_previous_choice_wins_over_this_runs_for_the_same_zone_and_new_zones_are_added():
    prev = _used({"H3": {"priority": "refine", "reason": "hole"}})
    now = _used({"H3": {"priority": "standard", "reason": ""}, "F9": {"priority": "refine", "reason": "mark"}})
    got = FA.carried(now, prev, zone_ids={"H3", "F9"})
    assert got["decision"]["zones"]["H3"]["priority"] == "refine"
    assert got["decision"]["zones"]["F9"]["priority"] == "refine"


def test_no_answer_now_takes_the_previous_one_and_unknown_zones_are_dropped():
    prev = _used({"H3": {"priority": "refine", "reason": ""}, "Z99": {"priority": "refine", "reason": ""}},
                 notes_remark="old words")
    now = FA.section(None, [], status="failed", note="no model")
    got = FA.carried(now, prev, zone_ids={"H3"})
    assert got["status"] == "used" and got["source"] == "previous run"
    assert set(got["decision"]["zones"]) == {"H3"}
    assert "notes_remark" not in got["decision"]


def test_nothing_to_carry_leaves_the_answer_as_it_was():
    now = _used({"F9": {"priority": "refine", "reason": ""}})
    assert FA.carried(now, None) == now
    assert FA.carried(now, FA.section(None, [], status="off")) == now
    assert FA.carried(now, {"status": "used", "decision": "not a dict"}) == now
