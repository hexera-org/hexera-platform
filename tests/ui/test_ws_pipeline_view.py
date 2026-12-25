# Responsibility: Verify the Pipeline view's states and wiring in a real browser (the spine itself is
#   test_ws_pipeline_v3.py): with no part, no build, an unreadable builds list or graph it says so in plain words and
#   draws no step; with no build asked for it opens the newest; it has no inputs; a quiet re-read that fails keeps what
#   is on screen; the tree holds every build, a family's meshes under it, and opens what is clicked.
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
    assert words(live) == ["Build 1 could not be read just now.", 0]
    assert_clean(live, "the pipeline's empty states")


def test_a_quiet_re_read_that_fails_keeps_the_spine(live):
    setup(live)
    live.evaluate("window.__D.fail = true; window.__view.refreshSoon(10)")
    live.wait_for("window.__calls.filter((c) => c[0] === 'graph').length >= 2", what="the re-read")
    live.evaluate("new Promise((r) => setTimeout(r, 100))")
    assert words(live) == [None, len(GRAPH["nodes"])]


def test_the_tree_holds_every_build_and_opens_what_is_clicked(live):
    """Areen, 21 Dec: a file explorer beside the pipeline: the part, its builds, a family's meshes under it."""
    rows = [{"number": 2, "status": "passed"}] + [
        {"number": n, "status": s, "study_id": "st_41", "study_kind": "family", "slot": i, "slot_name": nm, "try": 1}
        for i, (n, s, nm) in enumerate([(14, "passed", "coarse"), (15, "building", "medium"), (16, "passed", "fine")])]
    setup(live, rows=rows, picker=True, study=STUDY, members=member_graphs())
    tree = """[...document.querySelectorAll('#t-host .wpl-row')].map((b) => [b.querySelector('.wpl-tn').textContent,
      b.dataset.fold ? 'folder ' + b.getAttribute('aria-expanded') : b.dataset.role, b.getAttribute('aria-current')])"""
    live.wait_for("document.querySelectorAll('#t-host .wpl-row').length === 5", what="the tree")
    assert live.evaluate(tree) == [["Build 1", "ok", None], ["Build 2", "folder true", None], ["Coarse", "ok", None],
                                   ["Medium", "busy", None], ["Fine", "ok", "true"]]
    assert live.evaluate("document.querySelector('#t-host .wpl-tree-part').textContent") == "bracket_v4.step"
    name = "document.querySelector('#t-host .wpl-sub').textContent"
    assert live.evaluate(name) == "Build 2 \u00b7 Fine"
    assert ["study", "st_41"] in live.evaluate("window.__calls")
    # a mesh of the family, then a build of its own: one click each
    live.evaluate("document.querySelector('#t-host .wpl-mesh[data-mesh=\"14\"]').click()")
    live.wait_for("window.__view.state.build === 14", what="Coarse")
    assert live.evaluate(name) == "Build 2 \u00b7 Coarse"
    live.evaluate("document.querySelector('#t-host .wpl-mesh[data-mesh=\"2\"]').click()")
    live.wait_for("window.__view.state.build === 2 && !window.__view.state.family", what="Build 1")
    # the folder folds and opens, by a click and by the arrow keys
    live.evaluate("document.querySelector('#t-host .wpl-folder').click()")
    was = live.evaluate("document.querySelector('#t-host .wpl-folder').getAttribute('aria-expanded')")
    key = """((k) => { const f = document.querySelector('#t-host .wpl-folder'); f.focus();
      f.dispatchEvent(new KeyboardEvent('keydown', {key: k, bubbles: true, cancelable: true}));
      return [document.querySelector('#t-host .wpl-folder').getAttribute('aria-expanded'), document.querySelectorAll('#t-host .wpl-row').length]; })"""
    assert was == "true"
    assert live.evaluate(key + "('ArrowLeft')") == ["false", 2] and live.evaluate(key + "('ArrowRight')") == ["true", 5]
    # and the whole tree hides, giving its room to the pipeline
    wide = "document.querySelector('#t-host .wpl-main').getBoundingClientRect().width"
    before = live.evaluate(wide)
    live.evaluate("document.querySelector('#t-host .wpl-tree-btn').click()")
    assert live.evaluate(wide) > before + 150
    live.evaluate("document.querySelector('#t-host .wpl-tree-btn').click(); window.__view.unmount(); true")
    assert_clean(live, "the tree")


def _nine():
    """A study of nine: seven done (one of them failed at its volume mesh), one being made, one not started."""
    import copy

    from test_ws_pipeline_v3 import running_graph
    members, runs = {}, []
    for i in range(8):
        n = 21 + i
        g = {**(running_graph() if i == 7 else copy.deepcopy(GRAPH)), "build": n}
        if i == 3:
            g["status"] = "not_delivered"
            at = next(k for k, x in enumerate(g["nodes"]) if x["id"] == "volume")
            g["nodes"][at]["status"] = "failed"
            g["nodes"] = g["nodes"][:at + 1]
        members[str(n)] = g
        runs.append({"number": n, "slot": i, "slot_name": None, "try": 1,
                     "status": "building" if i == 7 else "not_delivered" if i == 3 else "passed"})
    return {**copy.deepcopy(STUDY), "of": 9, "runs": runs}, members


STRIP = """[...document.querySelectorAll('#t-host .wpl-tree ul ul .wpl-mesh')].map((b) => [b.querySelector('.wpl-tn').textContent,
  b.dataset.role, b.getAttribute('aria-current')])"""


def test_nine_meshes_are_a_folder_to_pick_from_and_one_whole_spine(live):
    study, members = _nine()
    rows = [{**r, "study_id": study["study"], "study_kind": "study"} for r in study["runs"]]
    setup(live, rows=rows, study=study, members=members)
    live.evaluate(f"window.__view.show({{ study: {json.dumps(study['study'])}, sid: {json.dumps(SID)} }})")
    live.wait_for("document.querySelectorAll('#t-host .wpl-tree ul ul .wpl-mesh').length === 9", what="the row of nine")
    got = live.evaluate(STRIP)
    assert [g[0] for g in got] == [f"Mesh {i}" for i in range(1, 10)], got
    assert [g[1] for g in got] == ["ok", "ok", "ok", "bad", "ok", "ok", "ok", "busy", "wait"], got
    # the newest finished one is shown, whole
    assert [g[0] for g in got if g[2] == "true"] == ["Mesh 7"], got
    assert live.evaluate("document.querySelectorAll('#t-host .wpl-step').length") == len(GRAPH["nodes"])
    assert live.evaluate("document.querySelector('#t-host .wpl-folder .wpl-tc').textContent") == "6/9"
    # nothing runs past the pane, and another mesh is one click away
    assert live.evaluate("""(() => { const p = document.querySelector('#t-host').getBoundingClientRect();
      return [...document.querySelectorAll('#t-host .wpl-mesh')].every((b) => b.getBoundingClientRect().right <= p.right); })()""")
    live.evaluate("document.querySelector('#t-host .wpl-mesh[data-mesh=\"24\"]').click()")
    live.wait_for("window.__view.state.build === 24", what="Mesh 4")
    assert [g[0] for g in live.evaluate(STRIP) if g[2] == "true"] == ["Mesh 4"]
    assert live.evaluate("document.querySelectorAll('#t-host .wpl-step').length") == len(members["24"]["nodes"])
    assert_clean(live, "nine meshes")


def test_the_cads_unit_says_what_it_is_where_no_file_name_stands_before_it(live):
    got = live.evaluate("""(async () => {
      const { linesOf } = await import('/static/js/workspace/pipeline/pipeline_view.js');
      const cad = (more) => ({kind: 'cad', outputs: [{key: 'unit_to_mm', value: 1000}], ...more});
      return [linesOf(cad({})), linesOf(cad({detail: {file: 'part.step'}})), linesOf({kind: 'cad', outputs: []})];
    })()""")
    assert got == [["drawn in m"], ["part.step \u00b7 m"], []]
