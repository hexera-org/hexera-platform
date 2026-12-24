# Responsibility: THE RUN BOX AND THE CHAT NAME THE SAME STEP, AT EVERY EVENT OF A RUN (22 Dec: the page kept "Reviewing the
#   mesh" while the run moved to another machine and through its whole second run, and the chat said it waited): the same log
#   is read by the page (core/events.dispatch into render/stage.js) and by the server (contracts/run_rows.step_of, which is
#   what Opus is told), and after each event both must name one step, or that nothing runs and why.
# Boundaries: the console's own modules in a real browser; the log is made of the publisher's own events, one a second.
# Collaborates with: contracts/run_rows.py, application/maintenance/cleanup.py (the line said when a run moves), events.
from __future__ import annotations

import json

import pytest
from conftest import assert_clean

from meshpipeline import events as E
from meshpipeline.application.maintenance.cleanup import LOST_BUILD_LINE
from meshpipeline.contracts import run_rows as RR

pytestmark = pytest.mark.ui

ENGINE = E.note("engine_select", "Mesh engine: Tetrahedral mesh - for a stress analysis")
MOVED = E.note("", LOST_BUILD_LINE)
#: a run whose engine is set before it starts, one mesh, as far as the review
PINNED = [E.stage("geometry_admission"), E.stage("engine_select"), ENGINE, E.attempt("builder", 1),
          E.note("builder", "Designing the mesh"), E.narrate("builder", "measure", "Measuring the part"),
          E.meshing("builder", "gmsh", 600), E.mesh_stage("builder", "surface", "meshing the surfaces"),
          E.narrate("builder", "refine", "Meshing the surfaces", 40, 90, "faces"), E.meshed("builder", 9000, "elements"),
          E.stage("executor"), E.check("executor", "Every element is valid", ok=True), E.stage("reviewer"),
          E.narrate("reviewer", "check", "Looking at the mesh from every side")]
#: a run Opus picks the engine for, with a repair of the CAD before it
REPAIRED = [E.stage("repair"), E.repair_progress("repair", {"stage": "checking", "text": "Checking your CAD", "problem_total": 2}),
            E.repair_progress("repair", {"stage": "repairing", "text": "Repairing a thin gap", "problem_index": 1, "problem_total": 2}),
            E.stage("engine_select"), E.attempt("builder", 1), E.note("builder", "Designing the mesh"),
            E.narrate("builder", "machine", "Starting a machine for the mesh"), E.meshing("builder", "gmsh", 600)]
#: the part read by the run, or waited for, before the attempt begins (contracts/attempt_start), whenever the engine is named
READING = [E.narrate("geometry_admission", "read", f"Reading your part{step}")
           for step in ("", " · opening the file", " · measuring wall thickness")]
READ_FIRST = {"named at the first build": [E.stage("geometry_admission"), *READING, *PINNED[3:6], ENGINE, *PINNED[6:8]],
              "named as the run starts": [*PINNED[:3], *READING, *PINNED[3:8]]}
REFUSED = [E.check("executor", "Every element is valid", ok=False, detail="3 elements are inside out"), E.attempt("builder", 2),
           E.note("builder", "Designing the mesh"), E.meshing("builder", "gmsh", 600)]
LOGS = {"moved in the review, and again in the next build": [*PINNED, MOVED, *PINNED[:8], MOVED, *PINNED],
        "moved in its second attempt": [*PINNED, *REFUSED, MOVED, *PINNED],
        "moved after a repair, with Opus's own engine": [*REPAIRED, MOVED, *REPAIRED],
        "waiting before any machine had it": [MOVED, *PINNED],
        **{f"the part read first, {who}": log for who, log in READ_FIRST.items()}}

READ = """(async () => {
  const { Stage } = await import('/static/js/render/stage.js');
  const { dispatch } = await import('/static/js/core/events.js');
  Stage.mount();
  let cur = null;
  return __LOG__.map((e) => {
    cur = dispatch(e, Stage, cur);
    const on = Object.values(Stage.rows).filter((r) => r.state === 'active').map((r) => r.key);
    const live = [...document.querySelectorAll('.proc .rr-now')].filter((l) => !l.closest('[hidden]')).map((l) => l.textContent);
    return { on, live, said: Stage.proc.textContent };
  });
})()"""


def _wire(log):
    """The events as the run's log keeps them, one a second."""
    return [{**e.wire(), "ts": f"2026-12-22T22:{i // 60:02d}:{i % 60:02d}+00:00"} for i, e in enumerate(log)]


@pytest.mark.parametrize("name", LOGS)
def test_after_every_event_both_name_one_step(live, name):
    log = _wire(LOGS[name])
    page = live.evaluate(READ.replace("__LOG__", json.dumps(log)), timeout=60)
    for i, got in enumerate(page):
        said = RR.step_of(log[:i + 1])
        where = (name, i, log[i], got["on"], said)
        assert got["on"] == ([said["key"]] if said.get("key") else []), where
        if said.get("waits"):
            # nothing runs: the line said of the move is the box's one live line, with the time since
            assert len(got["live"]) == 1 and got["live"][0].startswith(said["waits"].rstrip(".")), where
    assert_clean(live, "the run box over a run that moved")


def test_the_move_is_said_on_the_step_the_run_begins_again_with(live):
    log = _wire([*PINNED, MOVED, *PINNED])
    page = live.evaluate(READ.replace("__LOG__", json.dumps(log)), timeout=60)
    n = len(PINNED)
    assert "Meshing the surfaces" in page[n - 1]["said"] and LOST_BUILD_LINE not in page[n - 1]["said"]
    # nothing of the lost machine's steps is left in the box, and why it began again stays there
    assert "Meshing the surfaces" not in page[n]["said"]
    assert page[n + 1]["said"].count(LOST_BUILD_LINE) == 1 and page[-1]["said"].count(LOST_BUILD_LINE) == 1
    # a job no machine had begun yet has nothing to begin again
    only = live.evaluate(READ.replace("__LOG__", json.dumps(_wire([MOVED, *PINNED]))), timeout=60)
    assert LOST_BUILD_LINE not in only[1]["said"]


def test_a_run_lost_for_good_ends_in_no_step(live):
    log = _wire([*PINNED, MOVED])
    got = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      const { dispatch } = await import('/static/js/core/events.js');
      Stage.mount();
      let cur = null;
      for (const e of __LOG__) cur = dispatch(e, Stage, cur);
      Stage.final({pass: false, createdAt: '2026-12-22T22:00:00Z', endedAt: '2026-12-22T22:09:00Z'});
      return { title: Stage.proc.querySelector('.proc-title').textContent, live: !!Stage.proc.querySelector('.rr-now'),
               states: Object.values(Stage.rows).map((r) => r.state) };
    })()""".replace("__LOG__", json.dumps(log)), timeout=60)
    assert got["title"] == "Run failed" and not got["live"] and "active" not in got["states"], got


@pytest.mark.parametrize("who", READ_FIRST)
def test_while_the_part_is_read_the_box_says_so_and_no_later_step_runs(live, who):
    """The page named a later step for as long as the run read the part (23 Dec)."""
    log = READ_FIRST[who]
    page = live.evaluate(READ.replace("__LOG__", json.dumps(_wire(log))), timeout=60)
    last = log.index(READING[-1])
    for i in range(last - len(READING) + 1, last + 1):
        assert page[i]["on"] == ["repair"] and log[i].wire()["text"].lower() in page[i]["live"][0].lower(), (who, i, page[i])
    # what was done there stays under its row: it is no step that was skipped
    assert "measuring wall thickness" in page[-1]["said"] and "No CAD check was run" not in page[-1]["said"]
    assert_clean(live, "the run box while the part is read")
