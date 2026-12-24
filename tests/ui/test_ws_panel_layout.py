# Responsibility: NOTHING IN THE PIPELINE LIES ON ANYTHING ELSE (Areen, 22 Dec: "it's overlapping stuff"). On the real
#   page, every step of every kind of build (_pipeline_cases: solids, sheets, both, flat, flow outside and inside by
#   every mesher, failed, running, nothing kept) is opened and measured at five sizes of the window, with the chat open,
#   hidden and (at the narrow ones) dragged as wide as it goes, with its own values and with values of any length. Every
#   visible line of text and every picture is read back as the box the browser gave it, and:
#     - no line of text crosses another line, or leaves any box it is in (its row, its section, its column, the panel);
#     - no picture (its shadow included) covers another picture or a line of text, and none is too small to read;
#     - nothing is cut off unless it can be scrolled to; a line the spine shortens keeps its full words in its title;
#     - the numbers stand clear of the scroll bar, and the last line clear of the lower edge and of the hint under it;
#     - a long value reads from the left under its own words.
# Boundaries: the shipped page on the mock layer with the server's own graphs; the rules name no step, kind or part.
#   Pictures of the cases go to SHOTS_DIR (~/ui/shots/panel-layout).
from __future__ import annotations

import json
import os
from pathlib import Path

import _pipeline_cases as C
import pytest
from _shots import set_viewport
from conftest import assert_clean
from test_ws_pipeline_frame import PANE
from test_ws_plot_frame import _ready

pytestmark = pytest.mark.ui

SHOTS = Path(os.environ.get("SHOTS_DIR", str(Path.home() / "ui" / "shots" / "panel-layout")))
#: (1544 x 835 is the window of the 22 Dec screenshots)
SIZES = [(1280, 720), (1440, 900), (1544, 835), (1920, 1080), (2560, 1440)]
#: the chat dragged to its widest is measured where it leaves the pipeline the least room
WIDE_CHAT_UNDER = 1600
#: the builds that are also measured with values of any length: between them every kind of step
STRETCHED = ("solid_fixed", "sheets", "flow_outside", "flow_inside", "failed", "running_long", "running")

PROBE = r"""(() => {
  const PANE = () => document.querySelector('#workbench > .ws-pane[data-w=pipeline]');
  const EPS = 1.5, CLEAR = 6;
  const say = (t) => { const s = String(t).replace(/\s+/g, ' ').trim(); return s.length > 34 ? s.slice(0, 32) + '..' : s; };
  const box = (r) => ({ l: r.left, t: r.top, r: r.right, b: r.bottom });
  const meet = (a, b) => ({ l: Math.max(a.l, b.l), t: Math.max(a.t, b.t), r: Math.min(a.r, b.r), b: Math.min(a.b, b.b) });
  const real = (a) => a.r - a.l > EPS && a.b - a.t > EPS;
  const scrolls = (s) => /auto|scroll/.test(s.overflowX + s.overflowY);
  const clips = (s) => /auto|scroll|hidden|clip/.test(s.overflowX + s.overflowY);
  const seen = (el) => el.checkVisibility({ opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true });
  /** where a box is really shown, going out from the element `from`: `c` cut by every one that clips; `ctx` the nearest one that
   *  scrolls, and `k` as it is once scrolled to there (cut only by what clips inside it: a third line under a two-line
   *  limit has a box and is not shown) */
  function shownIn(from, r, pane) {
    let ctx = null, c = r, k = r;
    for (let e = from; e && e !== pane.parentElement; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (!clips(s)) continue;
      if (!ctx && scrolls(s)) ctx = e;
      c = meet(c, box(e.getBoundingClientRect()));
      if (!ctx) k = c;
    }
    return { ctx, c, k };
  }
  /** a box's shadow is part of the picture: how far it reaches beyond it */
  function shadowed(el, r) {
    const s = getComputedStyle(el), out = { ...r };
    const add = (text) => { const px = [...text.matchAll(/(-?[\d.]+)px/g)].map((m) => Number(m[1]));
      if (px.length < 3) return; const [x, y, blur, spread = 0] = px, k = blur + spread;
      out.l = Math.min(out.l, r.l + x - k); out.r = Math.max(out.r, r.r + x + k);
      out.t = Math.min(out.t, r.t + y - k); out.b = Math.max(out.b, r.b + y + k); };
    for (const m of s.filter.matchAll(/drop-shadow\(([^()]*(?:\([^()]*\)[^()]*)*)\)/g)) add(m[1]);
    if (s.boxShadow !== 'none') for (const part of s.boxShadow.split(/,(?![^(]*\))/)) if (!/inset/.test(part)) add(part);
    return out;
  }
  window.__layout = () => {
    const pane = PANE(), bad = [], put = (what, ...w) => bad.push([what, ...w.map(say)].join(' | '));
    // a line the spine shortens keeps its full words in its title
    const inPop = (e) => pop.contains(e), bare = (t) => String(t || '').replace(/[\s\u00b7]+/g, '');
    const titled = (e) => { const by = e.closest('[title]'); return !!by && bare(by.title).includes(bare(e.textContent)); };
    const work = pane.querySelector('.wpl-work'), on = work.classList.contains('is-sel');
    const panel = pane.querySelector('.wpl-panel'), pop = pane.querySelector('.wpl-pop'), hint = pane.querySelector('.wpl-hint');
    const win = { l: 0, t: 0, r: innerWidth, b: innerHeight };
    // ------------------------------------------------------------------------------------------ every line of text
    const lines = [], walk = document.createTreeWalker(pane, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) {
      const el = n.parentElement;
      if (!n.data.trim() || !seen(el)) continue;
      if (/^\s*(null|undefined|NaN|\[object Object\])\s*$/.test(n.data)) put('a word of the code on the page', n.data, '.' + el.parentElement.className);
      const fs = parseFloat(getComputedStyle(el).fontSize), rg = document.createRange();
      rg.selectNodeContents(n);
      for (const q of rg.getClientRects()) {
        if (q.width < 0.5 || q.height < 0.5) continue;
        const pad = Math.max(0, (q.height - fs) / 2);          // (the letters, not the room the font keeps round them)
        const r = { l: q.left, r: q.right, t: q.top + pad, b: q.bottom - pad };
        lines.push({ n, el, r, text: n.data, ...shownIn(el, r, pane) });
      }
    }
    // -------------------------------------------------------------------------------------------- every picture
    const plates = [];
    for (const el of work.querySelectorAll('.wpl-stagebox .sp-pic, .wpl-stagebox .sp-domain img, .wpl-panel img, .wpl-pic')) {
      if (!seen(el) || (el.matches('.wpl-pic') && !el.querySelector('img'))) continue;
      const own = box(el.getBoundingClientRect()), r = shadowed(el, own), img = el.matches('img') ? el : el.querySelector('img');
      if (own.r - own.l < 1 || own.b - own.t < 1) continue;
      plates.push({ el, r, own, text: 'picture ' + (el.dataset.node || el.className || el.alt), ...shownIn(el.parentElement, r, pane) });
      if (img && img !== el) {
        const i = box(img.getBoundingClientRect());
        if (i.l < own.l - EPS || i.r > own.r + EPS || i.t < own.t - EPS || i.b > own.b + EPS) put('a picture is larger than its plate', el.dataset.node);
      }
      if (el.matches('.wpl-stagebox .sp-pic')) {
        let dim = 1;
        for (let e = el; e && e !== pop; e = e.parentElement) {
          const s = getComputedStyle(e), m = /brightness\(([\d.]+)\)/.exec(s.filter);
          dim *= Number(s.opacity) * (m ? Number(m[1]) : 1);
        }
        const w = own.r - own.l, h = own.b - own.t;
        if (w < 60 || h < 44) put('a picture is too small to read', el.dataset.node, `${Math.round(w)} x ${Math.round(h)}`);
        if (dim < 0.55) put('a picture is too dark to read', el.dataset.node, dim.toFixed(2));
      }
    }
    // ------------------------------------------------------------------------------- nothing lies on anything else
    const over = (a, b) => (a.ctx === b.ctx ? meet(a.k, b.k) : meet(a.c, b.c));
    for (let i = 0; i < lines.length; i++) for (let j = i + 1; j < lines.length; j++) {
      const a = lines[i], b = lines[j];
      if (a.n === b.n || !real(a.c) && !real(b.c) && a.ctx !== b.ctx) continue;
      if (real(over(a, b))) put('text on text', a.text, b.text);
    }
    for (let i = 0; i < plates.length; i++) {
      for (let j = i + 1; j < plates.length; j++) {
        const a = plates[i], b = plates[j];
        if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
        if (real(over(a, b))) put('a picture on a picture', a.text, b.text);
      }
      for (const t of lines) if (!plates[i].el.contains(t.el) && real(over(plates[i], t))) put('a picture on text', plates[i].text, t.text);
    }
    // ------------------------------------------------------------- every line inside every box it is in, and reachable
    for (const t of lines) {
      for (let e = t.el; e && e !== pane; e = e.parentElement) {
        const s = getComputedStyle(e);
        if (s.display === 'inline' || s.display === 'contents') continue;
        const b = box(e.getBoundingClientRect());
        const right = e.clientWidth ? b.l + e.clientLeft + e.clientWidth : b.r;
        if (t.r.l < b.l - EPS || t.r.r > right + EPS) {
          // a shortened line of the spine is let through when its title holds the whole of it
          const cut = clips(s) && !scrolls(s) && !inPop(e) && titled(e);
          if (!cut) put('text leaves its box', t.text, '.' + String(e.className).split(' ')[0]);
          break;
        }
      }
      if (!t.ctx && !real(meet(t.r, win))) put('text off the window', t.text);
    }
    for (const e of pane.querySelectorAll('*')) {
      if (!seen(e) || !e.textContent.trim() || e.closest('svg')) continue;
      const s = getComputedStyle(e);
      const x = e.scrollWidth > e.clientWidth + 1 && /hidden|clip/.test(s.overflowX);
      const y = e.scrollHeight > e.clientHeight + 1 && /hidden|clip/.test(s.overflowY);
      if (!(x || y) || !e.clientWidth || e === work) continue;
      if (e.matches('.wpl-pipe') && !lines.some((t) => t.ctx === e && t.r.r > e.getBoundingClientRect().right + EPS)) continue;
      if (e === panel && !lines.some((t) => t.ctx === e && t.r.r > e.getBoundingClientRect().right + EPS)) continue;
      if (!inPop(e) && titled(e)) continue;
      put('cut off, and no way to scroll to it', '.' + String(e.className).split(' ')[0], e.textContent);
    }
    if (on) {
      // ------------------------------------------------------------------------------ the panel's right and lower edge
      const pr = panel.getBoundingClientRect(), bar = panel.offsetWidth - panel.clientWidth;
      const tall = panel.scrollHeight > panel.clientHeight + 1, inPanel = lines.filter((t) => panel.contains(t.el));
      if (tall) {
        const edge = pr.right - (bar > 0 ? bar : 10);
        for (const t of inPanel) if (t.r.r > edge - CLEAR) put('a number under the scroll bar', t.text);
      }
      if (inPanel.length) {
        const at = panel.scrollTop;
        const last = Math.max(...inPanel.map((t) => t.r.b)) + at - Math.max(0, panel.scrollHeight - panel.clientHeight);
        const end = tall ? last : Math.max(...inPanel.map((t) => t.r.b));
        if (end > pr.bottom - 12) put('the last line touches the lower edge', `${Math.round(pr.bottom - end)} px`);
        if (tall && !/gradient/.test(getComputedStyle(panel).maskImage)) put('the lower edge cuts a line through its middle', '.wpl-panel');
      }
      if (seen(hint)) {
        const under = hint.getBoundingClientRect().top - pr.bottom;
        if (under < 6) put('the hint sits on the panel', `${Math.round(under)} px`);
      }
      // --------------------------------------------------------------------- a long value reads from the left, under its words
      for (const row of panel.querySelectorAll('.sp-row')) {
        const k = row.querySelector('.sp-k'), v = row.querySelector('.sp-v');
        if (!k || !v || !seen(v) || row.classList.contains('sp-fact')) continue;
        const mine = inPanel.filter((t) => v.contains(t.el)), tops = [];
        for (const t of mine.sort((a, b) => a.r.t - b.r.t)) if (!tops.length || t.r.t - tops[tops.length - 1] > 6) tops.push(t.r.t);
        if (tops.length < 2) continue;
        const on = (y) => mine.filter((t) => Math.abs(t.r.t - y) <= 6), left = row.getBoundingClientRect().left;
        // (a quiet note may have the line under the value, at the row's left: the value itself is then the one line)
        while (tops.length > 1 && on(tops[tops.length - 1]).every((t) => t.el.closest('.sp-note') && t.r.l < left + 24)) tops.pop();
        if (tops.length < 2) continue;
        const firsts = tops.map((y) => Math.min(...on(y).map((t) => t.r.l)));
        if (Math.max(...firsts) - Math.min(...firsts) > 24) put('a long value is not in line on its left', v.textContent);
        else if (Math.min(...firsts) > row.getBoundingClientRect().left + 24) put('a long value is not under its words', v.textContent);
      }
      for (const cols of panel.querySelectorAll('.sp-cols')) {
        const cs = [...cols.children].map((e) => e.getBoundingClientRect());
        if (cs.length > 1 && Math.abs(cs[0].top - cs[1].top) < 2 && Math.min(...cs.map((q) => q.width)) < 220) put('two columns with no room for both', `${Math.round(cs[0].width)} px`);
      }
    }
    return { bad: [...new Set(bad)], lines: lines.length, pictures: plates.length };
  };
  /** everything that moves has stopped, and what the browser had to lay out again is laid out */
  window.__still = async () => {
    const frame = () => new Promise((r) => requestAnimationFrame(r));
    for (let i = 0; i < 3; i++) await frame();
    for (let i = 0; i < 40; i++) {
      const going = PANE().getAnimations({ subtree: true }).filter((a) => a.playState === 'running'
        && Number.isFinite(a.effect.getComputedTiming().endTime));
      if (!going.length) break;
      await Promise.all(going.map((a) => a.finished.catch(() => null)));
      await frame();
    }
    await frame();
    return true;
  };
  /** step `id` chosen, its pictures drawn (when this step or one before it has a picture) */
  window.__choose = async (id) => {
    const S = await import('/static/js/workspace/pipeline/stage_pictures.js');
    const li = PANE().querySelector(`.wpl-step[data-node="${CSS.escape(id)}"]`);
    if (!li) throw new Error('no step ' + id);
    li.click();
    const g = S.withDelivered(window.__graph), at = g.nodes.findIndex((n) => n.id === id);
    const has = g.nodes.slice(0, at + 1).some((n) => S.viewOf(n, !!g.live));
    const t0 = performance.now(), ok = () => { const i = PANE().querySelector('.wpl-stagebox .sp-big img'); return i && i.complete && i.naturalWidth; };
    while (has && !ok()) { if (performance.now() - t0 > 60000) throw new Error('no picture of ' + id); await new Promise((r) => setTimeout(r, 30)); }
    return has;
  };
  return true;
})()"""


def open_build(live, base_url, graph: dict, size=(1280, 720)) -> None:
    """The real page on the Pipeline of one build whose graph is `graph`."""
    set_viewport(live, *size)
    _ready(live, base_url)
    n = 14
    live.evaluate(f"""(() => {{ document.documentElement.dataset.viewport = 'charcoal';
      document.documentElement.dataset.theme = 'dark';
      window.__graph = {json.dumps({**graph, 'build': n})}; globalThis.__WS_GRAPHS__ = {{'{n}': window.__graph}}; return true; }})()""")
    live.evaluate(PROBE)
    live.evaluate(f"window.__reg.openWindow('pipeline', {{builds: [{n}]}})")
    live.wait_for(f"{PANE} && !{PANE}.hidden && {PANE}.querySelectorAll('.wpl-step').length === {len(graph['nodes'])}",
                  timeout=30, what="the spine of the build")
    live.evaluate("window.__still()")


def chat(live, how: str) -> None:
    """The chat "open" at its own width, "hidden", or "wide" (dragged as far as it goes), by the page's own switch and
    its own line between the chat and the work."""
    live.evaluate(f"""(() => {{ const app = document.getElementById('app'), hidden = app.classList.contains('wb-collapsed');
      const how = {json.dumps(how)}, edge = document.querySelector('.ws-chat-edge');
      if (hidden !== (how === 'hidden')) document.getElementById('wb-toggle').click();
      if (how === 'hidden') return true;
      const at = (t, x) => edge.dispatchEvent(new PointerEvent(t, {{ bubbles: true, button: 0, pointerId: 1, clientX: x }}));
      edge.setPointerCapture = () => {{}}; edge.releasePointerCapture = () => {{}};
      if (how === 'wide') {{ at('pointerdown', 0); at('pointermove', innerWidth); at('pointerup', innerWidth); }}
      else edge.dispatchEvent(new MouseEvent('dblclick', {{ bubbles: true }}));
      return true; }})()""")


def measure(live, graph: dict, *, nodes: list[str] | None = None, sizes=SIZES) -> tuple[list[str], int]:
    """Every step of the build, chosen and measured at each size with the chat open and hidden, and the spine alone:
    what is wrong (each with where it was seen), and how many boxes were looked at."""
    wrong: dict[str, list[str]] = {}
    looked = 0

    def look(where: str) -> None:
        nonlocal looked
        live.evaluate("window.__still()", timeout=60)
        # (as it opens, then with everything folded away opened too)
        for got in live.evaluate('''(async () => { const all = [...document.querySelectorAll('.wpl-panel details')], was = all.map((d) => d.open);
            const a = window.__layout(); if (was.every(Boolean)) return [a];
            all.forEach((d) => { d.open = true; }); await window.__still(); const b = window.__layout();
            all.forEach((d, i) => { d.open = was[i]; }); return [a, b]; })()''', timeout=90):
            looked += got["lines"] + got["pictures"]
            for b in got["bad"]:
                wrong.setdefault(b, []).append(where)

    def all_sizes(what: str) -> None:
        for size in sizes:
            set_viewport(live, *size)
            for how in ("open", "hidden", *(("wide",) if size[0] < WIDE_CHAT_UNDER else ())):
                chat(live, how)
                look(f"{what} at {size[0]}, chat {how}")
        chat(live, "open")

    all_sizes("the spine")
    for n in nodes or [n["id"] for n in graph["nodes"]]:
        set_viewport(live, *sizes[0])
        live.evaluate(f"window.__choose({json.dumps(n)})", timeout=90)
        all_sizes(n)
    return [f"{b}   [{len(w)}x: {'; '.join(w[:3])}]" for b, w in wrong.items()], looked


def shoot(live, name: str) -> Path:
    import _shots
    _shots.SHOTS = SHOTS
    live.evaluate("window.__still()", timeout=60)
    return _shots.screenshot(live, name)


def verdict(wrong: list[str], looked: int, least: int) -> None:
    assert looked >= least, f"only {looked} boxes were measured"
    assert not wrong, f"{len(wrong)} things lie on others, leave their box or cannot be reached:\n  " + "\n  ".join(wrong[:60])


@pytest.mark.parametrize("case", list(C.CASES))
def test_every_step_keeps_its_own_room(live, base_url, case):
    g = json.loads(json.dumps(C.CASES[case]()))
    open_build(live, base_url, g)
    wrong, looked = measure(live, g)
    verdict(wrong, looked, 40 * len(g["nodes"]))
    assert_clean(live, f"the Pipeline of {case}")


@pytest.mark.parametrize("case", STRETCHED)
def test_a_value_of_any_length_keeps_to_its_column(live, base_url, case):
    g = json.loads(json.dumps(C.stretched(C.CASES[case]())))
    open_build(live, base_url, g)
    wrong, looked = measure(live, g)
    verdict(wrong, looked, 40 * len(g["nodes"]))
    assert_clean(live, f"the Pipeline of {case}, long values")


def test_the_cases_hold_every_kind_of_step():
    from meshpipeline.application.build_graph import LABELS
    nodes = [n for g in C.every().values() for n in g["nodes"]]
    # (a fix step made after a mesh with nothing wrong is called a change: a name of its own, not a kind)
    shown = {n["kind"] for n in nodes} | {k for k, word in LABELS.items() if any(n["label"].startswith(word) for n in nodes)}
    assert shown == set(LABELS), shown ^ set(LABELS)
    states = {n["status"] for g in C.every().values() for n in g["nodes"] if n.get("status")}
    assert {"done", "failed", "running", "skipped"} <= states, states
    long = C.stretched(C.solid_fixed())
    fix = next(n for n in long["nodes"] if n["kind"] == "fix")
    assert len(fix["detail"]["round"]["changed"]) == C.MANY and C.LONG_WORD in json.dumps(fix)
    assert str(C.LONG_NUMBER) in json.dumps(fix) and len(C.LONG_WORD) == 200 and " " not in C.LONG_WORD


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_a_step_opened_at_each_width_and_its_pictures(live, base_url, size):
    """Opened at the width itself (the pictures drawn for it), measured, and photographed."""
    for case, nodes in (("solid_fixed", ["fix:b5", "volume", "cad"]), ("flow_outside", ["layers", "far_field", "check"]),
                        ("failed", ["volume"]), ("running_long", ["volume"])):
        g = json.loads(json.dumps(C.CASES[case]()))
        open_build(live, base_url, g, size=size)
        for n in nodes:
            live.evaluate(f"window.__choose({json.dumps(n)})", timeout=90)
            shoot(live, f"{case}_{n.replace(':', '_')}_{size[0]}.png")
            live.evaluate("window.__still()")
            got = live.evaluate("window.__layout()", timeout=60)
            assert not got["bad"], (case, n, size, got["bad"][:20])
