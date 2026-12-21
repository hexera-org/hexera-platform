# Responsibility: Verify the one build picker (workspace/builds/picker.js, wave 8) in a real browser: builds numbered
#   1..N in start order, a family or study one build with its meshes inside it, a rebuild on its slot's row
#   ("Rebuilding") with the replaced try folded under the slot, a family never more rows than slots, the tick boxes one
#   shared state (every finished mesh ticked by default), the Pipeline's "Build k" dropdown that follows a build the
#   moment it starts, and Compare showing every finished ticked mesh (one alone with its quiet line).
# Boundaries: the shipped modules in the console page; the workspace api is stood in for. Pictures go to
#   PICKER_SHOTS (default ~/cleanout/shots/picker).
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest
from conftest import assert_clean
from test_ws_measures_kit import js, mesh_payload, open_stage
from test_ws_pipeline_v3 import GRAPH
from test_ws_plot_chart import PRELUDE

pytestmark = pytest.mark.ui

SHOTS = Path(os.environ.get("PICKER_SHOTS", str(Path.home() / "cleanout" / "shots" / "picker")))


def _row(n, status="passed", cells=None, study=None, rnd=None, slot=None, tr=None, name=None, kind=None, why=None):
    return {"number": n, "status": status, "study_id": study, "round": rnd, "slot": slot, "try": tr, "slot_name": name,
            "study_kind": kind, "why": why, "facts": {"cells": cells} if cells else {}}


#: Build 1 a single mesh; Build 2 a family of three whose medium is being rebuilt; Build 3 a two-round study; Build 4 a
#: single mesh building - the picture Areen approved (build_picker_mockup.png)
ROWS = [
    _row(1, cells=845_000),
    _row(2, cells=107_000, study="fam", rnd=1, slot=0, tr=1, name="coarse", kind="family"),
    _row(3, cells=300_000, study="fam", rnd=1, slot=1, tr=1, name="medium", kind="family"),
    _row(4, cells=741_000, study="fam", rnd=1, slot=2, tr=1, name="fine", kind="family"),
    _row(5, status="building", study="fam", rnd=2, slot=1, tr=2, name="medium", kind="family",
         why="same smoothing as coarse and fine"),
    _row(6, cells=50_000, study="st", rnd=1, slot=0, tr=1, kind="study"),
    _row(7, cells=60_000, study="st", rnd=1, slot=1, tr=1, kind="study"),
    _row(8, cells=70_000, study="st", rnd=2, slot=2, tr=1, kind="study"),
    _row(9, cells=80_000, study="st", rnd=2, slot=3, tr=1, kind="study"),
    _row(10, status="building"),
]


def _save(page, name: str, selector: str, pad: int = 12) -> Path:
    box = page.evaluate(f"""(() => {{ const e = document.querySelector({selector!r}); if (!e) return null;
      const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height]; }})()""")
    assert box, f"nothing to picture: {selector}"
    x, y, w, h = box
    data = page._send("Page.captureScreenshot", {"format": "png", "clip": {
        "x": max(0.0, x - pad), "y": max(0.0, y - pad), "width": w + 2 * pad, "height": h + 2 * pad, "scale": 1}},
        timeout=60)["data"]
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = SHOTS / f"{name}.png"
    out.write_bytes(base64.b64decode(data))
    return out


def _group(live, rows, studies=None):
    return live.evaluate(f"""(async () => {{
      const P = await import('/static/js/workspace/builds/picker.js');
      return P.groupBuilds({js(rows)}, {js(studies or [])}).map((g) => ({{k: g.k, kind: g.kindWords, status: g.status,
        count: g.count, meshes: g.meshes.map((m) => ({{name: m.name, n: m.n, status: m.status, count: m.count,
        earlier: m.earlier.map((e) => [e.n, e.words])}}))}}));
    }})()""")


def test_a_single_build_is_build_1(live):
    got = _group(live, [_row(1, cells=845_000)])
    assert got == [{"k": 1, "kind": "Single mesh", "status": "Done", "count": "845k",
                    "meshes": [{"name": "", "n": 1, "status": "Done", "count": "845k", "earlier": []}]}]


def test_a_family_with_a_rebuild_is_three_slots_and_a_study_one_build(live):
    got = _group(live, ROWS)
    assert [(g["k"], g["kind"], g["status"], g["count"]) for g in got] == [
        (1, "Single mesh", "Done", "845k"), (2, "Family", "2 of 3 done", ""), (3, "Mesh study", "Done", ""),
        (4, "Single mesh", "Building", "")]
    fam = got[1]["meshes"]
    assert [(m["name"], m["n"], m["status"], m["count"]) for m in fam] == [
        ("Coarse", 2, "Done", "107k"), ("Medium", 5, "Rebuilding", ""), ("Fine", 4, "Done", "741k")]
    assert fam[1]["earlier"] == [[3, "try 1 (replaced): same smoothing as coarse and fine"]]
    assert [m["name"] for m in got[2]["meshes"]] == ["Mesh 1", "Mesh 2", "Mesh 3", "Mesh 4"]
    # the rebuild finished: it is the slot's mesh, and the family is done
    done = [dict(r, status="passed", facts={"cells": 290_000}) if r["number"] == 5 else r for r in ROWS]
    fam2 = _group(live, done)[1]
    assert fam2["status"] == "Done" and fam2["meshes"][1]["status"] == "Done" and fam2["meshes"][1]["n"] == 5


def test_older_rows_without_slots_fall_back_to_their_order(live):
    rows = [dict(r, slot=None, **{"try": None}, slot_name=None, study_kind=None) for r in ROWS[5:9]]
    got = _group(live, rows, [{"id": "st", "kind": "study"}])
    assert [(g["kind"], [m["name"] for m in g["meshes"]]) for g in got] == [("Mesh study", ["Mesh 1", "Mesh 2", "Mesh 3", "Mesh 4"])]
    fam = [dict(r, slot=None, **{"try": None}, slot_name=None, study_kind=None) for r in ROWS[1:4]]
    got = _group(live, fam, [{"id": "fam", "kind": "family"}])
    assert [m["name"] for m in got[0]["meshes"]] == ["Coarse", "Medium", "Fine"]
    # a family's rebuild its plan has not named yet waits: never a fourth row
    got = _group(live, ROWS[1:5] + [_row(11, status="building", study="fam", rnd=3, kind="family")])
    assert len(got[0]["meshes"]) == 3


def test_ticks_are_one_shared_state_and_every_finished_mesh_is_ticked(live):
    got = live.evaluate(f"""(async () => {{
      localStorage.clear();
      const P = await import('/static/js/workspace/builds/picker.js');
      const {{ renderBuilds }} = await import('/static/js/workspace/builds/list.js');
      P.setPart('s-pick'); P.setBuilds({js(ROWS)}, []);
      const first = P.ticked(), shown = P.tickedFinished();
      // the Builds list and a dropdown, side by side; a tick in the dropdown is the list's tick too
      const a = document.createElement('div'), b = document.createElement('div');
      document.body.append(a, b);
      const draw = () => renderBuilds(a, {{builds: P.rows(), shown: 1}});
      draw(); P.subscribe((w) => {{ if (w === 'ticks') draw(); }});
      const dd = P.mountPicker(b, {{shown: () => 1}});
      b.querySelector('.bp-btn').click();
      const label = b.querySelector('.bp-btn').textContent;
      document.querySelector('.bp-pop:not([hidden]) .bp-row.bp-build[data-key="b:1"] .bp-tick').click();
      const after = P.ticked();
      const inList = a.querySelector('.bp-row.bp-build[data-key="b:1"] .bp-tick').getAttribute('aria-checked');
      // the family opens to its slots; the replaced try sits under its slot
      a.querySelector('.bp-fold[data-fold="s:fam"]').click();
      const meshes = [...a.querySelectorAll('.bp-row.bp-mesh')].map((r) => [r.querySelector('.bp-name').textContent,
        r.querySelector('.bp-status').textContent]);
      a.querySelector('.bp-tries-fold').click();
      const tries = [...a.querySelectorAll('.bp-try .bp-name')].map((x) => x.textContent);
      const famTick = a.querySelector('.bp-row.bp-build[data-key="s:fam"] .bp-tick').getAttribute('aria-checked');
      const builds = [...a.querySelectorAll('.bp-row.bp-build')].map((r) => [...r.children].map((c) => c.textContent.trim()).filter(Boolean).join(' | '));
      dd.destroy(); a.remove(); b.remove();
      return {{first, shown, after, inList, meshes, tries, famTick, label, builds}};
    }})()""")
    assert got["first"] == [2, 4, 6, 7, 8, 9], "the newest six finished meshes, the replaced try never"
    assert got["shown"] == [2, 4, 6, 7, 8, 9]
    assert got["label"] == "Build 1 \u25be"
    assert got["after"] == [1, 2, 4, 6, 7, 8, 9] and got["inList"] == "true"
    assert got["meshes"] == [["Coarse", "Done"], ["Medium", "Rebuilding"], ["Fine", "Done"]]
    assert got["tries"] == ["try 1 (replaced): same smoothing as coarse and fine"]
    assert got["famTick"] == "mixed"
    assert got["builds"] == ["Build 1 | Single mesh | Done | 845k", "Build 2 | Family \u25be | 2 of 3 done",
                             "Build 3 | Mesh study \u25b8 | Done", "Build 4 | Single mesh | Building"]
    assert_clean(live, "the build picker's ticks")


SETUP = """(async () => {
  localStorage.clear();
  const host = __PRELUDE__;
  host.style.height = '640px'; host.style.zIndex = '1';
  const P = await import('/static/js/workspace/builds/picker.js');
  const { createPipelineView } = await import('/static/js/workspace/pipeline/pipeline_view.js');
  const D = __D__;
  window.__got = [];
  P.setPart('s-pipe-pick'); P.setBuilds(D.rows, []);
  const api = {
    listBuilds: async () => ({ builds: P.rows() }),
    buildGraph: async (sid, n) => { window.__got.push(n); return { ...D.graph, build: n, status: n === 10 || n === 11 ? 'building' : 'passed' }; },
  };
  const view = createPipelineView({ api, picker: P, setContext: () => {}, getContext: () => ({}),
                                    currentPart: () => ({ sid: 's-pipe-pick', build: null }) });
  window.__view = view; window.__P = P;
  view.mount(host, { sid: 's-pipe-pick' });
  return true;
})()"""


def _pipeline_css(live):
    live.evaluate("""new Promise((ok) => {
      const l = document.createElement('link');      // loaded here, not only asked for by the page
      l.rel = 'stylesheet'; l.href = '/static/css/ws_pipeline.css';
      l.onload = () => ok(true); l.onerror = () => ok(false);
      document.head.appendChild(l);
    })""")


def test_the_pipeline_picker_opens_on_the_newest_and_follows_a_build_that_starts(live):
    _pipeline_css(live)
    live.evaluate("document.documentElement.style.setProperty('color-scheme', 'dark'); true")
    live.evaluate(SETUP.replace("__PRELUDE__", PRELUDE).replace("__D__", json.dumps(
        {"rows": ROWS, "graph": GRAPH})))
    live.wait_for("window.__view.state.build === 10", what="the newest build in the Pipeline")
    assert live.evaluate("document.querySelector('.wpl-head .bp-btn').textContent") == "Build 4 \u25be"
    # a name picked shows that mesh here
    live.evaluate("""(() => { document.querySelector('.wpl-head .bp-btn').click();
      document.querySelector('.bp-pop:not([hidden]) .bp-fold[data-fold="s:fam"]').click();
      [...document.querySelectorAll('.bp-pop:not([hidden]) .bp-mesh .bp-name')].find((b) => b.textContent === 'Fine').click();
      return true; })()""")
    live.wait_for("window.__view.state.build === 4", what="Build 2 · Fine in the Pipeline")
    assert live.evaluate("document.querySelector('.wpl-head .bp-btn').textContent") == "Build 2 \u00b7 Fine \u25be"
    # a new build starts: the Pipeline jumps to it
    live.evaluate(f"window.__P.setBuilds(window.__P.rows().concat([{js(_row(11, status='building'))}]), []); true")
    live.wait_for("window.__view.state.build === 11", what="the Pipeline on the build just started")
    assert live.evaluate("document.querySelector('.wpl-head .bp-btn').textContent") == "Build 5 \u25be"
    # the picture: the list open on Build 5, the family open with its rebuild
    # (the family stays open as the user left it)
    live.evaluate("document.querySelector('.wpl-head .bp-btn').click(); true")
    live.wait_for("!!document.querySelector('.bp-pop:not([hidden]) .bp-mesh')", what="the picker open")
    SHOTS.mkdir(parents=True, exist_ok=True)
    box = live.evaluate("""(() => { const h = document.querySelector('.wpl-head').getBoundingClientRect(),
      p = document.querySelector('.bp-pop:not([hidden])').getBoundingClientRect();
      return [h.left, h.top, p.right - h.left + 16, p.bottom - h.top + 16]; })()""")
    data = live._send("Page.captureScreenshot", {"format": "png", "clip": {"x": box[0], "y": box[1], "width": box[2],
                                                                            "height": box[3], "scale": 1}})["data"]
    (SHOTS / "pipeline_picker_open.png").write_bytes(base64.b64decode(data))
    live.evaluate("window.__view.unmount(); true")
    assert_clean(live, "the Pipeline's build picker")


def _compare(live, rows):
    open_stage(live, 1440, chat=420)
    live.evaluate("document.getElementById('ws07').style.zIndex = '1'; true")   # (the stand-in stage under the page's own layers)
    payloads = {r["number"]: mesh_payload(stacks=40, slices=80, seed=r["number"]) for r in rows}
    return live.evaluate(f"""(async () => {{
      localStorage.clear();
      const P = await import('/static/js/workspace/builds/picker.js');
      P.setPart('s-cmp-pick-' + Math.random()); P.setBuilds({js(rows)}, []);
      const PL = {js({str(k): v for k, v in payloads.items()})};
      const {{ install }} = await import('/static/js/workspace/compare/install.js');
      const {{ loadVtk }} = await import('/static/js/viewer/scene/vtk_load.js');
      const api = {{ gridSurface: async (sid, n) => PL[String(n)], listBuilds: async () => ({{ builds: P.rows() }}) }};
      const win = install(window.__reg, api, {{ loadVtk }});
      window.__cw = win; window.__P = P;
      win.mount(document.getElementById('ws07-win'), {{sid: 's1'}});
      await win.show({{}}, {{sid: 's1'}});
      return true;
    }})()""", timeout=120)


def _cells(live):
    return live.evaluate("""(() => ({ cells: [...document.querySelectorAll('.ws-cmp-cell b')].map((b) => b.textContent),
      note: document.querySelector('.ws-cmp-note').hidden ? '' : document.querySelector('.ws-cmp-note').textContent,
      empty: document.querySelector('.ws-cmp-empty').hidden ? '' : document.querySelector('.ws-cmp-empty').textContent }))()""")


def test_compare_shows_one_finished_build_alone_then_adds_the_next(live):
    _compare(live, [_row(1, cells=845_000), _row(2, status="building")])
    got = _cells(live)
    assert got == {"cells": ["Build 1"], "note": "the next one appears here when it finishes", "empty": ""}, got
    live.evaluate(f"window.__P.setBuilds([{js(_row(1, cells=845_000))}, {js(_row(2, cells=900_000))}], []); true")
    live.wait_for("document.querySelectorAll('.ws-cmp-cell:not(.is-loading)').length === 2", what="the second build added")
    assert _cells(live) == {"cells": ["Build 1", "Build 2"], "note": "", "empty": ""}
    assert_clean(live, "compare adding a build as it finishes")


def test_compare_shows_every_finished_ticked_mesh_and_follows_the_ticks(live):
    _compare(live, ROWS)
    live.wait_for("document.querySelectorAll('.ws-cmp-cell:not(.is-loading)').length === 6", what="six meshes")
    got = _cells(live)
    assert got["cells"] == ["Build 2 \u00b7 Coarse", "Build 2 \u00b7 Fine", "Build 3 \u00b7 Mesh 1",
                            "Build 3 \u00b7 Mesh 2", "Build 3 \u00b7 Mesh 3", "Build 3 \u00b7 Mesh 4"], got
    # the study unticked in Compare's own dropdown: its meshes go
    live.evaluate("""(() => { document.querySelector('.ws-cmp-pick .bp-btn').click();
      document.querySelector('.bp-pop:not([hidden]) .bp-row.bp-build[data-key="s:st"] .bp-tick').click(); return true; })()""")
    live.wait_for("document.querySelectorAll('.ws-cmp-cell').length === 2 && "
                  "!document.querySelector('.ws-cmp-cell.is-loading')", what="the study's meshes gone")
    assert _cells(live)["cells"] == ["Build 2 \u00b7 Coarse", "Build 2 \u00b7 Fine"]
    live.evaluate("""(() => { document.querySelector('.bp-pop:not([hidden]) .bp-row.bp-build[data-key="b:1"] .bp-tick').click();
      document.querySelector('.bp-pop:not([hidden]) .bp-fold[data-fold="s:fam"]').click(); return true; })()""")
    live.wait_for("document.querySelectorAll('.ws-cmp-cell').length === 3 && "
                  "!document.querySelector('.ws-cmp-cell.is-loading')", what="Build 1 added")
    live.settle(0.5)
    assert live.evaluate("!!document.querySelector('.bp-pop:not([hidden]) .bp-mesh')"), "the dropdown stays open"
    _save(live, "compare_ticked", "#ws07-win", pad=0)
    assert_clean(live, "compare following the ticks")


def test_the_viewers_header_dropdown_in_the_demo_part(page, base_url):
    from test_ws_frame import _demo
    page._send("Emulation.setDeviceMetricsOverride", {"width": 1600, "height": 900, "deviceScaleFactor": 1, "mobile": False})
    _demo(page, base_url)
    page.settle(1.0)
    page.evaluate("""(() => { const b = document.querySelector('.v-bar > .ws-bh .bh-pick .bp-btn'); b.click(); return true; })()""")
    page.wait_for("!!document.querySelector('.bp-pop:not([hidden]) .bp-mesh')", what="the header's list")
    pop = page.evaluate("""(() => { const p = document.querySelector('.bp-pop:not([hidden])').getBoundingClientRect();
      return {left: p.left, right: p.right, width: innerWidth}; })()""")
    assert pop["left"] >= 0 and pop["right"] <= pop["width"], pop
    _save(page, "viewer_header_picker_open", ".bp-pop:not([hidden])", pad=40)
    assert_clean(page, "the Viewer header's build picker")
