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
import re

import pytest
from conftest import TYPED, assert_clean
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
    live.evaluate("(async () => { await (" + TYPED + ")('fea'); })()", timeout=30)
    live.wait_for("document.getElementById('cc').innerText.includes('What will you analyze?')", what="the reply")
    assert _buttons(live) == []
    assert live.evaluate("(async () => (await import('/static/js/core/state.js')).get.opus())()") is True
    assert_clean(live, "a question on Opus's part")


def test_an_older_route_keeps_its_buttons_without_a_coming_soon_tooltip(live):
    sid = "or-choices-older"
    _chat_answers(live, sid, {"session_id": sid, "reply": "What will you analyze?", "choices": CHOICES,
                              "brief": OLDER_BRIEF})
    live.evaluate("(async () => { await (" + TYPED + ")('shell fea'); })()",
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
    chat = live.evaluate("document.getElementById('cc').innerText")
    assert "Confirmed" not in chat, chat
    # (no magic word to type: the plain fact, then the server's own way on, word for word - wave 11 console D4)
    from meshpipeline.contracts.failure_cause import GO_AGAIN
    assert "Send any message" not in chat and not re.search(r"\b(Say|Type|Tell)\b", chat), chat
    assert "the plan did not come back. " + GO_AGAIN in chat.replace("\n", " "), chat
    assert live.evaluate("document.getElementById('chat-input').disabled") is False
    assert_clean(live, "a lost turn after the check, on an older route")


@pytest.mark.parametrize("opus", [True, False])
def test_a_refused_check_on_opus_part_says_the_fact_never_waiting_on_an_answer(live, opus):
    """Wave 11 (console R1, decision 9): the stage's facts refused for a reason that does not clear by itself. On Opus's
    part the chat asks nothing (confirmFn is quiet), so the panel says the refusal as the plain fact, never "Waiting on
    your answer in the chat."; a kept route keeps its line and asks in the chat."""
    sid = f"or-refused-{int(opus)}"
    why = "The openings are not named yet."
    check = {"status": "ready", "named": True, "skin": True, "pictures": [], "route": "flow",
             "proposal": PROPOSAL, "opus": opus}
    live.evaluate("""(async () => {
      const SKIN = __SKIN__, CHECK = __CHECK__;
      const json = (v, status = 200) => Promise.resolve(new Response(JSON.stringify(v), {status, headers: {'Content-Type': 'application/json'}}));
      const real = window.fetch.bind(window);
      window.__sent = []; window.__refused = 0;
      window.fetch = (u, o) => {
        const url = String(u);
        if (url.includes('/geometry/__S__/check/skin')) return json(SKIN);
        if (url.includes('/geometry/__S__/check/confirm')) { window.__refused += 1; return json({detail: '__WHY__'}, 409); }
        if (url.includes('/geometry/__S__/check')) return json(CHECK);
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
       .replace("__WHY__", why).replace("__S__", sid), timeout=60)
    live.wait_for("window.__refused > 0", timeout=90, what="the facts to be sent and refused")
    live.wait_for("[...document.querySelectorAll('.gc-info')].some((e) => e.textContent.trim())", timeout=30,
                  what="the panel's line")
    got = live.evaluate("""({info: [...document.querySelectorAll('.gc-info')].map((e) => e.textContent.trim()).filter(Boolean),
      chat: [...document.querySelectorAll('#cc > .im')].map((e) => e.innerText.trim()), sent: window.__sent})""")
    assert got["sent"] == [], got
    if opus:
        assert got["info"] == [why], got
        assert not any("Waiting on your answer" in t for t in got["info"]) and got["chat"] == [], got
    else:
        assert got["info"] == ["Waiting on your answer in the chat."], got
        assert any(why in t for t in got["chat"]), got
    assert_clean(live, "a refused check")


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


_SAID_IN_CHAT = "input, select, button, textarea"
_PANEL = """(() => {
  const form = document.querySelector('#gstage-__S__ .gc-form');
  const said = [...form.querySelectorAll('__SAID__')];
  // what Opus had no tool for before set_stage_openings / set_stage_inputs (engineer/ws_tools/stage_inputs)
  const kept = [...form.querySelectorAll('.gc-ref, .gc-kind, .gc-add')];
  const tools = form.querySelector('.gc-tools');
  return {said: said.length, saidOff: said.filter(e => e.disabled).length, titles: [...new Set(said.map(e => e.title))],
          kept: kept.length, keptOff: kept.filter(e => e.disabled).length, axis: (form.querySelector('.gc-axis') || {}).value,
          addHint: !!tools && !tools.hidden};
})()"""


def _open_flow_stage(live, sid: str, opus: bool, proposal: dict | None = None) -> dict:
    check = {"status": "ready", "named": True, "skin": True, "pictures": [], "route": "flow",
             "proposal": proposal or PROPOSAL, "opus": opus, "confirmed": {"message": "kept"}}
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
    # EVERY input is said in the chat (set_stage_flow, set_flow, set_ground, set_domain, set_stage_openings,
    # set_stage_inputs): the flow, its direction, the ground, the far field, the file kind, the reference length, adding
    # an opening - none is taken on the panel
    assert got["said"] >= 9 and got["saidOff"] == got["said"], got
    assert got["titles"] == ["Opus sets this from the chat."], got
    assert got["axis"] == "+x", got                       # still held, as the check measured it
    # A FACT IS TEXT, AND NO PANEL BESIDE THE PART (Areen, 22 Dec): nothing of it is on the screen - the flow's set-up
    # is the plan card's - and what it keeps to send on is words, never a box
    seen = live.evaluate("""(() => { const f = document.querySelector('#gstage-or-panel-opus .gc-form');
      const panel = f.closest('.gc-panel');
      return {boxes: [...f.querySelectorAll('input, select, button')].filter((e) => e.offsetParent).length,
              panel: panel.hidden && !panel.offsetParent,
              said: [...f.querySelectorAll('.gc-said')].map((e) => e.textContent)}; })()""")
    assert seen["boxes"] == 0 and seen["panel"] is True and "around the part" in seen["said"], seen
    assert got["kept"] == 3 and got["keptOff"] == 3 and got["addHint"] is False, got
    assert_clean(live, "the flow panel on Opus's part")


def test_the_flow_panel_keeps_its_inputs_on_an_older_route(live):
    # (`opus` false on a flow stage: a route Opus does not mesh - the kept 2D route)
    got = _open_flow_stage(live, "or-panel-older", opus=False)
    assert got["said"] >= 9 and got["saidOff"] == 0 and got["keptOff"] == 0 and got["addHint"] is True, got
    assert_clean(live, "the flow panel on an older route")


#: a pipe through which the fluid flows, two openings measured, one hole more the check found, leaks closed
THROUGH = {"part": "a pipe", "input_kind": "body-surface", "flow": "internal", "size_mm": [40.0, 40.0, 200.0],
           "seed_point_mm": None, "unit": "mm", "unit_basis": "file_declared", "scale_to_m": 0.001, "notes": [],
           "openings": [{"id": 1, "name": "end_1", "role": "inlet", "shape": "circle", "diameter_mm": 40.0,
                         "centroid_mm": [20.0, 20.0, 0.0], "normal": [0, 0, -1], "confidence": 0.9},
                        {"id": 2, "name": "end_2", "role": "outlet", "shape": "circle", "diameter_mm": 40.0,
                         "centroid_mm": [20.0, 20.0, 200.0], "normal": [0, 0, 1], "confidence": 0.9}],
           "leaks": {"found": 1, "close_up_to_mm": 0.5, "leaks": [{"width_mm": 0.3, "at_mm": [0, 0, 100]}]}}


def test_on_opus_part_the_panel_draws_what_opus_set_and_sends_it_on_with_no_hand_input(live):
    """BEFORE THE PLAN STEP, on Opus's part: Opus renamed an opening, added one and switched the leaks off with its
    own tools (engineer/ws_tools/stage_inputs); the next read of the check serves that proposal, and the panel draws it
    as served and sends it on as an amendment - nothing on the panel itself could have changed it."""
    sid = "or-opus-inputs"
    _open_flow_stage(live, sid, opus=True, proposal=THROUGH)
    served = json.loads(json.dumps(THROUGH))
    served["openings"][0]["name"] = "water_in"
    served["openings"].append({"id": 3, "name": "drain", "role": "outlet", "shape": "circle", "diameter_mm": 8.0,
                               "centroid_mm": [0.0, 20.0, 100.0], "normal": [-1, 0, 0], "confidence": 0.5,
                               "added": True})
    served["leaks"]["off"] = True
    got = live.evaluate("""(async () => {
      const SKIN = __SKIN__;
      const json = (v) => Promise.resolve(new Response(JSON.stringify(v), {status: 200, headers: {'Content-Type': 'application/json'}}));
      const real = window.fetch.bind(window);
      window.fetch = (u, o) => String(u).includes('/check/skin') ? json(SKIN) : real(u, o);
      const G = await import('/static/js/viewer/geometry_stage.js');
      window.__amended = [];
      const check = {status: 'ready', named: true, skin: true, pictures: [], route: 'flow', proposal: __P__, opus: true};
      const stage = await G.openGeometryStage('__S__-2', check, async (b) => ({}),
        {amend: async (sid, body) => { window.__amended.push(body); return {}; }, amendMs: 0});
      // the facts went on by themselves once the part was named
      await new Promise((r) => { const t = setInterval(() => {
        if (document.querySelector('#gstage-__S__-2 .gc-form[data-confirmed]')) { clearInterval(t); r(); } }, 50); });
      stage.update({...check, proposal: __SERVED__});
      await new Promise((r) => setTimeout(r, 400));
      const form = document.querySelector('#gstage-__S__-2 .gc-form');
      return {names: [...form.querySelectorAll('.gc-name')].map((e) => e.value),
              leakOn: form.querySelector('.gc-leak-on').checked,
              off: [...form.querySelectorAll('input, select, button')].every((e) => e.disabled),
              amended: window.__amended};
    })()""".replace("__SKIN__", json.dumps(_skin())).replace("__P__", json.dumps(THROUGH))
       .replace("__SERVED__", json.dumps(served)).replace("__S__", sid), timeout=90)
    assert got["names"] == ["water_in", "end_2", "drain"] and got["leakOn"] is False and got["off"], got
    assert got["amended"], got
    sent = got["amended"][-1]
    assert [o["name"] for o in sent["openings"]] == ["water_in", "end_2", "drain"], sent
    assert sent["close_leaks_mm"] == 0, sent
    assert_clean(live, "Opus's settings drawn and sent on")


def test_the_far_field_is_never_a_number_written_in_the_console(live):
    """R2: on Opus's part no far field is sent from the panel (set_domain owns it); on a kept route a blank box is
    not sent and no margin is clamped - never "5 part lengths" written by the page."""
    out = live.evaluate("""(async () => {
      const F = await import('/static/js/render/geometry_form.js');
      const P = __P__;
      const box = (p, opus) => { const d = document.createElement('div'); d.innerHTML = F.formHtml(p);
        document.body.appendChild(d); F.chatOnly(d, opus); return d; };
      const blank = {...P, extents: {}};
      const opus = F.readForm(box(P, true), P);
      const older = F.readForm(box(blank, false), blank);
      const small = box(P, false); small.querySelector('.gc-ext-upstream').value = '0.2';
      const typed = F.readForm(small, P);
      return {opus: 'extents' in opus, older: older.extents === undefined,
              boxes: [...box(blank, false).querySelectorAll('.gc-extents input')].map((i) => i.value), typed: typed.extents};
    })()""".replace("__P__", json.dumps(PROPOSAL)))
    assert out["opus"] is False and out["older"] is True, out
    assert out["boxes"] == ["", "", "", ""], out
    assert out["typed"] == {"upstream": 0.2, "downstream": 10, "lateral": 5, "vertical": 5}, out
    assert_clean(live, "the far field")


def test_the_far_field_box_drawn_is_the_one_set_never_five_lengths_from_the_page(live):
    """Wave 5 (console R1): the stage draws the far field the server sent (shown in the boxes, on Opus's part too, where
    nothing is sent back) - and while any side has no number it draws no box and says so, never 5 part lengths."""
    out = live.evaluate("""(async () => {
      const F = await import('/static/js/render/geometry_form.js');
      const P = {...__P__, flow: 'external'};
      const box = (p, opus) => { const d = document.createElement('div'); d.innerHTML = F.formHtml(p);
        document.body.appendChild(d); F.chatOnly(d, opus); return d; };
      const set = box(P, true), blank = box({...P, extents: {}}, true), part = box({...P, extents: {upstream: 3}}, false);
      const note = blank.querySelector('.gc-ext-none');
      return {set: F.drawnFarField(set), blank: F.drawnFarField(blank), part: F.drawnFarField(part),
              note: note ? {hidden: note.hidden, text: note.textContent} : null, sent: 'extents' in F.readForm(set, P)};
    })()""".replace("__P__", json.dumps(PROPOSAL)))
    assert out["set"] == {"upstream": 5, "downstream": 10, "lateral": 5, "vertical": 5}, out
    assert out["blank"] is None and out["part"] is None, out
    assert out["note"] == {"hidden": True, "text": "No far-field box is drawn: its size is not set yet. It is set when "
                                                   "the mesh is planned."}, out
    assert out["sent"] is False, "on Opus's part the boxes are drawn, never sent"
    src = live.evaluate("(async () => (await (await fetch('/static/js/viewer/geometry_stage.js')).text()))()")
    assert "|| 5" not in src, "no far-field length is picked by the page"
    assert_clean(live, "the far field drawn")


def test_no_openings_on_opus_part_points_at_no_button_that_is_not_there(live):
    """Wave 11 (console D2): on Opus's part the "Add an opening" button is hidden (chatOnly), so "No openings found."
    says only that; a kept route keeps the way to add one below it."""
    out = live.evaluate("""(async () => {
      const F = await import('/static/js/render/geometry_form.js');
      const P = {...__P__, flow: 'internal', openings: []};
      const said = (opus) => { const d = document.createElement('div'); d.innerHTML = F.formHtml(P);
        document.body.appendChild(d); F.chatOnly(d, opus);
        const n = d.querySelector('.gc-none'), add = d.querySelector('.gc-add');
        const out = {note: n ? n.innerText.trim() : null, button: !!(add && add.offsetParent)}; d.remove(); return out; };
      return {opus: said(true), older: said(false)};
    })()""".replace("__P__", json.dumps(PROPOSAL)))
    assert out["opus"] == {"note": "No openings found.", "button": False}, out
    assert out["older"] == {"note": "No openings found. Add one below if the fluid flows through this part.",
                            "button": True}, out
    assert_clean(live, "no openings, on Opus's part and on a kept route")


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


def test_this_is_acceptable_with_the_chat_box_closed_still_starts_nothing_on_opus_part(live):
    """R3: the chat box is not open (toChat answers false): on Opus's part the page says plainly the reason goes to Opus in the chat - no
    box of its own, nothing posted, no run started; an older route keeps its box."""
    out = live.evaluate("""(async () => {
      window.__disputes = 0;
      const real = window.fetch.bind(window);
      window.fetch = (u, o) => { if (String(u).includes('/dispute')) window.__disputes += 1; return real(u, o); };
      const D = await import('/static/js/viewer/dispute.js');
      let reruns = 0;
      D.configureDispute({onRerun: () => { reruns += 1; }, opus: () => true, chat: () => false});
      D.acceptMesh('job-held-closed', ['worst shape']);
      const m = document.querySelector('.v-modal');
      const got = {modal: !!m, text: m ? m.innerText : '', box: !!(m && m.querySelector('textarea')),
                   go: !!(m && m.querySelector('#v-acc-go')), said: D.ACCEPT_NOTE};
      m?.querySelector('#v-acc-ok')?.click();
      got.closed = !document.querySelector('.v-modal'); got.reruns = reruns;
      D.configureDispute({});
      return got;
    })()""")
    assert out["modal"] and out["said"] in out["text"] and not out["box"] and not out["go"], out
    assert out["closed"] and out["reruns"] == 0, out
    assert live.evaluate("window.__disputes") == 0
    assert_clean(live, "a held-back mesh said acceptable with the chat box closed")


def _after_run(live, sid: str, opus: bool) -> dict:
    return live.evaluate("""(async () => {
      const st = await import('/static/js/core/state.js');
      st.set.sessionId('__S__');
      const C = await import('/static/js/shell/composer.js');
      C.noteOwner({brief: __BRIEF__});
      C.enableInput();
      C.offerNewRun();
      const chip = document.getElementById('rerun-again');
      return {chip: !!chip, opus: st.get.opus()};
    })()""".replace("__S__", sid).replace("__BRIEF__", json.dumps(OPUS_BRIEF if opus else OLDER_BRIEF)))


def test_no_run_again_chip_sends_fixed_words_on_opus_part(live):
    """R4: after a run on Opus's part no chip offers to send "Run it again with the same requirements." in the
    user's name - Opus offers the next step on its card; an older route keeps its chip."""
    got = _after_run(live, "or-rerun-opus", opus=True)
    assert got == {"chip": False, "opus": True}, got
    got = _after_run(live, "or-rerun-older", opus=False)
    assert got == {"chip": True, "opus": False}, got
    assert_clean(live, "the Run again chip")


def test_a_chat_reply_naming_a_run_or_a_change_attaches_nothing_on_opus_part(live):
    """R7: before the plan step, a chat reply that carries a run (done + job_id) or a change (change_of + job_id)
    starts and attaches nothing on Opus's part - only the card's Proceed does."""
    sid = "or-reply-run"
    _chat_answers(live, sid, {"session_id": sid, "reply": "Noted.", "choices": [], "brief": OPUS_BRIEF,
                              "done": True, "job_id": "run-from-reply", "change_of": "run-before"})
    live.evaluate("(async () => { await (" + TYPED + ")('change the inlet'); })()",
                  timeout=30)
    live.wait_for("document.getElementById('cc').innerText.includes('Noted.')", what="the reply")
    live.settle(1.0)
    got = live.evaluate("""(async () => ({job: (await import('/static/js/core/state.js')).get.jobId(),
      boxes: document.querySelectorAll('#cc .proc').length}))()""")
    assert got == {"job": None, "boxes": 0}, got
    assert_clean(live, "a chat reply naming a run on Opus's part")


@pytest.mark.parametrize("outcome", ["review_inconclusive", "delivered_not_reviewed", ""])
def test_nothing_is_shown_as_reviewed_when_the_review_was_inconclusive(live, outcome):
    """R8: a run delivered with its review inconclusive - or that nobody reviewed (application/final_result
    "delivered_not_reviewed": a safety mesh, another mesher's build on Opus's run), or with no review outcome at all
    (review_outcome_of None: no verdict was given; wave 5, console R2) - is never "Passed.",
    and a run the review found for the wrong problem is a fail - on the result panel, the review row, its verdict word
    and the run box."""
    out = live.evaluate("""(async () => {
      const { verdictOf } = await import('/static/js/viewer/result_panel.js');
      const { reviewEnd } = await import('/static/js/render/review_row.js');
      const { verdictWords } = await import('/static/js/core/run_format.js');
      const { createRunProgress } = await import('/static/js/render/run_progress.js');
      const data = {pass: true, reviewOutcome: '__O__', concerns: [], notes: [], findings: []};
      const end = reviewEnd(data, {checks: {bad: []}, verdict: 'PASS'});
      let t = 0; const m = createRunProgress(() => t);
      m.final({pass: true, unreviewed: true, totalMs: 60000}, 0);
      return {panel: verdictOf({outcome: '__O__', withNotes: []}),
              wrong: verdictOf({outcome: 'wrong_problem'}),
              row: end.verdict, word: verdictWords(data),
              box: m.view().current};
    })()""".replace("__O__", outcome))
    assert out["panel"]["cls"] == "pass" and out["panel"]["head"] == "Delivered, not reviewed.", out
    assert out["wrong"]["cls"] == "fail" and "Passed" not in out["wrong"]["head"], out
    assert out["row"] == "Delivered, not reviewed.", out
    assert out["word"] == "Not reviewed" and out["box"].startswith("Mesh ready, not reviewed"), out
    assert_clean(live, "an inconclusive review")


def test_a_press_that_starts_nothing_says_why_on_the_box_never_as_opus_speaking(live):
    """Decision 3: the console's own line for a Proceed that started nothing (no card waiting, before the plan step) is
    the chat box's notice - never an assistant bubble in the first person."""
    sid = "or-press-nothing"
    _chat_answers(live, sid, {"session_id": sid, "reply": "", "brief": OPUS_BRIEF})
    got = live.evaluate("""(async () => {
      const C = await import('/static/js/shell/composer.js');
      const before = document.querySelectorAll('#cc .im').length;
      const ok = await C.pressCard();
      return {ok, bubbles: document.querySelectorAll('#cc .im').length - before,
              under: document.querySelector('#input-bar > .box-msg').textContent};
    })()""")
    assert got == {"ok": False, "bubbles": 0, "under": "Nothing is waiting for Proceed."}, got
    assert_clean(live, "a press with nothing waiting")


def test_a_send_that_fails_says_so_on_the_box_and_gives_the_words_back(live):
    """Decision 3: "Could not send that" is the chat box's own notice, never Opus speaking; the words go back in the
    box to send again, and no bubble stands for a message that was not taken."""
    sid = "or-send-fails"
    live.evaluate("""(async () => {
      const real = window.fetch.bind(window);
      window.fetch = (u, o) => {
        const url = String(u);
        if (url.includes('/chat/message')) return Promise.resolve(new Response(JSON.stringify({detail: 'the server is busy'}),
          {status: 503, headers: {'Content-Type': 'application/json'}}));
        if (url.includes('/chat/card/')) return Promise.resolve(new Response(JSON.stringify({card: null}),
          {status: 200, headers: {'Content-Type': 'application/json'}}));
        return real(u, o);
      };
      (await import('/static/js/core/state.js')).set.sessionId('__S__');
      (await import('/static/js/shell/composer.js')).enableInput();
    })()""".replace("__S__", sid))
    live.evaluate("(async () => { await (" + TYPED + ")('finer at the holes'); })()", timeout=30)
    got = live.evaluate("""({bubbles: [...document.querySelectorAll('#cc .im')].map(e => e.innerText.trim()),
      under: document.querySelector('#input-bar > .box-msg').textContent,
      box: document.getElementById('chat-input').value})""")
    assert got["under"].startswith("Could not send that") and got["box"] == "finer at the holes", got
    assert not [b for b in got["bubbles"] if "finer at the holes" in b or "Could not send" in b], got
    assert_clean(live, "a send that failed")


def test_the_cad_revisions_menu_puts_its_words_in_the_box_and_sends_nothing(page, base_url):
    """R1 (console): the part menu's "CAD revisions" never sends words the user did not type - it drafts them in the
    chat box, and the user sends them (or not)."""
    from test_projects_ui import _demo
    _demo(page, base_url)
    before = page.evaluate("document.querySelectorAll('#cc .im.user').length")
    page.evaluate("document.querySelector('#workbench > .ws-top .ws-cr-part').click()")
    page.wait_for("document.querySelector('.ws-cr-menu').matches(':popover-open')", what="the part's menu")
    page.evaluate("document.querySelector('.ws-cr-menu [data-a=revisions]').click()")
    page.settle(0.6)
    got = page.evaluate("""({box: document.getElementById('chat-input').value,
      users: document.querySelectorAll('#cc .im.user').length})""")
    assert got == {"box": "Show the CAD revisions of this part", "users": before}, got


def test_the_plan_card_names_no_elements_the_plan_did_not(live):
    """D8: an FEA solid's plan with no `elements` shows no "Tetrahedra" row made up from its element order; a plan that
    names them shows them as named."""
    got = live.evaluate("""(async () => {
      const { planRows } = await import('/static/js/render/plan_card.js');
      const b = {purpose: 'structural', engine_params: {element_order: 2}, mesh_plan: {base_size_mm: 2}};
      return {bare: planRows(b), named: planRows({...b, mesh_plan: {...b.mesh_plan, elements: 'Hexahedra'}})};
    })()""")
    assert not [r for r in got["bare"] if r[0] == "Elements"], got
    assert ["Elements", "Hexahedra"] in got["named"], got


def test_a_join_the_server_did_not_state_is_shown_as_none(live):
    """D9: the FEA panel shows a pair's join only as the server states it - never a made-up Bonded."""
    got = live.evaluate("""(async () => {
      const { pairDefault } = await import('/static/js/render/fea_form.js');
      return {none: pairDefault({}, 'bonded', true), stated: pairDefault({type: 'contact'}, 'bonded', true),
              ruled: pairDefault({defaults: {'bonded|on': 'bonded'}, type: 'contact'}, 'bonded', true)};
    })()""")
    assert got == {"none": "", "stated": "contact", "ruled": "bonded"}, got


# ---------------------------------------------------------------------------------------------- wave 4 (console R1-R6)

def test_a_reloaded_conversation_before_the_plan_step_keeps_opus_ownership_from_the_history(live):
    """R1, BEFORE THE PLAN STEP: a reload mid-intake on Opus's part reads the history's own `opus` flag (no Opus card
    yet) - no question buttons from a stored `choices`, and the page knows the part is Opus's."""
    sid = "or-reload-intake"
    got = live.evaluate("""(async () => {
      const st = await import('/static/js/core/state.js');
      const C = await import('/static/js/shell/composer.js');
      C.resumeSession('__S__', {session_id: '__S__', job_id: null, opus: true, brief: null, messages: [],
                                choices: __CHOICES__}, {watch: false});
      return {opus: st.get.opus(), buttons: document.querySelectorAll('#cc .qc-btn').length};
    })()""".replace("__S__", sid).replace("__CHOICES__", json.dumps(CHOICES)))
    assert got == {"opus": True, "buttons": 0}, got
    assert_clean(live, "a reloaded intake on Opus's part")


def test_a_missing_owner_flag_never_brings_the_older_inputs_back_on_a_part_known_as_opus(live):
    """R1: what the server said of a conversation's owner is kept per conversation on the page. Switching to another
    part and back, or an answer with no `opus` flag and no card, leaves an Opus part Opus's (no Run again chip); only
    the server's own `opus: false` (a hand-off to a kept route) turns it off."""
    got = live.evaluate("""(async () => {
      const st = await import('/static/js/core/state.js');
      const C = await import('/static/js/shell/composer.js');
      const chip = () => { C.enableInput(); C.offerNewRun(); return !!document.getElementById('rerun-again'); };
      const out = {};
      st.set.sessionId('or-known-opus'); C.noteOwner({opus: true});
      st.set.sessionId('or-other-part'); out.other = st.get.opus();
      st.set.sessionId('or-known-opus'); out.back = st.get.opus();
      C.continueSession('or-known-opus'); C.noteOwner({session_id: 'or-known-opus', messages: []});
      out.missing = st.get.opus(); out.chip = chip();
      // the flag wins over a card that says otherwise
      C.noteOwner({opus: true, brief: {title: 'Mesh plan'}}); out.flagWins = st.get.opus();
      C.noteOwner({opus: false}); out.handedOff = st.get.opus(); out.chipAfter = chip();
      C.clearNewRunOffer();
      return out;
    })()""")
    assert got == {"other": False, "back": True, "missing": True, "chip": False, "flagWins": True,
                   "handedOff": False, "chipAfter": True}, got
    assert_clean(live, "the owner kept per conversation")


@pytest.mark.parametrize("opus", [True, False])
def test_a_reloaded_run_page_reads_the_owner_from_the_history(page, base_url, opus):
    """R1: a finished run's page reloaded by link (main.openRun -> continueSession) reads ownership from the history's
    `opus` flag (api/v1/chat history, after the run the brief is gone): on Opus's part no "Run again" chip sends
    "Run it again with the same requirements." in the user's name; a kept route keeps its chip."""
    from test_run_in_chat import _history, _job, _stub
    job, session = f"or-reload-{int(opus)}", f"or-reload-sess-{int(opus)}"
    said = [{"role": "user", "content": "static stress", "job_id": job}]
    hist = {**_history(session, said), "job_id": job, "last_job_id": job, "opus": opus, "brief": None}
    cfg = {"jobs": {job: _job(job, session, status="succeeded")}, "history": {session: hist}, "replies": []}
    sid = page._send("Page.addScriptToEvaluateOnNewDocument", {"source": _stub(cfg)})["identifier"]
    try:
        page.open(f"{base_url}/ui?job={job}", ready="!!document.querySelector('#cc .proc')")
        # the box says who answers: Opus on its part, Hexera on a kept route (wave 11 console D5)
        prompt = "Message Opus" if opus else "Message Hexera"
        page.wait_for(f"document.getElementById('chat-input').placeholder === '{prompt}'", timeout=40,
                      what="the box open for the next word")
        page.settle(0.5)
        got = page.evaluate("""(async () => ({opus: (await import('/static/js/core/state.js')).get.opus(),
          chip: !!document.getElementById('rerun-again')}))()""")
        assert got == {"opus": opus, "chip": not opus}, got
    finally:
        page._send("Page.removeScriptToEvaluateOnNewDocument", {"identifier": sid})


def test_a_build_nobody_reviewed_is_never_said_to_have_passed(live):
    """R2: a build delivered that no review passed (status "not_reviewed", build_ledger_record.status_of) reads "Not
    reviewed" in the build list, its header, the study rows and the pipeline's words - never "Passed" - and a server's
    own status words still win. Its mark is green: a mesh was delivered (Areen, 22 Dec)."""
    got = live.evaluate("""(async () => {
      const F = await import('/static/js/workspace/frame/format.js');
      const { statusWords } = await import('/static/js/workspace/studies/words.js');
      const { buildHeaderHtml } = await import('/static/js/workspace/builds/header.js');
      const { renderBuilds } = await import('/static/js/workspace/builds/list.js');
      const host = document.createElement('div'); document.body.appendChild(host);
      const b = {number: 4, status: 'not_reviewed', started_at: new Date().toISOString(), steps: []};
      renderBuilds(host, {builds: [b]});
      const word = host.querySelector('.bp-status');
      const out = {role: F.statusRole('not_reviewed'), word: F.statusWord('not_reviewed'), mesh: F.WITH_MESH.has('not_reviewed'),
                   study: statusWords('not_reviewed'), header: buildHeaderHtml(b), list: word && word.textContent,
                   said: F.statusWord('not_reviewed', 'Delivered, not reviewed')};
      host.remove();
      return out;
    })()""")
    assert got["role"] == "ok" and got["word"] == "Not reviewed" and got["mesh"], got
    assert got["study"] == ["Not reviewed", "ok"] and got["list"] == "Not reviewed", got
    assert "Not reviewed" in got["header"] and "Passed" not in got["header"], got
    assert got["said"] == "Delivered, not reviewed", got


def test_a_build_delivered_with_concerns_is_never_said_to_have_passed_with_notes(live):
    """Wave-6 A1: a build delivered with a check or an ask left open (status "concerns", build_ledger_record.status_of)
    reads "Delivered with concerns" in the build list, the study rows and its header, has a mesh, and its viewer
    verdict is "Delivered with concerns." - never "Delivered with notes"."""
    got = live.evaluate("""(async () => {
      const F = await import('/static/js/workspace/frame/format.js');
      const { statusWords } = await import('/static/js/workspace/studies/words.js');
      const { buildHeaderHtml } = await import('/static/js/workspace/builds/header.js');
      const { verdictOf } = await import('/static/js/viewer/result_panel.js');
      const b = {number: 5, status: 'concerns', started_at: new Date().toISOString(), steps: []};
      return {role: F.statusRole('concerns'), word: F.statusWord('concerns'), mesh: F.WITH_MESH.has('concerns'),
              study: statusWords('concerns'), header: buildHeaderHtml(b),
              verdict: verdictOf({metrics: {pass: true}, outcome: 'delivered_with_concerns'}).head};
    })()""")
    assert got["role"] == "ok" and got["word"] == "Delivered with concerns" and got["mesh"], got
    assert got["study"] == ["Delivered with concerns", "ok"], got
    assert "Delivered with concerns" in got["header"] and "Passed" not in got["header"], got
    assert got["verdict"] == "Delivered with concerns.", got


def test_a_failed_run_box_promises_no_typed_word_and_says_no_first_person(live):
    """R4: a failed run's box carries no "Tell me what to change, or run it again." - the run's closing message says the
    way on (final_result.GO_AGAIN, or Opus)."""
    got = live.evaluate("""(async () => {
      const { createRunProgress } = await import('/static/js/render/run_progress.js');
      let t = 0; const m = createRunProgress(() => t);
      m.final({pass: false, totalMs: 60000}, 0);
      return m.view();
    })()""")
    assert got["state"] == "failed" and not got.get("advice"), got


def test_the_consoles_own_failure_lines_are_plain_notices(live):
    """R5/R6: the console's own lines have no first person and promise nothing that may not come: a stop the API
    refused is said in its dialog (never as the assistant), a face that could not be read, and a geometry check that
    could not read the file points at the chat (no fixed questions follow on Opus's part)."""
    got = live.evaluate("""(async () => {
      const { STOP_FAILED } = await import('/static/js/shell/cancel.js');
      const { FACE_FAILED } = await import('/static/js/viewer/mesh_pick.js');
      const { CHECK_UNREAD } = await import('/static/js/shell/composer.js');
      return [STOP_FAILED, FACE_FAILED, CHECK_UNREAD];
    })()""")
    import re
    for line in got:
        assert not re.search(r"\b(I|I'll|I've|me|we)\b|couldn't", line), line
    assert "questions" not in got[2] and "in the chat" in got[2], got
    assert_clean(live, "the console's own failure lines")


def test_a_refused_stop_is_said_in_its_dialog_never_as_the_assistant(live):
    """R5: the stop dialog's refusal stays in the dialog (main.js passes no onError that drew an assistant bubble)."""
    got = live.evaluate("""(async () => {
      const real = window.fetch.bind(window);
      window.fetch = (u, o) => String(u).includes('/cancel')
        ? Promise.resolve(new Response('{"detail": "no"}', {status: 500, headers: {'Content-Type': 'application/json'}}))
        : real(u, o);
      const { confirmCancel, STOP_FAILED } = await import('/static/js/shell/cancel.js');
      const before = document.querySelectorAll('#cc .im.assistant').length;
      confirmCancel('or-stop-run');
      document.getElementById('c-go').click();
      for (let i = 0; i < 50 && !document.querySelector('.v-modal .v-acc-err'); i++) await new Promise((r) => setTimeout(r, 100));
      const err = document.querySelector('.v-modal .v-acc-err');
      const out = {err: err && err.textContent, want: STOP_FAILED,
                   bubbles: document.querySelectorAll('#cc .im.assistant').length - before};
      document.querySelector('.v-modal').remove();
      window.fetch = real;
      return out;
    })()""", timeout=30)
    assert got["err"] == got["want"] and got["bubbles"] == 0, got


def test_a_stop_hands_a_ready_mesh_over_and_pressed_again_ends_the_run(live):
    """Areen, 22 Dec: at every end the best valid mesh is delivered. The first Stop leaves the choice to the server and
    says so; a run that is handing its mesh over is ended at once by the next one, and the dialog says what that costs."""
    got = live.evaluate("""(async () => {
      const real = window.fetch.bind(window), sent = [];
      window.fetch = (u, o) => String(u).includes('/cancel')
        ? (sent.push(JSON.parse(o.body)), Promise.resolve(new Response(JSON.stringify({job_id: 'x', status: 'running', finishing: true}),
            {status: 200, headers: {'Content-Type': 'application/json'}})))
        : real(u, o);
      const { confirmCancel } = await import('/static/js/shell/cancel.js');
      const said = [];
      for (let k = 0; k < 2; k++) {
        confirmCancel('or-stop-ready');
        said.push(document.querySelector('.v-modal .box').textContent);
        document.getElementById('c-go').click();
        for (let i = 0; i < 50 && document.querySelector('.v-modal'); i++) await new Promise((r) => setTimeout(r, 50));
      }
      window.fetch = real;
      return {said, sent, open: !!document.querySelector('.v-modal')};
    })()""", timeout=30)
    assert [s["at_once"] for s in got["sent"]] == [False, True] and not got["open"], got
    assert "If one of its meshes is ready, you get that one" in got["said"][0], got
    assert "you get no mesh from this run" in got["said"][1], got


@pytest.mark.parametrize("outcome,word", [
    ("delivered_with_concerns", "Delivered with concerns"),
    ("asks_not_met", "Delivered, but 1 of the 3 things you asked for was not met"),
    ("passed_with_notes", "Delivered with notes"),
    ("passed", "Passed"),
])
def test_the_review_rows_heading_says_the_servers_status_words(live, outcome, word):
    """Wave 7 A2 (console D1): the review row's heading (core/run_format.verdictWords) is never "Delivered with notes"
    over a mesh delivered with concerns or with an ask missed - the same words as the result panel and the ledger."""
    got = live.evaluate("""(async () => {
      const { verdictWords } = await import('/static/js/core/run_format.js');
      return verdictWords({pass: true, reviewOutcome: '__O__', asks: {missed: 1, total: 3}});
    })()""".replace("__O__", outcome))
    assert got == word, got


def test_an_fea_check_that_measured_nothing_is_never_passed_and_opus_floor_note_is_a_note(live):
    """Wave 7 A2 (console D2, decision 2): the FEA block's "unmeasured" check reads "Not fully checked.",
    never "Delivered with notes."; Opus's own FEA "note" (its element floor not met) on a reviewed mesh is a pass
    with notes, never a plain "Passed."; and Opus's FEA block saying nobody reviewed it is "Delivered, not reviewed."."""
    got = live.evaluate("""(async () => {
      const { verdictOf } = await import('/static/js/viewer/result_panel.js');
      const o = {metrics: {pass: true}, outcome: 'passed'};
      return {unmeasured: verdictOf(o, {check: {outcome: 'unmeasured'}}),
              note: verdictOf(o, {check: {outcome: 'note'}}),
              unreviewed: verdictOf(o, {check: {outcome: 'note'}, reviewed: false}),
              pass: verdictOf(o, {check: {outcome: 'pass'}, reviewed: true})};
    })()""")
    assert got["unmeasured"]["cls"] == "pass" and got["unmeasured"]["head"] == "Not fully checked.", got
    assert got["note"]["cls"] == "pass" and got["note"]["head"] == "Delivered with notes.", got
    assert got["unreviewed"]["cls"] == "pass" and got["unreviewed"]["head"] == "Delivered, not reviewed.", got
    assert got["pass"]["head"] == "Passed.", got


def test_the_box_says_message_opus_only_on_opus_part(live):
    """Wave 11 (console D5, decision 10): the chat box says "Message Opus" only while Opus owns the part, and follows the
    owner as the server says it; a kept route (or no part yet) says "Message Hexera"; a run's own prompt is left alone."""
    got = live.evaluate("""(async () => {
      const st = await import('/static/js/core/state.js');
      const C = await import('/static/js/shell/composer.js');
      const box = () => document.getElementById('chat-input').placeholder;
      st.set.sessionId('or-prompt-1'); C.enableInput(); const kept = box();
      C.noteOwner({opus: true}); const opus = box();
      C.noteOwner({brief: {purpose: 'structural', mesh_as: 'shell'}}); const back = box();
      C.noteOwner({brief: {mesh_plan: {engineer: true}}}); const card = box();
      st.set.sessionId('or-prompt-2'); const other = box();
      st.set.sessionId('or-prompt-1'); const again = box();
      C.setPlaceholder(C.RUN_GOING); C.noteOwner({opus: false}); const run = box();
      return {kept, opus, back, card, other, again, run};
    })()""")
    assert got == {"kept": "Message Hexera", "opus": "Message Opus", "back": "Message Hexera", "card": "Message Opus",
                   "other": "Message Hexera", "again": "Message Opus", "run": "Generating the mesh…"}, got
    assert_clean(live, "the box's prompt following the owner")
