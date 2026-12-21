# Responsibility: Verify brief item 1 (Compare -> Viewer, V2 21 Dec) on the demo part (?mock=1) in a real browser: a
#                 click on a Compare tile SELECTS that mesh and stays in Compare; Enter or "Open in Viewer" then opens it,
#                 and a build picker row opens its build at once - each through the registry's one way (openInViewer):
#                 the Viewer tab shown, that build's own mesh asked for and drawn, the build ticked and shown in the
#                 picker. A build still building opens nothing (no mid-run mesh). The panel's data route answers too.
#                 v3 (e3_compare_selected): the selected tile wears the crimson mark, the panel on the right says what
#                 the mock's details record says (and nothing it does not), and Open in Viewer sits in that panel.
# Boundaries: the page is the shipped one; ?mock=1 (the shipped mock layer) stands in for the server, and its
#             __wsMock.calls says which mesh was asked for. Pictures go to SHOTS_DIR (default ~/ui/shots/G4).
from __future__ import annotations

import base64
import os
from pathlib import Path

import pytest
from conftest import assert_clean
from test_ws_frame import _demo

pytestmark = pytest.mark.ui

SHOTS = Path(os.environ.get("SHOTS_DIR", str(Path.home() / "ui" / "shots" / "G4b")))

STATE = """(() => {
  const ws = globalThis._wsdbg.state(), v = document.querySelector('#workbench > .viewer:not([hidden])');
  const row = (n) => v && v.querySelector(`.v-bar .ws-builds-list .bp-row[data-n="${n}"]`);
  return { show: document.getElementById('workbench').dataset.wsShow, shown: ws.shown,
           onScreen: v ? v.dataset.wsBuild || null : null, ticked: globalThis._wsdbg.frameContext().ticked,
           surfaces: (globalThis.__wsMock.calls || []).filter((c) => /\\/builds\\/\\d+\\/surface$/.test(c))
             .map((c) => Number(c.match(/\\/builds\\/(\\d+)\\/surface$/)[1])),
           shownRows: v ? [...v.querySelectorAll('.v-bar .ws-builds-list .bp-row.is-shown')].map((r) => Number(r.dataset.n)) : [] };
})()"""


def _shot(page, name: str) -> Path:
    data = page._send("Page.captureScreenshot", {"format": "png"}, timeout=60)["data"]
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = SHOTS / f"{name}.png"
    out.write_bytes(base64.b64decode(data))
    return out


def _compare(page, base_url) -> list[int]:
    """The demo part with Compare on screen, its tiles drawn. Returns the tiles' build numbers, in order."""
    page._send("Emulation.setDeviceMetricsOverride", {"width": 1600, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    _demo(page, base_url)
    page.evaluate("globalThis.__hexeraWorkspace.openWindow('compare', {}); true")
    page.wait_for("document.getElementById('workbench').dataset.wsShow === 'compare' && "
                  "document.querySelectorAll('.ws-cmp-cell').length > 1 && "
                  "!document.querySelector('.ws-cmp-cell.is-loading') && !!document.querySelector('.ws-cmp-gl canvas')",
                  timeout=90, what="Compare with its tiles")
    page.settle(0.5)
    return page.evaluate("[...document.querySelectorAll('.ws-cmp-cell')].map((c) => Number(c.dataset.n))")


def _wait_viewer(page, n: int, what: str) -> dict:
    page.wait_for(f"globalThis._wsdbg.state().shown === {n} && "
                  "document.getElementById('workbench').dataset.wsShow === 'viewer' && "
                  f"document.querySelector('#workbench > .viewer:not([hidden])')?.dataset.wsBuild === '{n}' && "
                  "!!document.querySelector('#workbench > .viewer:not([hidden]) .v-bar .ws-builds-list .bp-row')",
                  timeout=60, what=what)
    # the Viewer asks for the mesh as it opens: n's own, and no other
    page.wait_for(f"(globalThis.__wsMock.calls || []).some((c) => c.endsWith('/builds/{n}/surface'))",
                  timeout=60, what=f"#{n}'s mesh asked for")
    page.settle(0.5)
    return page.evaluate(STATE)


def _tile(page, n):
    return page.evaluate(f"""(() => {{ const r = document.querySelector('.ws-cmp-cell[data-n="{n}"] .ws-cmp-view')
      .getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()""")


def _select(page, base_url):
    """Compare on screen and a tile (not the shown build) clicked. Returns (tiles, the selected build)."""
    tiles = _compare(page, base_url)
    shown = page.evaluate("globalThis._wsdbg.state().shown")
    pick = next(n for n in reversed(tiles) if n != shown)
    page.evaluate("window.__sel = []; window.addEventListener('hexera:compare-select', (e) => window.__sel.push(e.detail));"
                  "globalThis.__wsMock.calls.length = 0; true")
    page.click(*_tile(page, pick))
    page.settle(0.6)
    return tiles, pick


def test_a_tile_click_selects_that_mesh_and_stays_in_compare(page, base_url):
    tiles, pick = _select(page, base_url)
    got = page.evaluate(STATE)
    assert got["show"] == "compare" and pick not in got["surfaces"], f"a tile click navigated: {got}"
    sel = page.evaluate(f"""(() => {{ const c = document.querySelector('.ws-cmp-cell[data-n="{pick}"]');
      return {{ mark: [c.dataset.selected, c.getAttribute('aria-selected')],
               others: [...document.querySelectorAll('.ws-cmp-cell[data-selected]')].length,
               button: !document.querySelector('.ws-cmp-open').hidden, events: window.__sel }}; }})()""")
    assert sel["mark"] == ["true", "true"] and sel["others"] == 1 and sel["button"], sel
    assert [e["build"] for e in sel["events"]] == [pick] and sel["events"][0]["builds"] == tiles
    assert sel["events"][0]["sid"] == "mock-wing", sel
    _shot(page, "1_compare_tile_selected")
    assert_clean(page, "a Compare tile selected")


def test_enter_opens_the_selected_mesh_in_the_viewer_ticked_with_its_own_mesh(page, base_url):
    _tiles, pick = _select(page, base_url)
    page._send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13,
                                         "text": "\r"})
    page._send("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
    got = _wait_viewer(page, pick, f"#{pick} in the Viewer after Enter")
    assert got["surfaces"] == [pick], f"the Viewer asked for another mesh than #{pick}: {got}"
    assert pick in got["ticked"] and got["shownRows"] == [pick], got
    assert page.evaluate("[document.querySelector('.ws-win[data-w=viewer]').getAttribute('aria-pressed'), "
                         "document.querySelector('.ws-win[data-w=compare]').getAttribute('aria-pressed')]") == ["true", "false"]
    page.wait_for(f"!!(window._vdbg && window._vdbg['mockjob-{pick}:heat'])", timeout=90, what=f"#{pick}'s mesh drawn")
    page.settle(0.8)
    _shot(page, "2_viewer_after_enter")
    assert_clean(page, "Enter opened the selected mesh")


def test_the_open_in_viewer_button_opens_the_selected_mesh(page, base_url):
    _tiles, pick = _select(page, base_url)
    page.evaluate("document.querySelector('.ws-cmp-open').click(); true")
    got = _wait_viewer(page, pick, f"#{pick} in the Viewer from the button")
    assert got["surfaces"] == [pick] and pick in got["ticked"] and got["shownRows"] == [pick], got
    assert_clean(page, "the Open in Viewer button")


def test_the_panels_data_for_the_selected_mesh(page, base_url):
    tiles, pick = _select(page, base_url)
    got = page.evaluate(f"""(async () => {{
      const api = await import('/static/js/api/workspace.js');
      return api.buildDetails('mock-wing', {pick}, {tiles});
    }})()""")
    assert got["build"] == pick and got["elements"]["count"] > 0, got
    assert got["measures"] and all(0 <= m.get("past_share", 0) <= 1 and m["bins"] for m in got["measures"]), got
    assert got["files"] and all(f["url"] for f in got["files"]), got
    assert got["verdict"]["status"] == got["status"], got
    assert any(c.endswith(f"/builds/{pick}/details") for c in page.evaluate("globalThis.__wsMock.calls"))


def test_a_picker_row_in_compare_opens_an_unticked_build_ticked_in_the_viewer(page, base_url):
    tiles = _compare(page, base_url)
    # a finished single build that is not a tile now: untick it first, so its tick comes from the open
    target = page.evaluate(f"""(async () => {{
      const P = await import('/static/js/workspace/builds/picker.js');
      const g = P.groups().find((g) => g.kind === 'single' && ['Done'].includes(g.status) && !{tiles}.includes(g.meshes[0].n))
        || P.groups().find((g) => g.kind === 'single' && g.status === 'Done');
      const n = g.meshes[0].n;
      P.setTicks([n], false);
      return n;
    }})()""")
    assert target not in page.evaluate("globalThis._wsdbg.frameContext().ticked")
    page.evaluate("document.querySelector('.ws-cmp-pick .bp-btn').click(); true")
    page.wait_for("!!document.querySelector('.bp-pop:not([hidden]) .bp-build')", what="Compare's build list")
    name = f".bp-pop:not([hidden]) .bp-build[data-key=\"b:{target}\"] .bp-name"
    assert page.evaluate(f"document.querySelector('{name}').title") == "Open in Viewer"
    _shot(page, "3_compare_picker_open")
    page.evaluate("globalThis.__wsMock.calls.length = 0; true")
    page.evaluate(f"document.querySelector('{name}').click(); true")
    got = _wait_viewer(page, target, f"#{target} in the Viewer from Compare's list")
    assert got["surfaces"] == [target], got
    assert target in got["ticked"] and got["shownRows"] == [target], got
    tick = page.evaluate(f"document.querySelector('#workbench > .viewer:not([hidden]) .v-bar .ws-builds-list "
                         f".bp-build[data-key=\"b:{target}\"] .bp-tick').getAttribute('aria-checked')")
    assert tick == "true"
    page.settle(0.8)
    _shot(page, "4_viewer_after_picker_row")
    assert_clean(page, "a Compare list row opened in the Viewer")


def test_the_viewer_header_row_of_another_build_loads_that_builds_mesh(page, base_url):
    page._send("Emulation.setDeviceMetricsOverride", {"width": 1600, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    _demo(page, base_url)
    other = page.evaluate("""(async () => {
      const P = await import('/static/js/workspace/builds/picker.js');
      return P.groups().find((g) => g.kind === 'single' && g.status === 'Done' && g.meshes[0].n !== globalThis._wsdbg.state().shown).meshes[0].n;
    })()""")
    # (the demo's own mesh drawn first: its request is not this click's)
    page.wait_for("!!(window._vdbg && window._vdbg['mockjob-14:heat'])", timeout=90, what="the demo's mesh drawn")
    page.evaluate("globalThis.__wsMock.calls.length = 0; document.querySelector('.v-bar > .ws-bh .bh-pick .bp-btn').click(); true")
    page.wait_for("!!document.querySelector('.bp-pop:not([hidden]) .bp-build')", what="the header's list")
    page.evaluate(f"document.querySelector('.bp-pop:not([hidden]) .bp-build[data-key=\"b:{other}\"] .bp-name').click(); true")
    got = _wait_viewer(page, other, f"#{other} from the Viewer header's list")
    assert got["surfaces"] == [other] and other in got["ticked"], got
    assert_clean(page, "the Viewer header's row")


def test_a_build_still_building_opens_nothing(page, base_url):
    _compare(page, base_url)
    running = page.evaluate("""(async () => {
      const P = await import('/static/js/workspace/builds/picker.js');
      for (const g of P.groups()) for (const m of g.meshes) if (m.row.status === 'building') return [g.key, m.n];
      return null;
    })()""")
    assert running, "the demo part has a build still building"
    key, n = running
    before = page.evaluate(STATE)
    page.evaluate("globalThis.__wsMock.calls.length = 0; document.querySelector('.ws-cmp-pick .bp-btn').click(); true")
    page.wait_for("!!document.querySelector('.bp-pop:not([hidden]) .bp-build')", what="Compare's build list")
    page.evaluate(f"""(() => {{ const f = document.querySelector('.bp-pop:not([hidden]) .bp-fold[data-fold="{key}"]');
      if (f && f.getAttribute('aria-expanded') !== 'true') f.click(); return true; }})()""")
    row = f".bp-pop:not([hidden]) .bp-row[data-n=\"{n}\"] .bp-name"
    page.wait_for(f"!!document.querySelector('{row}')", what=f"#{n}'s row")
    assert page.evaluate(f"document.querySelector('{row}').hasAttribute('title')") is False, "a running row says it opens"
    _shot(page, "5_compare_picker_running_row")
    page.evaluate(f"document.querySelector('{row}').click(); true")
    page.settle(1.0)
    after = page.evaluate(STATE)
    assert after["show"] == "compare" and after["shown"] == before["shown"], after
    assert n not in after["surfaces"] and n not in after["ticked"], after
    assert page.evaluate(f"globalThis.__hexeraWorkspace.openInViewer({n})") is False
    page.settle(0.5)
    assert page.evaluate(STATE)["show"] == "compare"
    assert_clean(page, "a running build's row")


def test_a_selected_build_that_is_still_building_does_not_open(page, base_url):
    _compare(page, base_url)
    n = page.evaluate("""(async () => {
      const P = await import('/static/js/workspace/builds/picker.js');
      for (const g of P.groups()) for (const m of g.meshes) if (m.row.status === 'building') return m.n;
      return null; })()""")
    got = page.evaluate(f"""(async () => {{
      const reg = await import('/static/js/workspace/registry.js');
      const win = reg.windowSpec('compare');
      const refused = win.select({n});                     // never on screen: it cannot be selected
      win._state.selected = {n};                           // and were it so, Enter and the button still open nothing
      const opened = win.open();
      document.querySelector('.ws-cmp').dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', bubbles: true}}));
      return [refused, opened];
    }})()""")
    assert got == [None, None], got
    page.settle(1.0)
    after = page.evaluate(STATE)
    assert after["show"] == "compare" and n not in after["surfaces"], after
    assert_clean(page, "a selected build still building")


# ---------------------------------------------------------------- v3: the mark and the panel on the demo part

PANEL = """(() => { const p = document.querySelector('.ws-cmpp');
  const words = (e) => { const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT), out = [];
    while (w.nextNode()) { const x = w.currentNode.textContent.trim(); if (x) out.push(x); } return out.join(' '); };
  const q = (s) => p.querySelector(s);
  return { hidden: p.hidden, n: Number(p.dataset.n), title: q('.ws-cmpp-t b') && q('.ws-cmpp-t b').textContent,
    status: q('.ws-cmpp-st') && q('.ws-cmpp-st').textContent, sub: q('.ws-cmpp-sub') && words(q('.ws-cmpp-sub')),
    secs: [...p.querySelectorAll('.ws-cmpp-sec')].map((x) => x.dataset.sec),
    measures: [...p.querySelectorAll('.ws-cmpp-m')].map((m) => m.dataset.key),
    hist: [...p.querySelectorAll('.ws-cmpp-m')].map((m) => m.querySelectorAll('.ws-cmpp-hist i').length),
    kv: [...p.querySelectorAll('.ws-cmpp-kv')].map((k) => k.dataset.k), differs: [...p.querySelectorAll('.ws-cmpp-df')].map((d) => d.dataset.key),
    opus: q('[data-sec=verdict]') && words(q('[data-sec=verdict]')),
    files: [...p.querySelectorAll('.ws-cmpp-f')].map((f) => f.getAttribute('href')),
    download: q('.ws-cmpp-dl') && q('.ws-cmpp-dl').getAttribute('href'), open: !!q('.ws-cmp-open'),
    loading: !!q('.ws-cmpp-note') }; })()"""


def _panel_for(page, n: int) -> tuple[dict, dict]:
    """The panel drawn for build n, and the details record the mock's route gives for it (against the other tiles)."""
    page.wait_for(f"document.querySelector('.ws-cmpp:not([hidden])')?.dataset.n === '{n}' && "
                  "!document.querySelector('.ws-cmpp .ws-cmpp-note')", timeout=30, what=f"#{n}'s panel")
    tiles = page.evaluate("[...document.querySelectorAll('.ws-cmp-cell')].map((c) => Number(c.dataset.n))")
    rec = page.evaluate(f"""(async () => {{ const api = await import('/static/js/api/workspace.js');
      return api.buildDetails('mock-wing', {n}, {[t for t in tiles if t != n]}); }})()""")
    return page.evaluate(PANEL), rec


def test_v3_the_selected_tile_wears_the_crimson_mark_and_the_panel_says_the_mocks_details(page, base_url):
    tiles, pick = _select(page, base_url)
    mark = page.evaluate("""[...document.querySelectorAll('.ws-cmp-cell')].map((c) => [Number(c.dataset.n),
      getComputedStyle(c, '::after').boxShadow.includes('rgb(210, 19, 25)')])""")
    assert [n for n, on in mark if on] == [pick], mark
    got, rec = _panel_for(page, pick)
    assert got["hidden"] is False and got["open"], got
    label = page.evaluate(f"(async () => (await import('/static/js/workspace/builds/picker.js')).rowLabel("
                          f"(await import('/static/js/workspace/builds/picker.js')).groups(), {pick}))()")
    assert got["title"] == label and got["status"] == rec["verdict"]["words"], (got, rec)
    el = rec["elements"]
    assert got["sub"] == f"{el['count']:,} elements · {el['nodes']:,} nodes", (got, el)
    # every measure the record has, each with its histogram; the facts, differences and files it has, and no more
    assert got["measures"] == [m["key"] for m in rec["measures"]], (got, rec)
    assert got["hist"] == [len(m["bins"]) for m in rec["measures"]], got
    assert got["kv"] == ["size", "time", "mesher"] and got["differs"] == [d["key"] for d in rec.get("differs", [])], got
    assert got["files"] == [f["url"] for f in rec["files"]], got
    assert got["download"] == next(f["url"] for f in rec["files"] if f["kind"] == "bundle"), got
    # Opus's verdict only where the record has the review's notes: never for this one
    assert "notes" not in rec.get("verdict", {}) and got["opus"] is None and "verdict" not in got["secs"], got
    assert_clean(page, "the v3 panel")


def test_v3_the_panel_shows_opus_only_for_the_build_it_reviewed(page, base_url):
    tiles = _compare(page, base_url)
    assert 14 in tiles, tiles
    page.click(*_tile(page, 14))
    got, rec = _panel_for(page, 14)
    assert rec["verdict"]["notes"], rec
    assert got["opus"] == "Opus " + " ".join(rec["verdict"]["notes"]) and got["secs"][-2:] == ["verdict", "files"], got
    # Escape lets it go: the mark and the panel with it
    page._send("Input.dispatchKeyEvent", {"type": "keyDown", "key": "Escape", "code": "Escape", "windowsVirtualKeyCode": 27})
    page.settle(0.3)
    assert page.evaluate("[document.querySelector('.ws-cmpp').hidden, document.querySelectorAll('.ws-cmp-cell[data-selected]').length]") == [True, 0]
    assert_clean(page, "Opus in the panel")


@pytest.mark.parametrize("w,h", [(1440, 900), (1920, 1080)])
def test_v3_screens_with_a_mesh_selected(page, base_url, w, h):
    tiles = _compare(page, base_url)
    page._send("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})
    page.settle(1.0)
    page.click(*_tile(page, 14))
    _panel_for(page, 14)
    page.settle(1.0)
    # nothing spills: the header, the tiles, the bar and the panel all inside the window, the bar under the tiles
    got = page.evaluate("""(() => { const w = document.querySelector('.ws-cmp').getBoundingClientRect();
      const out = [...document.querySelectorAll('.ws-cmp-h > *:not([hidden]), .ws-cmp-cell, .ws-cmpk, .ws-cmpp, .ws-cmpp-foot > *')]
        .filter((e) => { const r = e.getBoundingClientRect(); return r.width && (r.left < w.left - 1 || r.right > w.right + 1 || r.bottom > w.bottom + 1); })
        .map((e) => e.className);
      const last = [...document.querySelectorAll('.ws-cmp-cell')].pop().getBoundingClientRect(), bar = document.querySelector('.ws-cmpk-bar').getBoundingClientRect();
      const h = document.querySelector('.ws-cmp-h').getBoundingClientRect(), c = document.querySelector('.ws-cmp-cell').getBoundingClientRect();
      return {out, under: bar.top > last.bottom, header: c.top >= h.bottom - 1,
              panel: getComputedStyle(document.querySelector('.ws-cmpp')).backgroundColor}; })()""")
    assert got == {"out": [], "under": True, "header": True, "panel": "rgb(17, 17, 16)"}, got
    # THE HEADER IS ONE ROW (e3): every item on the title's line, in sentence case, the measure's name the one to give way
    row = page.evaluate("""(() => { const h = document.querySelector('.ws-cmp-h'), t = document.querySelector('.ws-cmp-t').getBoundingClientRect();
      const items = [...h.children].filter((e) => !e.hidden && e.getBoundingClientRect().width > 0);
      const mid = (r) => r.top + r.height / 2;
      return { one: items.every((e) => Math.abs(mid(e.getBoundingClientRect()) - mid(t)) < 4), height: Math.round(h.getBoundingClientRect().height),
               title: document.querySelector('.ws-cmp-t').textContent, pick: document.querySelector('.ws-cmp-pick .bp-btn').textContent,
               colour: document.querySelector('.ws-cmp-colour .ws-menu-l').textContent,
               caps: getComputedStyle(document.querySelector('.ws-cmp-colour .ws-menu-b')).textTransform }; })()""")
    assert row["one"] and row["height"] < 60, row   # one row (a second would be ~85 px)
    assert row["title"] == "Compare" and row["pick"] == f"{len(tiles)} builds \u25be", row
    assert row["colour"].startswith("Colour by ") and row["caps"] == "none", row
    # every wing framed inside its narrowed tile (the click that selected one is not a camera move)
    framed = page.evaluate("""(async () => { const reg = await import('/static/js/workspace/registry.js');
      const s = reg.windowSpec('compare')._scene();
      return [...document.querySelectorAll('.ws-cmp-cell')].map((c, i) => { const t = c.querySelector('.ws-cmp-view').getBoundingClientRect(), b = s.partBox(i);
        return b.left >= t.left + t.width * 0.02 && b.right <= t.right - t.width * 0.02 && b.top >= t.top && b.bottom <= t.bottom; }); })()""")
    assert all(framed), framed
    out = _shot(page, f"v3_compare_selected_{w}x{h}")
    # nothing left over between the tiles from the wider frame before the panel opened: every gap is one flat colour
    from PIL import Image
    im = Image.open(out).convert("RGB")
    gaps = page.evaluate("""(() => { const c = [...document.querySelectorAll('.ws-cmp-cell')].map((e) => e.getBoundingClientRect());
      return c.slice(1).filter((b, i) => Math.abs(b.top - c[i].top) < 2).map((b, i) => [c[c.indexOf(b) - 1].right + 1, b.top + 4, b.left - 1, b.bottom - 4]); })()""")
    assert gaps, "no gap between tiles found"
    for g in gaps:
        px = im.crop(tuple(round(v) for v in g)).getdata()
        assert max(max(c) for c in px) - min(min(c) for c in px) < 12, f"a part drawn in the gap between tiles at {g}"
    assert_clean(page, f"Compare with a mesh selected at {w}x{h}")
