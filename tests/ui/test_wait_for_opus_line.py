# Responsibility: THE LINE THAT THE RUN WAITS FOR OPUS (22 Dec): in view under the step at work, in the run box and in the
#                 Pipeline's own reading of it, there again after a reload (the events are replayed), gone when Opus answers
#                 again and when the run ends; and the Pipeline's head says that the build waits.
# Boundaries: the console's own modules fed through the one event dispatch with the events engines/fea_engineer publishes
#             (on_wait, on_tool). No new panel, no button.
from __future__ import annotations

import re

import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

WAITING = "Opus can't be reached right now. Nothing is lost: the run waits and goes on by itself when Opus answers."
RUN = """(async () => {
  const { Stage } = await import('/static/js/render/stage.js');
  const { dispatch } = await import('/static/js/core/events.js');
  const { readRun } = await import('/static/js/workspace/pipeline/live_run.js');
  const S0 = Date.now() - 600000, iso = (s) => new Date(S0 + s * 1000).toISOString();
  let c = null;
  const ev = (s, e) => { c = dispatch({stage: 'builder', ...e, ts: iso(s)}, Stage, c); };
  const lines = () => [...document.querySelectorAll('.proc .rr-wait')].filter(e => e.offsetParent).map(e => e.textContent);
  const facts = (k) => { const r = readRun(Stage).steps.find(s => s.key === k); return r ? r.facts : null; };
  const live = () => [...document.querySelectorAll('.proc .rr-now')].filter(e => e.offsetParent).map(e => e.textContent).join(' ');
  const planning = [[1, {type: 'stage', stage: 'builder'}], [2, {type: 'narrate', kind: 'plan', text: 'Planning the mesh'}]];
  const built = [
    [3, {type: 'narrate', kind: 'machine', text: 'Starting the mesher'}],
    [3, {type: 'meshing', engine: 'Tetrahedral mesh', budget_s: 0}],
    [5, {type: 'narrate', kind: 'refine', text: 'Meshing the surfaces'}],
    [60, {type: 'meshed', cells: 81100, unit: 'elements'}]];
  const away = [[61, {type: 'narrate', kind: 'wait', text: "__WAITING__"}],
                [180, {type: 'narrate', kind: 'plan', text: 'Still waiting for Opus'}]];
  const fresh = () => { document.querySelectorAll('.proc').forEach(e => e.remove()); Stage.newRun(); Stage.ensureProc(); c = null; };
  const play = (...parts) => parts.flat().forEach(([s, e]) => ev(s, e));
  const out = {};
  Stage.mount();
  fresh(); play(planning, away); out.designing = lines(); out.design_facts = facts('design');
  fresh(); play(planning, built); out.before = lines();
  play(away); out.waiting = lines(); out.pipeline = facts('build'); out.now = live();
  out.steps = [...document.querySelectorAll('[data-row=build] .rr-steps li .rs-t')].map(e => e.textContent);
  fresh(); play(planning, built, away); out.reloaded = lines();
  __END__
  return out;
})()""".replace("__WAITING__", WAITING)


def test_the_wait_is_in_view_while_it_lasts_and_gone_when_opus_answers(live):
    out = live.evaluate(RUN.replace("__END__", """
  ev(200, {type: 'narrate', kind: 'goes_on', text: 'Opus answers again. The run goes on where it was.'}); out.back = lines(); out.after = live();"""),
                        timeout=60)
    assert out["designing"] == [WAITING] and WAITING in out["design_facts"]
    assert out["before"] == []
    assert out["waiting"] == [WAITING] and WAITING in out["pipeline"]
    # its clock is the wait's own (the wait began at 61 s of a run that is 600 s old), and the step's own line is back after it
    assert re.fullmatch(r"Still waiting for Opus \u00b7 (8 min 5\d s|9 min( \d+ s)?)", out["now"]), out["now"]
    assert "Opus" not in out["after"] and out["after"], out["after"]
    assert not any("reached right now" in s for s in out["steps"]), out["steps"]
    assert out["reloaded"] == [WAITING]
    assert out["back"] == []
    assert_clean(live, "a run that waits for Opus")


def test_a_run_that_ends_while_it_waits_keeps_no_waiting_line(live):
    out = live.evaluate(RUN.replace("__END__", "Stage.final({pass: false, cancelled: true, attempts: 1, text: '', "
                                    "createdAt: iso(0), endedAt: iso(300)}); out.ended = lines();"), timeout=60)
    assert out["ended"] == []
