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
  return { text: e.textContent, inBar: e.parentElement.id === 'input-bar', inChat: !!e.closest('#cc, #stage'),
           above: r.bottom <= b.top + 1 && b.top - r.bottom < 24, lines: Math.round(r.height / parseFloat(cs.lineHeight || 16)),
           font: cs.fontSize, colour: cs.color, faint: getComputedStyle(document.documentElement).getPropertyValue('--text-faint'),
           title: e.title, count: document.querySelectorAll('#box-reading').length,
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
