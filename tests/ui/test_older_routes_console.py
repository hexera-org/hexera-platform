# Responsibility: Verify the console takes no input outside the chat on a part Opus owns, BEFORE THE PLAN STEP (no
# intake approval yet), where the card bug hid: no rule-written question buttons, no words sent in the user's name after
# the part check went on (and nothing said for it), no run started by anything but the card's Proceed, the flow panel's settings Opus sets with
# its own tools shown and never taken, and "This is acceptable" going to the chat. The routes with no Opus path (a
# shell, a thermal model) keep their buttons and say their way on when the confirm brings nothing.
# Boundaries: the page's own modules (shell/composer.js, render/stage.js, viewer/geometry_stage.js, viewer/dispute.js);
# only the network is stood in for. Ownership is the server's (application/engineer_chat.owns), said on the part
# check's `opus` and on the card's `mesh_plan.engineer` (api/v1/chat OPUS_BRIEF).
from __future__ import annotations

import json

import pytest
from conftest import assert_clean
from test_check_panel_route import PROPOSAL, _skin

pytestmark = pytest.mark.ui

OPUS_BRIEF = {"mesh_plan": {"engineer": True}, "title": "Mesh plan"}
OLDER_BRIEF = {"purpose": "structural", "mesh_as": "shell", "title": "Mesh plan"}
CHOICES = [{"label": "Static stress", "send": "Static stress", "soon": False},
           {"label": "Modal (coming soon)", "send": "Modal (coming soon)", "soon": True}]


def _chat_answers(live, sid: str, answer: dict) -> None:
    """The chat's send answered with `answer`; every message sent is kept on window.__sent."""
    live.evaluate("""(async () => {
      const json = (v) => Promise.resolve(new Response(JSON.stringify(v), {status: 200, headers: {'Content-Type': 'application/json'}}));
      const real = window.fetch.bind(window);
      window.__sent = [];
      window.fetch = (u, o) => {
        const url = String(u);
        if (url.includes('/chat/message')) { window.__sent.push(JSON.parse(o.body).content); return json(__A__); }
        if (url.includes('/chat/card/')) return json({card: null, part_reading: null});
        return real(u, o);
      };
      const st = await import('/static/js/core/state.js');
      st.set.sessionId('__S__');
      (await import('/static/js/shell/composer.js')).enableInput();
    })()""".replace("__A__", json.dumps(answer)).replace("__S__", sid))


def _buttons(live) -> list[dict]:
    return live.evaluate("""[...document.querySelectorAll('#cc .qc-btn')].filter(b => !b.closest('.qc.done'))
      .map(b => ({label: b.textContent, title: b.getAttribute('title')}))""")


def test_no_question_buttons_on_a_part_opus_owns_before_the_plan_step(live):
    sid = "or-choices-opus"
    _chat_answers(live, sid, {"session_id": sid, "reply": "What will you analyze?", "choices": CHOICES,
                              "brief": OPUS_BRIEF})
    live.evaluate("(async () => { await (await import('/static/js/shell/composer.js')).say('fea'); })()", timeout=30)
    live.wait_for("document.getElementById('cc').innerText.includes('What will you analyze?')", what="the reply")
    assert _buttons(live) == []
    assert live.evaluate("(async () => (await import('/static/js/core/state.js')).get.opus())()") is True
    assert_clean(live, "a question on Opus's part")


def test_an_older_route_keeps_its_buttons_without_a_coming_soon_tooltip(live):
    sid = "or-choices-older"
    _chat_answers(live, sid, {"session_id": sid, "reply": "What will you analyze?", "choices": CHOICES,
                              "brief": OLDER_BRIEF})
    live.evaluate("(async () => { await (await import('/static/js/shell/composer.js')).say('shell fea'); })()",
                  timeout=30)
    live.wait_for("document.querySelectorAll('#cc .qc-btn').length === 2", what="the question's buttons")
    got = _buttons(live)
    assert [b["label"] for b in got] == ["Static stress", "Modal (coming soon)"], got
    assert all(b["title"] is None for b in got), got          # no hardcoded "Coming soon: ..." tooltip
    assert_clean(live, "a question on an older route")


def _confirm_flow(live, sid: str, *, opus: bool, next_turn: dict | None) -> None:
    """An external flow part checked and going on by itself; the confirm answers with `next_turn` as its next turn, and
    any message sent after it is kept (window.__sent) and answered empty."""
    check = {"status": "ready", "named": True, "skin": True, "pictures": [], "route": "flow",
             "proposal": PROPOSAL, "opus": opus}
    live.evaluate("""(async () => {
      const SKIN = __SKIN__, CHECK = __CHECK__, NEXT = __NEXT__;
      const json = (v) => Promise.resolve(new Response(JSON.stringify(v), {status: 200, headers: {'Content-Type': 'application/json'}}));
      const real = window.fetch.bind(window);
      window.__sent = []; window.__confirmed = null;
      window.fetch = (u, o) => {
        const url = String(u);
        if (url.includes('/geometry/__S__/check/skin')) return json(SKIN);
        if (url.includes('/geometry/__S__/check/confirm')) {
          window.__confirmed = JSON.parse(o.body);
          return json({ok: true, message: '✓ Confirmed: the part', next: NEXT}); }
        if (url.includes('/geometry/__S__/check')) return json(window.__confirmed ? {...CHECK, confirmed: {message: 'kept'}} : CHECK);
        if (url.includes('/chat/message')) { window.__sent.push(JSON.parse(o.body).content);
          return json({session_id: '__S__', reply: '', choices: []}); }
        if (url.includes('/chat/card/')) return json({card: null, part_reading: null});
        return real(u, o);
      };
      const st = await import('/static/js/core/state.js');
      st.set.sessionId('__S__');
      const C = await import('/static/js/shell/composer.js');
      C.enableInput();
      C.watchGeometryCheck('__S__');
    })()""".replace("__SKIN__", json.dumps(_skin())).replace("__CHECK__", json.dumps(check))
       .replace("__NEXT__", json.dumps(next_turn)).replace("__S__", sid), timeout=60)
    live.wait_for("window.__confirmed !== null", timeout=90, what="the flow part to go on by itself")


def test_nothing_is_said_or_sent_after_the_check_on_opus_part(live):
    # DESIGN "Chat content" (20 Dec): on Opus's part the check goes on in silence - no "Confirmed" block, no line of
    # ours, no mark, no message in the user's name
    _confirm_flow(live, "or-pickup-opus", opus=True, next_turn=None)
    live.settle(1.5)
    got = live.evaluate("""({sent: window.__sent, said: [...document.querySelectorAll('#cc > .im')].map((e) => e.innerText.trim()),
      marks: document.querySelectorAll('#cc .tk').length, open: !document.getElementById('chat-input').disabled})""")
    assert got == {"sent": [], "said": [], "marks": 0, "open": True}, got
    assert_clean(live, "the check going on, on Opus's part")


def test_an_older_route_says_its_way_on_when_the_check_brings_nothing(live):
    _confirm_flow(live, "or-pickup-older", opus=False, next_turn=None)
    live.wait_for("document.getElementById('cc').innerText.includes('did not come back')", timeout=30,
                  what="the plain line")
    live.settle(1.0)
    assert live.evaluate("window.__sent") == [], "words were sent in the user's name"
    assert "Confirmed" not in live.evaluate("document.getElementById('cc').innerText")
    assert_clean(live, "a lost turn after the check, on an older route")


def test_a_turn_that_names_a_run_after_the_check_starts_nothing(live):
    sid = "or-no-start"
    _confirm_flow(live, sid, opus=True, next_turn={"session_id": sid, "reply": "Here is the plan.", "choices": [],
                                                   "done": True, "job_id": "run-from-confirm", "brief": OPUS_BRIEF})
    live.settle(1.5)
    got = live.evaluate("""(async () => ({job: (await import('/static/js/core/state.js')).get.jobId(),
      boxes: document.querySelectorAll('#cc .proc').length, text: document.getElementById('cc').innerText}))()""")
    # nothing is started, and the confirm's turn says nothing on Opus's part (Opus speaks in its own turns)
    assert got["job"] is None and got["boxes"] == 0 and "Here is the plan." not in got["text"], got
    assert_clean(live, "a turn naming a run after the check")


_SAID_IN_CHAT = ".gc-flow, .gc-axis, .gc-ground, .gc-extents input"
_PANEL = """(() => {
  const form = document.querySelector('#gstage-__S__ .gc-form');
  const said = [...form.querySelectorAll('__SAID__')];
  const kept = [...form.querySelectorAll('.gc-ref, .gc-kind, .gc-add')];
  return {said: said.length, saidOff: said.filter(e => e.disabled).length, titles: said.map(e => e.title),
          kept: kept.length, keptOff: kept.filter(e => e.disabled).length, axis: (form.querySelector('.gc-axis') || {}).value};
})()"""


def _open_flow_stage(live, sid: str, opus: bool) -> dict:
    check = {"status": "ready", "named": True, "skin": True, "pictures": [], "route": "flow",
             "proposal": PROPOSAL, "opus": opus, "confirmed": {"message": "kept"}}
    live.evaluate("""(async () => {
      const SKIN = __SKIN__;
      const json = (v) => Promise.resolve(new Response(JSON.stringify(v), {status: 200, headers: {'Content-Type': 'application/json'}}));
      const real = window.fetch.bind(window);
      window.fetch = (u, o) => String(u).includes('/geometry/__S__/check/skin') ? json(SKIN) : real(u, o);
      const G = await import('/static/js/viewer/geometry_stage.js');
      await G.openGeometryStage('__S__', __CHECK__, async () => ({}), {});
    })()""".replace("__SKIN__", json.dumps(_skin())).replace("__CHECK__", json.dumps(check))
       .replace("__S__", sid), timeout=60)
    live.wait_for(f"window._vdbg && window._vdbg['gstage:{sid}']", timeout=90, what="the flow stage")
    return live.evaluate(_PANEL.replace("__S__", sid).replace("__SAID__", _SAID_IN_CHAT))


def test_the_flow_panel_shows_what_opus_sets_and_takes_none_of_it_on_its_part(live):
    got = _open_flow_stage(live, "or-panel-opus", opus=True)
    # the flow, its direction, the ground and the far field: said in the chat (Opus's set_flow, set_ground, set_domain)
    assert got["said"] >= 7 and got["saidOff"] == got["said"], got
    assert set(got["titles"]) == {"Say it in the chat to change it."}, got
    assert got["axis"] == "+x", got                       # still shown, as the check measured it
    # what Opus has no tool for yet stays the user's: the reference length, the file kind, adding an opening
    assert got["kept"] == 3 and got["keptOff"] == 0, got
    assert_clean(live, "the flow panel on Opus's part")


def test_the_flow_panel_keeps_its_inputs_on_an_older_route(live):
    got = _open_flow_stage(live, "or-panel-older", opus=False)
    assert got["said"] >= 7 and got["saidOff"] == 0 and got["keptOff"] == 0, got
    assert_clean(live, "the flow panel on an older route")


def test_this_is_acceptable_goes_to_the_chat_on_opus_part(live):
    out = live.evaluate("""(async () => {
      window.__disputes = 0;
      const real = window.fetch.bind(window);
      window.fetch = (u, o) => { if (String(u).includes('/dispute')) window.__disputes += 1; return real(u, o); };
      (await import('/static/js/shell/composer.js')).enableInput();
      const D = await import('/static/js/viewer/dispute.js');
      D.acceptMesh('job-held', ['worst shape'], {opus: true});
      return {box: document.getElementById('chat-input').value, modal: !!document.querySelector('.v-modal'),
              focus: document.activeElement && document.activeElement.id, lead: D.ACCEPT_IN_CHAT};
    })()""")
    assert out["box"] == out["lead"] and not out["modal"] and out["focus"] == "chat-input", out
    assert live.evaluate("window.__disputes") == 0
    # an older route keeps its own box (the re-review there is the server's)
    modal = live.evaluate("""(async () => {
      const D = await import('/static/js/viewer/dispute.js');
      D.acceptMesh('job-held-older', ['worst shape']);
      const m = !!document.querySelector('.v-modal'); document.querySelector('.v-modal')?.remove(); return m;
    })()""")
    assert modal is True
    assert_clean(live, "a held-back mesh said acceptable")
