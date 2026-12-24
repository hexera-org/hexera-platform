# Responsibility: THE CHAT AND THE PAGE NAME THE SAME STEP (22 Dec: the page said Reviewing the mesh, the chat that the mesh was
#   delivered): the server's step table is the page's table, and a run's log folds into the step the page shows, since when.
# Boundaries: the page's file is read as text (no node on the lab machines); the events are the publisher's own wire events.
# Collaborates with: contracts/run_rows.py, apps/console/public/static/js/core/run_rows.js.
from __future__ import annotations

import json
import re
from pathlib import Path

from meshpipeline.contracts import run_rows as RR

PAGE = Path(__file__).resolve().parents[3] / "apps" / "console" / "public" / "static" / "js" / "core" / "run_rows.js"


def _log(*events):
    """One event a second, as the run's log keeps them."""
    return [json.dumps({"ts": f"2026-12-22T22:00:{i:02d}+00:00", **e}) for i, e in enumerate(events)]


def _e(stage, typ, **more):
    return {"type": typ, "stage": stage, **more}


CHOOSING = (_e("geometry_admission", "stage"), _e("engine_select", "stage"), _e("builder", "attempt", n=1, of=4))
STARTED = (*CHOOSING[:2], _e("engine_select", "note", text="Mesh engine: Tetrahedral mesh"), CHOOSING[2],
           _e("builder", "note", text="Designing the mesh"))
BUILT = (*STARTED, _e("builder", "meshing", engine="gmsh", budget_s=60), _e("builder", "mesh_stage", key="surface", label=""),
         _e("builder", "meshed", cells=10))
REVIEWED = (*BUILT, _e("executor", "stage"), _e("executor", "check", statement="valid", ok=True), _e("reviewer", "stage"),
            _e("reviewer", "narrate", kind="check", text="Looking at the mesh"))


def test_the_steps_are_the_pages():
    src = PAGE.read_text(encoding="utf-8")
    rows = re.findall(r'\{\s*key:\s*"(\w+)",\s*title:\s*"([^"]+)"', src)
    assert tuple(rows) == RR.ROWS
    table = re.search(r"export const STAGE_ROW = \{(.*?)\};", src, re.S).group(1)
    assert dict(re.findall(r'(\w+):\s*"(\w+)"', table)) == RR.STAGE_ROW
    assert re.search(r'export const DESIGNS_IN = "(\w+)"', src).group(1) == RR.DESIGNS_IN


def test_each_step_and_since_when():
    assert RR.step_of([]) == {}
    assert RR.step_of(_log(*STARTED[:1]))["key"] == "repair"
    # (the engine's step stays open until the engine is named, as Opus picks it while it designs)
    assert RR.step_of(_log(*CHOOSING, _e("builder", "note", text="Designing")))["name"] == "Choosing the engine"
    got = RR.step_of(_log(*STARTED))
    assert (got["name"], got["since"]) == ("Designing the mesh", "2026-12-22T22:00:04+00:00")
    got = RR.step_of(_log(*BUILT))
    assert (got["name"], got["since"]) == ("Creating the mesh", "2026-12-22T22:00:05+00:00")
    got = RR.step_of(_log(*REVIEWED))
    assert (got["name"], got["since"], got["doing"]) == ("Reviewing the mesh", "2026-12-22T22:00:08+00:00",
                                                         "Looking at the mesh")


def test_the_part_being_read_is_a_step_of_its_own():
    """The page named a later step while the run read the part (23 Dec)."""
    line = "Reading your part · measuring wall thickness"
    reading = (_e("geometry_admission", "stage"), _e("geometry_admission", "narrate", kind="read", text=line))
    got = RR.step_of(_log(*reading))
    assert (got["name"], got["doing"]) == ("Reading your part", line)
    begun = (_e("builder", "attempt", n=1), _e("builder", "note", text="Designing the mesh"))
    assert RR.step_of(_log(*reading, *begun))["name"] == "Designing the mesh"
    settled = (_e("engine_select", "stage"), _e("engine_select", "note", text="Mesh engine: Hex core"))
    assert RR.step_of(_log(reading[0], *settled, reading[1]))["doing"] == line
    assert RR.step_of(_log(reading[0], *settled, reading[1], *begun))["name"] == "Designing the mesh"


def test_the_first_step_is_a_check_or_a_repair_only_once_one_speaks():
    """A run that asked for no repair reads the part there; the page's row takes its name by the same rule (render/stage)."""
    start = (_e("geometry_admission", "stage"), _e("engine_select", "note", text="Mesh engine: Hex core"))
    looks = _e("repair", "repair_progress", progress={"stage": "checking", "text": "Checking your CAD"})
    found = _e("repair", "repair_progress", progress={"stage": "checking", "text": "Found 2 problems to fix", "problem_total": 2})
    again = _e("repair", "repair_progress", progress={"stage": "checking", "text": "Checked again: no new problems"})
    for log, name in ((start, "Reading your part"), ((*start, looks), "Checking your CAD"), ((*start, looks, found), "Repairing your CAD"),
                      ((*start, looks, found, again), "Repairing your CAD"),
                      ((*start, _e("repair", "note", text="The repair check found nothing to fix")), "Checking your CAD")):
        assert RR.step_of(_log(*log))["name"] == name, name
    src = PAGE.read_text(encoding="utf-8")
    assert re.search(r'export const CHECKS = "([^"]+)", REPAIRS = "([^"]+)"', src).groups() == (RR.CHECKS, RR.REPAIRS)


def test_a_late_line_of_an_earlier_step_does_not_take_the_run_back():
    late = _log(*REVIEWED, _e("builder", "narrate", kind="step", text="Late words of the build"))
    assert RR.step_of(late)["name"] == "Reviewing the mesh"


def test_a_refused_mesh_starts_the_design_again_and_says_what_it_missed():
    log = _log(*BUILT, _e("executor", "stage"), _e("executor", "check", statement="Every element is valid", ok=False,
                                                    detail="3 elements are inside out"), _e("builder", "attempt", n=2, of=4),
               _e("builder", "note", text="Designing the mesh"))
    got = RR.step_of(log)
    assert got["name"] == "Designing the mesh" and got["sent_back"] == ["3 elements are inside out"]
    assert got["begun_again_at"] == "2026-12-22T22:00:10+00:00"


def test_a_run_moved_to_another_machine_is_in_no_step_until_that_one_speaks():
    moved = (*REVIEWED, _e("", "note", text="The machine running this build was taken back; restarting it."))
    got = RR.step_of(_log(*moved))
    assert not got.get("name") and got["waits"].startswith("The machine")
    got = RR.step_of(_log(*moved, *STARTED))
    assert got["name"] == "Designing the mesh" and not got.get("waits")
    # ... and it keeps why it began again, and when
    assert got["moved"].startswith("The machine") and got["moved_at"] == f"2026-12-22T22:00:{len(REVIEWED):02d}+00:00"
    assert got["up_at"] == f"2026-12-22T22:00:{len(moved):02d}+00:00"


def test_a_job_no_machine_had_begun_only_waits():
    waiting = _e("", "note", text="The platform is updating.")
    got = RR.step_of(_log(waiting))
    assert got["waits"] == "The platform is updating." and not got.get("moved")
    assert not {"waits", "moved"} & set(RR.step_of(_log(waiting, *STARTED)))


def test_a_line_that_is_no_event_is_left_out():
    assert RR.step_of(["not json", None, *_log(*STARTED)])["name"] == "Designing the mesh"
