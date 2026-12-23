# Responsibility: Verify the build tree on the Pipeline, Compare and Plot tabs (Areen, 22 Dec) in the real frame: the same
#                 list at the same place on all three, open or hidden and unfolded alike; boxes on Compare and Plot only;
#                 one set of ticks for both, kept over a tab switch and a reload; rows, a study's row and the file's row
#                 tick with mouse and keyboard and never open a pipeline; Compare and every kind of graph show exactly the
#                 ticked builds; a build that finishes arrives ticked until somebody has chosen.
# Boundaries: the shipped page over the mock layer (?mock=1); what each graph draws in detail is test_ws_plot_*'s, the
#             grid's own layout and cameras test_ws_compare_grid's. Pictures go to WS07_SHOTS (default ~/ui/shots/ticks).
from __future__ import annotations

import json
import os
from pathlib import Path

import _shots
import pytest
from _shots import screenshot, set_viewport
from conftest import assert_clean
from test_ws_plot_frame import _ready

pytestmark = pytest.mark.ui

SHOTS = Path(os.environ.get("WS07_SHOTS", str(Path.home() / "ui" / "shots" / "ticks")))
TABS = ("pipeline", "compare", "plot")
VIS = "[...document.querySelectorAll('.wpl-tree')].find((t) => t.offsetWidth > 0)"
WIN = "[...document.querySelectorAll('.wpl-win')].find((t) => t.offsetWidth > 0)"
HISTOGRAM = {"kind": "histogram", "checks": True}
KINDS = [{"kind": k, "x": "base_size_mm", "y": "worst_shape", "checks": True} for k in ("scatter", "line", "bar")] + [HISTOGRAM]


def _part(live, base_url, keep=None, size=(1440, 900), fresh=True):
    """The demo part in the frame, with only the builds in `keep` (None: all eighteen)."""
    set_viewport(live, *size)
    if fresh:                 # (what another test ticked in this browser is not this one's)
        live.evaluate("localStorage.clear(); true")
    _ready(live, base_url)
    live.evaluate("document.documentElement.dataset.viewport = 'charcoal'; document.documentElement.dataset.theme = 'dark'")
    live.evaluate(f"""(async () => {{ const keep = {json.dumps(keep)};
      const P = window.__P = await import('/static/js/workspace/builds/picker.js');
      const m = await import('/static/js/api/mock_workspace.js'), part = m.installed();
      window.__relist = async () => {{ const api = await import('/static/js/api/workspace.js'); const got = await api.listBuilds('mock-wing');
        P.setBuilds(got.builds || got); return true; }};
      if (keep) {{ const left = part.builds.filter((b) => keep.includes(b.number)); part.builds.splice(0, part.builds.length, ...left); await window.__relist(); }}
      window.__part = part; return true; }})()""")


def _tab(live, name, args=None):
    live.evaluate(f"window.__reg.openWindow('{name}', {json.dumps(args or {})}); true")
    live.wait_for(f"!!({VIS}) && document.getElementById('workbench').dataset.wsShow === '{name}' && !!({VIS}).querySelector('.wpl-row')",
                  timeout=30, what=f"the tree on {name}")
    live.settle(0.6)          # (a window eases in)


def _tree(live):
    return live.evaluate(f"""(() => {{ const t = {VIS}, b = ({WIN}).querySelector('.wpl-tree-btn'), r = (e) => {{ const x = e.getBoundingClientRect();
        return [x.left, x.top, x.width, x.height].map(Math.round); }};
      return {{ nav: r(t), btn: r(b), rows: [...t.querySelectorAll('.wpl-tree-part, .wpl-row')].map((e) => [r(e), e.querySelector('.wpl-tn') ? e.querySelector('.wpl-tn').textContent : e.textContent]),
        names: [...t.querySelectorAll('.wpl-tn')].map((e) => r(e)), boxes: t.querySelectorAll('.wpl-box').length }}; }})()""")


def _ticked(live):
    return live.evaluate("window.__P.ticked()")


def _tiles(live):
    return live.evaluate("[...document.querySelectorAll('.ws-cmp-cell')].map((c) => Number(c.dataset.n))")


def _shoot(live, name):
    _shots.SHOTS = SHOTS
    live.settle(0.6)
    return screenshot(live, name)


def test_the_tree_stands_still_from_tab_to_tab_and_has_boxes_on_two(live, base_url):
    _part(live, base_url)
    seen = {}
    for t in TABS:
        _tab(live, t)
        seen[t] = _tree(live)
    for t in ("compare", "plot"):
        assert {k: seen[t][k] for k in ("nav", "btn", "rows")} == {k: seen["pipeline"][k] for k in ("nav", "btn", "rows")}, t
    assert seen["pipeline"]["boxes"] == 0
    assert seen["compare"]["boxes"] == seen["plot"]["boxes"] == len(seen["compare"]["rows"]) > 4
    # folded on one tab, folded on all; hidden on one, hidden on all
    live.evaluate(f"({VIS}).querySelector('.wpl-folder .wpl-chev').click(); true")
    folded = _tree(live)["rows"]
    assert len(folded) != len(seen["plot"]["rows"])
    _tab(live, "pipeline")
    assert _tree(live)["rows"] == folded
    live.evaluate(f"({WIN}).querySelector('.wpl-tree-btn').click(); true")
    for t in TABS:
        live.evaluate(f"window.__reg.openWindow('{t}', {{}}); true")
        live.wait_for(f"document.getElementById('workbench').dataset.wsShow === '{t}' && !!({WIN})", what=t)
        assert live.evaluate(f"[!({VIS}), ({WIN}).querySelector('.wpl-tree-btn').getAttribute('aria-pressed')]") == [True, "false"], t
    live.evaluate(f"({WIN}).querySelector('.wpl-tree-btn').click(); true")
    assert_clean(live, "the tree on three tabs")


def test_rows_tick_and_never_open_a_pipeline_and_the_choice_is_kept(live, base_url):
    _part(live, base_url)
    _tab(live, "compare")
    every = _ticked(live)
    assert every == [1, 2, 3, 6, 7, 8, 9, 10, 11, 12, 14, 18], "all with a mesh, none building or not delivered"
    live.evaluate(f"({VIS}).querySelector('[data-mesh=\"2\"]').click(); true")
    assert _ticked(live) == [n for n in every if n != 2]
    assert live.evaluate("document.getElementById('workbench').dataset.wsShow") == "compare", "a row opened something"
    # one with no mesh: its box is off and says why
    off = live.evaluate(f"""(() => {{ const r = ({VIS}).querySelector('[data-mesh="4"]'); r.click();
      return [r.getAttribute('aria-disabled'), r.getAttribute('aria-checked'), r.title]; }})()""")
    assert off[:2] == ["true", "false"] and "no mesh" in off[2] and 4 not in _ticked(live), off
    # the study's row: its meshes together
    study = f"({VIS}).querySelector('.wpl-folder')"
    live.evaluate(f"{study}.click(); true")
    assert _ticked(live) == [1, 3] and live.evaluate(f"{study}.getAttribute('aria-checked')") == "false"
    live.evaluate(f"{study}.click(); true")
    assert _ticked(live) == [n for n in every if n != 2]
    live.wait_for(f"[...document.querySelectorAll('.ws-cmp-cell')].length === {len(every) - 1}", what="the tiles")
    # the file's row: all of them, none of them
    part = f"({VIS}).querySelector('.wpl-tree-part')"
    assert live.evaluate(f"{part}.getAttribute('aria-checked')") == "mixed"
    live.evaluate(f"{part}.click(); true")
    assert _ticked(live) == every and live.evaluate(f"{part}.getAttribute('aria-checked')") == "true"
    live.evaluate(f"{part}.click(); true")
    assert _ticked(live) == []
    assert live.evaluate("document.querySelector('.ws-cmp-empty').textContent") == "Tick a build in the list to compare it."
    _tab(live, "plot")
    assert live.evaluate("document.querySelector('.wsp-empty').textContent") == "Tick a build in the list to plot it."
    live.evaluate(f"({VIS}).querySelector('[data-mesh=\"1\"]').click(); ({VIS}).querySelector('[data-mesh=\"3\"]').click(); true")
    _tab(live, "compare")
    assert _tiles(live) == [1, 3] == _ticked(live)
    # a reload finds the same ticks
    _part(live, base_url, fresh=False)
    _tab(live, "plot")
    assert _ticked(live) == [1, 3]
    assert_clean(live, "ticks across the tabs")


def test_the_boxes_work_from_the_keyboard(live, base_url):
    _part(live, base_url, keep=[1, 2, 3])
    _tab(live, "compare")

    def key(k, code, vk, text=""):
        for kind in ("keyDown", "keyUp"):
            live._send("Input.dispatchKeyEvent", {"type": kind, "key": k, "code": code, "windowsVirtualKeyCode": vk,
                                                  **({"text": text} if text and kind == "keyDown" else {})})
        live.settle(0.1)
    live.settle(1.0)
    live.evaluate(f"({VIS}).querySelector('.wpl-tree-part').focus(); true")
    assert live.evaluate("document.activeElement.className") == "wpl-tree-part"
    key(" ", "Space", 32, " ")
    assert _ticked(live) == []
    key("ArrowDown", "ArrowDown", 40)
    key("ArrowDown", "ArrowDown", 40)
    key(" ", "Space", 32, " ")
    assert _ticked(live) == [2]
    key("ArrowDown", "ArrowDown", 40)
    key("Enter", "Enter", 13, "\r")
    assert _ticked(live) == [2, 3]
    at = live.evaluate("(() => { const a = document.activeElement; return [a.dataset.mesh, a.getAttribute('role'), a.getAttribute('aria-checked'), a.getAttribute('aria-label')]; })()")
    assert at == ["3", "treeitem", "true", "Build 3, Passed"], at
    assert live.evaluate("document.getElementById('workbench').dataset.wsShow") == "compare"
    assert_clean(live, "ticks by keyboard")


def test_a_build_that_finishes_arrives_ticked_until_somebody_has_chosen(live, base_url):
    _part(live, base_url)
    _tab(live, "plot")
    done = "(async (n) => { Object.assign(window.__part.builds.find((b) => b.number === n), {status: 'passed'}); return window.__relist(); })"
    live.evaluate(f"{done}(13)")
    assert 13 in _ticked(live)
    live.evaluate(f"({VIS}).querySelector('[data-mesh=\"1\"]').click(); true")
    live.evaluate(f"{done}(15)")
    assert 15 not in _ticked(live) and 1 not in _ticked(live) and 13 in _ticked(live)
    assert live.evaluate(f"({VIS}).querySelector('[data-mesh=\"15\"]').getAttribute('aria-disabled')") is None
    assert_clean(live, "a build arriving")


def _at(live, js):
    """The pointer in the middle of what `js` finds."""
    x, y = live.evaluate(f"(() => {{ const e = {js}; e.scrollIntoView({{block: 'nearest'}}); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
    live._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    live.settle(0.3)


def _strong(live, kind):
    """[the builds a plot brings out, the opacity of the others] - none brought out: every build is as it was."""
    return live.evaluate(f"""(() => {{ const s = document.querySelector('.pl-kind-{kind}'), of = (e) => Number(e.dataset.build), faint = (e) => getComputedStyle(e.querySelector('.pl-bar') || e).opacity;
      const marks = [...s.querySelectorAll('.pl-points>*')], on = marks.filter((e) => e.classList.contains('is-on'));
      if (!s.classList.contains('has-on')) return [[], [...new Set(marks.map(faint))].join()];
      return [[...new Set(on.map(of))].sort((a, b) => a - b), [...new Set(marks.filter((e) => !on.includes(e)).map(faint))].join()]; }})()""")


def test_a_build_pointed_at_stands_out_on_every_plot(live, base_url):
    """With twelve builds the histogram's lines were one pale colour: pointing at a build says which is which."""
    _part(live, base_url)
    ticked = _ticked(live)
    assert len(ticked) > 6
    _tab(live, "plot", {"plots": KINDS})
    for kind in ("scatter", "line", "bar", "histogram"):
        live.wait_for(f"!!document.querySelector('.pl-kind-{kind}')", timeout=30, what=kind)
        assert _strong(live, kind) == [[], "0.9" if kind == "bar" else "1"], kind
    n = ticked[3]
    # a row of the tree
    live.evaluate(f"(({VIS}).querySelectorAll('.wpl-folder[aria-expanded=false]')).forEach((f) => f.querySelector('.wpl-chev').click()); true")
    live.settle(0.3)
    _at(live, f"({VIS}).querySelector('[data-mesh=\"{n}\"]')")
    for kind in ("scatter", "line", "bar", "histogram"):
        assert _strong(live, kind) == [[n], "0.18"], kind
    assert live.evaluate(f"getComputedStyle(document.querySelector('.pl-kind-histogram .pl-out[data-build=\"{n}\"] .pl-outline')).strokeWidth") == "2px"
    live.evaluate("document.querySelector('.pl-kind-histogram').scrollIntoView({block: 'center'}); true")
    _shoot(live, "pointed_tree.png")
    # the whole part's row: every build, so nothing goes faint
    _at(live, f"({VIS}).querySelector('.wpl-tree-part')")
    assert _strong(live, "histogram") == [[], "1"]
    # its name in the histogram's key
    key = "[...document.querySelectorAll('.pl-kind-histogram .pl-name')]"
    m = live.evaluate(f"Number({key}[1].dataset.build)")
    _at(live, f"{key}[1]")
    assert _strong(live, "histogram") == [[m], "0.18"] and _strong(live, "bar") == [[m], "0.18"]
    # a line of the histogram: it stands out and is named
    live._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 5, "y": 5})
    live.settle(0.3)
    assert _strong(live, "histogram") == [[], "1"], "the pointer left"
    k = live.evaluate("""(() => { const g = [...document.querySelectorAll('.pl-kind-histogram .pl-bing')].filter((e) => Number(e.dataset.count) > 0)
        .map((e) => ({ e, r: e.querySelector('.pl-hit').getBoundingClientRect() }));
      // (a line no other lies on, there: two builds made alike have the same one)
      const alone = g.filter((a) => g.every((b) => b === a || b.r.right <= a.r.left || b.r.left >= a.r.right || Math.abs(b.r.top - a.r.top) > 3));
      const best = alone.reduce((m, x) => (x.r.top < m.r.top ? x : m));
      best.e.id = 'the-top'; return Number(best.e.dataset.build); })()""")
    _at(live, "document.querySelector('#the-top .pl-hit')")
    assert _strong(live, "histogram") == [[k], "0.18"]
    assert live.evaluate(f"document.querySelector('.wsp-tip').textContent.startsWith(window.__P.buildName({k}) + ' ·') && !document.querySelector('.wsp-tip').hidden")
    _shoot(live, "pointed_line.png")
    live._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 5, "y": 5})
    assert_clean(live, "pointing at builds")


@pytest.mark.parametrize("w,h", [(1440, 900), (1920, 1080)])
@pytest.mark.parametrize("name,keep", [("one", [1]), ("three", [1, 2, 3]), ("many", None)])
def test_each_tab_with_one_three_and_many_builds(live, base_url, w, h, name, keep):
    _part(live, base_url, keep=keep, size=(w, h))
    want = _ticked(live)
    _tab(live, "pipeline", {"builds": [keep[-1] if keep else 14]})
    _shoot(live, f"tab_pipeline_{name}_{w}.png")
    _tab(live, "compare")
    live.wait_for("document.querySelectorAll('.ws-cmp-cell').length > 0 && !document.querySelector('.ws-cmp-cell.is-loading')", timeout=60, what="the meshes")
    assert _tiles(live) == want
    _shoot(live, f"tab_compare_{name}_{w}.png")
    _tab(live, "plot", {"plots": KINDS})
    drawn = ("Object.fromEntries([...document.querySelectorAll('.wsp-plot')].map((p) => [((p.querySelector('.pl-svg') || {classList: []}).classList[1] || '').slice(8),"
             " [...new Set([...p.querySelectorAll('.pl-pt')].map((g) => Number(g.dataset.build)))].sort((a, b) => a - b)]))")
    for kind in ("scatter", "line", "bar", "histogram"):
        live.wait_for(f"JSON.stringify(({drawn})['{kind}']) === '{json.dumps(want, separators=(',', ':'))}'", timeout=30, what=f"{want} on the {kind}")
    live.evaluate("[...document.querySelectorAll('.wsp-plot')].find((p) => p.querySelector('.pl-kind-scatter')).scrollIntoView(); true")
    _shoot(live, f"tab_plot_{name}_{w}.png")
    for kind in ("bar", "histogram"):
        live.evaluate(f"[...document.querySelectorAll('.wsp-plot')].find((p) => p.querySelector('.pl-kind-{kind}')).scrollIntoView({{block: 'end'}}); true")
        _shoot(live, f"tab_plot_{kind}_{name}_{w}.png")
    assert_clean(live, f"{name} on each tab at {w}")
