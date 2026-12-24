# Responsibility: Verify the Pipeline view (v3, the spine) inside the real workspace frame on ?mock=1: it opens on the
#   shown build's spine read from the server's build graph (the mock layer's /builds/{n}/graph), one step per graph node in
#   the graph's order; a click on a step slides the spine aside, brings the chosen stage forward and puts that build and
#   step in the real chip; Esc slides back. Screenshots of idle, running, family and step-selected at 1440x900 and
#   1920x1080 go to SHOTS_DIR (~/ui/shots/v3-pipeline-spine/) to be compared with ~/ui/mockups/v3/p3_*.png.
# Boundaries: the shipped page with the shipped mock layer; the running and family graphs are the mock seed's own graph
#   told as a build being made / a family (test_ws_pipeline_v3.running_graph and family seeds), set on the seed the mock
#   layer serves from. The stage pictures and the step panel are their owners' modules (stubs until they land).
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from _shots import screenshot, set_viewport
from conftest import assert_clean
from test_ws_pipeline_v3 import GRAPH, STUDY, member_graphs, running_graph
from test_ws_plot_frame import UNTIL, _ready

pytestmark = pytest.mark.ui

PANE = "document.querySelector('#workbench > .ws-pane[data-w=pipeline]')"
SHOTS = Path(os.environ.get("SHOTS_DIR", str(Path.home() / "ui" / "shots" / "v3-pipeline-spine")))
SIZES = [(1440, 900), (1920, 1080)]


def _open(live, base_url, *, graph=None, study=None, builds=None, size=(1440, 900)):
    set_viewport(live, *size)
    _ready(live, base_url)
    live.evaluate("document.documentElement.dataset.viewport = 'charcoal'; document.documentElement.dataset.theme = 'dark'")
    if graph or study or builds:
        live.evaluate(UNTIL.replace("__BODY__", f"""
          const m = await import('/static/js/api/mock_workspace.js');
          const G = {json.dumps(graph)}, St = {json.dumps(study)}, B = {json.dumps(builds)};
          if (G) m.SEED.build_graph = G;
          if (St) m.SEED.study_graph = St;
          if (B) {{
            const part = m.installed();
            for (const r of B) {{
              const at = part.builds.find((x) => x.number === r.number);
              if (at) Object.assign(at, r); else part.builds.push({{...part.builds[0], ...r}});
            }}
            const p = await import('/static/js/workspace/builds/picker.js');
            const api = await import('/static/js/api/workspace.js');
            const got = await api.listBuilds('mock-wing');
            p.setBuilds(got.builds || got);
          }}"""), timeout=30)
    live.evaluate("window.__reg.openWindow('pipeline', {builds: [14]})")
    # (the build asked for, not the one the page had opened before it: its pictures would go with it)
    ids = json.dumps([n["id"] for n in graph["nodes"]] if graph else None)
    live.wait_for(f"{PANE} && !{PANE}.hidden && ((at) => {ids} ? JSON.stringify(at) === JSON.stringify({ids}) : at.length >= 4)"
                  f"([...{PANE}.querySelectorAll('.wpl-step')].map((s) => s.dataset.node))", timeout=20, what="the spine of build #14")


def _shoot(live, name):
    os.environ.setdefault("SHOTS_DIR", str(SHOTS))
    import _shots
    _shots.SHOTS = SHOTS
    live.evaluate("new Promise((r) => setTimeout(r, 450))")
    return screenshot(live, name)


def test_the_spine_in_the_frame_slides_and_sets_the_chip(live, base_url):
    _open(live, base_url)
    names = live.evaluate(f"[...{PANE}.querySelectorAll('.wpl-step .wpl-name')].map(b => b.textContent)")
    assert names == [n["label"] for n in GRAPH["nodes"]], names
    assert live.evaluate(f"{PANE}.querySelectorAll('input, select, textarea').length") == 0
    live.evaluate(f"{PANE}.querySelector('.wpl-step[data-node=volume]').click()")
    live.wait_for(f"{PANE}.querySelector('.wpl-work').classList.contains('is-sel')", what="the slide")
    assert live.evaluate("window.__reg.getContext()") == {"build": 14, "step": "Volume mesh"}
    live.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
    assert not live.evaluate(f"{PANE}.querySelector('.wpl-work').classList.contains('is-sel')")
    assert live.evaluate("window.__reg.getContext()") == {"build": 14}
    assert_clean(live, "the Pipeline spine in the frame")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_screenshots_idle_and_selected(live, base_url, size):
    _open(live, base_url, size=size)
    _shoot(live, f"idle_{size[0]}x{size[1]}.png")
    live.evaluate(f"{PANE}.querySelector('.wpl-step[data-node=volume]').click()")
    _shoot(live, f"step_selected_{size[0]}x{size[1]}.png")
    assert_clean(live, "the Pipeline spine, idle and selected")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_screenshots_running(live, base_url, size):
    _open(live, base_url, graph=running_graph(), builds=[{"number": 14, "status": "building"}], size=size)
    live.wait_for(f"{PANE}.querySelector('.wpl-step.is-running')", what="the running step")
    _shoot(live, f"running_{size[0]}x{size[1]}.png")
    assert_clean(live, "the Pipeline spine, running")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_screenshots_family(live, base_url, size):
    members = member_graphs()
    builds = [{"number": n, "status": s, "study_id": "st_41", "study_kind": "family", "slot": i, "slot_name": nm, "try": 1}
              for i, (n, s, nm) in enumerate([(14, "passed", "coarse"), (15, "building", "medium"), (16, "passed", "fine")])]
    _open(live, base_url, study=STUDY, builds=builds, size=size)
    # each mesh's own graph by its number (Medium is being made), then the family's own row as the picker sends it
    live.evaluate(f"""(() => {{
      const M = {json.dumps(members)}, was = window.fetch;
      window.fetch = (u, ...a) => {{
        const m = /\\/builds\\/(\\d+)\\/graph$/.exec(String(u && u.url || u));
        return m && M[m[1]] ? Promise.resolve(new Response(JSON.stringify(M[m[1]]), {{status: 200,
          headers: {{'content-type': 'application/json'}}}})) : was(u, ...a);
      }};
      window.__reg.openWindow('pipeline', {{study: 'st_41'}});
      return true;
    }})()""")
    live.wait_for(f"{PANE}.querySelectorAll('.wpl-tree ul ul .wpl-mesh').length === 3",
                  what="the family in the tree")
    _shoot(live, f"family_{size[0]}x{size[1]}.png")
    assert_clean(live, "the Pipeline spine, family")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_screenshots_nine_meshes(live, base_url, size):
    from test_ws_pipeline_view import _nine
    study, members = _nine()
    builds = [{**r, "study_id": "st_41", "study_kind": "study"} for r in study["runs"]]
    _open(live, base_url, study=study, builds=builds, size=size)
    live.evaluate(f"""(() => {{
      const M = {json.dumps(members)}, was = window.fetch;
      window.fetch = (u, ...a) => {{
        const m = /\\/builds\\/(\\d+)\\/graph$/.exec(String(u && u.url || u));
        return m && M[m[1]] ? Promise.resolve(new Response(JSON.stringify(M[m[1]]), {{status: 200,
          headers: {{'content-type': 'application/json'}}}})) : was(u, ...a);
      }};
      window.__reg.openWindow('pipeline', {{study: 'st_41'}});
      return true;
    }})()""")
    live.wait_for(f"{PANE}.querySelectorAll('.wpl-tree ul ul .wpl-mesh').length === 9", timeout=20, what="the row of nine")
    _shoot(live, f"nine_{size[0]}x{size[1]}.png")
    assert_clean(live, "nine meshes in the frame")
