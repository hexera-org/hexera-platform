# Responsibility: Verify the page shows both answers when a message was sent while Opus was still on the one before it
#   (dev, 18 Dec, session 518ad6c4: "Proceed" typed during "Looking at the part..."): each message has its own turn
#   (DESIGN "Console", 20 Dec), both are followed, and each reply is drawn once, in order. Without a socket.
# Boundaries: the page's own wiring (apps/console/public/static/js/shell/composer.js); only the network is stood in for.
from __future__ import annotations

import pytest
from tests.ui.test_run_in_chat import INTAKE, READ, _say, _stub, _talk

pytestmark = pytest.mark.ui

ASK, GO = "coarse, medium and fine", "Proceed"
CARD, READY = "Here is the family card.", "The card is ready. Press Proceed on it to build the three."

# each reply by its key, as it stands now (`c.by`), and how often each was asked for
NET = r"""(() => {
  const c = window.__RB; c.asked = {};
  const real = window.fetch;
  window.fetch = (u, o) => {
    const m = /\/chat\/engineer\/[^/]+\/([^/?]+)/.exec(String(u));
    if (!m) return real(u, o);
    c.asked[m[1]] = (c.asked[m[1]] || 0) + 1;
    return Promise.resolve(new Response(JSON.stringify(c.by[m[1]]), {status: 200,
      headers: {'Content-Type': 'application/json'}}));
  };
})();"""
DONE = {"status": "done", "brief": None, "awaiting_confirmation": False, "followup": None}
THINKING = {"status": "thinking", "doing": "Looked at the part"}


def _open(live, session: str, replies: list, by: dict) -> None:
    live.evaluate(_stub({"jobs": {}, "history": {}, "by": by, "replies": [
        {"session_id": session, "reply": "", "reply_later": True, "engineer_reply": k, "done": False} for k in replies]}))
    live.evaluate(NET)
    live.evaluate("""(async () => { (await import('/static/js/shell/composer.js')).setEngineerPoll(40); })()""")
    _talk(live, session, INTAKE[:1])


def test_the_message_that_waited_is_answered_after_the_answer_it_waited_for(live):
    _open(live, "wm-both", ["k1", "k2"], {"k1": THINKING, "k2": THINKING})
    _say(live, ASK)
    live.wait_for("window.__RB.asked.k1 > 1", what="the first answer asked for")
    # the second message is typed while the first answer is still on its way: Enter sends it (the button is Stop now),
    # and it waits its turn - asked once the first answer is in (the chat's own queue; no package sends in their name)
    live.evaluate("""(() => { const inp = document.getElementById('chat-input'); inp.value = __GO__;
      inp.dispatchEvent(new Event('input', {bubbles: true}));
      inp.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true})); })()"""
                  .replace("__GO__", _js(GO)), timeout=30)
    live.evaluate(f"window.__RB.by.k1 = {_js({**DONE, 'reply': CARD})}")
    live.wait_for(f"document.getElementById('cc').innerText.includes({_js(CARD)})", what="the first answer")
    live.wait_for("window.__RB.asked.k2 > 1", what="the waiting message asked for")
    live.evaluate(f"window.__RB.by.k2 = {_js({**DONE, 'reply': READY})}")
    live.wait_for(f"document.getElementById('cc').innerText.includes({_js(READY)})", what="the second answer")
    live.evaluate("new Promise((r) => setTimeout(r, 400))")
    said = [x for x in live.evaluate(READ)["order"] if x.startswith("A:")]
    assert said[-2:] == ["A:" + CARD, "A:" + READY] and said.count("A:" + READY) == 1, said


def _js(x) -> str:
    import json
    return json.dumps(x)
