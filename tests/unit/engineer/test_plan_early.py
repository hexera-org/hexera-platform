# Responsibility: RUN-22 - the case planned while Opus starts the build is the card's as the run took it, is used only when everything it was planned from is unchanged, and is stopped and made again on any change; the job's take-over of its machine goes on beside the run and is waited for by whatever asks for the machine.
# Boundaries: a route whose child program is replaced (no mesher), a stand-in executor.
# Collaborates with: meshpipeline.engineer.routes.plan_early, meshpipeline.engineer.routes.hexcore, meshpipeline.contracts.mesh_execution.
from __future__ import annotations

import json
import threading
import time

import pytest

from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts.execution_guard import JobGivenUp
from meshpipeline.engineer.routes import hexcore as HX

CARD = [{"id": "C1", "op": "layers", "count": 5}, {"id": "C2", "op": "base_size", "mm": 5.0}]


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """A route over a staged run, and what its child planned: (controls, finished)."""
    base = tmp_path / "base"
    base.mkdir()
    (base / "input.stl").write_text("solid a")
    (tmp_path / "scene").mkdir()
    (tmp_path / "scene" / "scene.json").write_text("{}")
    planned, hold = [], threading.Event()
    hold.set()

    def child(_module, args, *, log, watch, **_kw):
        if args[0] != "plan":
            return 0, 0.0, ""
        row = {"controls": json.loads((watch / "job.json").read_text())["controls"], "done": False}
        planned.append(row)
        while not hold.wait(0.01):                       # (run_watched asks the same question at every look)
            why = ME.abandonment_reason()
            if why:
                raise JobGivenUp("the plan", why)
        row["done"] = True
        (watch / "result.json").write_text(json.dumps({"planned": True, "applied": [], "notes": []}))
        return 0, 0.0, ""
    monkeypatch.setattr(HX, "run_child", child)
    g = HX.HexCore(str(tmp_path / "a.step"), state={})
    g.base = str(base)
    return g, planned, hold, tmp_path


def test_the_cards_case_is_planned_once_and_the_build_uses_it(lab):
    g, planned, _hold, run = lab
    g.plan_early(run, "b1", CARD)
    g.before(run, "b1", CARD)
    g.build(run, "b1", CARD)
    assert [p["controls"] for p in planned] == [CARD]


def test_a_plan_still_going_is_waited_for_and_said(lab):
    from meshpipeline.contracts import mesh_progress
    from meshpipeline.contracts.narration import STAGES
    g, planned, hold, run = lab
    hold.clear()
    g.plan_early(run, "b1", CARD)
    threading.Timer(0.2, hold.set).start()
    said = []
    with mesh_progress.relaying(said.append):
        g.before(run, "b1", CARD)
        assert len(planned) == 1 and planned[0]["done"]
        assert [STAGES[s["key"]] for s in said] == [("plan", "Laying out the cells")]
        g.before(run, "b1", CARD)
        assert len(said) == 1                        # (planned already: nothing goes on)


def test_a_command_opus_changes_is_planned_again_and_the_first_plan_stopped(lab):
    g, planned, hold, run = lab
    hold.clear()
    g.plan_early(run, "b1", CARD)
    while not planned:
        time.sleep(0.01)
    other = [CARD[0], {**CARD[1], "mm": 3.0}]
    threading.Timer(0.3, hold.set).start()
    g.before(run, "b1", other)
    g.build(run, "b1", other)
    assert [p["controls"] for p in planned] == [CARD, other] and [p["done"] for p in planned] == [False, True]


@pytest.mark.parametrize("what", ["the part", "an added file", "the scene"])
def test_a_file_changed_since_is_planned_again(lab, what):
    g, planned, _hold, run = lab
    g.plan_early(run, "b1", CARD)
    g._early._thread.join()
    f = {"the part": run / "base" / "input.stl", "an added file": run / "base" / "far_field_request.json",
         "the scene": run / "scene" / "scene.json"}[what]
    f.write_text("solid b with its opening closed")
    g.before(run, "b1", CARD)
    assert len(planned) == 2


def test_openings_changed_in_place_are_planned_again(lab):
    g, planned, _hold, run = lab
    g.state["intake_patches"] = [{"name": "outlet_1", "type": "outlet"}]
    g.plan_early(run, "b1", CARD)
    g.state["intake_patches"].clear()
    g.before(run, "b1", CARD)
    assert len(planned) == 2


def test_what_an_earlier_build_came_to_is_part_of_the_plan(lab, monkeypatch):
    # a count asked is planned from what the run's builds came to: a plan begun before one ended is not the next one's
    g, planned, _hold, run = lab
    known = {"ratio": 1.2, "scale": 0.9}
    monkeypatch.setattr(HX.CNT, "earlier", lambda *_a, **_kw: dict(known))
    g.plan_early(run, "b2", CARD)
    g.before(run, "b2", CARD)
    assert len(planned) == 1
    known["ratio"] = 1.4
    g.before(run, "b2", CARD)
    assert len(planned) == 2
    assert json.loads((run / "builds" / "b2" / "job.json").read_text())["count_known"]["ratio"] == 1.4


def test_the_runs_own_outputs_and_words_change_nothing(lab):
    g, planned, _hold, run = lab
    g.plan_early(run, "b1", CARD)
    (run / "base" / "request.txt").write_text("make it finer")
    (run / "base" / "x.log").write_text("a log")
    g.before(run, "b1", CARD)
    assert len(planned) == 1


def test_a_stopped_plan_never_leaves_an_older_result_beside_its_job(lab):
    g, planned, hold, run = lab
    g.before(run, "b1", CARD)
    other = [CARD[0], {**CARD[1], "mm": 3.0}]
    hold.clear()
    with ME.abandonment_watch(lambda: "cancelled"), pytest.raises(JobGivenUp):
        g.before(run, "b1", other)
    hold.set()
    g.before(run, "b1", other)
    assert [p["done"] for p in planned] == [True, False, True]


def test_a_job_given_up_ends_its_early_plan(lab):
    g, planned, hold, run = lab
    hold.clear()
    with ME.abandonment_watch(lambda: "cancelled"):
        g.plan_early(run, "b1", CARD)
    g._early._thread.join(5)
    assert not g._early._thread.is_alive() and not planned[0]["done"]


def test_another_mesher_finds_none_of_it_in_its_folder(lab):
    g, planned, hold, run = lab
    hold.clear()
    g.plan_early(run, "b1", CARD)
    while not planned:
        time.sleep(0.01)
    g.drop_early()
    assert not (run / "builds" / "b1").exists() and not planned[0]["done"] and g._early is None


def test_a_rework_plans_nothing_early(lab):
    g, planned, _hold, run = lab
    g.plan_early(run, "b2", [*CARD, {"id": "C3", "op": "rework"}])
    assert not planned and g._early is None


class _Slow:
    """An executor whose take-over takes a moment."""

    def __init__(self):
        self.did = []

    def adopt_session(self, job, session):
        time.sleep(0.2)
        self.did.append("taken")
        return "big"

    def machine_up_now(self):
        self.did.append("asked")
        return "big"

    def ready_machine(self, job):
        self.did.append("asked")
        return "big"


@pytest.mark.parametrize("ask", [lambda: ME.machine_up_now(), lambda: ME.ready_machine("j")])
def test_the_machine_is_asked_for_only_once_it_is_the_jobs(monkeypatch, ask):
    ex = _Slow()
    monkeypatch.setattr(ME, "_executor", ex)
    with ME.taking_over("j", "s"):
        assert ex.did == []                              # (the run goes on meanwhile)
        assert ask() == "big"
    assert ex.did == ["taken", "asked"]


def test_a_run_that_ends_at_once_still_waits_for_its_take_over(monkeypatch):
    ex = _Slow()
    monkeypatch.setattr(ME, "_executor", ex)
    with pytest.raises(ValueError), ME.taking_over("j", "s"):
        raise ValueError
    assert ex.did == ["taken"]
