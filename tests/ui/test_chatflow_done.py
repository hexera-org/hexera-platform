# Responsibility: Prove the chat flow's done bar (~/chatflow/BRIEF.md "Done when", DESIGN.md) on ONE real console page:
#   a fresh upload of an FEA solid says only "Got your part."; two quick messages show at once, in order, on the right;
#   one thinking mark at a time, under the message Opus is on, moving when that message's turn starts; replies stream
#   in order, the mark going as the text starts, each turn folding into one steps group; the first reply is Opus's
#   "still reading", and once the reading ends Opus goes on by itself (a turn nobody typed) with the plan and the card
#   (Proceed only); the glass part panel says the part is being read, then shows the read facts. The final chat holds
#   exactly that and nothing else. Measured in the page (performance.now()): Enter -> first mark, and thinking push ->
#   the mark moved; printed and written to ~/chatflow/shots/done_timings.json with a screenshot of each step.
# Boundaries: the shipped page (/ui, its real CSS and JS: composer, stage, chat package, geometry stage, live card);
#   only the network and the chat socket are stood in for, answering what the server does (DESIGN.md "Server") - the
#   check's route comes once the user's words say FEA (fea_check.stage_route), a confirm while the part is still
#   measured is refused with the server's own words, the reading's end comes with its continuation's key.
from __future__ import annotations

import copy
import json

import pytest
from _shots import SHOTS, screenshot, set_viewport
from conftest import assert_clean
from test_geometry_stage_health import _clean, _skin
from test_geometry_stage_thickness import _thickness


def _spot(i: int, kind: str, shape: str, at, face: str, **size) -> dict:
    return {"id": f"H{i}", "type": kind, "shape": shape, "at_mm": at, "faces": [face], **size}


SPOTS = [_spot(1, "fillet", "fillet", [20.0, 0.0, 100.0], "Face_1", radius_mm=1.5),
         _spot(2, "fillet", "fillet", [60.0, 0.0, 100.0], "Face_1", radius_mm=4.0),
         _spot(3, "fillet", "fillet", [100.0, 0.0, 100.0], "Face_3", radius_mm=2.0),
         _spot(4, "hole", "hole", [140.0, 50.0, 100.0], "Face_2", radius_mm=3.0),
         _spot(5, "hole", "hole", [170.0, 50.0, 100.0], "Face_2", radius_mm=3.0),
         _spot(6, "sharp_corner", "inside corner", [200.0, 100.0, 0.0], "Face_4", angle_deg=90.0, capped=True)]


def _check(*, bodies: int = 1, measured: bool = True, progress: dict | None = None) -> dict:
    counts: dict[str, int] = {}
    for h in SPOTS:
        counts[h["type"]] = counts.get(h["type"], 0) + 1
    measure = {"measured": True, "basis": "cad", "thickness_min_mm": 1.2, "thickness_face": "Face_1",
               "hot_spots": SPOTS, "counts": {**counts, "notch": 0}, "more": 0, "summary": "6 hot spots",
               "notes": [], "contacts": 3, "refine_words": "refined automatically"}
    return {"status": "ready", "named": True, "skin": True, "route": "fea", "pictures": [],
            "progress": progress or {"state": "done", "live": False, "current": "Checked in 12 s"},
            "proposal": {"part": "bracket", "input_kind": "solid-body", "size_mm": [200.0, 100.0, 100.0], "unit": "mm",
                         "unit_basis": "file", "notes": [], "openings": [], "faces": [], "holes": []},
            "fea": {"question": "Is this your part and are the units right?", "bodies": bodies, "pieces": bodies,
                    "clean": False, "clean_summary": "238 gaps in the CAD", "single_part_only": "", "can_proceed": True,
                    "clean_short": "238 gaps in the CAD",
                    "clean_details": ["238 gaps between faces, the widest 0.02 mm - we'll still try"],
                    "file_notes": ["2 curves carried as their triangles."],
                    "warnings": [], "measure": measure if measured else None, "plan": None}}


pytestmark = pytest.mark.ui

SID = "cf-done"
M1, M2 = "FEA, static stress", "figure out a good mesh"
STILL_1 = ("Static stress FEA, got it. I'm still reading your part; it has a lot of open edges, so give me about a "
           "minute. I'll put the plan up as soon as it's read.")
STILL_2 = ("I'll size the mesh from the walls and features once the part is read; the plan will say the element "
           "size for each.")
PLAN = ("Your part is read: one solid, 200 × 100 × 100 mm, thinnest wall 1.2 mm. Plan: static stress, second-order "
        "tets, 4 mm overall, 1 mm on the fillets and holes. Press Proceed to mesh it.")
CARD = {"id": "c1", "revision": 1, "title": "Static stress mesh", "state": "waiting", "kind": "plan",
        "can_approve": True, "rows": [["Analysis", "Static stress"], ["Elements", "Second-order tets"],
                                      ["Size", "4 mm, 1 mm on fillets and holes"]]}
#: the server's refusal of a confirm while the part is still measured (application/geometry_confirmation)
STILL_MEASURING = ("Still measuring your part: its walls and the clean check are not in yet. It goes on by itself "
                   "in 41 s at most, with or without them.")
GONE = ("Checked in", "Confirmed", "Finishing my answer", "Reading your message", "Sends when Opus finishes",
        "Iterating", "Triangulating", "Pondering", "Meshing…", "Reading the part", "Measuring the walls", "Go on.")


def _phases() -> dict:
    """The check as the server serves it at each point: just uploaded (no purpose said yet: no route, the part alone);
    FEA said while the part is still read; read; and confirmed (the stage's facts sent on by itself)."""
    reading = {"state": "running", "live": True, "current": "Measuring the walls and hot spots…"}
    a = {"status": "scouted", "opus": True, "check_mode": "fea", "skin": True, "named": False, "route": "",
         "progress": {"state": "running", "live": True, "current": "Reading the part…"},
         "proposal": {"part": "bracket", "input_kind": "solid-body", "size_mm": [200.0, 100.0, 100.0], "unit": "mm",
                      "unit_basis": "file", "notes": [], "openings": [], "faces": [], "holes": []}}
    b = {**_check(measured=False, progress=reading), "status": "scouted", "opus": True, "check_mode": "fea"}
    c = {**_check(), "opus": True, "check_mode": "fea",
         "progress": {"state": "done", "live": False, "current": "Checked in 41 s"}}
    d = {**copy.deepcopy(c), "confirmed": {"fea_mesh_as": "solid"}}
    return {"A": a, "B": b, "C": c, "D": d}


# THE STAND-IN SERVER. Sends answer at once with their own key (k1, k2); the reply route answers C.replies[key]; the
# check answers C.phases[C.phase]; the card slot answers {card, part_reading}. A sampler counts the marks every few ms
# (and on every change of the chat), each sample tagged with the test's phase (C.tag).
SETUP = r"""(async () => {
  const S = __SID__, PH = __PH__, SKIN = __SKIN__, THICK = __THICK__, HEALTH = __HEALTH__, GONE_MSG = __REFUSE__;
  const json = (x, s) => Promise.resolve(new Response(JSON.stringify(x),
    {status: s || 200, headers: {'Content-Type': 'application/json'}}));
  const C = window.__CF = {S, sockets: [], sent: [], replies: {}, n: 0, phases: PH, phase: 'A', confirms: 0,
                           refused: 0, uploads: 0, checks: 0, card: null, reading: {state: 'running', why: '', seconds: 0},
                           tag: 'idle', samples: [], t: {}};
  const real = window.__realFetch || (window.__realFetch = window.fetch.bind(window));
  window.fetch = (u, o = {}) => {
    const s = String(u);
    if (s.includes('/api/v1/ws/chat-ticket')) return json({ticket: 't1', expires_in_seconds: 30});
    if (s.endsWith('/api/v1/chat/message')) {
      const text = JSON.parse(o.body).content;
      C.sent.push(text);
      // the user's words settle the purpose: the check's route is FEA from now on (fea_check.stage_route)
      if (/\bFEA\b/.test(text) && C.phase === 'A') C.phase = 'B';
      return json({session_id: S, reply: '', reply_later: true, engineer_reply: 'k' + (++C.n)});
    }
    if (s.includes('/api/v1/chat/engineer/' + S + '/')) {
      const key = decodeURIComponent(s.split('/').pop().split('?')[0]);
      return json(C.replies[key] || {status: 'queued'});
    }
    if (s.includes('/api/v1/chat/card/' + S)) return json({card: C.card, part_reading: C.reading});
    if (s.includes('/api/v1/upload/step-file')) {
      C.uploads += 1;
      return json({session_id: S, step_filename: 'bracket.step', intake_greeting: 'Got your part.'});
    }
    if (s.includes('/api/v1/geometry/' + S + '/check/skin')) return json(SKIN);
    if (s.includes('/api/v1/geometry/' + S + '/check/edge-health')) return json(HEALTH);
    if (s.includes('/api/v1/geometry/' + S + '/check/thickness')) return json(THICK);
    if (s.includes('/api/v1/geometry/' + S + '/check/confirm')) {
      if (C.phase !== 'C' && C.phase !== 'D') { C.refused += 1; return json({detail: GONE_MSG}, 409); }
      C.confirms += 1; C.phase = 'D';
      return json({ok: true, message: 'GEOMETRY CHECK (confirmed): a solid part for structural analysis (FEA).', next: null});
    }
    if (s.match(new RegExp('/api/v1/geometry/' + S + '/check(\\?|$)'))) { C.checks += 1; return json(C.phases[C.phase]); }
    return real(u, o);
  };
  class FakeSocket {
    constructor(url) { this.url = url; C.sockets.push(this); setTimeout(() => this.onopen && this.onopen(), 0); }
    close() { if (this.closed) return; this.closed = true; this.onclose && this.onclose(); }
    push(d) { this.onmessage && this.onmessage({data: JSON.stringify(d)}); }
  }
  window.WebSocket = FakeSocket;
  C.push = (d) => C.sockets[C.sockets.length - 1].push(d);
  const cc = document.getElementById('cc');
  const sample = () => C.samples.push([performance.now(), document.querySelectorAll('.tk').length, C.tag]);
  new MutationObserver(sample).observe(document.body, {childList: true, subtree: true});
  setInterval(sample, 4);
  // FIRST SIGN: Enter on the first message -> the first mark in the chat
  document.getElementById('chat-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && C.t.enter1 == null) C.t.enter1 = performance.now(); }, {capture: true});
  new MutationObserver((_, o) => { if (C.t.enter1 != null && cc.querySelector('.tk')) {
    C.t.mark1 = performance.now(); o.disconnect(); } }).observe(cc, {childList: true, subtree: true});
  (await import('/static/js/shell/composer.js')).setEngineerPoll(150);
  return true;
})()"""

# the conversation as a person reads it, top to bottom: "U:" a message, "A:" Opus's words, "MARK" the thinking mark,
# "STEPS:" a turn's group summary (its state: open / closed); hidden places left out
READ = r"""(() => [...document.getElementById('cc').children].filter((e) => e.checkVisibility()).map((e) => {
  const w = (n) => (n ? n.innerText.replace(/[\u00a0\u202f]/g, ' ').replace(/\s+/g, ' ').trim() : '');
  if (e.classList.contains('user')) return 'U:' + w(e.querySelector('.bub'));
  const bits = [];
  if (e.querySelector(':scope > .tk')) bits.push('MARK');
  const g = e.querySelector(':scope > .ag-steps');
  if (g) bits.push('STEPS' + (g.open ? '(open)' : '') + ':' + w(g.querySelector('summary')));
  const t = e.querySelector(':scope > .txt, :scope > .ag-text');
  if (t && w(t)) bits.push('A:' + w(t));
  const rest = w(e).replace(w(g), '').replace(t ? w(t) : '', '').trim();
  if (rest) bits.push('OTHER:' + rest);
  return bits.join(' | ') || ('EMPTY:' + e.className);
}))()"""

#: the message the one mark stands under, "" when there is no mark (several: "MANY")
MARK_UNDER = r"""(() => { const m = document.querySelectorAll('.tk'); if (m.length > 1) return 'MANY';
  if (!m.length) return ''; let e = m[0].closest('#cc > *'); if (!e) return 'OUTSIDE';
  for (let p = e.previousElementSibling; p; p = p.previousElementSibling)
    if (p.classList.contains('user')) return p.querySelector('.bub').innerText.trim();
  return 'NONE'; })()"""

PANEL = r"""(() => {
  const st = document.getElementById('gstage-' + window.__CF.S); if (!st) return null;
  const root = st.querySelector('.fea-panel'), bar = st.querySelector(':scope > .v-bar');
  const txt = (e) => e ? e.textContent.replace(/\s+/g, ' ').trim() : null;
  const shown = (e) => !!e && !e.closest('[hidden]') && e.getClientRects().length > 0;
  const said = (e) => { const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT), out = [];
    for (let n = w.nextNode(); n; n = w.nextNode()) if (shown(n.parentElement) && n.textContent.trim()) out.push(n.textContent.trim());
    return out.join(' '); };
  const out = {fea: st.classList.contains('fea-stage'), glass: !!bar && bar.classList.contains('v-glass') && shown(bar),
               blur: bar ? getComputedStyle(bar).backdropFilter : ''};
  if (!root) return out;
  const status = root.querySelector('.fea-reading');
  return {...out, title: txt(root.querySelector('.fea-title')), chip: txt(root.querySelector('.fea-tag')),
    rows: Object.fromEntries([...root.querySelectorAll('.fea-facts .rc-row')].filter(shown)
      .map((r) => [txt(r.querySelector('.rc-k')), said(r.querySelector('.rc-v'))])),
    groups: [...root.querySelectorAll('.fea-spot-group')].filter(shown).map((g) => [txt(g.querySelector('.fea-grp-t')),
      Number(txt(g.querySelector('.fea-spot-n'))), txt(g.querySelector('.fea-spot-sum'))]),
    status: shown(status) ? txt(status) : '', text: said(root)};
})()"""

CARD_SLOT = r"""(() => { const el = document.getElementById('live-card'); if (!el || !el.checkVisibility()) return null;
  return {mode: el.dataset.mode, state: el.dataset.state || '', title: (el.querySelector('.lc-title') || {}).textContent || '',
          buttons: [...el.querySelectorAll('button')].filter((b) => b.checkVisibility() && !b.classList.contains('lc-head') && !b.classList.contains('lc-name'))
            .map((b) => [b.textContent.trim(), b.disabled]),
          text: el.innerText.replace(/\s+/g, ' ').trim(), inChat: !!el.closest('#cc')}; })()"""


def _enter(live, *texts, tag=None):
    """Typed in the box and sent with Enter, as a person would - several, one right after the other. `tag`: what the marks
    are counted under from the same moment on (set before, a count in between found no mark yet)."""
    live.evaluate((f"window.__CF.tag = {json.dumps(tag)};" if tag else "") + """(() => { const i = document.getElementById('chat-input');
      for (const t of __T__) { i.focus(); i.value = t; i.dispatchEvent(new Event('input', {bubbles: true}));
        i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true})); } })()"""
                  .replace("__T__", json.dumps(list(texts))))


def _push(live, d, tag=None):
    live.evaluate((f"window.__CF.tag = {json.dumps(tag)};" if tag else "") + f"window.__CF.push({json.dumps(d)})")


def _end(live, key, reply, tag=None, **more):
    """The turn ends: its checked reply is on its route, and the socket says so."""
    live.evaluate(f"window.__CF.replies[{json.dumps(key)}] = {json.dumps({'status': 'done', 'reply': reply, **more})}")
    _push(live, {"key": key, "status": "done"}, tag)


def _tag(live, tag):
    live.evaluate(f"window.__CF.tag = {json.dumps(tag)}")


def _stream(live, key, text, tag, thought_s, mid=None):
    """The reply written into the socket a few words at a time; `mid` is called halfway (the words part-written)."""
    words = text.split(" ")
    for n in (3, len(words) // 2, len(words)):
        _push(live, {"key": key, "status": "live", "text": " ".join(words[:n]), "thought_s": thought_s}, tag)
        live.settle(0.15)
        if mid and n == len(words) // 2:
            live.wait_for("document.querySelector('#cc .ag-text') && document.querySelector('#cc .ag-text').innerText"
                          f".includes({json.dumps(' '.join(words[:n])[-15:])})", what="the words halfway")
            mid()


def _shot(live, name):
    live.settle(0.4)
    path = screenshot(live, name)
    print(f"screenshot: {path}", flush=True)
    return path


def test_the_done_bar_one_upload_two_quick_messages_one_mark_streamed_replies_the_card_and_the_glass_panel(live):
    set_viewport(live)
    problems: list[str] = []          # what the product does wrong, collected so every step is still seen and shot

    def check(ok, what):
        if not ok:
            problems.append(what)
            print(f"PRODUCT: {what}", flush=True)

    ph = _phases()
    assert live.evaluate(SETUP.replace("__SID__", json.dumps(SID)).replace("__PH__", json.dumps(ph))
                         .replace("__SKIN__", json.dumps(_skin())).replace("__THICK__", json.dumps(_thickness()))
                         .replace("__HEALTH__", json.dumps(_clean())).replace("__REFUSE__", json.dumps(STILL_MEASURING)),
                         timeout=60) is True

    # ---- 1. THE UPLOAD: one line, "Got your part."; the part on the stage, the reading said on its panel
    live.evaluate("""(() => { const i = document.getElementById('step-file-input');
      const dt = new DataTransfer(); dt.items.add(new File(['ISO-10303-21;'], 'bracket.step'));
      i.files = dt.files; i.dispatchEvent(new Event('change')); })()""")
    live.wait_for("window.__CF.uploads === 1 && window.__CF.checks >= 1", timeout=15, what="the upload and the check")
    live.wait_for(f"!!document.getElementById('gstage-{SID}')", timeout=30, what="the part on the stage")
    live.settle(1.5)
    seen = live.evaluate(READ)
    assert seen == ["A:Got your part."], seen
    assert live.evaluate("document.querySelectorAll('.tk').length") == 0
    p1 = live.evaluate(PANEL)
    print(f"panel after upload: {json.dumps({k: v for k, v in (p1 or {}).items() if k != 'text'})}", flush=True)
    check(bool(p1 and not p1.get("glass")), f"a panel stands beside the part (Areen, 22 Dec: none) - got {p1}")
    _shot(live, "done_1_upload.png")

    # ---- 2. TWO QUICK MESSAGES: both bubbles at once, in order, on the right; ONE mark, under the first
    _enter(live, M1, M2, tag="thinking1")
    live.wait_for("window.__CF.sent.length === 2", what="both messages sent")
    live.wait_for("window.__CF.t.mark1 != null", timeout=3, what="the first mark")
    seen = live.evaluate(READ)
    assert seen == ["A:Got your part.", f"U:{M1}", "MARK", f"U:{M2}"], seen
    assert live.evaluate(MARK_UNDER) == M1
    right = live.evaluate("""[...document.querySelectorAll('#cc > .user .bub')].map((b) => {
      const r = b.getBoundingClientRect(), c = document.getElementById('cc').getBoundingClientRect();
      return (c.right - r.right) < (r.left - c.left); })""")
    assert right == [True, True], right
    live.wait_for("window.__CF.sockets.length >= 1 && !!window.__CF.sockets[window.__CF.sockets.length - 1].onmessage",
                  what="the chat socket")
    # the user's words said FEA: the next poll of the check opens the part's FEA stage, the glass panel reading
    live.wait_for(f"!!document.querySelector('#gstage-{SID}.fea-stage .fea-panel')", timeout=12, what="the FEA stage")
    _shot(live, "done_2_two_sent.png")
    p2 = live.evaluate(PANEL)
    assert not p2["glass"], p2

    # ---- 3. THE FIRST TURN: thinking, a step, then the reply streams; the mark goes as the text starts
    _push(live, {"key": "k1", "status": "thinking"})
    _push(live, {"key": "k1", "status": "thinking", "doing": "Looked at the part"})
    live.settle(0.3)
    assert live.evaluate(MARK_UNDER) == M1
    def halfway():
        assert live.evaluate("document.querySelectorAll('.tk').length") == 0       # the mark went as the text started
        s3 = live.evaluate(READ)
        assert s3[2].startswith("STEPS:Thought for 4 s | A:Static stress FEA, got it.") and s3[3] == f"U:{M2}", s3
        assert not s3[2].endswith(STILL_1), s3                                     # part-written
        _shot(live, "done_3_first_streaming.png")
    _stream(live, "k1", STILL_1, "streaming1", 4, mid=halfway)
    live.wait_for("document.querySelector('#cc .ag-text') && document.querySelector('#cc .ag-text').innerText"
                  f".includes({json.dumps(STILL_1[-20:])})", what="the first reply streamed in")
    assert live.evaluate("document.querySelectorAll('.tk').length") == 0
    _end(live, "k1", STILL_1, "gap", steps=["Looked at the part"], thought_s=4)
    live.wait_for("[...document.querySelectorAll('#cc > .im.assistant > .txt')].some((t) => t.innerText.includes("
                  f"{json.dumps(STILL_1[-20:])}))", what="the first reply settled")
    live.settle(0.5)

    # ---- 4. THE SECOND TURN STARTS: the mark moves under the second message (measured from the push)
    live.evaluate(r"""(() => { const C = window.__CF, cc = document.getElementById('cc'); C.tag = 'thinking2';
      const under = () => { const m = cc.querySelector('.tk'); if (!m) return false;
        const e = m.closest('#cc > *'), p = e && e.previousElementSibling;
        return !!p && p.classList.contains('user') && p.innerText.trim() === __M2__; };
      const o = new MutationObserver(() => { if (C.t.moved == null && under()) { C.t.moved = performance.now(); o.disconnect(); } });
      o.observe(cc, {childList: true, subtree: true});
      C.t.push2 = performance.now();
      C.push({key: 'k2', status: 'thinking'});
      if (under()) { C.t.moved = performance.now(); o.disconnect(); } })()""".replace("__M2__", json.dumps(M2)))
    live.wait_for("window.__CF.t.moved != null", timeout=3, what="the mark under the second message")
    _push(live, {"key": "k2", "status": "thinking", "doing": "Read the walls measured so far"})
    live.settle(0.3)
    assert live.evaluate(MARK_UNDER) == M2
    seen = live.evaluate(READ)
    assert seen[:3] == ["A:Got your part.", f"U:{M1}", f"STEPS:Thought for 4 s | A:{STILL_1}"], seen
    assert seen[3] == f"U:{M2}" and seen[4].startswith("MARK | STEPS(open):Working… ") and len(seen) == 5, seen
    _shot(live, "done_4_second_thinking.png")
    _stream(live, "k2", STILL_2, "streaming2", 3)
    assert live.evaluate("document.querySelectorAll('.tk').length") == 0
    _end(live, "k2", STILL_2, "gap", steps=["Read the walls measured so far"], thought_s=3)
    live.wait_for(f"document.getElementById('cc').innerText.includes({json.dumps(STILL_2[-25:])}) && "
                  "!document.querySelector('#cc .ag-turn')", what="the second reply settled")
    _shot(live, "done_5_still_reading_answers.png")
    held = live.evaluate("(async () => (await import('/static/js/shell/composer.js')).liveCard())()")
    assert held is None, held                     # no card before the plan

    # ---- 5. THE READING ENDS: Opus goes on by itself (a turn nobody typed) with the plan and the card
    live.evaluate("""(() => { const C = window.__CF; C.phase = 'C'; C.tag = 'thinking3';
      C.reading = {state: 'done', why: '', seconds: 41, reply_key: 'w1'};
      C.push({key: 'w1', status: 'thinking', unasked: true}); })()""")
    live.wait_for("document.querySelector('#cc > :last-child .tk')", what="the continuation's mark at the bottom")
    _push(live, {"key": "w1", "status": "thinking", "doing": "Wrote the plan"})
    live.settle(0.3)
    assert live.evaluate("document.querySelectorAll('.tk').length") == 1
    _stream(live, "w1", PLAN, "streaming3", 5)
    live.evaluate(f"window.__CF.card = {json.dumps(CARD)}")
    _end(live, "w1", PLAN, "after", steps=["Wrote the plan"], thought_s=5, card=CARD)
    live.wait_for("document.getElementById('cc').innerText.includes('Press Proceed') && !document.querySelector('#cc .ag-turn')",
                  what="the plan settled")
    live.wait_for("document.getElementById('live-card') && document.getElementById('live-card').dataset.mode === 'card'",
                  timeout=5, what="the card")
    # the part panel shows the read facts (the next poll of the check, then the facts sent on by themselves)
    live.wait_for(f"(() => {{ const r = document.querySelector('#gstage-{SID} .fea-reading'); "
                  f"return !!document.querySelector('#gstage-{SID} .fea-spot-group') && (!r || r.hidden); }})()",
                  timeout=15, what="the read facts on the panel")
    live.wait_for("window.__CF.confirms >= 1", timeout=20, what="the stage's facts sent on by themselves")
    live.settle(1.0)
    card = live.evaluate(CARD_SLOT)
    assert card and card["mode"] == "card" and card["title"] == "Static stress mesh" and not card["inChat"], card
    # Proceed can be pressed; the card's Save is there, quiet - nothing was changed on it (Save, then Proceed)
    assert card["buttons"] == [["", False], ["Save", True], ["Proceed", False]], card
    assert not live.evaluate(PANEL)["glass"]
    _shot(live, "done_6_plan_card.png")

    # ---- THE FINAL CHAT: exactly this, and nothing else
    seen = live.evaluate(READ)
    assert seen == ["A:Got your part.",
                    f"U:{M1}", f"STEPS:Thought for 4 s | A:{STILL_1}",
                    f"U:{M2}", f"STEPS:Thought for 3 s | A:{STILL_2}",
                    f"STEPS:Thought for 5 s | A:{PLAN}"], seen
    groups = live.evaluate("""[...document.querySelectorAll('#cc > .im.assistant')].filter((e) => e.checkVisibility())
      .map((e) => [...e.querySelectorAll('details.ag-steps')].map((d) => [d.open, d.querySelectorAll('.ag-line').length]))""")
    assert groups == [[], [[False, 1]], [[False, 1]], [[False, 1]]], groups
    text = live.evaluate("document.getElementById('cc').innerText")
    for gone in GONE:
        assert gone not in text, (gone, text)
    assert text.count("Got your part.") == 1 and text.count("Your part is read") == 1, text
    assert live.evaluate("document.querySelectorAll('#cc .gp, #cc .gp-row, #check-progress, #cc .wsx-mark').length") == 0
    assert live.evaluate("window.__CF.sent") == [M1, M2]          # nothing sent for the user

    # ---- ONE MARK AT A TIME: every sample, and exactly one in each stretch where Opus was thinking
    samples = live.evaluate("window.__CF.samples")
    by: dict[str, list[int]] = {}
    for _, n, tag in samples:
        by.setdefault(tag, []).append(n)
    summary = {t: {"samples": len(v), "min": min(v), "max": max(v)} for t, v in by.items()}
    print(f"mark samples: {json.dumps(summary)}", flush=True)
    assert max(n for _, n, _ in samples) <= 1, summary
    for t in ("thinking1", "thinking2", "thinking3"):
        assert by.get(t) and len(by[t]) >= 20 and set(by[t]) == {1}, (t, summary)
    for t in ("streaming1", "streaming2", "streaming3", "after"):
        assert set(by.get(t, [0])) == {0}, (t, summary)

    # ---- THE NUMBERS, measured in the page
    t = live.evaluate("window.__CF.t")
    timings = {"enter_to_first_mark_ms": round(t["mark1"] - t["enter1"], 2),
               "thinking_push_to_mark_moved_ms": round(t["moved"] - t["push2"], 2),
               "mark_samples": summary}
    print(f"\nENTER -> FIRST MARK (message 1): {timings['enter_to_first_mark_ms']} ms", flush=True)
    print(f"THINKING PUSH -> MARK MOVED (message 2): {timings['thinking_push_to_mark_moved_ms']} ms", flush=True)
    SHOTS.mkdir(parents=True, exist_ok=True)
    (SHOTS / "done_timings.json").write_text(json.dumps(timings, indent=2))
    assert timings["enter_to_first_mark_ms"] < 1000 and timings["thinking_push_to_mark_moved_ms"] < 1000, timings
    print(f"confirm refused while reading: {live.evaluate('window.__CF.refused')}, "
          f"confirmed: {live.evaluate('window.__CF.confirms')}", flush=True)
    assert_clean(live, "the done bar's page")
    assert not problems, "the product does not meet the done bar:\n  " + "\n  ".join(problems)
