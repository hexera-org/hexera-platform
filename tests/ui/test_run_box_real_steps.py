# Responsibility: Verify the run box follows a real engineer build in a real browser (Areen's run e20d1a11, 20 Dec):
#                 the steps tick in order as their events come - "Creating the mesh" from the mesher starting to the
#                 review - a step that ran never wears the skipped mark, the mesher's own progress (its stage and its
#                 count) is on the live line, and every time shown comes from ONE clock: the press to the end, on the
#                 server's clock, however far this page's own clock is off.
# Boundaries: the console's own modules, fed through the one event dispatch with the events engines/fea_engineer
#             (_build_box) and engines/mesher_log publish; Date.now is moved by hand.
from __future__ import annotations

import json
from pathlib import Path

import _shots
import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

#: the screenshots, where the clean-out keeps them
SHOTS = Path.home() / "cleanout" / "shots" / "runbox"
#: Areen's run: 58 min 38 s from the press to the end; the page read it 7 h 31 min off the server's clock
RUN_S = 58 * 60 + 38
SKEW_MS = (7 * 60 + 31) * 60 * 1000

RUN = """(async () => {
  const { Stage } = await import('/static/js/render/stage.js');
  const { dispatch } = await import('/static/js/core/events.js');
  const realNow = Date.now;
  window.__realNow = realNow;
  let now = realNow.call(Date);
  Date.now = () => now;
  const iso = (ms) => new Date(ms).toISOString();
  const B0 = now, SKEW = __SKEW__, S0 = B0 + SKEW;      // the press, by the server's clock
  const sync = __SYNC__;
  const at = (s) => { now = B0 + s * 1000; };            // this page's clock, s seconds after the press
  const poll = () => Stage.clock(iso(S0), null, sync ? S0 + (now - B0) : undefined);
  let c = null;
  // (an event reaches the page when it happens: this page's clock moves on with it)
  const ev = (s, e) => { if (B0 + s * 1000 > now) at(s); c = dispatch({...e, ts: iso(S0 + s * 1000)}, Stage, c); };
  const tick = () => new Promise(r => setTimeout(r, 1200));
  const row = (k) => document.querySelector(`#tl .tl-node[data-row=${k}]`);
  const read = () => ({
    clock: document.getElementById('proc-clock').textContent,
    title: document.querySelector('.proc-title').textContent,
    rows: Object.fromEntries(['repair', 'engine', 'design', 'build', 'review'].map(k => [k, {
      dot: row(k).querySelector('.tl-dot').className.replace('tl-dot', '').trim(),
      dur: (row(k).querySelector('.dur') || {}).textContent || ''}])),
    now: ([...document.querySelectorAll('.proc .rr-live, .proc .rs-live')]
      .find(e => !e.hidden && e.querySelector('.rr-now')) || {querySelector: () => ({textContent: ''})})
      .querySelector('.rr-now').textContent,
    steps: [...document.querySelectorAll('[data-row=build] .rr-steps li')].map(li =>
      [(li.querySelector('.rs-t') || li).textContent, li.className]),
  });
  const out = {};
  try {
    Stage.mount(); Stage.newRun(); Stage.ensureProc();
    at(1); poll();
    ev(1, {type: 'stage', stage: 'engine_select'});
    ev(2, {type: 'note', stage: 'engine_select', text: 'Mesh engine: Tetrahedral mesh', tone: 'info'});
    ev(3, {type: 'stage', stage: 'builder'});
    ev(3, {type: 'narrate', stage: 'builder', kind: 'plan', text: 'Reading your part'});
    ev(6, {type: 'narrate', stage: 'builder', kind: 'plan', text: 'Building mesh 1'});
    at(7); poll(); await tick();
    out.designing = read();
    // engines/fea_engineer._build_box: the machine, then the mesher starting - "Creating the mesh" opens here
    ev(8, {type: 'narrate', stage: 'builder', kind: 'machine', text: 'Meshing on the standard machine'});
    ev(8, {type: 'meshing', stage: 'builder', engine: 'Tetrahedral mesh', budget_s: 0});
    // engines/mesher_log, through contracts/mesh_progress: the mesher's own stages and its count
    ev(10, {type: 'narrate', stage: 'builder', kind: 'refine', text: 'Meshing the edges'});
    ev(60, {type: 'narrate', stage: 'builder', kind: 'refine', text: 'Meshing the surfaces'});
    ev(300, {type: 'narrate', stage: 'builder', kind: 'fill', text: 'Filling the volume'});
    ev(1500, {type: 'narrate', stage: 'builder', kind: 'fill', text: 'Filling the volume', n: 412000, unit: 'elements'});
    at(1543); poll(); await tick();
    out.building = read();
    ev(3300, {type: 'narrate', stage: 'builder', kind: 'check', text: 'Improving the elements', n: 844947, unit: 'elements'});
    ev(3400, {type: 'meshed', stage: 'builder', cells: 844947, unit: 'elements'});
    ev(3405, {type: 'narrate', stage: 'builder', kind: 'plan', text: 'Measuring the mesh'});
    ev(3450, {type: 'stage', stage: 'reviewer'});
    ev(3460, {type: 'narrate', stage: 'reviewer', kind: 'check', text: 'Checking the elements'});
    ev(3515, {type: 'verdict', stage: 'reviewer', verdict: 'PASS'});
    // read back the next morning: the end is the job's, never this page's "now"
    at(RUN_S + 7 * 3600);
    Stage.final({pass: true, attempts: 1, text: '', createdAt: iso(S0), endedAt: __ENDED__});
    await tick();
    out.ended = read();
    return out;
  } finally { Date.now = realNow; }
})()"""


def _run(live, *, skew_ms: int, sync: bool, ended: bool = True) -> dict:
    script = (RUN.replace("__SKEW__", str(skew_ms)).replace("__SYNC__", json.dumps(sync))
              .replace("RUN_S", str(RUN_S))
              .replace("__ENDED__", f"iso(S0 + {RUN_S} * 1000)" if ended else "''"))
    return live.evaluate(script, timeout=90)


def _check(out: dict) -> None:
    d, b, e = out["designing"], out["building"], out["ended"]
    # Opus's planning is the design; nothing is building yet
    assert d["rows"]["design"]["dot"] == "active" and d["rows"]["build"]["dot"] == "", d
    # THE STEPS TICK IN ORDER: from the mesher starting, "Creating the mesh" runs and the design is done in its 5 s
    assert b["rows"]["design"]["dot"] not in ("active", "skip") and b["rows"]["design"]["dur"] == "5 s", b
    assert b["rows"]["build"]["dot"] == "active", b
    # ONE CLOCK: the run's 25 min 43 s at the top, the build's 25 min 35 s (from its start at 8 s) below it
    assert b["clock"] == "25 min 43 s", b
    assert b["rows"]["build"]["dur"] == "25 min 35 s", b
    # THE MESHER'S OWN PROGRESS on the live line: its stage and its count
    assert b["now"].startswith("Filling the volume · 412k elements so far · "), b
    assert [s[0] for s in b["steps"]] == ["Getting the machine ready", "Meshing the surface", "Filling the volume"], b
    assert [s[1] for s in b["steps"]] == ["done", "done", "now"], b
    # THE END: the run's own 58 min 38 s, never the hours this page was off or read it later
    assert e["clock"] == "58 min 38 s", e
    assert e["title"].startswith("Mesh ready"), e
    # no step that ran wears the skipped mark; "Creating the mesh" is ticked
    for k in ("engine", "design", "build", "review"):
        assert e["rows"][k]["dot"] not in ("skip", "active", ""), (k, e)
    assert all(s[1] == "done" for s in e["steps"]), e


def test_a_run_reads_one_clock_when_this_pages_clock_is_hours_behind(live):
    out = _run(live, skew_ms=SKEW_MS, sync=True)
    _check(out)
    _shots.SHOTS = SHOTS
    live.evaluate("document.querySelector('.proc').classList.add('proc-open')")
    _shots.screenshot(live, "runbox_ended.png", ".proc")
    assert_clean(live, "a run read hours off the server's clock")


def test_the_clock_holds_without_the_servers_date_and_with_no_end_time(live):
    # no Date header (sync false): the server's times teach the offset; no ended_at: the last event's time ends it
    out = _run(live, skew_ms=SKEW_MS, sync=False, ended=False)
    d, b, e = out["designing"], out["building"], out["ended"]
    assert b["clock"] == "25 min 43 s" and b["rows"]["build"]["dur"] == "25 min 35 s", b
    # (ended by its last event, the verdict at 58 min 35 s)
    assert e["clock"] == "58 min 35 s", e
    assert e["rows"]["build"]["dot"] not in ("skip", "active", ""), e
    assert d["rows"]["design"]["dot"] == "active"


def test_a_page_clock_ahead_of_the_server_reads_the_same(live):
    out = _run(live, skew_ms=-SKEW_MS, sync=True)
    _check(out)


def test_screenshot_mid_run(live):
    script = RUN.replace("__SKEW__", "0").replace("__SYNC__", "true").replace("RUN_S", str(RUN_S)) \
        .replace("__ENDED__", "''").replace("out.building = read();", "out.building = read(); return out;") \
        .replace("} finally { Date.now = realNow; }", "} finally {}")
    # (this page's clock stays where the run left it for the picture, then goes back)
    try:
        out = live.evaluate(script, timeout=90)
        assert out["building"]["rows"]["build"]["dot"] == "active"
        _shots.SHOTS = SHOTS
        _shots.screenshot(live, "runbox_building.png", ".proc")
    finally:
        live.evaluate("Date.now = window.__realNow || Date.now")
