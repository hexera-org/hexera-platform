# Responsibility: Verify the part read's progress above the chat box (Areen, 21 Dec): while the geometry check reads the
#                 part, ONE quiet line just above the message box says the check's own step and time ("Reading your
#                 part · measuring the shape · 6 min"), in the Working line's look; it follows the read, says when it
#                 is slow and when it stops by itself, and goes once the read is done. It is never in the conversation.
# Boundaries: the page's own wiring (shell/composer.js watchGeometryCheck -> shell/reading_line.js); the progress views
#             are the server's own (application/geometry_progress.progress_view). Only the network is stood in for.
from __future__ import annotations

import json

import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

T0 = 1000.0


def _view(now: float, current: str = "measuring", steps: dict | None = None) -> dict:
    from meshpipeline.application import geometry_progress as G
    stored = {"status": "pending", "written_at": T0}
    rec = {"scout": {"marker": T0, "picked_at": T0 + 2, "current": current, "work": {},
                     "steps": steps or {"reading": {"at": T0 + 2, "end": T0 + 40}, current: {"at": T0 + 40}}}}
    return G.progress_view(stored, None, rec, now=now, scout_limit_s=1800, naming_limit_s=1800, fea=True)


def _done() -> dict:
    from meshpipeline.application import geometry_progress as G
    stored = {"status": "ready", "written_at": T0, "seconds": 400.0}
    return G.progress_view(stored, {"requested_at": T0}, None, now=T0 + 500, scout_limit_s=1800, naming_limit_s=1800,
                           fea=True)


_LINE = """(() => { const e = document.getElementById('box-reading'), box = document.getElementById('input-inner');
  if (!e) return null;
  const r = e.getBoundingClientRect(), b = box.getBoundingClientRect(), cs = getComputedStyle(e);
  const turn = document.querySelector('.ag-steps > summary');
  return { text: e.querySelector('.br-words').textContent, stop: e.querySelector('.br-stop').textContent, inBar: e.parentElement.id === 'input-bar', inChat: !!e.closest('#cc, #stage'),
           above: r.bottom <= b.top + 1 && b.top - r.bottom < 24, lines: Math.round(r.height / parseFloat(cs.lineHeight || 16)),
           font: cs.fontSize, colour: cs.color, faint: getComputedStyle(document.documentElement).getPropertyValue('--text-faint'),
           title: e.querySelector('.br-words').title, count: document.querySelectorAll('#box-reading').length,
           leftAligned: Math.abs(r.left - b.left) <= 1 }; })()"""


def test_the_read_says_its_step_above_the_chat_box_and_goes_when_done(live):
    from _shots import screenshot, set_viewport
    sid = "reading-line"
    phases = [_view(T0 + 20, "reading", {"reading": {"at": T0 + 2}}), _view(T0 + 400), _done()]
    set_viewport(live, 1440, 900)
    live.evaluate("""(async () => {
      const json = (x) => Promise.resolve(new Response(JSON.stringify(x), {status: 200, headers: {'Content-Type': 'application/json'}}));
      const P = __P__; window.__phase = 0;
      const real = window.fetch.bind(window);
      window.fetch = (u, o) => {
        const s = String(u);
        if (s.endsWith('/geometry/__S__/check')) {
          const p = P[window.__phase];
          return json({status: window.__phase < 2 ? 'pending' : 'ready', named: window.__phase >= 2, skin: false,
                       pictures: [], route: 'fea', opus: true, progress: p});
        }
        return real(u, o);
      };
      const st = await import('/static/js/core/state.js');
      st.set.sessionId('__S__');
      const c = await import('/static/js/shell/composer.js');
      c.enableInput();
      window.__watch = c.watchGeometryCheck('__S__');
    })()""".replace("__P__", json.dumps(phases)).replace("__S__", sid), timeout=60)
    try:
        live.wait_for("!!document.getElementById('box-reading')", timeout=30, what="the reading line")
        first = live.evaluate(_LINE)
        assert first["text"] == "Reading your part · reading your CAD · 18 s", first
        assert first["inBar"] and not first["inChat"] and first["above"] and first["count"] == 1, first
        # the Working line's look (css/chat.css .ag-steps): its size and its faint ink
        assert first["font"] == "12.5px" and first["lines"] == 1, first
        # the read moves on: the next step, its time, and that it will stop by itself (the server's own minutes)
        live.evaluate("window.__phase = 1")
        live.wait_for("document.getElementById('box-reading').textContent.includes('measuring')", timeout=15,
                      what="the line to follow the read")
        second = live.evaluate(_LINE)
        assert second["text"] == "Reading your part · measuring the shape · 6 min · stops itself within 24 min", second
        assert "stop by itself within 24 min" in second["title"] and second["lines"] == 1, second
        screenshot(live, "reading_line_1440x900.png")
        screenshot(live, "reading_line_1440x900_box.png", "#input-bar")
        # nothing of it in the conversation
        assert live.evaluate("!(document.getElementById('stage').textContent || '').includes('Reading your part')")
        # done: the line goes, the watch goes on
        live.evaluate("window.__phase = 2")
        live.wait_for("!document.getElementById('box-reading')", timeout=15, what="the line to go once the read is done")
        assert_clean(live, "the reading line")
    finally:
        live.evaluate("(async () => (await import('/static/js/core/state.js')).set.sessionId('other'))()")


def test_stop_quits_the_reading_and_an_upload_on_its_way(live):
    """Areen, 22 Dec: "if it takes too long or something is broken now you can't quit it". Stop ends the reading on the
    server and gives a new part's page - also when the check says nothing at all; while the file is still on its way it
    frees the page at once, and that part's reading is stopped when the server has it."""
    got = live.evaluate("""(async () => {
      const json = (x, s = 200) => Promise.resolve(new Response(JSON.stringify(x), {status: s, headers: {'Content-Type': 'application/json'}}));
      const real = window.fetch.bind(window), out = {stops: []};
      let land, refuse = true;
      window.fetch = (u, o) => {
        const s = String(u);
        if (s.endsWith('/check/stop')) { out.stops.push(s.split('/').at(-3)); return refuse ? json({detail: 'Please press Stop again.'}, 503) : json({ok: true}); }
        if (s.includes('/upload/step-file')) return new Promise((r) => { land = () => json({session_id: 'late', step_filename: 'a.step'}).then(r); });
        return real(u, o);
      };
      const R = await import('/static/js/shell/reading_line.js');
      const st = await import('/static/js/core/state.js');
      const c = await import('/static/js/shell/composer.js');
      const line = () => { const e = document.getElementById('box-reading'); return e && e.querySelector('.br-words').textContent; };
      const press = async () => { document.querySelector('#box-reading .br-stop').click(); await new Promise((r) => setTimeout(r, 250)); };
      const wait = async (f) => { for (let i = 0; i < 100 && !f(); i++) await new Promise((r) => setTimeout(r, 50)); };
      st.set.sessionId(null);
      const input = document.getElementById('step-file-input'), dt = new DataTransfer();
      dt.items.add(new File(['x'], 'a.step')); input.disabled = false; input.files = dt.files;
      input.dispatchEvent(new Event('change', {bubbles: true}));
      await wait(() => land);
      out.up = line(); await press(); out.after = line();
      refuse = false; land(); await wait(() => out.stops.length); out.late = [...out.stops]; out.sid = st.get.sessionId();
      // being read, and the check says nothing: the line and its Stop stand
      st.set.sessionId('stuck'); R.showPart({state: 'running', seconds: 700});
      out.reading = line();
      // what is being done is said with it: the check's own step while it has one, else the reading's
      R.showPart({state: 'running', seconds: 700, step: 'joining the parts'}); out.step = line();
      R.showReading({live: true, state: 'running', current: '', elapsed_s: 9}, 'stuck'); out.both = line();
      R.showReading({live: true, state: 'running', current: 'Measuring the shape…', elapsed_s: 9}, 'stuck'); out.check = line();
      R.showReading(null, 'stuck');
      // a refused stop is said, and can be pressed again
      refuse = true; await press(); out.refused = line();
      R.showPart(null); out.gone = line(); st.set.sessionId('other');
      return out;
    })()""", timeout=60)
    assert got["up"] == "Uploading your part" and got["after"] is None, got
    assert got["late"] == ["late"] and got["sid"] is None, got
    assert got["reading"] == "Reading your part · 11 min" and got["stops"][-1] == "stuck", got
    assert got["refused"] == "Please press Stop again." and got["gone"] is None, got
    assert got["step"] == "Reading your part · joining the parts · 11 min", got
    assert got["both"] == "Reading your part · joining the parts · 9 s", got
    assert got["check"] == "Reading your part · measuring the shape · 9 s", got
