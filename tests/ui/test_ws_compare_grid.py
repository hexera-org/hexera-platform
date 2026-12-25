# Responsibility: The Compare window in a real browser: the ticked builds, any number, in ONE WebGL context, cameras locked together,
#                 one shared key (v3: the long thin bar for a shape measure, 0 at the left, 1 at the right), a click on
#                 a cell selects it and opens the panel of its details (v3 e3), and every state (nothing ticked, one, a
#                 build that will not load, more than fit on the screen). The tiles' shape ramp is the Viewer's own module.
# Boundaries: the shipped modules under apps/console/public/static/js/workspace/compare; the registry and the API answers are stood in for.
from __future__ import annotations

import re
from pathlib import Path

import pytest
from conftest import assert_clean, seed_builds
from test_ws_measures_kit import js, mesh_payload, open_stage, shot

pytestmark = pytest.mark.ui

REPO = Path(__file__).parents[2]


def _shaped(payload: dict, shape: str | None) -> dict:
    """The kit's body bent into another part, point by point (the faces and their values stay as they are): "wing" - a
    long, thin, flat span 24 x 1.6 x 0.12; "bracket" - folded at its middle into an L, 96 wide and 96 tall."""
    if not shape:
        return payload
    import base64

    import numpy as np
    for p in payload["patches"]:
        pts = np.frombuffer(base64.b64decode(p["points_b64"]), dtype=np.float32).reshape(-1, 3).astype(np.float64)
        x, y, z = pts[:, 0], pts[:, 1], pts[:, 2]
        if shape == "wing":
            out = np.stack([x * 5.0, y * 0.8 + x * 0.25, z * 0.15], axis=1)
        else:
            base = x >= 0
            out = np.where(base[:, None], np.stack([x * 40, y * 50, z * 6], axis=1), np.stack([z * 6, y * 50, -x * 40], axis=1))
        p["points_b64"] = base64.b64encode(out.astype(np.float32).tobytes()).decode()
    return payload


def _open(live, builds, *, fail=(), width=1440, chat=420, stacks=60, slices=120, colour_by=None, rng=None, details=None,
          shape=None, kept_bytes=None):
    """`details`: {n: the details record} the panel's route answers (absent n: null, as a failed read). `shape`: the
    part's form (_shaped)."""
    open_stage(live, width, chat=chat)
    seed_builds(live)
    payloads = {n: _shaped(mesh_payload(stacks=stacks, slices=slices, seed=n), shape) for n in builds if n not in fail}
    return live.evaluate(f"""(async () => {{
      const P = {js({str(k): v for k, v in payloads.items()})}, FAIL = {js(list(fail))}, D = {js(details) if details is not None else 'null'};
      const {{ install }} = await import('/static/js/workspace/compare/install.js');
      const {{ loadVtk }} = await import('/static/js/viewer/scene/vtk_load.js');
      const api = {{
        gridSurface: async (sid, n) => {{ if (FAIL.includes(n)) throw new Error('503'); return P[String(n)]; }},
      }};
      if (D) api.buildDetails = async (sid, n, vs) => {{ (window.__dcalls = window.__dcalls || []).push([sid, n, vs]); return D[String(n)] || null; }};
      const picker = await import('/static/js/workspace/builds/picker.js');
      // (the part's builds with their counts, as the frame hands them to the picker)
      picker.setBuilds(Array.from({{length: 30}}, (_, i) => ({{number: i + 1, status: 'passed', facts: {{cells: 1800000 + (i + 1) * 410000}}}})), []);
      window.__P = picker;
      const win = install(window.__reg, api, {{ loadVtk{', keptBytes: ' + str(kept_bytes) if kept_bytes else ''} }});
      window.__cw = win; window.__meshes = P;
      const el = document.getElementById('ws07-win');
      win.mount(el, {{sid: 's1'}});
      const t0 = performance.now();
      await win.show({{builds: {js(builds)}{', colour_by: ' + js(colour_by) if colour_by else ''}{', range: ' + js(rng) if rng else ''}}}, {{sid: 's1'}});
      return {{ms: performance.now() - t0}};
    }})()""", timeout=120)


def test_six_builds_render_in_one_webgl_context_under_five_seconds(live):
    got = _open(live, [1, 2, 3, 4, 5, 6])
    state = live.evaluate("""(() => { const s = window.__cw._scene();
      return {canvases: document.querySelectorAll('#ws07-win canvas').length, renderers: s.renderers(),
              same: s.sameCamera(), cells: document.querySelectorAll('.ws-cmp-cell').length,
              keys: document.querySelectorAll('.ws-cmp-key .ws-cmpk').length,
              cellKeys: document.querySelectorAll('.ws-cmp-ck .ws-mkey').length,
              title: document.querySelector('.ws-cmp-t').textContent,
              lock: document.querySelector('[data-t=lock]').getAttribute('aria-pressed'),
              shared: document.querySelector('[data-t=shared]').getAttribute('aria-pressed'),
              facts: [...document.querySelectorAll('.ws-cmp-facts')].map((f) => f.textContent)}; })()""")
    print(f"six builds of {60 * 120} faces each: {got['ms']:.0f} ms")
    assert state["canvases"] == 1 and state["renderers"] == 6 and state["cells"] == 6, state
    # every cell has the same light rig (the window's own renderer once kept an extra headlight: cell 1 was brighter)
    lights = live.evaluate("window.__cw._scene().lights()")
    assert all(ls == lights[0] for ls in lights) and "HeadLight" not in lights[0], lights
    assert state["same"] is True and state["lock"] == "true" and state["shared"] == "true", state
    assert state["keys"] == 1 and state["cellKeys"] == 0, state
    assert state["title"] == "Compare"
    assert live.evaluate("document.querySelectorAll('.ws-cmp .bp-btn, .ws-cmp .bp-tick').length") == 0, "the tree's ticks are the only selector"
    assert state["facts"][0].startswith("2.2 M cells · lowest "), state
    assert got["ms"] < 5000, f"six builds took {got['ms']:.0f} ms"
    # the bar's words sit inside the key and never on each other (the limit's among the round ticks)
    fit = live.evaluate("""(() => { const k = document.querySelector('.ws-cmp-key .ws-cmpk'), kr = k.getBoundingClientRect();
      const ts = [...k.querySelectorAll('.ws-cmpk-t')].map((t) => t.getBoundingClientRect()).sort((a, b) => a.left - b.left);
      return {inside: ts.every((r) => r.left >= kr.left - 1 && r.right <= kr.right + 1),
              apart: ts.every((r, i) => i === 0 || r.left >= ts[i - 1].right)}; })()""")
    assert fit == {"inside": True, "apart": True}, fit
    shot(live, "compare_six_1440")
    assert_clean(live, "the compare grid")


def test_cameras_move_together_and_apart_when_unlocked(live):
    _open(live, [1, 2, 3])

    def drag(cell):
        r = live.evaluate(f"""(() => {{ const r = document.querySelectorAll('.ws-cmp-cell')[{cell}].getBoundingClientRect();
          return [r.left + r.width / 2, r.top + r.height / 2]; }})()""")
        x, y = r
        live._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        live._send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
        for k in range(1, 9):
            live._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x + 12 * k, "y": y + 3 * k, "button": "left", "buttons": 1})
        live._send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x + 96, "y": y + 24, "button": "left", "clickCount": 1})
        live.settle(0.2)

    cams = "[0, 1, 2].map((i) => window.__cw._scene().camera(i).position.map((v) => +v.toFixed(5)))"
    before = live.evaluate(cams)
    drag(1)
    after = live.evaluate(cams)
    assert after[0] != before[0], "dragging a cell did not turn the camera"
    assert after[0] == after[1] == after[2], after
    # a drag is not a click: no build was opened
    assert live.evaluate("window.__reg.R.opened.length") == 0
    live.evaluate("document.querySelector('[data-t=lock]').click(); true")
    assert live.evaluate("window.__cw._scene().sameCamera()") is False
    drag(2)
    apart = live.evaluate(cams)
    assert apart[2] != apart[0] and apart[0] == apart[1], apart
    # locking again brings every cell onto one camera
    live.evaluate("document.querySelector('[data-t=lock]').click(); true")
    assert live.evaluate("window.__cw._scene().sameCamera()") is True


def test_shared_range_gives_one_key_and_off_gives_one_per_cell(live):
    _open(live, [1, 2, 3, 4], colour_by="first_layer_mm")
    on = live.evaluate("""[document.querySelectorAll('.ws-cmp-key .ws-mkey').length,
      document.querySelectorAll('.ws-cmp-ck .ws-mkey').length, document.querySelector('.ws-menu--colour .ws-menu-l').textContent]""")
    assert on == [1, 0, "Colour by First layer"], on
    live.evaluate("document.querySelector('[data-t=shared]').click(); true")
    off = live.evaluate("""[document.querySelectorAll('.ws-cmp-key .ws-mkey').length,
      document.querySelectorAll('.ws-cmp-ck .ws-mkey').length,
      [...document.querySelectorAll('.ws-cmp-ck .t-hi')].map((t) => t.textContent)]""")
    assert off[0] == 0 and off[1] == 4, off
    assert len(set(off[2])) > 1, "each cell should show its own range"
    # the shared key's ends drag the range of every cell at once
    live.evaluate("document.querySelector('[data-t=shared]').click(); true")
    live.evaluate("""(() => { const e = document.querySelector('.ws-cmp-key .e-hi'); e.focus();
      for (let i = 0; i < 10; i++) e.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true})); return true; })()""")
    hi = live.evaluate("document.querySelector('.ws-cmp-key .t-hi').textContent")
    assert float(hi) < 0.055, hi
    assert_clean(live, "shared range")


def test_a_range_opus_set_lands_on_the_shared_key(live):
    _open(live, [1, 2], colour_by="first_layer_mm", rng=[0.01, 0.04])
    got = live.evaluate("[document.querySelector('.ws-cmp-key .t-lo').textContent, document.querySelector('.ws-cmp-key .t-hi').textContent]")
    assert got == ["0.01", "0.04"], got


def test_click_a_cell_selects_it_and_enter_or_the_button_opens_it(live):
    # Areen, V2 21 Dec: a click selects the mesh (a panel says what it is); Enter or "Open in Viewer" opens it
    _open(live, [3, 5, 7])
    live.evaluate("window.__sel = []; window.addEventListener('hexera:compare-select', (e) => window.__sel.push(e.detail)); true")
    r = live.evaluate("""(() => { const r = document.querySelectorAll('.ws-cmp-cell')[1].getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2]; })()""")
    live.click(*r)
    live.settle(0.2)
    got = live.evaluate("""(() => ({ opened: window.__reg.R.opened, sel: window.__sel, now: window.__cw.selected(),
      marked: [...document.querySelectorAll('.ws-cmp-cell')].map((c) => [c.dataset.n, c.dataset.selected || '', c.getAttribute('aria-selected')]),
      button: !!document.querySelector('.ws-cmpp:not([hidden]) .ws-cmp-open'), focus: document.activeElement === document.getElementById('ws07-win') }))()""")
    assert got["opened"] == [], "a click on a cell never opens the Viewer now"
    assert got["now"] == 5 and got["sel"] == [{"build": 5, "builds": [3, 5, 7], "sid": "s1"}], got
    assert got["marked"] == [["3", "", "false"], ["5", "true", "true"], ["7", "", "false"]], got
    assert got["button"] and got["focus"], got
    # (the panel opened beside the grid: the cell moved, so it is found again)
    r = live.evaluate("""(() => { const r = document.querySelectorAll('.ws-cmp-cell')[1].getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2]; })()""")
    live.click(*r)                                           # the same cell again: no new event
    live.settle(0.2)
    assert len(live.evaluate("window.__sel")) == 1
    live.evaluate("document.getElementById('ws07-win').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true})); true")
    assert live.evaluate("window.__reg.R.opened") == [["viewer", {"builds": [5]}]]
    live.evaluate("document.querySelector('.ws-cmp-open').click(); true")
    assert live.evaluate("window.__reg.R.opened") == [["viewer", {"builds": [5]}], ["viewer", {"builds": [5]}]]
    live.evaluate("document.getElementById('ws07-win').dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); true")
    assert live.evaluate("[window.__cw.selected(), document.querySelector('.ws-cmpp').hidden, !!document.querySelector('.ws-cmp-open'), "
                         "window.__sel.length]") == [None, True, False, 2]
    live.evaluate("document.getElementById('ws07-win').dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true})); true")
    assert len(live.evaluate("window.__reg.R.opened")) == 2, "Enter with nothing selected opens nothing"


def test_nothing_finished_none_ticked_and_a_build_that_will_not_load(live):
    open_stage(live, 1440)
    live.evaluate("""(async () => {
      const { install } = await import('/static/js/workspace/compare/install.js');
      window.__P = await import('/static/js/workspace/builds/picker.js');
      window.__P.setPart('s-none'); window.__P.setBuilds([], []);
      window.__cw = install(window.__reg, {gridSurface: async () => null}, {});
      window.__cw.mount(document.getElementById('ws07-win'), {sid: 's1'});
      return true; })()""")
    line = "document.querySelector('.ws-cmp-empty').hidden ? '' : document.querySelector('.ws-cmp-empty').textContent"
    assert live.evaluate(line) == "No finished build yet. Each one appears here when it finishes."
    assert live.evaluate("[...document.querySelectorAll('.ws-cmp-tg')].every((b) => b.hidden)") is True
    # one build that will not load: the others still show, the failed one says so and offers to try again
    _open(live, [2, 3, 4], fail=(3,))
    bad = live.evaluate("""(() => { const c = document.querySelector('.ws-cmp-cell[data-n="3"]');
      return {cls: c.className, text: c.querySelector('.ws-cmp-facts').textContent, again: !!c.querySelector('.ws-cmp-again'),
              renderers: window.__cw._scene().renderers()}; })()""")
    assert "is-error" in bad["cls"] and bad["text"] == "Could not be loaded." and bad["again"], bad
    assert bad["renderers"] == 2, bad
    shot(live, "compare_one_failed_1440")
    # none ticked: one plain line; the camera is as it was when a build comes back
    live.evaluate("window.__P.setTicked([]); true")
    assert live.evaluate(line) == "Tick a build in the list to compare it."
    assert live.evaluate("document.querySelectorAll('.ws-cmp-cell').length") == 0
    shot(live, "compare_none_ticked_1440")
    live.evaluate("window.__P.setTicks([4], true); true")
    assert live.evaluate(line) == ""
    assert live.evaluate("window.__cw._scene().drawn()") == [4]


def test_ticking_a_build_keeps_the_camera_the_colour_and_the_other_tiles(live):
    _open(live, [1, 2], colour_by="first_layer_mm")
    r = live.evaluate("""(() => { const r = document.querySelector('.ws-cmp-cell').getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2]; })()""")
    live._send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": r[0], "y": r[1], "button": "left", "clickCount": 1})
    for k in range(1, 6):
        live._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": r[0] + 14 * k, "y": r[1] + 4 * k, "button": "left", "buttons": 1})
    live._send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": r[0] + 70, "y": r[1] + 20, "button": "left", "clickCount": 1})
    live.settle(0.2)
    cam = "window.__cw._scene().camera(0).position.map((v) => +v.toFixed(4))"
    was = live.evaluate(cam)
    live.evaluate("window.__keep = document.querySelector('.ws-cmp-cell[data-n=\"2\"]'); window.__one = window.__cw._scene(); true")
    _add(live, 3)
    live.wait_for("window.__cw._scene().drawn().length === 3", what="the third build drawn")
    live.evaluate("window.__P.setTicks([1], false); true")
    assert live.evaluate("window.__cw._scene().drawn()") == [2, 3]
    assert live.evaluate(cam) == was, "the camera moved when a build was ticked"
    assert live.evaluate("window.__cw._scene() === window.__one && document.querySelector('.ws-cmp-cell[data-n=\"2\"]') === window.__keep")
    assert live.evaluate("document.querySelector('.ws-menu--colour .ws-menu-l').textContent") == "Colour by First layer"
    assert_clean(live, "ticking a build in Compare")


def _add(live, n):
    """Give the stand-in server build `n`'s mesh, then tick it."""
    live.evaluate(f"window.__meshes[{n}] = {js(mesh_payload(stacks=20, slices=40, seed=n))}; window.__P.setTicks([{n}], true); true")


#: every buffer the page has on the graphics card, with its size (vtk.js itself does not say)
CARD = """(() => { const P = WebGL2RenderingContext.prototype, o = {}, at = {}, live = new Map();
  for (const k of ['createBuffer', 'deleteBuffer', 'bindBuffer', 'bufferData']) o[k] = P[k];
  P.createBuffer = function () { const b = o.createBuffer.call(this); live.set(b, 0); return b; };
  P.deleteBuffer = function (b) { live.delete(b); return o.deleteBuffer.call(this, b); };
  P.bindBuffer = function (t, b) { at[t] = b; return o.bindBuffer.call(this, t, b); };
  P.bufferData = function (t, d, ...r) { if (at[t]) live.set(at[t], typeof d === 'number' ? d : d.byteLength); return o.bufferData.call(this, t, d, ...r); };
  window.__card = () => [live.size, [...live.values()].reduce((s, x) => s + x, 0)]; return true; })()"""


def test_a_mesh_let_go_gives_its_memory_on_the_card_back(live):
    """vtk.js leaves a removed mesh's buffers on the card: every tick and every scroll would add to them."""
    live.evaluate(CARD)
    _open(live, [3, 5, 7, 9])
    live.settle(0.6)
    full = live.evaluate("window.__card()")
    assert full[0] > 0 and full[1] > 0, full
    for _ in range(3):
        live.evaluate("window.__P.setTicked([3]); true")
        live.wait_for("window.__cw._scene().drawn().length === 1", what="one mesh")
        live.settle(0.3)
        one = live.evaluate("window.__card()")
        assert one[0] == full[0] / 4 and one[1] < 0.3 * full[1], (one, full)
        live.evaluate("window.__P.setTicked([3, 5, 7, 9]); true")
        live.wait_for("window.__cw._scene().drawn().length === 4", what="four meshes")
        live.settle(0.6)
        assert live.evaluate("window.__card()") == full
    assert_clean(live, "meshes let go and taken back")


def test_many_builds_scroll_and_only_the_ones_in_sight_are_held(live):
    ns = list(range(1, 25))
    live.evaluate(CARD)
    _open(live, ns, stacks=30, slices=60, kept_bytes=2_000_000)
    # (waited for in the page: the first draw of so many tiles can hold a busy machine past one poll's own limit)
    live.evaluate("""(async () => { const t0 = Date.now(); const said = () => (document.querySelector('.ws-cmpk-h') || {}).textContent || '';
      while (!said().includes('all 24 builds')) { if (Date.now() - t0 > 60000) throw new Error('not every mesh was read: ' + said());
        await new Promise((r) => setTimeout(r, 100)); } return true; })()""", timeout=90)
    got = live.evaluate("""(() => { const s = window.__cw._scene(), b = document.querySelector('.ws-cmp-scroll');
      return {cells: document.querySelectorAll('.ws-cmp-cell').length, drawn: s.drawn(), held: window.__cw._held().length, scrolls: b.scrollHeight > b.clientHeight + 50,
              facts: [...document.querySelectorAll('.ws-cmp-facts')].map((f) => f.textContent), card: window.__card(),
              small: [...document.querySelectorAll('.ws-cmp-cell')].some((c) => c.offsetWidth < 199 || c.offsetHeight < 149)}; })()""", timeout=30)
    assert got["cells"] == 24 and got["scrolls"] and not got["small"], got
    assert len(got["drawn"]) <= 18 and got["drawn"][0] == 1, got["drawn"]
    assert got["held"] < 24, "the meshes out of sight stayed in memory past the share kept"
    assert all(" cells \u00b7 lowest " in f for f in got["facts"]), got["facts"]     # each one's worst value is known all the same
    shot(live, "compare_many_1440")
    # the wheel scrolls the grid (Ctrl zooms), the far ones are read again and drawn, the first let go; the camera stays
    cam = live.evaluate("window.__cw._scene().camera(0).position")
    r = live.evaluate("(() => { const r = document.querySelector('.ws-cmp-gl').getBoundingClientRect(); return [r.left + 80, r.top + 80]; })()")
    for _ in range(12):
        live._send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": r[0], "y": r[1], "deltaX": 0, "deltaY": 900})
    live.wait_for("window.__cw._scene().drawn().includes(24) && !window.__cw._scene().drawn().includes(1)", timeout=30, what="the last build drawn")
    end = live.evaluate("({cam: window.__cw._scene().camera(0).position, card: window.__card(), touched: window.__cw._scene().touched()})")
    assert end["cam"] == cam and end["touched"] is False, (cam, end)
    assert 0 < end["card"][1] < 1.6 * got["card"][1], ("the meshes scrolled away stayed on the card", got["card"], end["card"])
    live.settle(0.3)
    shot(live, "compare_many_scrolled_1440")
    live._send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": r[0], "y": r[1], "deltaX": 0, "deltaY": -120, "modifiers": 2})
    live.settle(0.3)
    assert live.evaluate("window.__cw._scene().touched()") is True
    assert live.evaluate("document.querySelectorAll('#ws07-win canvas').length") == 1
    assert_clean(live, "24 builds compared")


def test_shape_ramp_is_one_ramp_shared_with_the_viewer():
    # ONE PLACE (approved 21 Dec): the Viewer builds its colours from compare/shape_ramp.js's rampPoints - it has no
    # stops of its own to drift from Compare's
    viewer = (REPO / "apps/console/public/static/js/viewer/viewer.js").read_text()
    assert 'import { rampPoints, colourOn } from "../workspace/compare/shape_ramp.js";' in viewer
    assert "rampPoints(lo,lim,hi,open)" in viewer.replace(" ", "")
    assert not re.search(r"const STOPS=\[\[", viewer) and "const PAST=" not in viewer
    # ...and the stop values live in viewer/shape_stops.js alone
    ramp = (REPO / "apps/console/public/static/js/workspace/compare/shape_ramp.js").read_text()
    assert 'from "../../viewer/shape_stops.js"' in ramp and not re.search(r"SHAPE_STOPS\s*=", ramp)
    # and the rule: 1.3 x the limit unless the mesh goes further, the bar from the floor
    assert "Math.max(lim*1.3,md.max||0)" in viewer.replace(" ", "")


def test_the_approved_ramp_is_amber_up_to_the_limit_and_red_only_past_it(live):
    open_stage(live, 1440)
    got = live.evaluate("""(async () => {
      const { flipFor, shapeRamp } = await import('/static/js/workspace/compare/shape_ramp.js');
      const fm = flipFor({low: true, best: 1, limit: 0.1, max: null, min: 0.05}), rp = shapeRamp(fm);
      const at = (q) => { const o = [0, 0, 0]; rp.color(fm.flip(q), o, 0); return o.map(Math.round); };
      return {ideal: at(1), inside: at(0.2), limit: at(0.1001), past: at(0.099), deep: at(0.0)};
    })()""")
    red = lambda c: c[0] > 150 and c[1] < 80 and c[2] < 80   # noqa: E731
    amber = lambda c: c[0] > 200 and 140 < c[1] < 200 and c[2] < 120   # noqa: E731
    assert not any(red(got[k]) for k in ("ideal", "inside", "limit")), got
    assert amber(got["limit"]), got
    assert red(got["past"]) and red(got["deep"]) or got["deep"][0] > 120 and got["deep"][1] < 30, got


@pytest.mark.parametrize("width", [1280, 1440, 1920, 2560])
def test_compare_screens_at_each_width(live, width):
    _open(live, [1, 2, 3, 4, 5, 6], width=width, stacks=40, slices=80)
    live.settle(0.4)
    shot(live, f"compare_six_{width}")
    over = live.evaluate("""(() => { const w = document.getElementById('ws07-win').getBoundingClientRect();
      const bad = [...document.querySelectorAll('.ws-cmp-h > *:not([hidden]), .ws-cmp-cell, .ws-cmp-key .ws-mkey, .ws-cmp-key .ws-cmpk, .ws-cmp-facts')].filter((e) => {
        const r = e.getBoundingClientRect(); if (!r.width) return false;
        return r.left < w.left - 1 || r.right > w.right + 1 || r.top < w.top - 1 || r.bottom > w.bottom + 1; });
      const h = document.querySelector('.ws-cmp-h').getBoundingClientRect(), c = document.querySelector('.ws-cmp-cell').getBoundingClientRect();
      return {bad: bad.map((e) => e.className), overlap: c.top < h.bottom - 1}; })()""")
    assert over == {"bad": [], "overlap": False}, f"at {width}px: {over}"
    # chat folded: the work area takes the whole width and the grid follows
    live.evaluate("document.getElementById('ws07').style.setProperty('--chatw', '0px'); true")
    live.settle(0.4)
    shot(live, f"compare_six_{width}_chat_folded")


def test_the_shape_keys_ends_are_the_fields_own_range_never_a_padded_scale(live):
    # Areen, dev, 18 Dec: an angle key read -14.7 deg at its top (1.3 x the limit, from a perfect element)
    _open(live, [1, 2], colour_by="scaled_jacobian")
    got = live.evaluate("""(() => { const k = document.querySelector('.ws-cmp-key .ws-cmpk');
      const t = [...k.querySelectorAll('.ws-cmpk-t:not(.lim)')];
      return [t[0].textContent, t[t.length - 1].textContent, k.querySelector('.ws-cmpk-t.lim').textContent]; })()""")
    # scaled Jacobian runs 0 to 1 (1 ideal) from left to right, as the Viewer's bar and the panel's spread do (Areen,
    # V2 21 Dec); the limit inside, near the left end
    assert got[0] == "0" and got[1] == "1 ideal" and got[2] == "limit 0.10", got
    where = live.evaluate("""(() => { const k = document.querySelector('.ws-cmp-key .ws-cmpk');
      const bar = k.querySelector('.ws-cmpk-bar').getBoundingClientRect();
      const t = [...k.querySelectorAll('.ws-cmpk-t:not(.lim)')].map((e) => e.getBoundingClientRect());
      const lim = k.querySelector('.ws-cmpk-lim').getBoundingClientRect();
      return {lo: t[0].left - bar.left, hi: bar.right - t[t.length - 1].right, lim: (lim.left + lim.width / 2 - bar.left) / bar.width,
              bg: getComputedStyle(k.querySelector('.ws-cmpk-bar')).backgroundImage}; })()""")
    # "0" starts at the bar's left end and "1 ideal" ends at its right end
    assert abs(where["lo"]) < 2 and abs(where["hi"]) < 2, where
    assert 0.05 < where["lim"] < 0.15, where
    # the faces' colours are drawn mirrored (from the right): the worst values' colour sits at the left, by 0
    assert "to left" in where["bg"], where
    # the rule for every shape measure, on the dev case and the others: ends from the field, widened only to the limit
    out = live.evaluate("""(async () => {
      const { flipFor, keyWindow } = await import('/static/js/workspace/compare/shape_ramp.js');
      const ang = {low: true, best: 70.53, limit: 5, unit: '°'}, fa = flipFor(ang);
      const asp = {low: false, limit: 10, floor: 1}, fs = flipFor(asp);
      const sj = {low: true, best: 1, limit: 0.1}, fj = flipFor(sj);
      const nat = (m, f, w) => w.slice(0, 2).map((x) => m.low ? m.best - x : x).map((x) => Math.round(x * 1000) / 1000);
      return {
        angle: nat(ang, fa, keyWindow(ang, fa, [12.4, 70.1])),          // worst 12.4, best 70.1, limit 5: 70.1 .. 5
        angleOver: nat(ang, fa, keyWindow(ang, fa, [3.2, 69.0])),       // past the limit: 69 .. 3.2
        aspect: nat(asp, fs, keyWindow(asp, fs, [1.1, 6.06])),          // 1.1 .. 10 (the limit past the worst)
        aspectOver: nat(asp, fs, keyWindow(asp, fs, [1.1, 14.2])),      // 1.1 .. 14.2
        sj: nat(sj, fj, keyWindow(sj, fj, [0.131, 0.98])),              // 1 .. 0
      };
    })()""")
    assert out == {"angle": [70.1, 5], "angleOver": [69.0, 3.2], "aspect": [1.1, 10], "aspectOver": [1.1, 14.2],
                   "sj": [1, 0]}, out
    assert_clean(live, "the shape key's ends")


# ---------------------------------------------------------------- v3 (e3_compare_selected): the panel and the bar

FULL = {"build": 5, "status": "passed",
        "elements": {"kind": "tet", "order": 2, "count": 1213560, "nodes": 1781902},
        "measures": [
            {"key": "scaled_jacobian", "label": "Scaled Jacobian", "unit": "", "n": 1213560, "worst": 0.177, "limit": 0.1,
             "past": 0, "past_share": 0.0, "past_side": "below",
             "bins": [{"from": i / 10, "to": (i + 1) / 10, "count": c, "past": 0} for i, c in enumerate([0, 0, 40, 900, 4000, 9e4, 3e5, 4e5, 3e5, 1e5])]},
            {"key": "non_ortho", "label": "Non-orthogonality", "unit": "\u00b0", "n": 1213560, "worst": 74.2, "limit": 70,
             "past": 4854, "past_share": 0.004, "past_side": "above",
             "bins": [{"from": 0, "to": 35, "count": 9e5, "past": 0}, {"from": 35, "to": 70, "count": 3e5, "past": 0},
                      {"from": 70, "to": 105, "count": 4854, "past": 4854}]},
            {"key": "size", "label": "Cell size", "unit": "mm", "n": 1213560,
             "bins": [{"from": 0.3, "to": 1, "count": 5e5, "past": 0}, {"from": 1, "to": 3.5, "count": 7e5, "past": 0}]}],
        "size": {"min_mm": 0.31, "median_mm": 0.74, "max_mm": 3.5},
        "time": {"seconds": 4320, "steps": [{"name": "Filling the volume", "seconds": 3000}]},
        "mesher": {"engine": "gmsh", "version": "4.15", "volume_mesher": "HXT"},
        "differs": [{"key": "base_size_mm", "label": "Base size", "unit": "mm", "value": 1.0, "others": {"3": 1.2, "7": 0.8}},
                    {"key": "growth", "label": "Growth", "unit": "", "value": 1.2, "others": {"3": 1.3, "7": 1.3}}],
        "verdict": {"status": "passed", "words": "Passed", "summary": "Passed at 1.2 M cells.",
                    "notes": ["The one to use for the stress run: worst 0.177 at the fillet."]},
        "files": [{"kind": "mesh", "label": "bracket_b5.inp", "bytes": 96400000, "url": "/files/b5.inp"},
                  {"kind": "report", "label": "quality_report.pdf", "bytes": 1300000, "url": "/files/b5.pdf"}]}
SPARSE = {"build": 7, "status": "passed", "elements": {"count": 845000}}

PANEL = """(() => { const p = document.querySelector('.ws-cmpp');
  const words = (e) => { const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT), out = [];
    while (w.nextNode()) { const x = w.currentNode.textContent.trim(); if (x) out.push(x); } return out.join(' '); };
  const t = (s) => { const e = p.querySelector(s); return e ? words(e) : null; };
  return { hidden: p.hidden, n: p.dataset.n, title: t('.ws-cmpp-t b'), status: t('.ws-cmpp-st'), sub: t('.ws-cmpp-sub'),
    secs: [...p.querySelectorAll('.ws-cmpp-sec')].map((x) => x.dataset.sec),
    measures: [...p.querySelectorAll('.ws-cmpp-m')].map((m) => [m.querySelector('.n').textContent, m.querySelector('.w').textContent,
      m.querySelector('.u').textContent, m.querySelectorAll('.ws-cmpp-hist i').length, m.querySelectorAll('.ws-cmpp-hist i.past').length]),
    kv: [...p.querySelectorAll('.ws-cmpp-kv')].map(words),
    differs: [...p.querySelectorAll('.ws-cmpp-df')].map(words),
    opus: t('[data-sec=verdict]'),
    files: [...p.querySelectorAll('.ws-cmpp-f')].map((f) => [words(f), f.getAttribute('href'), f.hasAttribute('download')]),
    open: t('.ws-cmp-open'), download: p.querySelector('.ws-cmpp-dl') && p.querySelector('.ws-cmpp-dl').getAttribute('href'),
    hint: t('.ws-cmpp-hint'), loading: t('.ws-cmpp-note') }; })()"""


def _click_cell(live, i):
    r = live.evaluate(f"""(() => {{ const r = document.querySelectorAll('.ws-cmp-cell')[{i}].getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2]; }})()""")
    live.click(*r)
    live.settle(0.3)


def test_a_selected_tile_wears_the_crimson_mark_and_only_it(live):
    _open(live, [3, 5, 7], colour_by="scaled_jacobian", details={"5": FULL})
    _click_cell(live, 1)
    got = live.evaluate("""(() => [...document.querySelectorAll('.ws-cmp-cell')].map((c) => getComputedStyle(c, '::after').boxShadow))()""")
    accent = live.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()")
    assert accent.lower() == "#d21319"
    assert "rgb(210, 19, 25)" in got[1] and "inset" in got[1], got
    assert all("rgb(210, 19, 25)" not in g for i, g in enumerate(got) if i != 1), got


def test_the_panel_says_what_the_selected_mesh_is(live):
    _open(live, [3, 5, 7], colour_by="scaled_jacobian", details={"5": FULL})
    assert live.evaluate("document.querySelector('.ws-cmpp').hidden") is True, "the panel shows before a pick"
    _click_cell(live, 1)
    live.wait_for("!document.querySelector('.ws-cmpp .ws-cmpp-note')", what="the details drawn")
    got = live.evaluate(PANEL)
    assert live.evaluate("window.__dcalls") == [["s1", 5, [3, 7]]], "the details asked for against the other tiles"
    assert got["hidden"] is False and got["n"] == "5" and got["title"] == "Build 5" and got["status"] == "Passed", got
    assert got["sub"] == "1,213,560 quadratic tets · 1,781,902 nodes", got
    assert got["secs"] == ["measures", "facts", "differs", "verdict", "files"], got
    assert got["measures"] == [["Scaled Jacobian", "0.177", "none", 10, 0], ["Non-orthogonality", "74.2°", "0.4%", 3, 1],
                               ["Cell size", "", "no limit", 2, 0]], got
    assert got["kv"] == ["Sizes 0.31 – 3.5 mm median 0.74", "Time 1 h 12 min", "Mesher gmsh 4.15 · HXT"], got
    assert got["differs"] == ["Base size 1 mm Build 3 1.2 mm · Build 7 0.80 mm", "Growth 1.2 1.3 in the others"], got
    assert got["opus"] == "Opus The one to use for the stress run: worst 0.177 at the fillet.", got
    assert got["files"] == [["bracket_b5.inp 96.4 MB", "/files/b5.inp", True], ["quality_report.pdf 1.3 MB", "/files/b5.pdf", True]], got
    assert got["open"] == "Open in Viewer" and got["download"] == "/files/b5.inp" and got["hint"] == "Enter opens it", got
    shot(live, "compare_panel_full_1440")
    # x closes it and lets the mesh go
    live.evaluate("document.querySelector('.ws-cmpp-x').click(); true")
    assert live.evaluate("[document.querySelector('.ws-cmpp').hidden, window.__cw.selected()]") == [True, None]
    assert_clean(live, "the panel")


def test_the_panel_leaves_out_what_the_record_does_not_have(live):
    _open(live, [3, 5, 7], colour_by="scaled_jacobian", details={"5": FULL, "7": SPARSE})
    _click_cell(live, 2)
    live.wait_for("!document.querySelector('.ws-cmpp .ws-cmpp-note')", what="the details drawn")
    got = live.evaluate(PANEL)
    assert got["n"] == "7" and got["sub"] == "845,000 elements", got
    assert got["status"] is None and got["secs"] == [] and got["opus"] is None, got
    assert got["measures"] == [] and got["kv"] == [] and got["differs"] == [] and got["files"] == [], got
    assert got["download"] is None and got["open"] == "Open in Viewer", got
    # nothing made up in the words either: no dash, no zero, no "unknown"
    body = live.evaluate("document.querySelector('.ws-cmpp').textContent")
    assert not re.search(r"(^|\s)(-|—|0|unknown|n/a)(\s|$)", body, re.I), body
    # a build whose details cannot be read says so, and still opens
    _click_cell(live, 0)
    live.wait_for("document.querySelector('.ws-cmpp').dataset.n === '3' && "
                  "document.querySelector('.ws-cmpp-note')?.textContent === 'Could not be read.'", what="the failed read")
    live.evaluate("document.querySelector('.ws-cmp-open').click(); true")
    assert live.evaluate("window.__reg.R.opened") == [["viewer", {"builds": [3]}]]
    shot(live, "compare_panel_sparse_1440")
    assert_clean(live, "a sparse panel")


def test_the_shared_bar_reads_0_at_the_left_and_1_at_the_right_with_each_builds_worst(live):
    _open(live, [3, 5, 7], colour_by="scaled_jacobian", details={"5": FULL})
    got = live.evaluate("""(() => { const k = document.querySelector('.ws-cmp-key .ws-cmpk'), bar = k.querySelector('.ws-cmpk-bar').getBoundingClientRect();
      const ts = [...k.querySelectorAll('.ws-cmpk-t:not(.lim)')];
      const mid = (e) => { const r = e.getBoundingClientRect(); return (r.left + r.width / 2 - bar.left) / bar.width; };
      return { lo: k.dataset.lo, hi: k.dataset.hi, first: [ts[0].textContent, ts[0].getBoundingClientRect().left - bar.left],
               last: [ts[ts.length - 1].textContent, bar.right - ts[ts.length - 1].getBoundingClientRect().right],
               words: k.querySelector('.ws-cmpk-h').textContent.replace(/\\s+/g, ' ').trim(),
               marks: [...k.querySelectorAll('.ws-cmpk-b')].map((b) => [b.dataset.n, b.textContent, +mid(b).toFixed(3), b.classList.contains('on')]),
               facts: [...document.querySelectorAll('.ws-cmp-facts')].map((f) => f.textContent),
               h: bar.height, w: bar.width }; })()""")
    assert got["lo"] == "0" and got["hi"] == "1", got
    assert got["first"][0] == "0" and abs(got["first"][1]) < 2, got
    assert got["last"][0] == "1 ideal" and abs(got["last"][1]) < 2, got
    assert got["words"] == "Scaled Jacobian · 1 is ideal · Shared range, all 3 builds", got
    assert got["h"] <= 6 and got["w"] > 400, "a long thin bar"
    # each build's worst value marked where the tiles say it is
    lows = [float(f.split("lowest ")[1]) for f in got["facts"]]
    assert [m[0] for m in got["marks"]] == ["3", "5", "7"] or sorted(m[0] for m in got["marks"]) == ["3", "5", "7"], got
    for m in got["marks"]:
        want = lows[[3, 5, 7].index(int(m[0]))]
        assert abs(m[2] - want) < 0.02, (m, want)
    assert not any(m[3] for m in got["marks"]), "nothing selected yet"
    _click_cell(live, 1)
    on = live.evaluate("[...document.querySelectorAll('.ws-cmp-key .ws-cmpk-b.on')].map((b) => b.dataset.n)")
    assert on == ["5"], on
    shot(live, "compare_bar_selected_1440")


def test_escape_on_the_panels_own_button_lets_the_mesh_go(live):
    _open(live, [3, 5], colour_by="scaled_jacobian", details={"5": FULL})
    _click_cell(live, 1)
    live.evaluate("document.querySelector('.ws-cmp-open').focus(); document.activeElement.dispatchEvent("
                  "new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); true")
    assert live.evaluate("[window.__cw.selected(), document.querySelector('.ws-cmpp').hidden]") == [None, True]
    assert live.evaluate("window.__reg.R.opened") == [], "Escape never opens"



# ---------------------------------------------------------------- every part framed in its own tile

FRAMED = """(() => { const s = window.__cw._scene();
  return [...document.querySelectorAll('.ws-cmp-cell')].map((c, i) => {
    const t = c.querySelector('.ws-cmp-view').getBoundingClientRect(), b = s.partBox(i);
    const mx = t.width * 0.02, my = t.height * 0.02;
    return { inside: b.left >= t.left + mx && b.right <= t.right - mx && b.top >= t.top + my && b.bottom <= t.bottom - my,
             fill: +Math.max((b.right - b.left) / t.width, (b.bottom - b.top) / t.height).toFixed(2), box: b, tile: [t.left, t.top, t.right, t.bottom] };
  }); })()"""


@pytest.mark.parametrize("shape", ["wing", "bracket"])
@pytest.mark.parametrize("width", [1440, 1920])
def test_each_part_is_framed_in_its_tile_from_its_own_bounds(live, shape, width):
    _open(live, [3, 5, 7, 9], colour_by="scaled_jacobian", details={"5": FULL}, shape=shape, width=width)
    live.settle(0.3)
    at_load = live.evaluate(FRAMED)
    assert all(t["inside"] for t in at_load), at_load
    # framed, not lost in the tile: the part fills most of it one way (fitBounds' 0.9 of the view)
    assert all(t["fill"] >= 0.6 for t in at_load), at_load
    assert live.evaluate("window.__cw._scene().sameCamera()") is True, "one camera across the tiles while locked"
    # a click selects a tile and opens the panel: every tile changes, and every part is framed again in its new tile
    _click_cell(live, 1)
    live.wait_for("!document.querySelector('.ws-cmpp').hidden", what="the panel")
    live.settle(0.4)
    narrowed = live.evaluate(FRAMED)
    assert narrowed[0]["tile"] != at_load[0]["tile"], "the panel should leave the tiles less room"
    assert max(t["tile"][2] for t in narrowed) < max(t["tile"][2] for t in at_load) - 50, narrowed
    assert all(t["inside"] for t in narrowed), narrowed
    assert live.evaluate("window.__cw._scene().touched()") is False, "a click is not a camera move"
    out = shot(live, f"compare_framed_{shape}_{width}")
    # nothing left over between the tiles from the wider frame before the panel opened: the gap is one flat colour
    from PIL import Image
    gap = live.evaluate("""(() => { const a = document.querySelectorAll('.ws-cmp-cell')[0].getBoundingClientRect(),
      b = document.querySelectorAll('.ws-cmp-cell')[1].getBoundingClientRect(); return b.left > a.right ? [a.right + 1, a.top + 4, b.left - 1, a.bottom - 4] : [a.left + 4, a.bottom + 1, a.right - 4, b.top - 1]; })()""")
    px = Image.open(out).convert("RGB").crop(tuple(round(v) for v in gap)).getdata()
    assert max(max(c) for c in px) - min(min(c) for c in px) < 12, f"a part drawn in the gap between tiles: {gap}"
    # once the user turns the part, a size change never reframes it
    r = live.evaluate("""(() => { const r = document.querySelectorAll('.ws-cmp-cell')[0].getBoundingClientRect();
      return [r.left + r.width / 2, r.top + r.height / 2]; })()""")
    x, y = r
    live._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    live._send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
    for k in range(1, 7):
        live._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x + 10 * k, "y": y + 2 * k, "button": "left", "buttons": 1})
    live._send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x + 60, "y": y + 12, "button": "left", "clickCount": 1})
    live.settle(0.2)
    cam = "window.__cw._scene().camera(0)"
    moved = live.evaluate(cam)
    assert live.evaluate("window.__cw._scene().touched()") is True
    live.evaluate("document.querySelector('.ws-cmpp-x').click(); true")      # the panel closes: the tiles widen again
    live.settle(0.4)
    assert live.evaluate(cam) == moved, "the camera was reframed after the user moved it"
