# Responsibility: A MESH IS THE USER'S WHEN ITS RUN HANDED IT OVER: the record's "delivered" follows the job's row for every
#   status it can have, a run that gave nothing gives the user back what they had, and two choices of one run are told apart.
# Boundaries: pure records (engineer/handover); the session's use of it is test_chat_true_state.py.
# Collaborates with: engineer/handover.py, application/build_ledger_record.STATUS_WORDS, application/build_mesh.WITH_MESH.
from __future__ import annotations

import copy

import pytest

from meshpipeline.application.build_ledger_record import STATUS_WORDS
from meshpipeline.application.build_mesh import WITH_MESH
from meshpipeline.engineer import handover as HO


def _second_run():
    """b1 was handed over by an earlier run; this one chose b2, its check refused it, and it chose b3."""
    s = {"delivered": "b1", "turns": [{"job": "j1", "delivered": "b1"}],
         "builds": {"b1": {"elements": 10}, "b2": {"elements": 20}, "b3": {"elements": 30}}}
    for b in ("b2", "b3"):
        HO.chose(s, b, "j2")
        s["delivered"] = b
        s["turns"].append({"job": "j2", "delivered": b})
    return s


def test_until_the_run_ends_the_user_has_the_mesh_before_it():
    s = _second_run()
    assert HO.pending(s) == {"job": "j2", "build": "b3", "before": "b1"}
    assert HO.had(s) == "b1" and HO.given(s) == ["b1"]


@pytest.mark.parametrize("status", sorted(STATUS_WORDS))
def test_the_record_follows_the_jobs_row(status):
    s = _second_run()
    found = HO.settle(s, status)
    if status in WITH_MESH:
        assert found == HO.HANDED_OVER and s["delivered"] == "b3" and HO.given(s) == ["b1", "b3"]
        assert not HO.pending(s)
    elif status == HO.GOING:
        assert found == HO.WAITING and s["delivered"] == "b1" and HO.pending(s)["build"] == "b3"
        assert HO.settle(s, "passed") == HO.HANDED_OVER and HO.given(s) == ["b1", "b3"]       # its end is still read
    else:
        assert found == HO.NOT_HANDED_OVER and s["delivered"] == "b1" and HO.given(s) == ["b1"]
        assert s["builds"]["b3"]["not_handed_over"] == status and not HO.pending(s)
    assert HO.settle(copy.deepcopy(s), status) in ("", HO.WAITING)


def test_of_two_choices_the_one_handed_over_is_the_one_with_its_count():
    s = _second_run()
    HO.settle(s, "notes", cells=20)
    assert s["delivered"] == "b2" and HO.given(s) == ["b1", "b2"]


def test_a_row_that_cannot_be_read_changes_nothing():
    s = _second_run()
    was = copy.deepcopy(s)
    assert HO.settle(s, "") == HO.UNKNOWN and s == was and HO.had(s) == "b1"


def test_a_record_with_no_run_open_is_left_as_it_is():
    s = {"delivered": "b1", "turns": [{"delivered": "b1"}], "builds": {"b1": {}}}
    assert HO.settle(s, "stopped") == "" and HO.had(s) == "b1" and HO.given(s) == ["b1"]
