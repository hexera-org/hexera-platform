# Responsibility: Verify that Opus answers from the upload on in the page (Areen, 18 Dec; 05's early route and
#   wake_reading): a message sent while the part is still being read gets Opus's answer in the chat (the send answers at
#   once with the reply's key, the working mark stands, then the reply); the reading's end wakes Opus and that turn
#   nobody typed is drawn once, under the conversation; a page that met the reading already ended (a reload) draws
#   nothing of its own (the history keeps that reply); the slot above the box says nothing of the reading (it is the
#   part panel's own small status).
# Boundaries: the page's own wiring (ui/js/shell/composer.js refreshCard / sendTurn / engineerLater, the workspace
#   chat's slot) on the shipped page with ?mock=1; only the card, send, engineer-reply and socket-ticket requests are
#   stood in for, with no chat socket (the poll alone carries the replies). Reads the DOM.
from __future__ import annotations

import json

import pytest
from conftest import TYPED, assert_clean
from test_ws_chat_live_card import chat  # noqa: F401  (the workspace page with its slot, on ?mock=1)

pytestmark = pytest.mark.ui

ASKED = "What is this part?"
ANSWER = "It's a bracket, about 120 mm long, with two bolt holes. What is the mesh for?"
WOKE = "Your part is read: one solid, 120 x 60 x 38 mm, closed. What is the mesh for?"

# the stand-in network: GET /chat/card reads "running" until window.__N.readDone, then "done" with the wake turn's key
# (or none); the send answers at once with its key; each reply's route says "thinking" until it is let go
SETUP = """(async () => {
  const S = 'mock-wing', CFG = __CFG__;
  const json = (x, s) => Promise.resolve(new Response(JSON.stringify(x), {status: s || 200, headers: {'Content-Type': 'application/json'}}));
  const N = window.__N = {readDone: false, ready: {}, asks: {}, sent: [], cards: 0};
  const real = window.__realFetch || (window.__realFetch = window.fetch.bind(window));
  window.fetch = (u, o = {}) => {
    const s = String(u);
    if (s.includes('/api/v1/ws/chat-ticket')) return json({detail: 'none here'}, 404);
    if (s.endsWith('/api/v1/chat/card/' + S)) {
      N.cards += 1;
      return json({card: null, part_reading: N.basics && !N.readDone
        ? {state: 'running', why: '', seconds: 9, basics: true, waiting: ['wall thickness'], reply_key: CFG.wakeKey} : N.readDone
        ? {state: 'done', why: '', seconds: 41, reply_key: CFG.wakeKey}
        : {state: 'running', why: '', seconds: 3}});
    }
    if (s.includes('/api/v1/chat/engineer/' + S + '/')) {
      const key = decodeURIComponent(s.split('/').pop());
      N.asks[key] = (N.asks[key] || 0) + 1;
      if (!N.ready[key]) return json({status: 'thinking', doing: 'Looking at your part'});
      return json({status: 'done', reply: CFG.replies[key] || ''});
    }
    if (s.endsWith('/api/v1/chat/message')) {
      N.sent.push(JSON.parse(o.body).content);
      return json({session_id: S, reply: '', reply_later: true, engineer_reply: 'k-msg'});
    }
    return real(u, o);
  };
  const st = await import('/static/js/core/state.js');
  const C = await import('/static/js/shell/composer.js');
  C.setEngineerPoll(150);
  C.enableInput();
  C.refreshCard(S);
  return true;
})()"""


def _open(page, wake_key):
    cfg = {"wakeKey": wake_key, "replies": {"k-msg": ANSWER, "k-wake": WOKE}}
    assert page.evaluate(SETUP.replace("__CFG__", json.dumps(cfg))) is True
    page.wait_for("window.__N.cards >= 1", what="the reading asked for")


def _said(page) -> list:
    return page.evaluate("""[...document.querySelectorAll('#cc .im.assistant .txt')].map(e => e.innerText.replace(/[\\u202f\\u00a0\\u2009]/g, ' ').trim())""")


def test_a_message_sent_while_the_part_is_read_gets_opuss_answer(chat):  # noqa: F811  (the imported fixture)
    _open(chat, None)
    chat.evaluate(f"(async () => {{ ({TYPED})({json.dumps(ASKED)}); }})()")
    chat.wait_for("window.__N.asks['k-msg'] >= 1", timeout=10, what="the reply's key asked for")
    held = chat.evaluate("""({pending: document.querySelectorAll('#cc .im-pending').length,
      user: [...document.querySelectorAll('#cc .im.user')].map(e => e.innerText.trim()).pop(),
      slot: !!document.querySelector('#live-card')})""")
    # the message is in, the working mark stands where the answer will be, and the slot says nothing of the reading
    assert held["pending"] == 1 and held["user"] == ASKED and held["slot"] is False, held
    assert chat.evaluate("window.__N.sent") == [ASKED]
    chat.evaluate("window.__N.ready['k-msg'] = true")
    chat.wait_for("!document.querySelector('#cc .im-pending')", timeout=10, what="Opus's answer")
    chat.wait_for("[...document.querySelectorAll('#cc .im.assistant .txt')].some(e => e.innerText.includes('two bolt holes'))",
                  timeout=10, what="the answer's words")
    said = _said(chat)
    assert said.count(ANSWER) == 1, said
    # the answer is under the message it answers
    order = chat.evaluate("""[...document.querySelectorAll('#cc > .im')].slice(-2).map(e => e.classList.contains('user') ? 'user' : 'assistant')""")
    assert order == ["user", "assistant"], order
    assert_clean(chat, "a message while the part is read")


def test_the_reading_ending_wakes_opus_and_that_turn_is_drawn_once(chat):  # noqa: F811  (the imported fixture)
    _open(chat, "k-wake")
    before = len(_said(chat))
    chat.evaluate("window.__N.readDone = true")
    chat.wait_for("window.__N.asks['k-wake'] >= 1", timeout=10, what="the wake turn's key asked for")
    # Opus is at it: the working mark under the conversation; the slot says nothing of the reading
    assert chat.evaluate("document.querySelectorAll('#cc .im-pending').length") == 1
    assert chat.evaluate("!document.querySelector('#live-card')")
    chat.evaluate("window.__N.ready['k-wake'] = true")
    chat.wait_for("!document.querySelector('#cc .im-pending')", timeout=10, what="Opus's words on the part")
    chat.wait_for("[...document.querySelectorAll('#cc .im.assistant .txt')].some(e => e.innerText.includes('Your part is read'))",
                  timeout=10, what="the wake reply's words")
    # read again (another push or answer): the same turn is not drawn twice
    chat.evaluate("(async () => { await (await import('/static/js/shell/composer.js')).refreshCard('mock-wing'); })()")
    chat.settle(1.0)
    said = _said(chat)[before:]
    assert said.count(WOKE) == 1 and len(said) == 1, said
    assert_clean(chat, "the reading's end wakes Opus")


def test_the_basics_wake_opus_and_the_end_of_the_reading_draws_nothing_twice(chat):  # noqa: F811  (the imported fixture)
    _open(chat, "k-wake")
    before = len(_said(chat))
    line = "(document.querySelector('#box-reading .br-words') || {textContent: ''}).textContent"
    chat.wait_for(f"{line}.startsWith('Reading your part')", timeout=10, what="the reading's line")
    chat.evaluate("window.__N.basics = true")
    chat.wait_for("window.__N.asks['k-wake'] >= 1", timeout=10, what="the turn the basics woke")
    # with no card to say it on, the line says what is still measured, once
    assert chat.evaluate(line) == "Still measuring wall thickness · 9 s"
    # (the part's own panel no longer says the check's step beside it)
    assert chat.evaluate("""(() => { const e = document.createElement('div'); e.className = 'fea-reading'; e.textContent = 'x';
      document.body.appendChild(e); const shown = e.checkVisibility(); e.remove(); return shown; })()""") is False
    chat.evaluate("window.__N.ready['k-wake'] = true")
    chat.wait_for("[...document.querySelectorAll('#cc .im.assistant .txt')].some(e => e.innerText.includes('Your part is read'))",
                  timeout=10, what="the wake reply's words")
    chat.evaluate("window.__N.readDone = true")
    chat.wait_for("!document.querySelector('#box-reading')", timeout=15, what="the line to go with the reading")
    chat.settle(1.0)
    said = _said(chat)[before:]
    assert said.count(WOKE) == 1 and len(said) == 1, said
    assert_clean(chat, "the basics wake Opus")


def test_a_page_opened_while_the_rest_is_measured_leaves_that_turn_to_the_history(chat):  # noqa: F811
    cfg = {"wakeKey": "k-wake", "replies": {"k-wake": WOKE}}
    assert chat.evaluate(SETUP.replace("__CFG__", json.dumps(cfg)).replace("readDone: false", "readDone: false, basics: true")) is True
    chat.wait_for("window.__N.cards >= 2", timeout=15, what="the card read again")
    chat.settle(1.0)
    assert chat.evaluate("window.__N.asks['k-wake'] || 0") == 0


def test_a_reading_met_already_ended_draws_nothing_of_its_own(chat):  # noqa: F811  (the imported fixture)
    # a reload after the part was read: the history has kept Opus's words; the page asks for no turn of its own
    cfg = {"wakeKey": "k-wake", "replies": {"k-wake": WOKE}}
    assert chat.evaluate(SETUP.replace("__CFG__", json.dumps(cfg)).replace("readDone: false", "readDone: true")) is True
    chat.wait_for("window.__N.cards >= 1", what="the card read")
    chat.settle(2.0)
    assert chat.evaluate("window.__N.asks['k-wake'] || 0") == 0
    assert chat.evaluate("document.querySelectorAll('#cc .im-pending').length") == 0
