# Responsibility: Verify "Use this mesh" (the run box and a study's row): nothing before a mesh is ready; then one button beside
#   the line; with more than one ready a list, the run's own best first, each with its name, count, worst value and misses; a
#   press sends the build to the run's one route, says so in the box and nothing in the chat; a press that got lost can be made
#   again; it is gone when Opus chose, the run is sent back, moves or ends, and on a run read back after its end; and when the
#   mesh they chose fails the last check, the box and a study's row say what goes out, or go on with the run.
# Boundaries: the page's own wiring on a real load (?job=) and the study card on its package's stand-in; the API's answers are
#   stood in for (their shapes: tests/unit/application/test_take_mesh.py).
# Collaborates with: js/render/use_mesh.js, js/render/stage.js, js/workspace/studies/swarm.js, js/shell/cancel.js.
from __future__ import annotations

import json
import re

import pytest
from conftest import assert_clean
from test_run_in_chat import _history, _job, _stub
from test_ws_studies_flow import setup

pytestmark = pytest.mark.ui

JOB, SID = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
CHECKING, IMPROVING = "A mesh is ready to use. Opus is checking it", "A mesh is ready to use. Opus is improving it"
CHOSEN = "Finishing the mesh you chose"
OTHER = "The mesh you chose failed the last check, so another one of this run goes out: a corner folds over itself"
GOES_ON = "The mesh you chose failed the last check, so the run goes on: a corner folds over itself"

# The route of a run's ready meshes: what is ready (`meshes`), every call, and answers lost on their way (`lost`).
ROUTE = r"""(() => {
  const R = window.__RM = {meshes: [], taken: __TAKEN__, calls: [], lost: 0};
  const real = window.fetch.bind(window);
  window.fetch = (u, o) => {
    const m = String(u).match(/\/api\/v1\/parts\/([^/]+)\/builds\/([^/]+)\/ready$/);
    if (!m) return real(u, o);
    const post = !!o && o.method === 'POST';
    R.calls.push([post ? 'POST' : 'GET', m[1], m[2], post ? JSON.parse(o.body).build : null]);
    if (R.lost > 0) { R.lost--; return Promise.reject(new TypeError('lost')); }
    if (post) R.taken = true;
    return Promise.resolve(new Response(JSON.stringify(R.taken ? {meshes: [], over: true, build: 'b1', says: '__CHOSEN__'}
      : R.chose ? {meshes: [], over: true, says: R.chose} : {meshes: R.meshes, over: false}), {status: 200, headers: {'Content-Type': 'application/json'}}));
  };
})();""".replace("__CHOSEN__", CHOSEN)

ONE = [{"build": "b1", "name": "First mesh", "best": True, "count": "81,100 elements", "worst": "worst shape 0.23", "misses": [], "meets_all": True}]
THREE = [
    {"build": "b3", "name": "Change 1", "best": True, "count": "1,204,500 elements", "worst": "worst shape 0.31", "misses": [], "meets_all": True},
    {"build": "b2", "name": "Fix 1", "best": False, "count": "402,000 elements", "worst": "worst shape 0.08", "meets_all": False,
     "misses": ["holes in the flange (measured 3.1 mm, asked for about 2 mm)", "three cells across the web (measured 2)",
                "elements past the shape limit", "gap under 0.1 mm (measured 0.2 mm)"]},
    {**ONE[0], "best": False, "misses": [], "meets_all": False}]

# The page's helpers: events as the run's log has them, and what the box shows.
DRIVE = """(async () => {
  const { Stage } = await import('/static/js/render/stage.js');
  const { dispatch } = await import('/static/js/core/events.js');
  const T0 = Date.now() - 600000; let c = null;
  const shown = (e) => !!e && e.getClientRects().length > 0;
  window.D = {
    Stage, ev: (s, e) => { c = dispatch({stage: 'builder', ...e, ts: new Date(T0 + s * 1000).toISOString()}, Stage, c); },
    ready: (s, text) => D.ev(s, {type: 'narrate', kind: 'ready', text}),
    line: () => { const p = document.querySelector('.proc .rr-ready'); return shown(p) ? p.textContent : null; },
    q: (s) => { const e = document.querySelector(s); return shown(e) ? e : null; },
    use: () => D.q('.um-use'), more: () => D.q('.um-more'),
    items: () => [...document.querySelectorAll('.um-menu:popover-open .um-i')].map(b => [...b.querySelectorAll('span')].map(s => s.innerText.replace(/\\s+/g, ' ').trim())),
    until: async (f) => { for (let i = 0; i < 150 && !f(); i++) await new Promise(r => setTimeout(r, 30)); return !!f(); },
    build: (s) => { D.ev(s, {type: 'narrate', kind: 'machine', text: 'Meshing on the standard machine'});
      D.ev(s, {type: 'meshing', engine: 'Tetrahedral mesh', budget_s: 0}); D.ev(s + 3, {type: 'narrate', kind: 'refine', text: 'Meshing the surfaces'}); },
    chat: () => document.querySelectorAll('#cc .im').length };
  D.ev(1, {type: 'stage', stage: 'builder'}); D.build(2);
  return true; })()"""


def opened(page, base_url, *, taken=False, status="running", width=1440, height=900) -> None:
    """The page on a run of the part, its box drawn and its first build under way."""
    said = [{"role": "user", "content": "static stress"}, {"role": "assistant", "content": "Here is the plan."}]
    page._send("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
    page._send("Page.addScriptToEvaluateOnNewDocument", {"source": _stub(
        {"jobs": {JOB: _job(JOB, SID, status)}, "history": {SID: _history(SID, said)}, "replies": [], "presses": []})
        + ROUTE.replace("__TAKEN__", json.dumps(taken))})
    page.open(f"{base_url}/ui?job={JOB}", ready="!!document.querySelector('#cc .proc')")


def drive(page, js: str):
    return page.evaluate("(async () => { const R = window.__RM, out = {}; " + js + "; return out; })()", timeout=60)


def test_nothing_before_a_mesh_is_ready_then_one_button_that_takes_it(page, base_url):
    opened(page, base_url)
    page.evaluate(DRIVE)
    out = drive(page, """
      out.before = [D.line(), !!D.use(), document.querySelectorAll('.um').length, R.calls.length];
      R.meshes = __ONE__; D.ready(60, '__CHECKING__'); out.shown = await D.until(D.use); out.line = D.line(); out.more = !!D.more();
      out.title = D.use().title; D.ready(80, '__IMPROVING__: finer holes'); D.build(82); out.improving = [D.line(), !!D.use()];
      const n = D.chat(), focus = D.use(); focus.focus(); focus.click();
      out.once = focus.disabled; focus.click();
      out.said = await D.until(() => D.line() === '__CHOSEN__'); out.after = [!!D.use(), D.chat() - n, !!document.querySelector('.v-modal')];
      D.ready(90, '__IMPROVING__: on its way as they pressed'); out.late = D.line();
      D.ev(95, {type: 'stage', stage: 'reviewer'}); out.review = D.line();
      out.posts = R.calls.filter(c => c[0] === 'POST'); out.gets = R.calls.filter(c => c[0] === 'GET')"""
                .replace("__ONE__", json.dumps(ONE)).replace("__CHECKING__", CHECKING).replace("__IMPROVING__", IMPROVING)
                .replace("__CHOSEN__", CHOSEN))
    assert out["before"] == [None, False, 0, 0], out
    assert out["shown"] and out["line"] == CHECKING and out["more"] is False, out
    assert out["title"] == "First mesh: 81,100 elements · worst shape 0.23", out
    assert out["improving"] == [f"{IMPROVING}: finer holes", True], out
    # one press, one call to the run the box shows, no word in the chat and no question back
    assert out["once"] and out["said"] and out["posts"] == [["POST", SID, JOB, ""]] and out["after"] == [False, 0, False], out
    assert all(c[1:3] == [SID, JOB] for c in out["gets"]) and out["late"] == out["review"] == CHOSEN, out


# what the build row shows of a build at work: its caption with the clock, its bar, its running step, the row's own time, and the
# same as the Pipeline reads it
AT_WORK = """const { readRun } = await import('/static/js/workspace/pipeline/live_run.js');
  const row = document.querySelector('[data-row=build]'), seen = (s) => [...row.querySelectorAll(s)].filter(e => e.getClientRects().length).length;
  const work = () => { D.Stage.drawLive(); const p = readRun(D.Stage).steps.find(s => s.key === 'build');
    return [seen('.rr-now'), seen('.rr-bar'), seen('.rr-steps li.now'), p.doing !== '' || p.moving || p.pct !== null || p.steps.some(s => s.state === 'active')]; };
  const steps = () => [...row.querySelectorAll('.rr-steps li')].map(e => [e.querySelector('.rs-t').textContent, e.className, /[0-9]/.test(e.querySelector('.rs-d')?.textContent || '') ? 'time' : (e.querySelector('.rs-d')?.textContent || '')]);
  const time = () => row.querySelector('.dur').textContent, wait = (ms) => new Promise(r => setTimeout(r, ms));
  D.Stage.t0 = Date.now() - 600000;    // (the run began when its events say)
  R.meshes = __ONE__; D.ev(40, {type: 'meshed', cells: 81100, unit: 'elements'}); D.ready(60, '__CHECKING__'); await D.until(D.use);
""".replace("__ONE__", json.dumps(ONE)).replace("__CHECKING__", CHECKING)


@pytest.mark.parametrize("chose", ["", "Opus chose the mesh it hands over"])
def test_from_the_press_on_nothing_of_the_old_build_is_said_to_run(page, base_url, chose):
    """Whether the user took a mesh or Opus chose one: the last build's bar, caption and clock are gone at once and stay gone, and the review has its own."""
    opened(page, base_url)
    page.evaluate(DRIVE)
    out = drive(page, AT_WORK + """
      D.build(100); D.ev(130, {type: 'narrate', kind: 'fill', text: 'Filling the volume', n: 200000, of: 900000, unit: 'elements'}); out.before = work();
      if ('__CHOSE__') { R.chose = '__CHOSE__'; D.ready(140, R.chose); } else D.use().click();
      out.said = await D.until(() => D.line() === ('__CHOSE__' || '__CHOSEN__') && !D.use()); await wait(600); out.after = work(); out.steps = steps(); const t = time();
      // what was on its way from the stopped build, and what Opus does until it looks at the mesh
      D.ev(150, {type: 'narrate', kind: 'fill', text: 'Still filling the volume'}); D.ev(151, {type: 'narrate', kind: 'layer', text: 'Growing the layers'});
      D.ev(152, {type: 'meshed', cells: null, unit: 'elements'}); D.ev(153, {type: 'narrate', kind: 'plan', text: 'Weighing the meshes'});
      await wait(1300); out.late = work(); out.still = [time() === t, D.line(), JSON.stringify(steps()) === JSON.stringify(out.steps)];
      D.ev(160, {type: 'stage', stage: 'reviewer'}); D.Stage.drawLive(); out.review = document.querySelector('[data-row=review] .rr-now')?.textContent || ''; out.build = work()"""
                .replace("__CHOSE__", chose).replace("__CHOSEN__", CHOSEN))
    assert out["before"][:2] == [1, 1] and out["before"][3] is True, out
    assert out["said"] and out["after"] == out["late"] == out["build"] == [0, 0, 0, False], out
    assert out["still"] == [True, chose or CHOSEN, True], out
    assert "reviewing the mesh" in out["review"].lower(), out


@pytest.mark.parametrize(("then", "last"), [("null", ["Filling the volume", "skip", "stopped"]), ("90000", ["Filling the volume", "done", "time"])])
def test_the_step_a_build_was_stopped_in_is_said_as_stopped_and_one_that_had_ended_as_done(page, base_url, then, last):
    opened(page, base_url)
    page.evaluate(DRIVE)
    out = drive(page, AT_WORK + """
      D.build(100); D.ev(130, {type: 'narrate', kind: 'fill', text: 'Filling the volume'}); out.runs = steps().at(-1)[1]; D.use().click(); await D.until(() => !D.use());
      D.ev(152, {type: 'meshed', cells: """ + then + """, unit: 'elements'}); out.steps = steps(); out.work = work()""")
    assert out["runs"] == "now" and out["steps"][-1] == last and out["steps"][-2][1] == "done" and out["work"] == [0, 0, 0, False], out


# a mesh is pressed on while the next build is in a step of its own; `caption`: what the box says is done now
PRESSED = AT_WORK + """
  const caption = () => { D.Stage.drawLive(); return [...row.querySelectorAll('.rr-now')].filter(e => e.getClientRects().length).map(e => e.textContent).join('|'); };
  const gets = () => R.calls.filter(c => c[0] === 'GET').length, runs = async () => { const t = time(); await wait(1300); return time() !== t; };
  D.build(100); D.ev(130, {type: 'narrate', kind: 'fill', text: 'Filling the volume', n: 200000, of: 900000, unit: 'elements'});
  D.use().click(); out.said = await D.until(() => D.line() === '__CHOSEN__' && !D.use()); D.ev(152, {type: 'meshed', cells: null, unit: 'elements'});
  await wait(1300); out.pressed = [steps().at(-1), work()]; const n = gets();    // (its clock stands from the next second on)
""".replace("__CHOSEN__", CHOSEN)


def test_a_line_that_was_on_its_way_as_they_pressed_changes_nothing(page, base_url):
    opened(page, base_url)
    page.evaluate(DRIVE)
    out = drive(page, PRESSED + """D.ready(155, '__IMPROVING__: finer holes'); out.asked = await D.until(() => gets() > n); await wait(300);
      out.late = [D.line(), !!D.use(), steps().at(-1), work()]; out.runs = await runs()""".replace("__IMPROVING__", IMPROVING))
    assert out["said"] and out["pressed"] == [["Filling the volume", "skip", "stopped"], [0, 0, 0, False]] and out["asked"], out
    assert out["late"] == [CHOSEN, False, *out["pressed"]] and out["runs"] is False, out


def test_a_chosen_mesh_that_fails_with_another_one_to_give_is_said_and_no_build_is_said_to_run(page, base_url):
    opened(page, base_url)
    page.evaluate(DRIVE)
    out = drive(page, PRESSED + """R.taken = false; R.chose = '__OTHER__'; D.ready(155, R.chose); out.line = await D.until(() => D.line() === R.chose);
      out.after = [!!D.use(), steps().at(-1), work()]; out.runs = await runs()""".replace("__OTHER__", OTHER))
    assert out["said"] and out["line"] and out["after"] == [False, *out["pressed"]] and out["runs"] is False, out


def test_a_chosen_mesh_that_fails_with_no_other_is_said_and_the_run_goes_on(page, base_url):
    """The run takes the press back: its bar, caption and clock run again, the step the press had stopped is gone, the next build has its own steps
    and clocks, and its mesh can be taken. An answer that got lost is asked for again."""
    opened(page, base_url)
    page.evaluate(DRIVE)
    out = drive(page, PRESSED + """
      R.taken = false; R.meshes = []; R.lost = 1; D.ready(155, '__GOES_ON__'); out.line = await D.until(() => D.line() === '__GOES_ON__');
      out.on = [!!D.use(), work()]; out.waits = caption(); out.steps = steps(); out.runs = await runs();
      D.build(560); out.next = [caption(), work()]; D.ev(585, {type: 'narrate', kind: 'fill', text: 'Filling the volume'}); out.fills = [caption(), steps().at(-1)[1]];
      D.ev(590, {type: 'meshed', cells: 90000, unit: 'elements'}); R.meshes = __ONE__; D.ready(591, '__CHECKING__'); out.again = await D.until(D.use);
      D.use()?.click(); out.taken = await D.until(() => D.line() === '__CHOSEN__' && !D.use()); out.posts = R.calls.filter(c => c[0] === 'POST').length"""
                .replace("__GOES_ON__", GOES_ON).replace("__ONE__", json.dumps(ONE)).replace("__CHECKING__", CHECKING).replace("__CHOSEN__", CHOSEN))
    assert out["said"] and out["pressed"][0] == ["Filling the volume", "skip", "stopped"] and out["line"], out
    assert out["on"][0] is False and out["on"][1][:2] == [1, 1] and out["on"][1][3] is True and out["runs"] is True, out
    assert re.fullmatch(r"Still getting the next step ready · [0-2] s", out["waits"]), out
    assert out["steps"] == [["Getting the machine ready", "done", "time"], ["Meshing the surface", "done", "time"]], out
    # (the next build's surface began at 563 s and its filling at 585 s of a run that is at 600 s and a little)
    assert re.fullmatch(r"Still meshing the surfaces · (3[7-9]|[45]\d) s", out["next"][0]) and out["next"][1][:2] == [1, 1], out
    assert re.fullmatch(r"Still filling the volume · (1[5-9]|2\d) s", out["fills"][0]) and out["fills"][1] == "now", out
    assert out["again"] and out["taken"] and out["posts"] == 2, out


def test_with_more_than_one_ready_the_arrow_lists_them_the_runs_best_first(page, base_url):
    opened(page, base_url)
    page.evaluate(DRIVE)
    out = drive(page, """
      R.meshes = __ONE__; D.ready(60, '__CHECKING__'); D.build(100); D.build(200);
      R.meshes = __THREE__; D.ready(260, '__CHECKING__'); out.shown = await D.until(D.more);
      D.more().click(); out.open = await D.until(() => D.items().length === 3); out.items = D.items();
      out.expanded = D.more().getAttribute('aria-expanded');
      // the steps go on being drawn under an open list
      D.build(300); await new Promise(r => setTimeout(r, 200)); out.still = D.items().length;
      const m = document.querySelector('.um-menu').getBoundingClientRect(); out.inside = m.left >= 0 && m.top >= 0 && m.right <= innerWidth && m.bottom <= innerHeight;
      document.querySelector('.um-menu').hidePopover(); await D.until(() => !D.items().length); out.closed = [D.items().length, R.taken, !!D.use()];
      D.more().click(); await D.until(() => D.items().length === 3); [...document.querySelectorAll('.um-i')][1].click();
      out.said = await D.until(() => D.line() === '__CHOSEN__'); out.left = [!!D.use(), D.items().length, document.querySelectorAll('.um-menu').length];
      out.posts = R.calls.filter(c => c[0] === 'POST')"""
                .replace("__ONE__", json.dumps(ONE)).replace("__THREE__", json.dumps(THREE)).replace("__CHECKING__", CHECKING).replace("__CHOSEN__", CHOSEN))
    assert out["shown"] and out["open"] and out["expanded"] == "true" and out["still"] == 3 and out["inside"], out
    assert out["items"][0] == ["Change 1 Best so far", "1,204,500 elements · worst shape 0.31", "Meets everything you asked for"], out
    assert out["items"][1] == ["Fix 1", "402,000 elements · worst shape 0.08",
                               "Misses: holes in the flange (measured 3.1 mm, asked for about 2 mm); three cells across the web (measured 2); and 2 more"], out
    assert out["items"][2] == ["First mesh", "81,100 elements · worst shape 0.23", "Nothing missed so far"], out
    assert out["closed"] == [0, False, True], out
    assert out["said"] and out["posts"] == [["POST", SID, JOB, "b2"]] and out["left"] == [False, 0, 0], out


def test_an_answer_that_got_lost_leaves_the_button_to_be_pressed_again(page, base_url):
    opened(page, base_url)
    page.evaluate(DRIVE)
    out = drive(page, """
      const { TAKE_FAILED } = await import('/static/js/render/use_mesh.js');
      R.meshes = __ONE__; D.ready(60, '__CHECKING__'); await D.until(D.use); R.lost = 1; D.use().click();
      out.said = await D.until(() => D.q('.um-err')); out.words = [D.q('.um-err').textContent, TAKE_FAILED, D.line(), D.use().disabled];
      D.use().click(); out.taken = await D.until(() => D.line() === '__CHOSEN__')"""
                .replace("__ONE__", json.dumps(ONE)).replace("__CHECKING__", CHECKING).replace("__CHOSEN__", CHOSEN))
    assert out["said"] and out["words"][0] == out["words"][1] and out["words"][2:] == [CHECKING, False] and out["taken"], out


@pytest.mark.parametrize("then", [
    "D.ev(90, {type: 'attempt', n: 1}); D.ev(91, {type: 'attempt', n: 2})", "D.Stage.moved('The machine was taken back')",
    "R.meshes = []; D.ready(90, 'Opus chose the mesh it hands over')",
    "D.Stage.final({pass: false, cancelled: true, attempts: 1, text: '', createdAt: new Date(Date.now() - 6e5).toISOString(), endedAt: new Date().toISOString()})"])
def test_it_goes_when_the_run_goes_on_without_that_mesh_or_ends(page, base_url, then):
    opened(page, base_url)
    page.evaluate(DRIVE)
    out = drive(page, "R.meshes = " + json.dumps(THREE) + "; D.ready(60, '" + CHECKING + "'); await D.until(D.more); D.more().click(); "
                "await D.until(() => D.items().length); " + then + "; out.gone = await D.until(() => !D.use() && !D.items().length); out.taken = R.taken")
    assert out == {"gone": True, "taken": False}


def test_a_page_loaded_again_shows_what_was_taken_and_a_run_that_ended_asks_nothing(page, base_url):
    opened(page, base_url, taken=True)
    page.evaluate(DRIVE)
    out = drive(page, "D.ready(60, '" + CHECKING + "'); out.said = await D.until(() => D.line() === '" + CHOSEN + "'); out.use = !!D.use()")
    assert out == {"said": True, "use": False}


def test_a_run_read_back_after_its_end_has_no_button(page, base_url):
    opened(page, base_url, status="succeeded")
    page.evaluate(DRIVE)
    out = drive(page, "D.Stage._ended = false; D.ready(60, '" + CHECKING + "'); await new Promise(r => setTimeout(r, 300)); out.calls = R.calls.length; out.use = !!D.use()")
    assert out == {"calls": 0, "use": False}


@pytest.mark.parametrize("width", [380, 1280, 1920])
def test_the_line_and_the_button_fit_the_box_at_every_width(page, base_url, width):
    opened(page, base_url, width=width)
    page.evaluate(DRIVE)
    out = drive(page, """
      R.meshes = __THREE__; D.ready(60, '__IMPROVING__: the shape at the web is under its limit and the holes are too coarse'); await D.until(D.more);
      const box = document.querySelector('.proc').getBoundingClientRect(), b = document.querySelector('.um-b').getBoundingClientRect(),
        p = document.querySelector('.rr-ready').getBoundingClientRect();
      out.in = b.left >= box.left && b.right <= box.right + 0.5 && p.right <= box.right + 0.5; out.apart = b.left >= p.right || b.top >= p.bottom;
      out.one = D.use().getClientRects().length === 1 && b.height < 40; D.more().click(); await D.until(() => D.items().length);
      const m = document.querySelector('.um-menu').getBoundingClientRect(); out.menu = m.left >= 0 && m.right <= innerWidth && m.top >= 0 && m.bottom <= innerHeight"""
                .replace("__THREE__", json.dumps(THREE)).replace("__IMPROVING__", IMPROVING))
    assert out == {"in": True, "apart": True, "one": True, "menu": True}


def test_stop_says_that_a_ready_mesh_is_handed_over_only_when_there_is_one(page, base_url):
    opened(page, base_url)
    page.evaluate(DRIVE)
    out = drive(page, """
      const ask = () => { document.getElementById('proc-cancel').click(); const t = document.querySelector('.v-modal .box').innerText; document.getElementById('c-keep').click(); return t; };
      out.none = ask(); R.meshes = __ONE__; D.ready(60, '__CHECKING__'); await D.until(D.use); out.one = ask()"""
                .replace("__ONE__", json.dumps(ONE)).replace("__CHECKING__", CHECKING))
    assert "A mesh of it is ready: you get that one." in out["one"] and "A mesh of it is ready" not in out["none"], out


def test_a_worker_of_a_study_has_the_same_button_on_its_own_row(live):
    setup(live)
    out = live.evaluate("""(async () => {
      const T = window.__T, ev = T.twoRoundStudy(), calls = [], THREE = __THREE__;
      let taken = false;
      T.api.readyMeshes = async (sid, n) => { calls.push(['GET', sid, n]); return {meshes: taken ? [] : THREE, over: taken}; };
      T.api.takeMesh = async (sid, n, build) => { calls.push(['POST', sid, n, build]); taken = true; return {meshes: [], over: taken, says: '__CHOSEN__'}; };
      await T.play(ev.slice(0, 7)); await T.settle();
      const row = (n) => document.querySelector(`.ws-sw-row[data-build="${n}"]`), out = {};
      const until = async (f) => { for (let i = 0; i < 100 && !f(); i++) await T.settle(); return !!f(); };
      const was = ev.slice(0, 7).filter(e => e.status === 'worker').map(e => e).pop(), id = was.study_id;
      const w = {...ev.slice(0, 7).filter(e => e.status === 'worker' && e.worker.build === 10).pop().worker};
      out.before = document.querySelectorAll('.um, .rr-ready').length;
      T.push({status: 'worker', study_id: id, worker: {...w, ready: '__IMPROVING__'}});
      out.shown = await until(() => row(10).querySelector('.um:not([hidden])')); out.line = row(10).querySelector('.rr-ready').textContent;
      out.others = document.querySelectorAll('.um:not([hidden])').length;
      row(10).querySelector('.um-more').click(); await until(() => document.querySelectorAll('.um-menu:popover-open .um-i').length === 3);
      // the card is drawn again at every word of any worker: the list stays open
      T.push({status: 'worker', study_id: id, worker: {...w, build: 9, doing: 'Meshing the surfaces'}}); await T.settle();
      T.push({status: 'worker', study_id: id, worker: {...w, doing: 'Filling the volume', ready: '__IMPROVING__'}}); await T.settle();
      out.open = document.querySelectorAll('.um-menu:popover-open .um-i').length; out.gets = calls.filter(c => c[0] === 'GET').length;
      const main = () => { const m = row(10).querySelector('.ws-sw-main'); return [m.querySelector('.ws-sw-doing').textContent, m.querySelectorAll('.ws-sw-bar, .ws-sw-time').length]; };
      out.building = main(); document.querySelectorAll('.um-i')[1].click(); out.said = await until(() => main()[0] === '__CHOSEN__'); out.taken = main();
      // its build is stopped: a word of it on its way brings neither its bar nor its clock back
      T.push({status: 'worker', study_id: id, worker: {...w, doing: 'Still filling the volume', ready: '__IMPROVING__'}}); await T.settle(); out.late = main(); out.lines = row(10).querySelectorAll('.rr-ready').length;
      out.posts = calls.filter(c => c[0] === 'POST'); out.left = document.querySelectorAll('.um:not([hidden]), .um-menu').length;
      T.push({status: 'worker', study_id: id, worker: {...w, state: 'done', status: 'passed', ready: ''}}); await T.settle();
      out.ended = document.querySelectorAll('.rr-ready').length;
      return out; })()""".replace("__THREE__", json.dumps(THREE)).replace("__CHOSEN__", CHOSEN).replace("__IMPROVING__", IMPROVING), timeout=60)
    assert out["before"] == 0 and out["shown"] and out["line"] == IMPROVING and out["others"] == 1, out
    assert out["building"][1] == 2 and out["taken"] == out["late"] == [CHOSEN, 0] and out["lines"] == 0, out
    assert out["open"] == 3 and out["said"] and out["posts"] == [["POST", "s1", 10, "b2"]] and out["left"] == 0 and out["ended"] == 0, out
    assert_clean(live, "a study's row with a ready mesh")


@pytest.mark.parametrize(("line", "over"), [(IMPROVING, CHOSEN), (OTHER, OTHER), (GOES_ON, "")])
def test_a_line_after_the_press_on_a_studys_row_is_read_as_the_run_boxs_is(live, line, over):
    """On its way as they pressed: nothing changes. Their mesh failed: the row says what goes out, or works on with its bar and its clock."""
    setup(live)
    out = live.evaluate("""(async () => {
      const T = window.__T, ev = T.twoRoundStudy(), out = {}; let now = {meshes: __ONE__, over: false}, gets = 0;
      T.api.readyMeshes = async () => { gets++; return now; };
      T.api.takeMesh = async () => (now = {meshes: [], over: true, says: '__CHOSEN__'});
      await T.play(ev.slice(0, 7)); await T.settle();
      const until = async (f) => { for (let i = 0; i < 100 && !f(); i++) await T.settle(); return !!f(); };
      const row = () => document.querySelector('.ws-sw-row[data-build="10"]'), last = ev.slice(0, 7).filter(e => e.status === 'worker' && e.worker.build === 10).pop();
      const push = (more) => T.push({status: 'worker', study_id: last.study_id, worker: {...last.worker, doing: 'Filling the volume', ...more}});
      const read = () => [row().querySelector('.ws-sw-doing').textContent, row().querySelectorAll('.ws-sw-bar, .ws-sw-time').length, row().querySelector('.rr-ready')?.textContent || '', !!row().querySelector('.um:not([hidden])')];
      push({ready: '__CHECKING__'}); await until(() => read()[3]); row().querySelector('.um-use').click(); await until(() => read()[0] === '__CHOSEN__'); out.pressed = read();
      now = {meshes: [], over: !!'__OVER__', says: '__OVER__'}; const n = gets; push({ready: '__LINE__'}); out.asked = await until(() => gets > n); await T.settle(); await T.settle(); out.after = read();
      now = {meshes: __ONE__, over: !!'__OVER__', says: '__OVER__'}; push({ready: '__CHECKING__ again'}); await until(() => gets > n + 1); await T.settle(); await T.settle(); out.next = read();
      return out; })()""".replace("__ONE__", json.dumps(ONE)).replace("__CHOSEN__", CHOSEN).replace("__CHECKING__", CHECKING)
                        .replace("__OVER__", over).replace("__LINE__", line), timeout=60)
    assert out["pressed"] == [CHOSEN, 0, "", False] and out["asked"], out
    assert out["after"] == ([over, 0, "", False] if over else ["Filling the volume", 2, GOES_ON, False]), out
    assert out["next"] == ([over, 0, "", False] if over else ["Filling the volume", 2, f"{CHECKING} again", True]), out
    assert_clean(live, "a study's row after the press")
