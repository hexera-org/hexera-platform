# Responsibility: Verify THE CARD'S PROCEED in the shipped page (CHAT-card1): the button posts the card's id and the
#   revision on screen, once; a press the server refuses (the plan changed meanwhile) starts nothing, says the server's
#   line, takes the card as it is now, and can be pressed again; words typed in the chat never press it; an older card
#   never presses the one that took its place.
# Boundaries: the page on ?mock=1; only the two card paths are stood in for, with the server's own rule (the id and the
#   revision must be the card's).
from __future__ import annotations

import json

import pytest
from conftest import assert_clean
from test_ws_chat_flow import _open

pytestmark = pytest.mark.ui

SERVER = """(async () => {
  const S = window.__card = { posts: [], card: {id: 'c1', revision: 1, kind: 'family', ref: 'st_fam', title: 'Family',
    rows: [['Coarse', '4 mm'], ['Medium', '2.9 mm'], ['Fine', '2 mm']], state: 'waiting', can_approve: true,
    missing: '', button: 'Proceed', started: null} };
  const real = window.fetch.bind(window);
  const json = (b, status = 200) => new Response(JSON.stringify(b), {status, headers: {'Content-Type': 'application/json'}});
  window.fetch = (u, o = {}) => {
    const url = String(u && u.url || u);
    if (!url.includes('/api/v1/chat/card/')) return real(u, o);
    if (!url.endsWith('/approve')) return Promise.resolve(json({card: S.card}));
    const b = JSON.parse(o.body); S.posts.push(b);
    if (b.id !== S.card.id || b.revision !== S.card.revision)
      return Promise.resolve(json({detail: {message: 'The plan changed. Here is the card as it is now.', card: S.card}}, 409));
    S.card = {...S.card, state: 'approved', can_approve: false};
    return Promise.resolve(json({card: S.card, reply: 'Three meshes are building.', job_id: null, study_id: 'st_fam', change_of: null}));
  };
  const C = await import('/static/js/shell/composer.js');
  C.noteCard({...S.card});
  S.lines = () => [...document.querySelectorAll('#cc > .im .txt, #cc > .im .bub')].map((e) => e.textContent.trim());
  S.press = (of) => C.pressCard(of);
  // a press that started nothing says why on the chat box's own line, never as Opus speaking in the chat
  S.under = () => (document.querySelector('#input-bar > .box-msg') || {}).textContent || '';
  S.held = () => C.liveCard();
})()"""


def _ready(page, base_url):
    _open(page, base_url)
    page.evaluate(SERVER)


def test_the_press_sends_the_id_and_revision_on_screen_once(page, base_url):
    _ready(page, base_url)
    got = page.evaluate("""(async () => {
      const S = window.__card;
      const r = await Promise.all([S.press({study: 'st_fam'}), S.press({study: 'st_fam'})]);   // a double click
      return {r, posts: S.posts, held: S.held(), lines: S.lines().slice(-2)}; })()""")
    assert got["posts"] == [{"id": "c1", "revision": 1}] and got["r"] == [True, False], got
    assert got["held"]["state"] == "approved" and got["held"]["can_approve"] is False
    assert got["lines"][-1] == "Three meshes are building." and "Proceed" not in got["lines"]
    assert_clean(page, "the press")


def test_a_card_that_changed_is_refused_shown_as_it_is_now_and_pressed_again(page, base_url):
    _ready(page, base_url)
    got = page.evaluate("""(async () => {
      const S = window.__card;
      S.card = {...S.card, revision: 2, rows: [['Coarse', '5 mm'], ['Medium', '3.6 mm'], ['Fine', '2.5 mm']]};
      const first = await S.press({study: 'st_fam'});
      const now = S.held(), said = S.under(), bubble = S.lines().at(-1);
      const second = await S.press({study: 'st_fam'});
      return {first, now, said, bubble, second, posts: S.posts, cleared: S.under()}; })()""")
    assert got["first"] is False and got["said"] == "The plan changed. Here is the card as it is now."
    assert got["bubble"] != got["said"] and got["cleared"] == "", got
    assert got["now"]["revision"] == 2 and got["now"]["rows"][0] == ["Coarse", "5 mm"]
    assert got["second"] is True and [p["revision"] for p in got["posts"]] == [1, 2]


def test_an_older_card_never_presses_the_one_that_took_its_place(page, base_url):
    _ready(page, base_url)
    got = page.evaluate("""(async () => {
      const S = window.__card;
      const ok = await S.press({study: 'st_older'});
      return {ok, posts: S.posts, said: S.under(), bubble: S.lines().at(-1)}; })()""")
    assert got["ok"] is False and got["posts"] == []
    assert got["said"] == 'That card is out of date. The one waiting now is "Family".'
    assert got["bubble"] != got["said"], got


@pytest.mark.parametrize("words", ["Proceed", "okay go", "mesh it now"])
def test_typed_words_never_press_it(page, base_url, words):
    _ready(page, base_url)
    page.evaluate("""(async (w) => { const inp = document.getElementById('chat-input');
      inp.value = w; inp.dispatchEvent(new Event('input')); document.getElementById('send-btn').click();
      await new Promise((r) => setTimeout(r, 400)); })(__W__)""".replace("__W__", json.dumps(words)))
    assert page.evaluate("({posts: window.__card.posts, state: window.__card.card.state})") == \
        {"posts": [], "state": "waiting"}


REVIEWED = """(async () => {
  const S = window.__card, C = await import('/static/js/shell/composer.js');
  const { set, get, beginRun } = await import('/static/js/core/state.js');
  const { Stage } = await import('/static/js/render/stage.js');
  const boxes = () => document.querySelectorAll('.proc').length;
  Stage.newRun(); beginRun('j-parked', {sessionId: get.sessionId()}); Stage.ensureProc();
  const line = document.createElement('div'); line.id = 'rv-parked-j-parked'; document.body.appendChild(line);
  S.card = {id: 'c2', revision: 1, kind: 'repair', ref: 'j-parked', title: 'After the repair · Single mesh', short: '',
    rows: [['Repaired part used', 'Yes, you approved every change'], ['Size', '4 mm']], state: 'waiting',
    can_approve: true, missing: '', button: 'Proceed', started: null, repair: {choice: 'direct', locked: true, why: ''}};
  const real = window.fetch;
  window.fetch = async (u, o = {}) => {
    const r = await real(u, o);
    if (!String(u && u.url || u).endsWith('/approve') || !r.ok) return r;
    return new Response(JSON.stringify({...(await r.json()), reply: '', study_id: null, job_id: __JOB__}),
      {status: 200, headers: {'Content-Type': 'application/json'}});
  };
  C.noteCard({...S.card});
  const slot = document.getElementById('live-card');
  const drawn = {title: slot.querySelector('.lc-title').textContent, text: slot.textContent};
  const before = boxes(), said = S.lines().length;
  slot.querySelector('.lc-go').click();
  await new Promise((r) => setTimeout(r, 500));
  return {drawn, before, after: boxes(), posts: S.posts, job: get.jobId(), said: S.lines().length - said,
    line: !!document.getElementById('rv-parked-j-parked')};
})()"""


def test_proceed_on_a_reviewed_repair_lets_the_run_on_screen_go_on_in_its_own_box(page, base_url):
    """The run that waited for its review is the one on screen: it goes on in the box it has, with no second one and no
    line of code's in the chat."""
    _ready(page, base_url)
    got = page.evaluate(REVIEWED.replace("__JOB__", "'j-parked'"))
    assert got["drawn"]["title"] == "After the repair · Single mesh"
    assert "Yes, you approved every change" in got["drawn"]["text"] and "4 mm" in got["drawn"]["text"]
    assert got["posts"] == [{"id": "c2", "revision": 1}], got
    assert got["before"] == got["after"] >= 1 and got["job"] == "j-parked" and got["said"] == 0, got
    assert got["line"] is False, "the review's line is still there after the run went on"


def test_a_press_that_starts_another_run_still_gets_its_own_box(page, base_url):
    _ready(page, base_url)
    got = page.evaluate(REVIEWED.replace("__JOB__", "'j-new'"))
    assert got["after"] == got["before"] + 1 and got["job"] == "j-new", got
