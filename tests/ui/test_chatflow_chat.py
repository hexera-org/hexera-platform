# Responsibility: Verify the chat flows like Claude.ai's (~/chatflow/BRIEF.md points 1-12, DESIGN.md "Console") in the
#   shipped page: one still mark at a time, under the message Opus is on, with no words; messages sent while Opus works
#   show at once, in order, and the mark moves to each when its turn starts; one collapsible steps group per turn
#   ("Working… N s", then "Thought for N s" folded); the reply streams in from the socket and the mark goes when text
#   starts; Send is Stop while Opus works, Stop keeps what was written with a small "Stopped"; one plain retry line; the
#   card comes with its reply; no "Checked in" or "Confirmed" rows; the upload's one line; the reply route is polled only
#   without a socket; a turn nobody typed draws the same way; no mark on a send during a run's build. Also the stage
#   before the plan step: the part still being read, no intake approval yet.
# Boundaries: the page's own wiring (shell/composer.js, render/thinking.js, render/stage.js, workspace/chat) on /ui;
#   only the network and the chat socket are stood in for. Reads the DOM; screenshots go to ~/chatflow/shots when
#   CHATFLOW_SHOTS is set.
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

SID = "cf-chat"
SHOTS = os.environ.get("CHATFLOW_SHOTS", "")

# The stand-in network and socket. Each send answers at once with its own key (k1, k2, ...), as the server queues
# every message at once; each reply's route answers what `C.replies[key]` holds ({status: 'queued'} until set). The
# page records the highest number of marks it ever held (`C.maxMarks`), on every change of the conversation.
SETUP = r"""(async () => {
  const S = __SID__, CFG = __CFG__;
  const json = (x, s) => Promise.resolve(new Response(JSON.stringify(x),
    {status: s || 200, headers: {'Content-Type': 'application/json'}}));
  const C = window.__CF = {S, sockets: [], sent: [], asks: {}, replies: {}, stops: 0, ticket: CFG.ticket !== false,
                           n: 0, sends: [], card: null, cardReads: 0, reading: CFG.reading || null, maxMarks: 0,
                           uploads: 0, checks: 0, confirms: 0};
  const real = window.__realFetch || (window.__realFetch = window.fetch.bind(window));
  window.fetch = (u, o = {}) => {
    const s = String(u);
    if (s.includes('/api/v1/ws/chat-ticket')) return C.ticket ? json({ticket: 't1', expires_in_seconds: 30})
                                                             : json({detail: 'no pushes here'}, 503);
    if (s.endsWith('/api/v1/chat/message')) {
      C.sent.push(JSON.parse(o.body).content);
      return json(C.sends.shift() || {session_id: S, reply: '', reply_later: true, engineer_reply: 'k' + (++C.n)});
    }
    if (s.includes('/api/v1/chat/engineer/' + S + '/stop')) { C.stops += 1; return json({ok: true, stopping: true}); }
    if (s.includes('/api/v1/chat/engineer/' + S + '/')) {
      const key = decodeURIComponent(s.split('/').pop().split('?')[0]);
      C.asks[key] = (C.asks[key] || 0) + 1;
      return json(C.replies[key] || {status: 'queued'});
    }
    if (s.includes('/api/v1/chat/card/' + S)) { C.cardReads += 1; return json({card: C.card, part_reading: C.reading}); }
    if (s.includes('/api/v1/upload/step-file')) {
      C.uploads += 1;
      return json({session_id: S, step_filename: 'bracket.step', intake_greeting: 'Got your part.'});
    }
    if (s.includes('/api/v1/geometry/' + S + '/check/confirm')) {
      C.confirms += 1;
      return json({ok: true, message: 'GEOMETRY CHECK (confirmed by the user): a solid part for structural analysis (FEA).',
                   next: {reply: 'Go on.'}});
    }
    if (s.includes('/api/v1/geometry/' + S)) {
      C.checks += 1;
      return json({status: 'scouted', opus: true, check_mode: 'fea',
                   progress: {state: 'running', live: true, current: 'Reading the part…', elapsed_s: 4,
                              steps: [{key: 'reading', state: 'active', doing: 'Reading the part…'}]}});
    }
    return real(u, o);
  };
  class FakeSocket {
    constructor(url) { this.url = url; C.sockets.push(this); setTimeout(() => this.onopen && this.onopen(), 0); }
    close() { if (this.closed) return; this.closed = true; this.onclose && this.onclose(); }
    push(d) { this.onmessage && this.onmessage({data: JSON.stringify(d)}); }
  }
  window.WebSocket = FakeSocket;
  const cc = document.getElementById('cc');
  new MutationObserver(() => { C.maxMarks = Math.max(C.maxMarks, document.querySelectorAll('#cc .tk').length); })
    .observe(cc, {childList: true, subtree: true});
  const C2 = await import('/static/js/shell/composer.js');
  C2.setEngineerPoll(CFG.poll || 150);
  if (CFG.session !== false) {
    const st = await import('/static/js/core/state.js');
    st.set.sessionId(S); st.set.opus(true);
    const { Stage } = await import('/static/js/render/stage.js');
    Stage.chat('assistant', 'Got your part.');
    C2.enableInput();
  }
  return true;
})()"""

# the conversation as a person reads it, top to bottom: "U:" a message, "A:" Opus's words, "MARK" the thinking mark
# (with the turn it stands in), "STEPS:" a turn's group summary; hidden places are left out
READ = r"""(() => [...document.getElementById('cc').children].filter((e) => e.checkVisibility()).map((e) => {
  const w = (n) => (n ? n.innerText.replace(/\s+/g, ' ').trim() : '');
  if (e.classList.contains('user')) return 'U:' + w(e.querySelector('.bub'));
  const bits = [];
  if (e.querySelector(':scope > .tk')) bits.push('MARK');
  const g = e.querySelector(':scope > .ag-steps');
  if (g) bits.push('STEPS:' + w(g.querySelector('summary')));
  const t = e.querySelector(':scope > .txt');
  if (t && w(t)) bits.push('A:' + w(t));
  if (e.querySelector(':scope > .ag-stopped')) bits.push('STOPPED');
  return bits.join(' | ');
}).filter(Boolean))()"""

MARKS = "document.querySelectorAll('#cc .tk').length"


def _setup(live, **cfg):
    assert live.evaluate(SETUP.replace("__SID__", json.dumps(SID)).replace("__CFG__", json.dumps(cfg))) is True


def _enter(live, text):
    """Typed in the box and sent with Enter, as a person would."""
    live.evaluate("""(() => { const i = document.getElementById('chat-input');
      i.focus(); i.value = __T__; i.dispatchEvent(new Event('input', {bubbles: true}));
      i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true})); })()"""
                  .replace("__T__", json.dumps(text)))


def _push(live, d):
    live.evaluate(f"window.__CF.sockets[window.__CF.sockets.length - 1].push({json.dumps(d)})")


def _reply(live, key, d):
    live.evaluate(f"window.__CF.replies[{json.dumps(key)}] = {json.dumps(d)}")


def _end(live, key, reply, **more):
    """The turn ends: its checked reply is on its route, and the socket says so."""
    _reply(live, key, {"status": "done", "reply": reply, **more})
    _push(live, {"key": key, "status": "done"})


def _read(live):
    return live.evaluate(READ)


def _shot(live, name):
    if not SHOTS:
        return
    folder = Path(SHOTS).expanduser()
    folder.mkdir(parents=True, exist_ok=True)
    live.settle(0.3)
    shot = live._send("Page.captureScreenshot", {"format": "png"})
    (folder / f"chat_{name}.png").write_bytes(base64.b64decode(shot["data"]))


def _sockets(live):
    live.wait_for("window.__CF.sockets.length >= 1 && !!window.__CF.sockets[window.__CF.sockets.length - 1].onmessage",
                  what="the chat socket")


# ---------------------------------------------------------------- the mark

def test_one_still_mark_with_no_words_shows_under_the_message_at_once(live):
    _setup(live)
    assert live.evaluate(MARKS) == 0           # nothing in progress: no mark
    # FIRST SIGN: from Enter to the mark in the page, measured in the page
    live.evaluate("""(() => { const C = window.__CF; C.firstSign = null;
      document.getElementById('chat-input').addEventListener('keydown', () => { C.t0 = performance.now(); }, {capture: true});
      new MutationObserver((_, o) => { if (document.querySelector('#cc .tk') && C.t0 != null) {
        C.firstSign = performance.now() - C.t0; o.disconnect(); } })
        .observe(document.getElementById('cc'), {childList: true, subtree: true}); })()""")
    _enter(live, "FEA, static stress, figure out a good mesh")
    live.wait_for("window.__CF.firstSign != null", timeout=3, what="the first sign of Opus")
    ms = live.evaluate("window.__CF.firstSign")
    print(f"\nfirst sign (Enter -> mark): {ms:.1f} ms")
    assert ms < 3000, ms
    mark = live.evaluate("""(() => { const m = document.querySelector('#cc .tk'); const svg = m.querySelector('svg');
      const moving = [m, svg, ...svg.querySelectorAll('*')].some((n) => getComputedStyle(n).animationName !== 'none');
      return {words: m.innerText.trim(), moving, after: m.parentElement.previousElementSibling.innerText.trim(),
              label: m.getAttribute('aria-label')}; })()""")
    # no words, no motion; right under the message just sent
    assert mark == {"words": "", "moving": False, "after": "FEA, static stress, figure out a good mesh",
                    "label": "Opus is working"}, mark
    assert _read(live) == ["A:Got your part.", "U:FEA, static stress, figure out a good mesh", "MARK"]
    _shot(live, "1_sent")
    _sockets(live)
    _push(live, {"key": "k1", "status": "thinking"})
    _end(live, "k1", "Static stress, got it. Here is the plan.")
    live.wait_for("document.getElementById('cc').innerText.includes('Here is the plan')", what="the reply")
    assert live.evaluate(MARKS) == 0           # answered: no mark left
    assert live.evaluate("window.__CF.maxMarks") == 1
    assert_clean(live, "a send and its reply")


# ---------------------------------------------------------------- queued messages, in order

def test_messages_sent_while_opus_works_show_at_once_in_order_and_the_mark_moves(live):
    _setup(live)
    _enter(live, "first")
    _sockets(live)
    _push(live, {"key": "k1", "status": "thinking", "doing": "Looked at the part"})
    live.wait_for("window.__CF.sent.length === 1", what="the first message in")
    # Enter still sends while Opus works: each bubble at once, in order, with nothing under it
    _enter(live, "second")
    _enter(live, "third")
    live.wait_for("window.__CF.sent.length === 3", what="the queued messages sent")
    assert live.evaluate("window.__CF.sent") == ["first", "second", "third"]
    seen = _read(live)
    assert seen == ["A:Got your part.", "U:first", "MARK | STEPS:Working… 0 s", "U:second", "U:third"], seen
    assert live.evaluate(MARKS) == 1
    text = live.evaluate("document.getElementById('cc').innerText")
    assert "Finishing my answer" not in text and "Sends when Opus finishes" not in text, text
    _shot(live, "2_queued")
    # the first answer streams and lands under its own message; the mark moves under "second" when its turn starts
    _push(live, {"key": "k1", "status": "live", "text": "One."})
    _end(live, "k1", "One.")
    _push(live, {"key": "k2", "status": "thinking"})
    live.wait_for("document.querySelector('#cc .tk') && document.querySelector('#cc .tk').parentElement"
                  ".previousElementSibling.innerText.trim() === 'second'", what="the mark under the second message")
    _end(live, "k2", "Two.")
    _push(live, {"key": "k3", "status": "thinking"})
    live.wait_for("document.querySelector('#cc .tk') && document.querySelector('#cc .tk').parentElement"
                  ".previousElementSibling.innerText.trim() === 'third'", what="the mark under the third message")
    _end(live, "k3", "Three.")
    live.wait_for("document.getElementById('cc').innerText.includes('Three.')", what="the third reply")
    live.settle(1.0)
    seen = _read(live)
    assert seen == ["A:Got your part.", "U:first", "STEPS:1 step | A:One.", "U:second", "A:Two.",
                    "U:third", "A:Three."], seen
    assert live.evaluate("window.__CF.maxMarks") == 1          # never two marks, at any moment
    assert live.evaluate(MARKS) == 0
    assert_clean(live, "three messages in a row")


# ---------------------------------------------------------------- the steps group, streaming

def test_steps_collect_in_one_group_and_fold_to_thought_for_as_the_reply_streams(live):
    _setup(live)
    _enter(live, "finer holes please")
    _sockets(live)
    _push(live, {"key": "k1", "status": "thinking", "doing": "Looked at the part"})
    _push(live, {"key": "k1", "status": "thinking", "doing": "Measured the holes"})
    _push(live, {"key": "k1", "status": "live", "lines": ["The holes are 6 mm"]})
    live.wait_for("document.querySelectorAll('#cc .ag-turn .ag-line').length === 3", what="three step lines")
    g = live.evaluate("""(() => { const d = document.querySelector('#cc .ag-turn > details.ag-steps');
      return {open: d.open, sum: d.querySelector('summary').textContent, groups: document.querySelectorAll('#cc .ag-steps').length,
              lines: [...d.querySelectorAll('.ag-line')].map((l) => l.textContent), eyes: document.querySelectorAll('#cc .wsx-mark').length,
              mark: !!document.querySelector('#cc .ag-turn > .tk')}; })()""")
    assert g["open"] and g["sum"].startswith("Working… ") and g["groups"] == 1 and g["eyes"] == 0 and g["mark"], g
    assert g["lines"] == ["Looked at the part", "Measured the holes", "The holes are 6 mm"], g
    _shot(live, "3_steps")
    # THE TEXT STARTS: the mark goes, the group folds under how long Opus thought, the words stream in
    _push(live, {"key": "k1", "status": "live", "text": "The holes", "thought_s": 12, "lines": ["The holes are 6 mm"]})
    live.wait_for("document.querySelector('#cc .ag-turn .ag-text') && "
                  "document.querySelector('#cc .ag-turn .ag-text').innerText.includes('The holes')", what="streamed words")
    mid = live.evaluate("""(() => { const d = document.querySelector('#cc .ag-turn > details.ag-steps');
      return {marks: document.querySelectorAll('#cc .tk').length, open: d.open, sum: d.querySelector('summary').textContent}; })()""")
    assert mid == {"marks": 0, "open": False, "sum": "Thought for 12 s"}, mid
    _push(live, {"key": "k1", "status": "live", "text": "The holes are meshed at 0.5 mm now.", "thought_s": 12})
    live.wait_for("document.querySelector('#cc .ag-turn .ag-text').innerText.includes('meshed at')", what="the words grow")
    _shot(live, "4_streaming")
    _end(live, "k1", "The holes are meshed at 0.5 mm now.",
         steps=["Looked at the part", "Measured the holes", "The holes are 6 mm"])
    live.wait_for("!document.querySelector('#cc .ag-turn')", what="the checked reply in its place")
    live.settle(0.8)
    done = live.evaluate("""(() => { const el = [...document.querySelectorAll('#cc .im.assistant')].pop();
      const d = el.querySelector(':scope > details.ag-steps');
      return {open: d.open, sum: d.querySelector('summary').textContent, groups: el.querySelectorAll('.ag-steps').length,
              lines: d.querySelectorAll('.ag-line').length, text: el.querySelector(':scope > .txt').innerText.replace(/[\u00a0\u202f]/g, ' ').trim(),
              said: document.getElementById('cc').innerText.split('meshed at').length - 1}; })()""")
    assert done == {"open": False, "sum": "Thought for 12 s", "groups": 1, "lines": 3,
                    "text": "The holes are meshed at 0.5 mm now.", "said": 1}, done
    _shot(live, "5_answered")
    assert_clean(live, "steps then a streamed reply")


def test_a_long_turn_shows_it_is_working_in_its_group_before_any_step(live):
    _setup(live)
    _enter(live, "family of meshes please")
    _sockets(live)
    _push(live, {"key": "k1", "status": "thinking"})
    assert not live.evaluate("!!document.querySelector('#cc .ag-steps')")    # the mark alone, at first
    live.wait_for("document.querySelector('#cc .ag-turn > .ag-steps')", timeout=8, what="the group with its clock")
    s = live.evaluate("document.querySelector('#cc .ag-turn > .ag-steps summary').textContent")
    assert s.startswith("Working… ") and int(s.split()[1]) >= 5, s
    live.wait_for("parseInt(document.querySelector('#cc .ag-turn > .ag-steps summary').textContent.split(' ')[1]) >= 6",
                  timeout=3, what="the clock moving")
    _push(live, {"key": "k1", "status": "thinking", "doing": "Building mesh 2"})
    live.wait_for("document.querySelector('#cc .ag-turn .ag-line') && "
                  "document.querySelector('#cc .ag-turn .ag-line').textContent === 'Building mesh 2'", what="the step")


# ---------------------------------------------------------------- Stop

def test_send_becomes_stop_and_stop_keeps_what_was_written_marked_stopped(live):
    _setup(live)
    btn = "document.getElementById('send-btn')"
    assert live.evaluate(f"{btn}.textContent") == "Send"
    _enter(live, "explain the plan in detail")
    _sockets(live)
    live.wait_for(f"{btn}.textContent === 'Stop' && !{btn}.disabled", what="Send turned into Stop")
    # one button: no "Send now", no second Stop
    ctl = live.evaluate("""({now: [...document.querySelectorAll('button')].filter((b) => b.checkVisibility()
                                && /send now/i.test(b.textContent)).length,
                            stops: [...document.querySelectorAll('#input-inner button')].filter((b) => b.checkVisibility()
                                && b.textContent.trim() === 'Stop').length})""")
    assert ctl == {"now": 0, "stops": 1}, ctl
    _push(live, {"key": "k1", "status": "thinking"})
    _push(live, {"key": "k1", "status": "live", "text": "The plan has three"})
    _shot(live, "6_stop")
    live.evaluate(f"{btn}.click()")
    live.wait_for("window.__CF.stops === 1", what="the stop request")
    _reply(live, "k1", {"status": "stopped", "reply": "The plan has three", "stopped": True})
    _push(live, {"key": "k1", "status": "stopped"})
    live.wait_for("document.querySelector('#cc .ag-stopped') && "
                  "document.querySelector('#cc .ag-stopped').parentElement.innerText.includes('The plan has three')",
                  what="the Stopped mark under what was written")
    seen = _read(live)
    assert seen[-1] == "A:The plan has three | STOPPED", seen
    assert live.evaluate("document.querySelector('#cc .ag-stopped').textContent") == "Stopped"
    live.wait_for(f"{btn}.textContent === 'Send'", what="Stop back to Send")
    assert live.evaluate(MARKS) == 0
    assert_clean(live, "stop")


# ---------------------------------------------------------------- retry

def test_a_retried_model_call_shows_one_plain_line_then_the_answer(live):
    _setup(live)
    _enter(live, "what is the thinnest wall?")
    _sockets(live)
    _push(live, {"key": "k1", "status": "thinking"})
    _push(live, {"key": "k1", "status": "retrying", "doing": "Opus couldn't answer, trying again…"})
    _push(live, {"key": "k1", "status": "retrying", "doing": "Opus couldn't answer, trying again…"})
    live.wait_for("document.querySelector('#cc .ag-turn .ag-line')", what="the retry line")
    lines = live.evaluate("[...document.querySelectorAll('#cc .ag-line')].map((l) => l.textContent)")
    assert lines == ["Opus couldn't answer, trying again…"], lines
    _end(live, "k1", "The thinnest wall is 1.2 mm.")
    live.wait_for("document.getElementById('cc').innerText.includes('thinnest wall is')", what="the answer after the retry")
    assert live.evaluate("document.getElementById('cc').innerText.split(\"couldn't answer\").length - 1") <= 1


#: the server's own line for a failed turn (application/engineer_chat.NO_ANSWER)
SERVER_NO_ANSWER = "Opus did not get to answer this. Your message is kept and goes to Opus with your next one."


def test_a_failed_turn_says_the_servers_own_line(live):
    _setup(live)
    _enter(live, "hello")
    _sockets(live)
    _reply(live, "k1", {"status": "failed", "reply": SERVER_NO_ANSWER})
    _push(live, {"key": "k1", "status": "failed"})
    live.wait_for(f"document.getElementById('cc').innerText.includes({SERVER_NO_ANSWER[:40]!r})", what="the line")
    assert live.evaluate("document.getElementById('cc').innerText.split('did not get to answer').length - 1") == 1
    assert live.evaluate(MARKS) == 0


def test_a_failed_turn_with_no_words_gets_no_console_written_bubble(live):
    """Wave 9: the console's own fallback ("Opus couldn't answer that") is gone - the server writes its failure line;
    a failed turn that came back with none draws no assistant words of the console's making."""
    _setup(live)
    _enter(live, "hello")
    _sockets(live)
    before = live.evaluate("document.querySelectorAll('#cc .im.assistant').length")
    _reply(live, "k1", {"status": "failed", "reply": ""})
    _push(live, {"key": "k1", "status": "failed"})
    live.settle(0.8)
    text = live.evaluate("document.getElementById('cc').innerText")
    assert "couldn't answer" not in text and "could not answer" not in text, text
    # (the turn's thinking place goes; nothing takes it)
    assert live.evaluate("document.querySelectorAll('#cc .im.assistant').length") < before


# ---------------------------------------------------------------- the card with its reply

def test_the_card_comes_with_the_reply_that_made_it(live):
    _setup(live)
    _enter(live, "static stress, 2 mm elements")
    _sockets(live)
    _push(live, {"key": "k1", "status": "thinking", "doing": "Wrote the plan"})
    live.evaluate("window.__CF.card = {id: 'c1', revision: 1, title: 'Static stress mesh', state: 'waiting', kind: 'plan'}")
    reads = live.evaluate("window.__CF.cardReads")
    _push(live, {"status": "live_card", "key": "k1"})
    live.settle(0.5)
    # while Opus is still answering the card waits for its words
    assert live.evaluate("window.__CF.cardReads") == reads
    held = live.evaluate("(async () => (await import('/static/js/shell/composer.js')).liveCard())()")
    assert held is None, held
    card = {"id": "c1", "revision": 1, "title": "Static stress mesh", "state": "waiting", "kind": "plan"}
    _end(live, "k1", "Here is the plan.", card=card)
    live.wait_for("document.getElementById('cc').innerText.includes('Here is the plan')", what="the reply")
    got = live.evaluate("(async () => (await import('/static/js/shell/composer.js')).liveCard())()")
    assert got and got["id"] == "c1", got


# ---------------------------------------------------------------- the socket first, the poll as the fallback

def test_with_the_socket_up_the_reply_route_is_not_polled(live):
    _setup(live, poll=100)
    _enter(live, "hi")
    _sockets(live)
    _push(live, {"key": "k1", "status": "thinking"})
    live.settle(1.5)
    asks = live.evaluate("window.__CF.asks.k1 || 0")
    assert asks <= 2, asks            # asked once on its key (and once if the socket opened after), never every poll
    _end(live, "k1", "Hello.")
    live.wait_for("document.getElementById('cc').innerText.includes('Hello.')", what="the reply")


def _quiet(live, ms):
    live.evaluate(f"(async () => {{ (await import('/static/js/shell/composer.js')).setEngineerPoll(150, {ms}); }})()")


def test_a_turn_whose_end_never_came_over_the_open_socket_is_asked_about_and_its_card_opens(live):
    """23 Dec: Redis keeps nothing for a page a push did not reach. The mark kept turning, and Proceed stayed closed under
    "Opus is still answering" until the page was loaded again."""
    _setup(live)
    _quiet(live, 400)
    _enter(live, "2 mm elements")
    _sockets(live)
    _push(live, {"key": "k1", "status": "thinking"})
    card = {"id": "c1", "revision": 1, "title": "Static stress mesh", "state": "waiting", "kind": "plan", "can_approve": True}
    _reply(live, "k1", {"status": "done", "reply": "Here is the plan.", "card": card})      # (and no push says so)
    live.wait_for("document.getElementById('cc').innerText.includes('Here is the plan')", timeout=5, what="the reply")
    assert live.evaluate(MARKS) == 0
    assert live.evaluate("(async () => (await import('/static/js/shell/composer.js')).turnGoing())()") is False
    assert live.evaluate("(async () => (await import('/static/js/shell/composer.js')).liveCard())()")["id"] == "c1"


def test_a_turn_the_socket_speaks_of_is_not_asked_about(live):
    _setup(live)
    _quiet(live, 700)
    _enter(live, "hi")
    _sockets(live)
    _push(live, {"key": "k1", "status": "thinking"})
    live.settle(0.2)
    before = live.evaluate("window.__CF.asks.k1 || 0")
    live.evaluate("""window.__CF.talk = setInterval(() => window.__CF.sockets[window.__CF.sockets.length - 1]
      .push({key: 'k1', status: 'live', text: 'Reading it.'}), 100)""")
    live.settle(2)
    assert live.evaluate("window.__CF.asks.k1 || 0") == before
    live.evaluate("clearInterval(window.__CF.talk)")
    _end(live, "k1", "Hello.")
    live.wait_for("document.getElementById('cc').innerText.includes('Hello.')", what="the reply")


def test_a_card_closed_while_opus_checks_it_opens_though_that_end_never_came(live):
    _setup(live)
    closed = {"id": "c1", "revision": 1, "title": "Static stress mesh", "state": "waiting", "kind": "plan", "can_approve": False,
              "missing": "Opus is checking this plan against your part. Proceed opens in a moment."}
    live.evaluate(f"window.__CF.card = {json.dumps(closed)}")
    live.evaluate("(async () => { await (await import('/static/js/shell/composer.js')).refreshCard(); })()")
    now = "(async () => (await import('/static/js/shell/composer.js')).liveCard())()"
    assert live.evaluate(now)["can_approve"] is False
    live.evaluate(f"window.__CF.card = {json.dumps({**closed, 'can_approve': True, 'missing': ''})}")
    reads = live.evaluate("window.__CF.cardReads")
    live.wait_for(f"window.__CF.cardReads > {reads}", timeout=12, what="the card read again")
    live.settle(0.4)
    assert live.evaluate(now)["can_approve"] is True
    # (open: nothing is asked any more)
    reads = live.evaluate("window.__CF.cardReads")
    live.settle(5)
    assert live.evaluate("window.__CF.cardReads") == reads


def test_once_the_mesh_is_started_nothing_is_said_of_a_reading_that_failed(live):
    """23 Dec: "Wall thickness could not be measured. The mesh can still be built." stood above the box while it was built."""
    failed = {"state": "failed", "why": "", "seconds": 6.5, "basics": True, "waiting": ["wall thickness"], "step": "", "reply_key": None}
    _setup(live, reading=failed)
    waiting = {"id": "c1", "revision": 1, "title": "Static stress mesh", "state": "waiting", "kind": "plan", "can_approve": True}
    live.evaluate("""(async () => { window.__CF.heard = [];
      (await import('/static/js/workspace/registry.js')).onPush('live_card', (d) => { window.__CF.heard.push(d.part_reading && d.part_reading.state); }); })()""")
    for card in (waiting, {**waiting, "state": "approved", "can_approve": False}):
        live.evaluate(f"window.__CF.card = {json.dumps(card)}")
        live.evaluate("(async () => { await (await import('/static/js/shell/composer.js')).refreshCard(); })()")
    assert live.evaluate("window.__CF.heard") == ["failed", None]


def test_without_a_socket_the_poll_carries_the_turn_and_the_mark_moves(live):
    _setup(live, poll=100, ticket=False)
    _enter(live, "one")
    live.wait_for("window.__CF.sent.length === 1", what="sent")
    _reply(live, "k1", {"status": "thinking", "doing": "Looked at the part"})
    _enter(live, "two")
    live.wait_for("window.__CF.sent.length === 2", what="sent")
    live.wait_for("document.querySelector('#cc .ag-line')", what="the step, from the poll")
    live.wait_for("(window.__CF.asks.k1 || 0) >= 4", timeout=5, what="the poll")
    assert live.evaluate("window.__CF.sockets.length") == 0
    _reply(live, "k2", {"status": "thinking"})
    _reply(live, "k1", {"status": "done", "reply": "First answer."})
    live.wait_for("document.querySelector('#cc .tk') && document.querySelector('#cc .tk').parentElement"
                  ".previousElementSibling.innerText.trim() === 'two'", what="the mark under the second message")
    _reply(live, "k2", {"status": "done", "reply": "Second answer."})
    live.wait_for("document.getElementById('cc').innerText.includes('Second answer.')", what="the second reply")
    seen = [s.split(" | ")[-1] for s in _read(live)]
    assert seen == ["A:Got your part.", "U:one", "A:First answer.", "U:two", "A:Second answer."], seen
    assert live.evaluate("window.__CF.maxMarks") == 1


# ---------------------------------------------------------------- a turn nobody typed

def test_a_turn_nobody_typed_shows_the_mark_at_the_bottom_then_its_reply(live):
    _setup(live)
    _enter(live, "hi")
    _sockets(live)
    _end(live, "k1", "Hi. I'm still reading your part; I'll put the plan up as soon as it's read.")
    live.wait_for("document.getElementById('cc').innerText.includes('still reading')", what="the first reply")
    _push(live, {"key": "w1", "status": "thinking", "unasked": True})
    live.wait_for("document.querySelector('#cc > :last-child .tk')", what="the mark at the bottom")
    assert live.evaluate(MARKS) == 1
    _push(live, {"key": "w1", "status": "live", "text": "Your part is read."})
    live.wait_for("!document.querySelector('#cc .tk')", what="the mark gone with the text")
    _end(live, "w1", "Your part is read. Here is the plan.")
    live.wait_for("document.getElementById('cc').innerText.includes('Here is the plan')", what="the reply")
    live.settle(0.6)
    assert live.evaluate("document.getElementById('cc').innerText.split('Your part is read').length - 1") == 1


# ---------------------------------------------------------------- the check says nothing in the chat; the upload's line

def test_the_upload_says_got_your_part_and_the_check_draws_nothing_in_the_chat(live):
    _setup(live, session=False)
    live.evaluate("""(() => { const i = document.getElementById('step-file-input');
      const dt = new DataTransfer(); dt.items.add(new File(['ISO-10303-21;'], 'bracket.step'));
      i.files = dt.files; i.dispatchEvent(new Event('change')); })()""")
    live.wait_for("window.__CF.uploads === 1 && window.__CF.checks >= 2", timeout=15, what="the upload and the check")
    live.settle(0.5)
    text = live.evaluate("document.getElementById('cc').innerText")
    said = live.evaluate("[...document.querySelectorAll('#cc > .im')].map((e) => e.innerText.trim()).filter(Boolean)")
    assert said == ["Got your part."], said
    for gone in ("Checked in", "Confirmed", "Reading the part", "Checking"):
        assert gone not in text, (gone, text)
    assert live.evaluate("document.querySelectorAll('#cc .gp, #cc .gp-row, #check-progress').length") == 0
    _shot(live, "0_upload")


def test_a_confirmed_check_in_the_record_is_never_drawn(live):
    got = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      const a = Stage.chat('assistant', 'GEOMETRY CHECK (confirmed by the user): a solid part for structural analysis (FEA) (Bracket), input_kind solid-body: Part size: 120 x 60 x 38 mm.');
      const b = Stage.chat('assistant', 'a solid part for structural analysis (FEA), Part size: 1 x 2 x 3 mm.', undefined, {msg: {role: 'assistant', check_mark: 'confirmed'}});
      return {a: a === null, b: b === null, text: document.getElementById('cc').innerText};
    })()""")
    assert got["a"] and got["b"] and "Confirmed" not in got["text"], got


def test_the_composer_no_longer_writes_for_the_user():
    js = Path(__file__).parents[2] / "apps/console/public/static/js"
    composer = (js / "shell/composer.js").read_text()
    for gone in ("CONTINUE_TEXT", "pickUpAfterConfirm", "landedConfirmation", "Send now", "next_reply",
                 "model_panel", "modelAfterWords", "checkProgress", "sayDoing", "WAITING_WORDS"):
        assert gone not in composer, gone
    thinking = (js / "render/thinking.js").read_text()
    for gone in ("STEPS = [", "runThinking", "Triangulating", "setInterval(() => {\n    if (!host"):
        assert gone not in thinking, gone
    assert "confirmedCard" not in (js / "render/geometry_form.js").read_text()


# ---------------------------------------------------------------- during a run's build

def test_a_message_during_a_build_shows_no_mark_until_opus_is_on_it(live):
    _setup(live)
    live.evaluate("""(async () => { const st = await import('/static/js/core/state.js');
      st.set.jobId('job-1'); st.set.jobStatus('running'); })()""")
    _enter(live, "make the holes finer")
    _sockets(live)
    live.wait_for("window.__CF.sent.length === 1", what="sent")
    live.settle(0.3)
    assert live.evaluate(MARKS) == 0
    assert not live.evaluate("document.getElementById('chat-input').disabled")     # the chat stays usable
    _push(live, {"key": "k1", "status": "thinking"})
    live.wait_for(MARKS + " === 1", what="the mark once Opus is on it")
    _end(live, "k1", "Noted: finer holes go into the next change.")
    live.wait_for(MARKS + " === 0", what="answered")


# ---------------------------------------------------------------- before the plan step: the part still being read

def test_before_the_plan_step_two_quick_messages_and_the_reading_continuation_flow_in_order(live):
    # an upload, the part still being read (no intake approval, no plan, no card yet), two quick messages
    _setup(live, reading={"state": "running", "why": "", "seconds": 3})
    _enter(live, "FEA, static stress")
    _sockets(live)
    _enter(live, "figure out a good mesh")
    live.wait_for("window.__CF.sent.length === 2", what="both messages in")
    _push(live, {"key": "k1", "status": "thinking", "doing": "Looked at the part"})
    _push(live, {"key": "k1", "status": "live", "text": "Static stress FEA, got it. I'm still reading your part"})
    _end(live, "k1", "Static stress FEA, got it. I'm still reading your part; it has a lot of open edges, so give me "
                     "a minute. I'll put the plan up as soon as it's read.")
    _push(live, {"key": "k2", "status": "thinking"})
    live.wait_for("document.querySelector('#cc .tk') && document.querySelector('#cc .tk').parentElement"
                  ".previousElementSibling.innerText.trim() === 'figure out a good mesh'", what="the mark moved")
    _shot(live, "7_second_turn")
    _end(live, "k2", "I'll pick the mesh once the part is read.")
    live.wait_for("document.getElementById('cc').innerText.includes('once the part is read')", what="the second reply")
    # the reading ends: ONE continuation nobody typed, with the plan and the card
    live.evaluate("window.__CF.reading = {state: 'done', why: '', seconds: 41}")
    _push(live, {"key": "w1", "status": "thinking", "unasked": True})
    live.wait_for(MARKS + " === 1", what="the continuation's mark")
    card = {"id": "c1", "revision": 1, "title": "Static stress mesh", "state": "waiting", "kind": "plan"}
    _end(live, "w1", "Your part is read: one solid, 164 x 59 x 92 mm. Here is the plan.", card=card)
    live.wait_for("document.getElementById('cc').innerText.includes('Here is the plan')", what="the plan")
    live.settle(0.6)
    seen = [s.split(" | ")[-1] for s in _read(live)]
    assert seen == ["A:Got your part.", "U:FEA, static stress",
                    "A:Static stress FEA, got it. I'm still reading your part; it has a lot of open edges, so give me a "
                    "minute. I'll put the plan up as soon as it's read.",
                    "U:figure out a good mesh", "A:I'll pick the mesh once the part is read.",
                    "A:Your part is read: one solid, 164 x 59 x 92 mm. Here is the plan."], seen
    assert live.evaluate("window.__CF.maxMarks") == 1
    got = live.evaluate("(async () => (await import('/static/js/shell/composer.js')).liveCard())()")
    assert got and got["id"] == "c1", got
    _shot(live, "8_plan")
    assert_clean(live, "two quick messages while the part is read")
