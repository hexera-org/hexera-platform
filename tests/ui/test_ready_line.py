# Responsibility: THE LINE THAT A MESH IS READY WHILE THE RUN IMPROVES IT (22 Dec): one line on "Creating the mesh", in the
#                 run box and in the Pipeline's own reading of it, kept while the next build runs, said again as the reason
#                 changes, there again after a reload (the events are replayed), and gone once the run has ended.
# Boundaries: the console's own modules fed through the one event dispatch with the events engines/fea_engineer publishes
#             (_build_box, on_ready). No new panel, no button.
from __future__ import annotations

import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

RUN = """(async () => {
  const { Stage } = await import('/static/js/render/stage.js');
  const { dispatch } = await import('/static/js/core/events.js');
  const { readRun } = await import('/static/js/workspace/pipeline/live_run.js');
  const S0 = Date.now() - 600000, iso = (s) => new Date(S0 + s * 1000).toISOString();
  let c = null;
  const ev = (s, e) => { c = dispatch({stage: 'builder', ...e, ts: iso(s)}, Stage, c); };
  const lines = () => [...document.querySelectorAll('.proc .rr-ready')].map(e => e.textContent);
  const facts = () => { const r = readRun(Stage).steps.find(s => s.key === 'build'); return r ? r.facts : null; };
  const first = [
    [1, {type: 'stage', stage: 'builder'}],
    [2, {type: 'narrate', kind: 'machine', text: 'Meshing on the standard machine'}],
    [2, {type: 'meshing', engine: 'Tetrahedral mesh', budget_s: 0}],
    [5, {type: 'narrate', kind: 'refine', text: 'Meshing the surfaces'}],
    [60, {type: 'meshed', cells: 81100, unit: 'elements'}],
    [61, {type: 'narrate', kind: 'ready', text: 'A mesh is ready to use. Opus is checking it'}],
    [80, {type: 'narrate', kind: 'plan', text: 'Building mesh 1 again: the holes are too coarse'}],
    [81, {type: 'narrate', kind: 'ready', text: 'A mesh is ready to use. Opus is improving it: the holes are too coarse'}],
    [82, {type: 'narrate', kind: 'machine', text: 'Meshing on the standard machine'}],
    [82, {type: 'meshing', engine: 'Tetrahedral mesh', budget_s: 0}],
    [85, {type: 'narrate', kind: 'refine', text: 'Meshing the surfaces'}]];
  const out = {};
  document.querySelectorAll(".proc").forEach(e => e.remove());
  Stage.mount(); Stage.newRun(); Stage.ensureProc();
  first.slice(0, 5).forEach(([s, e]) => ev(s, e)); out.before = lines();
  ev(...first[5]); out.checking = lines();
  first.slice(6).forEach(([s, e]) => ev(s, e)); out.improving = lines(); out.pipeline = facts();
  out.steps = [...document.querySelectorAll('[data-row=build] .rr-steps li .rs-t')].map(e => e.textContent);
  // the page loaded again mid-run: the same events, replayed
  document.querySelectorAll(".proc").forEach(e => e.remove());
  Stage.newRun(); Stage.ensureProc(); c = null;
  first.forEach(([s, e]) => ev(s, e)); out.reloaded = lines();
  __END__
  return out;
})()"""


def test_the_ready_line_shows_while_the_run_goes_on_and_goes_with_it(live):
    out = live.evaluate(RUN.replace("__END__", """
  ev(90, {type: 'narrate', kind: 'ready', text: 'You took the mesh that was ready. Opus is finishing it'}); out.taken = lines();
  ev(95, {type: 'stage', stage: 'reviewer'}); ev(99, {type: 'verdict', stage: 'reviewer', verdict: 'PASS'});
  Stage.final({pass: true, attempts: 1, text: '', createdAt: iso(0), endedAt: iso(100)}); out.ended = lines();"""), timeout=60)
    assert out["before"] == []
    assert out["checking"] == ["A mesh is ready to use. Opus is checking it"]
    want = "A mesh is ready to use. Opus is improving it: the holes are too coarse"
    assert out["improving"] == [want] and want in out["pipeline"]
    # it is a line, never a step of the build
    assert not any("ready to use" in s for s in out["steps"]), out["steps"]
    assert out["reloaded"] == [want]
    assert out["taken"] == ["You took the mesh that was ready. Opus is finishing it"]
    assert out["ended"] == []
    assert_clean(live, "a run with a ready mesh")


def test_a_failed_run_and_a_stopped_one_keep_no_ready_line(live):
    for end in ("{pass: false, attempts: 1, text: ''", "{pass: false, cancelled: true, attempts: 1, text: ''"):
        out = live.evaluate(RUN.replace("__END__", "Stage.final(" + end + ", createdAt: iso(0), endedAt: iso(100)}); "
                                        "out.ended = lines();"), timeout=60)
        assert out["ended"] == [], end
