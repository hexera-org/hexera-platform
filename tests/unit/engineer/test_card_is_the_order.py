# Responsibility: Pin the step after Proceed (the pipeline, step 4): what Opus is told at its start, that the card's commands are kept as the user
#   approved them, that whatever a build was given otherwise is a row in the list of misses with its reason, that a stack approved on the card is
#   built without being asked about again, and that before Proceed the plan's facts say the step the build would find.
# Boundaries: pure functions and one session object with no model and no mesher.
# Collaborates with: meshpipeline.engineer.asked_built, meshpipeline.engineer.plan_facts, meshpipeline.engineer.prompts, meshpipeline.engineer.session.
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meshpipeline.engineer import asked_built as ASKED
from meshpipeline.engineer import asked_by as AB
from meshpipeline.engineer import plan_facts as PF
from meshpipeline.engineer import prompts as PR
from meshpipeline.engineer import session as S

OWN, USER, CARD = {"from": "derived", "how": "meets the wall cells"}, {"from": "user", "quote": "15 layers"}, {"from": "card", "change": "c1"}
STACK = {"id": "C2", "op": "layers", "where": ["all"], "count": 15, "growth": 1.25, "first_mm": 0.0149,
         "sources": {"count": USER, "growth": USER, "first_mm": {"from": "derived", "how": "y+ of about 1"}}}
SIZE = {"id": "C1", "op": "size", "where": ["all"], "size_mm": 2.0, "sources": {"size_mm": OWN}}


def _changed(c, **to):
    by = to.pop("by", OWN)
    return {**c, **to, "sources": {**c["sources"], **dict.fromkeys(to, by)}}


def test_a_build_of_the_card_as_it_stands_misses_nothing_of_it():
    assert ASKED.since_proceed([SIZE, STACK], {"controls": [dict(STACK), dict(SIZE)]}, [SIZE, STACK]) == []


@pytest.mark.parametrize("cid", ["C2", "C9"])             # (set again on the same places it has another id)
def test_a_number_of_opuss_own_set_otherwise_after_proceed_is_a_row_with_its_reason(cid):
    got = ASKED.since_proceed([SIZE, STACK], {"controls": [SIZE, {**_changed(STACK, first_mm=0.022), "id": cid}]})
    assert [(r["source"], r["what"], r["asked"], r["built"]) for r in got] == [("plan", "first layer 0.0149 mm", "0.0149 mm", "0.022 mm")]
    assert got[0]["note"] == "set otherwise after Proceed: meets the wall cells"


def test_the_users_own_number_set_otherwise_counts_as_asked_and_what_they_ask_since_is_no_miss():
    assert [r["source"] for r in ASKED.since_proceed([STACK], {"controls": [_changed(STACK, count=10)]})] == ["words"]
    typed = _changed(SIZE, size_mm=1.0, by=CARD)
    assert [r["source"] for r in ASKED.since_proceed([typed], {"controls": [_changed(typed, size_mm=3.0)]})] == ["card"]
    assert ASKED.since_proceed([STACK], {"controls": [_changed(STACK, count=10, by=USER)]}) == []


def test_a_command_left_out_or_added_before_the_first_build_is_told_and_a_mend_of_a_built_mesh_is_not():
    left = ASKED.since_proceed([SIZE, STACK], {"controls": [SIZE]})
    assert [(r["what"], r["built"]) for r in left] == [("the layers on the wall", ASKED.NOT_DONE)]
    growth = {"id": "C5", "op": "growth", "rate": 1.1, "sources": {"rate": OWN}}
    mend = {"id": "C6", "op": "fix_spot", "at": [0, 0, 0]}
    build = {"controls": [SIZE, STACK, growth, mend]}
    assert [r["built"] for r in ASKED.since_proceed([SIZE, STACK], build, [SIZE, STACK, growth, mend])] == ["1.1"]
    assert ASKED.since_proceed([SIZE, STACK], build, [SIZE, STACK]) == []            # (set for a place the first build showed)


def test_a_command_left_out_is_the_users_only_for_a_number_no_other_command_still_asks():
    """A finer zone Opus planned holds the user's general size as its far size: leaving the zone out leaves out nothing they asked for."""
    theirs = {"from": "user", "quote": "elements about 3 mm"}
    base = {"id": "C1", "op": "size", "where": ["all"], "size_mm": 3.0, "sources": {"size_mm": theirs}}
    zone = {"id": "C4", "op": "graded_size", "from": ["E1"], "near_mm": 1.0, "over_mm": 10.0, "far_mm": 3.0,
            "sources": {"near_mm": OWN, "over_mm": OWN, "far_mm": theirs}}

    def left_out(card, build):
        return [r["source"] for r in ASKED.since_proceed(card, {"controls": build}) if r["built"] == ASKED.NOT_DONE]

    assert left_out([base, zone], [base]) == [AB.PLAN]
    assert left_out([base, zone], [{**base, "size_mm": 2.0}]) == [AB.WORDS]                       # (their number stands nowhere now)
    assert left_out([base, zone], [{**base, "where": ["F3"]}]) == [AB.WORDS]                      # (it stands on one face only)
    asked_near = {**zone, "sources": {**zone["sources"], "near_mm": theirs}}
    assert left_out([base, asked_near], [base]) == [AB.WORDS]                                     # (their finer size is gone)
    hole = {"id": "C7", "op": "size", "where": ["F3"], "size_mm": 1.0, "sources": {"size_mm": theirs}}
    other = {**hole, "id": "C8", "where": ["F9"]}
    assert left_out([base, hole, other], [base, other]) == [AB.WORDS]                             # (the same number at another place)
    assert left_out([base, hole], [base, {**other, "where": ["F3", "F9"]}]) == [AB.PLAN]          # (asked there by another command)


def test_what_was_measured_is_said_as_built_where_it_was():
    build = {"controls": [_changed(STACK, first_mm=0.022)],
             "applied": [{"id": "C2", "op": "layers", "missed": [{"field": "first_mm", "built": "0.019 mm"}]}]}
    assert ASKED.since_proceed([STACK], build)[0]["built"] == "0.019 mm"


def _session(controls, job="j1", approved=None):
    s = SimpleNamespace(s={"controls": controls, **({"approved": approved} if approved else {})}, _handing_job=lambda: job)
    s.keep = lambda pressed: S.EngineerSession._keep_the_card(s, pressed)
    s.same = lambda *ops: S.EngineerSession._as_approved(s, *ops)
    return s


def test_the_card_is_kept_from_proceed_to_the_end_of_its_run():
    s = _session([SIZE, STACK])
    s.keep(PR.PROCEED_TOLD + "\nfacts")
    assert s.s["approved"]["commands"] == [SIZE, STACK] and s.same("layers", "size")
    s.s["controls"] = [SIZE, _changed(STACK, first_mm=0.022)]
    assert not s.same("layers", "size") and s.same("size")
    s.keep(PR.PROCEED_TOLD)                                  # (the same run, started again on another machine)
    s.keep("[The product's check after your turn refused the mesh you chose]")
    assert s.s["approved"]["commands"] == [SIZE, STACK]
    s.keep("")                                               # (the user's own words started this one)
    assert s.s["approved"] == {} and not s.same("layers", "size")


def test_the_next_run_has_its_own_card():
    s = _session([SIZE], approved={"job": "j0", "commands": [STACK]})
    s.keep(PR.PROCEED_TOLD)
    assert s.s["approved"] == {"job": "j1", "commands": [SIZE]}


def test_the_rule_is_told_where_the_step_starts():
    text = PR.turn_text("", None, False, None, pressed=PR.PROCEED_TOLD)
    assert "THE CARD IS THE ORDER" in text and "only when a step of the build failed" in text and "the rows you filled in yourself" in text


@pytest.mark.parametrize(("first", "wall", "said"), [(0.0149, 2.0, "a step of 2.95 times"), (0.0149, 1.0, ""), (0.05, 1.5, "grow more slowly")])
def test_the_step_the_build_would_find_is_said_before_proceed(first, wall, said):
    n, g = 15, 1.25
    stack = {"id": "C2", "where": ["all"], "count": n, "growth": g, "first_mm": first, "total_mm": first * (g**n - 1) / (g - 1),
             "last_mm": first * g ** (n - 1), "by": {}}
    text = PF.stacks_said(None, {"wall_mm": wall, "stacks": [stack]}, [], mesher="bodyfit", cfd=True, inside=False, fluid=False, flat=False)[0]
    assert (said in text) if said else "first cell outside" not in text
    assert "what closes it" in text if first / wall < 0.01 else "what closes it" not in text
    other = PF.stacks_said(None, {"wall_mm": wall, "stacks": [stack]}, [], mesher="snappy", cfd=True, inside=False, fluid=False, flat=False)[0]
    assert "first cell outside" not in other


def test_a_silent_change_stands_in_the_list_opus_and_the_user_read():
    """The live propeller (22 Dec): 0.0149 mm on the card, 0.022 set before the first build and built, and nothing was missed."""
    built = {"ok": True, "controls": [SIZE, _changed(STACK, first_mm=0.022)], "applied": [{"id": "C2", "op": "layers", "done": True}]}
    s = SimpleNamespace(s={"builds": {"b1": built}, "said": [], "controls": [], "approved": {"job": "j1", "commands": [SIZE, STACK]}},
                        t={"lines": [], "planned": [], "picks": []})
    got = S.EngineerSession._not_met(s, "b1")
    assert [(r["what"], r["built"], r["was_asked"]) for r in got["rows"]] == [("first layer 0.0149 mm", "0.022 mm", False)] and got["asked_not_met"] == 0
    said = S.EngineerSession._row_said(s, got["rows"][0])
    assert said == "Not as planned: first layer 0.0149 mm; it came out at 0.022 mm - set otherwise after Proceed: meets the wall cells"
    s.s["builds"]["b1"] = {**built, "controls": [SIZE, STACK]}
    assert S.EngineerSession._not_met(s, "b1")["rows"] == []
