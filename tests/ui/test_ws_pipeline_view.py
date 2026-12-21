# Responsibility: Verify the Pipeline view's states and wiring in a real browser (the spine itself is
#   test_ws_pipeline_v3.py): with no part, no build, an unreadable builds list or graph it says so in plain words and
#   draws no step; with no build asked for it opens the newest; it has no inputs; a quiet re-read that fails keeps what
#   is on screen; a family's own row in the build picker opens the family's one spine, one of its meshes that mesh alone.
# Boundaries: the view module in the console page with the shipped build picker; the workspace api is stood in for by a
#   recorder. The graphs are the mock seed's (test_ws_pipeline_v3).
from __future__ import annotations

import json

import pytest
from conftest import assert_clean
from test_ws_pipeline_v3 import GRAPH, PRELUDE, STUDY, member_graphs

pytestmark = pytest.mark.ui

SID = "s-pipe-1"

SETUP = """(async () => {
  const host = await __PRELUDE__;
  localStorage.clear();
  const { createPipelineView } = await import('/static/js/workspace/pipeline/pipeline_view.js');
  const P = await import('/static/js/workspace/builds/picker.js');
  const D = __D__;
  window.__D = D; window.__calls = [];
  P.setPart(D.sid + Math.random()); P.setBuilds(D.rows || [], []);
  const api = {
    listBuilds: async () => { window.__calls.push(['builds']); if (D.noList) throw new Error('down'); return { builds: D.rows || [] }; },
    buildGraph: async (sid, n) => { window.__calls.push(['graph', n]); if (window.__D.fail) return null;
      return (window.__D.members || {})[String(n)] || { ...window.__D.graph, build: n }; },
    studyGraph: async (sid, id) => { window.__calls.push(['study', id]); return window.__D.study; },
  };
  const view = createPipelineView({ api, picker: D.picker ? P : null, setContext: () => {}, getContext: () => ({}),
    currentPart: () => ({ sid: D.sid, build: null }) });
  window.__view = view; window.__P = P;
  view.mount(host, { sid: D.sid });
  return true;
})()"""


def setup(live, **d):
    data = {"sid": SID, "graph": GRAPH, "rows": [{"number": 3, "status": "passed"}], **d}
    live.evaluate(SETUP.replace("__PRELUDE__", PRELUDE).replace("__D__", json.dumps(data)))
    live.wait_for("['ready', 'empty'].includes(window.__view.state.status)", what="the pipeline to draw")


def words(live):
    return live.evaluate("""[document.querySelector('#t-host .wpl-empty').hidden ? null
      : document.querySelector('#t-host .wpl-empty').textContent,
      document.querySelectorAll('#t-host .wpl-step').length]""")


def test_it_opens_the_newest_build_and_has_no_inputs(live):
    setup(live, rows=[{"number": 3, "status": "passed"}, {"number": 7, "status": "passed"}])
    assert live.evaluate("window.__view.state.build") == 7
    assert ["graph", 7] in live.evaluate("window.__calls")
    assert words(live) == [None, len(GRAPH["nodes"])]
    assert live.evaluate("document.querySelectorAll('#t-host input, #t-host select, #t-host textarea').length") == 0
    assert_clean(live, "the pipeline on the newest build")


def test_empty_and_error_states_say_plain_words(live):
    setup(live, sid=None)
    assert words(live) == ["Open a part to see how its builds are made.", 0]
    setup(live, rows=[])
    assert words(live) == ["No build yet. Its steps show here once Opus starts the first one.", 0]
    setup(live, noList=True)
    assert words(live) == ["The builds of this part could not be read just now.", 0]
    setup(live, fail=True)
    assert words(live) == ["Build #3 could not be read just now.", 0]
    assert_clean(live, "the pipeline's empty states")


def test_a_quiet_re_read_that_fails_keeps_the_spine(live):
    setup(live)
    live.evaluate("window.__D.fail = true; window.__view.refreshSoon(10)")
    live.wait_for("window.__calls.filter((c) => c[0] === 'graph').length >= 2", what="the re-read")
    live.evaluate("new Promise((r) => setTimeout(r, 100))")
    assert words(live) == [None, len(GRAPH["nodes"])]


def test_the_familys_own_row_opens_its_spine_and_a_mesh_row_that_mesh(live):
    rows = [{"number": 2, "status": "passed"}] + [
        {"number": n, "status": s, "study_id": "st_41", "study_kind": "family", "slot": i, "slot_name": nm, "try": 1}
        for i, (n, s, nm) in enumerate([(14, "passed", "coarse"), (15, "building", "medium"), (16, "passed", "fine")])]
    setup(live, rows=rows, picker=True, study=STUDY, members=member_graphs())
    assert live.evaluate("window.__view.state.build") == 16
    assert live.evaluate("document.querySelector('#t-host .wpl-head .bp-btn').textContent") == "Build 2 \u00b7 Fine \u25be"
    # the family's own row
    live.evaluate("""(() => { document.querySelector('#t-host .wpl-head .bp-btn').click();
      [...document.querySelectorAll('.bp-pop:not([hidden]) .bp-build .bp-name')].find((b) => b.textContent === 'Build 2').click();
      return true; })()""")
    live.wait_for("window.__view.state.family === 'st_41' && document.querySelector('#t-host .wpl-work.is-family')",
                  what="the family's spine")
    assert ["study", "st_41"] in live.evaluate("window.__calls")
    assert live.evaluate("document.querySelector('#t-host .wpl-head .bp-btn').textContent") == "Build 2 \u00b7 Family \u25be"
    # one of its meshes: that mesh alone
    live.evaluate("""(() => { document.querySelector('#t-host .wpl-head .bp-btn').click();
      [...document.querySelectorAll('.bp-pop:not([hidden]) .bp-mesh .bp-name')].find((b) => b.textContent === 'Coarse').click();
      return true; })()""")
    live.wait_for("window.__view.state.build === 14 && !window.__view.state.family", what="Coarse alone")
    assert not live.evaluate("document.querySelector('#t-host .wpl-work').classList.contains('is-family')")
    live.evaluate("window.__view.unmount(); true")
    assert_clean(live, "the family row and a mesh row")
