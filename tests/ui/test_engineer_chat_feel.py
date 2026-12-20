# Responsibility: Verify the chat-feel request (Areen, 15 Dec) in the page: the engineer's reply reads as formatted
# text (paragraphs, real bullet and numbered lists, bold, a table; never raw HTML, never " - **X:**" run into one
# line); a whole reply is typed out quickly; a reopened conversation shows a reply whole. (The turn as it is worked
# on - the mark, the steps, the streamed words - is test_chatflow_chat.py's.)
# Boundaries: the page's own wiring (render/stage.js, render/reveal.js, core/format.js mdChat).
from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.ui

REPLY = ("The plate is meshed with 20,402 quadratic tetrahedra, which have 36,016 nodes. - **Plate:** median 1.67 mm."
         " - **Holes:** 0.60 mm.\n\n"
         "What changed:\n1. Holes finer\n2. Plate *coarser*\n\n"
         "| Where | Target | Measured |\n|---|---|---|\n| Holes | 0.6 mm | 0.60 mm |\n| Plate | 2 mm | 1.67 mm |\n\n"
         "<script>window.__RAN = 1</script><img src=x onerror=\"window.__RAN = 2\">")

def test_a_reply_reads_as_formatted_text_and_never_as_raw_html(live):
    got = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      const g = Stage.chat('assistant', __R__);
      const t = g.querySelector('.txt');
      // (the page writes "1.67 mm" with a no-break space: read with plain spaces)
      const P = (el) => el.innerText.replace(/[\u00a0\u202f]/g, ' ');
      return {lead: P(t.querySelector('p')),
              bullets: [...t.querySelectorAll('ul li')].map(P),
              bold: [...t.querySelectorAll('ul li strong')].map(P),
              numbered: [...t.querySelectorAll('ol li')].map(P),
              em: P(t.querySelector('ol em') || t),
              head: [...t.querySelectorAll('table thead th')].map(P),
              rows: [...t.querySelectorAll('table tbody tr')].map((r) => [...r.cells].map(P)),
              scripts: t.querySelectorAll('script, img').length, ran: window.__RAN || 0,
              flat: P(t).includes('nodes. - Plate'), text: P(t)};
    })()""".replace("__R__", json.dumps(REPLY)))
    assert got["lead"].startswith("The plate is meshed with 20,402") and not got["flat"], got
    assert got["bullets"] == ["Plate: median 1.67 mm.", "Holes: 0.60 mm."] and got["bold"] == ["Plate:", "Holes:"], got
    assert got["numbered"] == ["Holes finer", "Plate coarser"] and got["em"] == "coarser", got
    assert got["head"] == ["Where", "Target", "Measured"], got
    assert got["rows"] == [["Holes", "0.6 mm", "0.60 mm"], ["Plate", "2 mm", "1.67 mm"]], got
    # the reply's own markup is shown as words, never run
    assert got["scripts"] == 0 and got["ran"] == 0 and "<script>" in got["text"], got


def test_the_reveal_is_quick(live):
    took = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      const t0 = performance.now();
      const g = Stage.chat('assistant', __R__, undefined, {typed: true});
      await new Promise((r) => { const w = () => g.querySelector('.txt.typing') ? setTimeout(w, 20) : r(); w(); });
      return performance.now() - t0;
    })()""".replace("__R__", json.dumps(REPLY)))
    assert 400 < took < 2500, took


def test_a_reopened_conversation_shows_a_reply_whole(live):
    got = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      const g = Stage.chat('assistant', __R__);
      const t = g.querySelector('.txt');
      return {typing: t.classList.contains('typing'), rw: t.querySelectorAll('.rw').length,
              li: t.querySelectorAll('ul li').length};
    })()""".replace("__R__", json.dumps(REPLY)))
    assert got == {"typing": False, "rw": 0, "li": 2}, got
