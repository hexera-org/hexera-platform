# Responsibility: Verify the Pipeline's v3 spine (workspace/pipeline/pipeline_view.js) in a real browser, fed by the
#   server's build graph: the steps are the graph's nodes in its order with its labels, tools and key numbers; each time
#   bar is the step's real share of the build's seconds; a fix round is a dashed loop back up to the volume mesh; while a
#   build runs no mesh stage has a picture (even when one is offered), the running step shows its real sub-steps against
#   the one clock and no estimate; a family is a folder in the tree and the chosen mesh's spine; a click slides the spine aside
#   (its transform after 300 ms) and brings the stage stack and the step's panel forward, another click switches, and
#   Esc, a click outside or x slide back; every step is reachable and openable from the keyboard.
# Boundaries: the view module in the console page; the workspace api, the stage pictures and the step panel are stood in
#   for by recorders (their real modules belong to other slices). The graphs are the mock seed's (build_graph.json,
#   study_graph.json: application/build_graph over its test records), a running one cut from it as the server cuts one.
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

MOCK = Path(__file__).parent / "fixtures" / "static" / "js" / "api" / "mock_data"
GRAPH = json.loads((MOCK / "build_graph.json").read_text())
SID = "s-spine"


def running_graph():
    """The seed's build as the server tells it 31 min in: CAD in, check, skipped repair and the surface done, the
    volume mesh running in its third sub-step (no end, no seconds), nothing after it yet."""
    g = copy.deepcopy(GRAPH)
    g.update(status="building", live=True, now="2026-12-21T09:31:12+00:00")
    g.pop("ended_at", None)
    g.pop("seconds", None)
    keep = []
    for n in g["nodes"]:
        if n["id"] in ("quality", "review", "export") or n["id"].startswith("fix"):
            continue
        if n["id"] == "volume":
            n["status"] = "running"
            n.pop("ended_at", None)
            n.pop("seconds", None)
            n.pop("outputs", None)
            n["steps"] = n["steps"][:3]
            last = n["steps"][-1]
            last["status"] = "running"
            for k in ("ended_at", "seconds", "mesher_seconds"):
                last.pop(k, None)
        keep.append(n)
    g["nodes"] = keep
    g["edges"] = [e for e in g["edges"] if e["from"] in {n["id"] for n in keep} and e["to"] in {n["id"] for n in keep}]
    return g


STUDY = json.loads((MOCK / "study_graph.json").read_text())
STUDY["runs"] = [{"number": 14, "status": "passed", "slot": 0, "slot_name": "coarse", "try": 1},
                 {"number": 15, "status": "building", "slot": 1, "slot_name": "medium", "try": 1, "at": "fix"},
                 {"number": 16, "status": "passed", "slot": 2, "slot_name": "fine", "try": 1}]


def member_graphs():
    """Each mesh's own graph by its number: Coarse and Fine as the seed's finished build, Medium running."""
    return {"14": {**copy.deepcopy(GRAPH), "build": 14}, "15": {**running_graph(), "build": 15},
            "16": {**copy.deepcopy(GRAPH), "build": 16}}


PRELUDE = """(() => {
  document.documentElement.dataset.viewport = 'charcoal'; document.documentElement.dataset.theme = 'dark';
  const add = (href) => new Promise((ok) => {
    if (document.querySelector(`link[href="${href}"]`)) return ok();
    const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = href; l.onload = ok; l.onerror = ok;
    document.head.appendChild(l); });
  let host = document.getElementById('t-host');
  if (!host) {
    host = document.createElement('div'); host.id = 't-host';
    host.style.cssText = 'position:fixed;left:0;top:0;width:1100px;height:860px;z-index:99999';
    document.body.appendChild(host);
  }
  host.replaceChildren();
  return Promise.all([add('/static/css/workspace.css'), add('/static/css/ws_pipeline.css')]).then(() => host);
})()"""

SETUP = """(async () => {
  const host = await __PRELUDE__;
  const { createPipelineView } = await import('/static/js/workspace/pipeline/pipeline_view.js');
  const D = __D__;
  window.__calls = []; window.__ctx = {}; window.__run = D.run || null;
  const rec = (name) => (...a) => { window.__calls.push([name, ...a.filter((x) => typeof x !== 'object' || x === null
    || Array.isArray(x)).map(String)]); };
  const api = {
    listBuilds: async () => ({ builds: D.builds }),
    buildGraph: async (sid, n) => { rec('graph')(n); return D.members ? D.members[String(n)] || null : D.graph; },
    studyGraph: async (sid, id) => { rec('study')(id); return D.study; },
  };
  // pictures for EVERY node of every graph (a family: one call, a picture per mesh): the view decides which may be drawn
  const stub = (id) => { const el = document.createElement('i'); el.className = 'pic-stub'; el.dataset.of = id; return el; };
  const pictures = {
    stagePictures: async (graph, opts) => { rec('pictures')(graph.runs ? 'family' : 'build');
      // a mesh's own node for the family's step (its newest fix round for "fix")
      const own = (r, id) => { const g = ((opts.members || []).find((m) => m.number === r.number) || {}).graph;
        const ns = (g && g.nodes) || [];
        const n = id === 'fix' ? [...ns].reverse().find((x) => String(x.id).startsWith('fix')) : ns.find((x) => x.id === id);
        return n ? n.id : id; };
      return new Map(graph.nodes.map((n) => [n.id, graph.runs
        ? { el: null, bounds: null, members: graph.runs.map((r) => ({ number: r.number, el: stub(own(r, n.id)) })) }
        : { el: stub(n.id), bounds: null }])); },
    stageStack: (graph, id, host) => { rec('stack')(id); host.dataset.stack = id;
      return { dispose: () => { rec('dispose')(id); delete host.dataset.stack; } }; },
  };
  const stepPanel = (node, graph, opts) => { const el = document.createElement('div'); el.className = 'panel-stub';
    el.textContent = 'panel ' + node.id; window.__panelOpts = opts; return el; };
  const view = createPipelineView({ api, pictures, stepPanel,
    setContext: (c) => { window.__ctx = c; window.__calls.push(['ctx', JSON.stringify(c)]); },
    getContext: () => window.__ctx, currentPart: () => ({ sid: D.sid, build: null }),
    run: () => window.__run });
  window.__view = view;
  view.mount(host, { sid: D.sid });
  if (D.study) view.show({ study: D.study.study, sid: D.sid });
  return true;
})()"""


def setup(live, *, graph=GRAPH, study=None, members=None, builds=None, run=None):
    live.evaluate("document.body.style.margin = '0'; true")
    data = {"graph": graph, "study": study, "members": members, "sid": SID, "run": run,
            "builds": builds if builds is not None else [{"number": 3, "status": "passed"}]}
    live.evaluate(SETUP.replace("__PRELUDE__", PRELUDE).replace("__D__", json.dumps(data)))
    live.wait_for("window.__view.state.status === 'ready' || window.__view.state.status === 'empty'",
                  what="the pipeline to draw")
    live.evaluate("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")


def steps(live):
    return live.evaluate("""[...document.querySelectorAll('#t-host .wpl-step')].map((li) => ({
      id: li.dataset.node, cls: li.className,
      name: li.querySelector('.wpl-name').textContent,
      time: (li.querySelector('.wpl-time') || {}).textContent || '',
      tool: (li.querySelector('.wpl-tool') || {}).textContent || '',
      key: [...li.querySelectorAll('.wpl-key')].map((k) => k.textContent),
      lines: [...li.querySelectorAll('.wpl-line')].map((k) => k.textContent),
      said: (li.querySelector('.wpl-said') || {}).textContent || '',
      subs: [...li.querySelectorAll('.wpl-ss')].map((s) => [s.querySelector('.wpl-ss-n').textContent,
        s.querySelector('.wpl-ss-t').textContent, s.classList.contains('is-now')]),
      share: li.querySelector('.wpl-bar') ? Number(li.querySelector('.wpl-bar').dataset.share) : null,
      barPx: li.querySelector('.wpl-bar') ? [li.querySelector('.wpl-bar').getBoundingClientRect().width,
        li.querySelector('.wpl-bar i').getBoundingClientRect().width] : null,
      pics: [...li.querySelectorAll('.wpl-pic')].map((p) => p.querySelector('.pic-stub') ? p.querySelector('.pic-stub').dataset.of
        : p.classList.contains('is-empty') ? 'empty' : 'none'),
      mark: li.querySelector('.wpl-mk').className,
    }))""")


def slid(live):
    """[is-sel, the spine's translateX after the slide, the stage's opacity]"""
    live.evaluate("new Promise((r) => setTimeout(r, 360))")
    return live.evaluate("""(() => { const w = document.querySelector('#t-host .wpl-work');
      const m = new DOMMatrix(getComputedStyle(w.querySelector('.wpl-pipe')).transform);
      return [w.classList.contains('is-sel'), Math.round(m.m41),
              Number(getComputedStyle(w.querySelector('.wpl-pop')).opacity)]; })()""")


# ---------------------------------------------------------------- a finished build


def test_the_spine_is_the_graphs_nodes_in_order_with_their_words(live):
    setup(live)
    got = steps(live)
    assert [s["id"] for s in got] == [n["id"] for n in GRAPH["nodes"]]
    assert [s["name"] for s in got] == ["CAD in", "Check", "Repair", "Surface mesh", "Volume mesh", "Quality",
                                        "Opus review", "Fix 1", "Export"]
    by = {s["id"]: s for s in got}
    assert by["cad"]["tool"] == "gmsh 4.15.2 \u00b7 OpenCASCADE 7.8.1"
    assert by["cad"]["key"] == ["1 body, 48 faces"]
    assert by["cad"]["lines"] == ["bracket_v4.step \u00b7 mm", "120 \u00d7 40 \u00d7 30 mm"]
    assert by["check"]["time"] == "3 s" and by["check"]["tool"] == ""
    assert by["check"]["key"] == ["2 edges are open, 1 edge carries a tolerance that hides a gap, 6 edges are shorter than 0.05 mm"]
    assert by["repair"]["time"] == "skipped" and by["repair"]["key"] == ["3 check problems kept"]
    assert by["repair"]["tool"] == "Repair not used; meshing your file as uploaded"
    assert by["surface"]["tool"] == "gmsh 4.15.2 \u00b7 Frontal-Delaunay"
    assert by["surface"]["key"] == ["51,230 triangles"] and by["surface"]["time"] == "48 s"
    assert by["surface"]["lines"] == ["3 mm \u00b7 0.8 mm on 2 faces"]
    # a finished step's sub-steps, from the mesher's own log, as one quiet line
    assert by["surface"]["said"] == "Meshing the edges 3 s \u00b7 Meshing the surfaces 39 s" and by["surface"]["subs"] == []
    assert by["volume"]["key"] == ["398,112 tetrahedra \u00b7 order 2"] and by["volume"]["time"] == "2 min 47 s"
    assert by["volume"]["said"] == ("Filling the volume 1 min 53 s \u00b7 Improving the elements 35 s \u00b7 "
                                    "Curving the elements onto the surface 15 s \u00b7 Writing the solver files 4 s")
    assert by["quality"]["key"] == ["1 of 3 pass"]
    assert by["quality"]["lines"] == ["worst 0.04 \u00b7 37 under 0.1",
                                      "! every element's scaled Jacobian at least 0.1"]
    assert by["review"]["key"] == ["Holes are right; 37 slivers at the rib root."]
    assert by["review"]["lines"] == ["\u21ba 37 slivers at the rib root: a netgen pass there"]
    assert by["export"]["key"] == [".inp, .bdf, report"]
    assert by["export"]["lines"] == ["41.2 MB \u00b7 38.9 MB \u00b7 210 kB"]
    # the header: the build's status and its whole time, from the graph
    head = live.evaluate("[document.querySelector('#t-host .wpl-status').textContent,"
                         " document.querySelector('#t-host .wpl-clock').textContent]")
    assert head == ["Passed", "10 min 40 s"]
    # finished: every stage but the skipped repair has its picture; the skipped one has no slot to fill
    assert {s["id"]: s["pics"] for s in got}["repair"] == ["none"]
    assert all(s["pics"] == [s["id"]] for s in got if s["id"] != "repair")
    assert_clean(live, "the spine of a finished build")


def test_time_bars_are_each_steps_real_share_of_the_build(live):
    setup(live)
    got = {s["id"]: s for s in steps(live)}
    total = GRAPH["seconds"]
    for n in GRAPH["nodes"]:
        s = got[n["id"]]
        if "seconds" not in n or n["status"] == "skipped":
            assert s["share"] is None, f"{n['id']} has no seconds and must have no bar"
            continue
        assert s["share"] == pytest.approx(n["seconds"] / total, abs=1e-4), n["id"]
        track, fill = s["barPx"]
        assert fill / track == pytest.approx(max(n["seconds"] / total, 0.006), abs=0.01), n["id"]
    # the longest step has the longest bar
    assert max(got.values(), key=lambda s: s["share"] or 0)["id"] == "fix:b2"


def test_the_connectors_are_one_straight_line_and_one_return_track(live):
    """Every marker sits on one line, with a step chosen too; two fix rounds share one track up to the mesh they remade."""
    g = copy.deepcopy(GRAPH)
    fix = next(n for n in g["nodes"] if n["id"] == "fix:b2")
    second = {**copy.deepcopy(fix), "id": "fix:b9", "label": "Fix 2"}
    g["nodes"].insert(g["nodes"].index(fix) + 1, second)
    g["edges"].append({**next(e for e in g["edges"] if e.get("kind") == "loop"), "to": "fix:b9"})
    setup(live, graph=g)
    look = """(() => { const S = [...document.querySelectorAll('#t-host .wpl-spine')];
      const m = [...document.querySelectorAll('#t-host .wpl-mk')].map((x) => { const r = x.getBoundingClientRect(); return r.left + r.width / 2; });
      const o = document.querySelector('#t-host .wpl-lines').getBoundingClientRect().left;
      return { n: S.length, xs: [...new Set(S.flatMap((l) => [l.getAttribute('x1'), l.getAttribute('x2')]))].map(Number),
        off: Math.max(...m.map((x) => Math.abs(x - o - Number(S[0].getAttribute('x1'))))),
        loops: [...document.querySelectorAll('#t-host .wpl-loop')].map((p) => [p.dataset.from, p.dataset.to, Math.round(p.getBBox().x)]),
        heads: document.querySelectorAll('#t-host .wpl-ah').length }; })()"""
    for chosen in (False, True):
        if chosen:
            live.evaluate("window.__view.openStep('surface')")
            slid(live)
            live.evaluate("window.__view.refreshSoon(0); new Promise((r) => setTimeout(r, 400))")
        got = live.evaluate(look)
        assert got["n"] == len(g["nodes"]) - 1 and len(got["xs"]) == 1 and got["off"] <= 1.5, (chosen, got)
        assert [x[:2] for x in got["loops"]] == [["fix:b2", "volume"], ["fix:b9", "volume"]], got
        assert len({x[2] for x in got["loops"]}) == 1 and got["heads"] == 1, got


# ---------------------------------------------------------------- a build being made


def test_running_pictures_come_with_each_finished_step_and_live_sub_steps_on_one_clock(live):
    g = running_graph()
    setup(live, graph=g, builds=[{"number": 3, "status": "building"}])
    got = {s["id"]: s for s in steps(live)}
    assert list(got) == ["cad", "check", "repair", "surface", "volume"]
    # a finished step shows its picture while the next still runs; the running one has none, though one was offered
    assert got["cad"]["pics"] == ["cad"] and got["check"]["pics"] == ["check"]
    assert got["surface"]["pics"] == ["surface"] and got["volume"]["pics"] == ["empty"]
    assert live.evaluate("document.querySelectorAll('#t-host .wpl-pic:not(.is-empty) .pic-stub').length") == 3
    # done steps tick with their numbers; the running one says it and shows no bar and no estimate
    assert "is-tick" in got["surface"]["mark"] and got["surface"]["key"] == ["51,230 triangles"]
    assert "is-run" in got["volume"]["mark"] and got["volume"]["time"] == "29 min 44 s"   # since 09:01:28
    assert got["volume"]["share"] is None and all(s["share"] is None for s in got.values())
    assert got["volume"]["key"] == ["running"]
    subs = got["volume"]["subs"]
    assert [s[0] for s in subs] == ["Filling the volume", "Improving the elements", "Curving the elements onto the surface"]
    assert subs[0][1:] == ["1 min 53 s \u2713", False] and subs[1][1:] == ["35 s \u2713", False]
    # the running sub-step: its time since its start on the server's clock (graph.now = 09:31:12, started 09:03:56)
    assert subs[2][2] is True and subs[2][1] == "27 min 16 s", subs[2]
    head = live.evaluate("[document.querySelector('#t-host .wpl-status').textContent,"
                         " document.querySelector('#t-host .wpl-clock').textContent]")
    assert head == ["Running \u00b7 Volume mesh", "31 min 12 s"], head
    text = live.evaluate("document.getElementById('t-host').textContent")
    assert "left" not in text and "%" not in text and "estimate" not in text
    # the clock moves on its own beat
    live.evaluate("new Promise((r) => setTimeout(r, 2100))")
    later = live.evaluate("document.querySelector('#t-host .wpl-clock').textContent")
    assert later in ("31 min 14 s", "31 min 15 s"), later
    # the rest of the spine after the running step is dashed
    assert live.evaluate("document.querySelectorAll('#t-host .wpl-spine.is-todo').length") == 0
    assert_clean(live, "the running spine")


def test_a_change_in_the_run_box_reads_the_graph_again(live):
    run = {"job": "j1", "run": {"steps": [{"key": "volume", "state": "active", "steps": [1, 2, 3]}], "ended": False}}
    setup(live, graph=running_graph(), builds=[{"number": 3, "status": "building"}], run=run)
    live.evaluate("new Promise((r) => setTimeout(r, 1200))")
    before = live.evaluate("window.__calls.filter((c) => c[0] === 'graph').length")
    live.evaluate("window.__run = {job: 'j1', run: {steps: [{key: 'volume', state: 'active', steps: [1, 2, 3, 4]}], ended: false}}")
    live.wait_for(f"window.__calls.filter((c) => c[0] === 'graph').length > {before}", timeout=5,
                  what="the graph read again on the run box's change")
    # a worker push for this build does the same
    n = live.evaluate("window.__calls.filter((c) => c[0] === 'graph').length")
    live.evaluate("window.__view.onWorker({worker: {build: 3, state: 'done'}})")
    live.wait_for(f"window.__calls.filter((c) => c[0] === 'graph').length > {n}", timeout=5, what="the re-read on a push")


def test_what_is_done_with_a_finished_mesh_is_a_step_that_moves(live):
    """Live, 22 Dec: four minutes with nothing moving under a finished mesh of 2 M elements. The Export runs with what it
    does, and each new line of the run box after the mesh - it has no new step for them - reads the graph again; a
    count that goes up does not."""
    g = running_graph()
    for n in g["nodes"]:
        if n["id"] == "volume":
            n.update(status="done", seconds=113.0, ended_at="2026-12-21T09:30:00+00:00")
        n.update(views=[{"kind": "stage", "url": "/static/none.png"}], look={"by": "opus"})      # (none awaited)
    g["nodes"].append({"id": "export", "kind": "export", "label": "Export", "status": "running",
                       "started_at": "2026-12-21T09:30:20+00:00", "steps": [
                           {"key": "writing", "label": "Writing the solver files", "status": "done", "seconds": 12.0},
                           {"key": "packing", "label": "Packing your downloads", "status": "running", "n": 3, "of": 7,
                            "started_at": "2026-12-21T09:31:00+00:00"}]})

    def run(doing):
        return {"job": "j1", "run": {"steps": [{"key": "build", "state": "active", "steps": [], "doing": doing}],
                                     "ended": False}}
    setup(live, graph=g, builds=[{"number": 3, "status": "building"}], run=run("Writing the solver files\u2026"))
    drawn = live.evaluate("""(() => { const s = document.querySelector('#t-host .wpl-step[data-node="export"]');
      return s && { run: s.classList.contains('is-running'), now: (s.querySelector('.wpl-ss.is-now .wpl-ss-n') || {}).textContent,
        done: [...s.querySelectorAll('.wpl-ss.is-done .wpl-ss-n')].map((e) => e.textContent),
        clock: !!s.querySelector('.wpl-ss.is-now [data-since]'), head: document.querySelector('#t-host .wpl-status').textContent }; })()""")
    assert drawn == {"run": True, "now": "Packing your downloads", "done": ["Writing the solver files"], "clock": True,
                     "head": "Running \u00b7 Export"}
    reads = "window.__calls.filter((c) => c[0] === 'graph').length"
    live.evaluate("new Promise((r) => setTimeout(r, 1300))")
    before = live.evaluate(reads)
    live.evaluate(f"window.__run = {json.dumps(run('Packing your downloads - 1 of 7 files'))}")
    live.wait_for(f"{reads} > {before}", timeout=4, what="the graph read again at the new line")
    live.evaluate("new Promise((r) => setTimeout(r, 1300))")
    n = live.evaluate(reads)
    live.evaluate(f"window.__run = {json.dumps(run('Packing your downloads - 5 of 7 files'))}")
    live.evaluate("new Promise((r) => setTimeout(r, 1800))")
    assert live.evaluate(reads) == n, "a count alone is no new step"


# ---------------------------------------------------------------- a family


def test_a_family_is_a_folder_of_meshes_and_the_chosen_ones_whole_spine(live):
    setup(live, study=STUDY, members=member_graphs())
    live.wait_for("document.querySelectorAll('#t-host .wpl-tree ul ul .wpl-mesh').length === 3", what="a row for each mesh")
    tabs = """[...document.querySelectorAll('#t-host .wpl-tree ul ul .wpl-mesh')].map((b) => [b.querySelector('.wpl-tn').textContent,
      b.dataset.role, b.getAttribute('aria-current')])"""
    assert live.evaluate(tabs) == [["Coarse", "ok", None], ["Medium", "busy", None], ["Fine", "ok", "true"]]
    assert live.evaluate("document.querySelector('#t-host .wpl-folder .wpl-tc').textContent") == "2/3"
    # the header is the shown mesh's own: its status and its time
    assert live.evaluate("document.querySelector('#t-host .wpl-status').textContent") == "Passed"
    # Fine, the newest finished, whole: its own steps, one picture each, its own numbers
    got = {s["id"]: s for s in steps(live)}
    assert list(got) == [n["id"] for n in GRAPH["nodes"]]
    assert all(len(s["pics"]) == 1 for s in got.values())
    assert got["volume"]["key"] == ["398,112 tetrahedra \u00b7 order 2"] and got["volume"]["share"]
    # Medium is one click away: it is being made, so it shows its CAD pictures and no mesh
    live.evaluate("document.querySelector('#t-host .wpl-mesh[data-mesh=\"15\"]').click()")
    live.wait_for("window.__view.state.build === 15", what="Medium")
    live.evaluate("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")
    got = {s["id"]: s for s in steps(live)}
    assert got["cad"]["pics"] == ["cad"] and got["volume"]["pics"] == ["empty"]
    assert [t[2] for t in live.evaluate(tabs)] == [None, "true", None]
    assert_clean(live, "a family in the tree")


# ---------------------------------------------------------------- the slide


def test_click_slides_the_spine_aside_and_esc_outside_and_x_slide_back(live):
    setup(live)
    pic = live.evaluate("parseFloat(getComputedStyle(document.getElementById('t-host')).getPropertyValue('--wpl-pic'))")
    assert slid(live) == [False, 0, 0]
    live.evaluate("document.querySelector('#t-host .wpl-step[data-node=volume]').click()")
    sel, tx, op = slid(live)
    assert sel and tx == -round(pic) and op == 1, (sel, tx, op)
    on = live.evaluate("""[...document.querySelectorAll('#t-host .wpl-step.is-on')].map((l) => [l.dataset.node,
      l.getAttribute('aria-expanded')])""")
    assert on == [["volume", "true"]]
    assert live.evaluate("document.querySelector('#t-host .wpl-stagebox').dataset.stack") == "volume"
    assert live.evaluate("document.querySelector('#t-host .wpl-panel').textContent") == "panel volume"
    assert live.evaluate("document.querySelector('#t-host .wpl-pop-name').textContent") == "Volume mesh"
    assert live.evaluate("window.__ctx") == {"build": 3, "step": "Volume mesh"}
    # another step switches: the old stack is disposed, the new one drawn, the spine stays aside
    live.evaluate("document.querySelector('#t-host .wpl-step[data-node=quality]').click()")
    assert slid(live)[:2] == [True, -round(pic)]
    assert live.evaluate("document.querySelector('#t-host .wpl-stagebox').dataset.stack") == "quality"
    assert ["dispose", "volume"] in live.evaluate("window.__calls")
    # Esc
    live.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
    assert slid(live) == [False, 0, 0]
    assert live.evaluate("document.querySelector('#t-host .wpl-panel').childElementCount") == 0
    assert live.evaluate("window.__ctx") == {"build": 3}
    # a click outside the stage
    live.evaluate("document.querySelector('#t-host .wpl-step[data-node=cad]').click()")
    assert slid(live)[0]
    live.evaluate("document.querySelector('#t-host .wpl-pipe').click()")
    assert slid(live) == [False, 0, 0]
    # x
    live.evaluate("document.querySelector('#t-host .wpl-step[data-node=export]').click()")
    assert slid(live)[0]
    live.evaluate("document.querySelector('#t-host .wpl-x').click()")
    assert slid(live) == [False, 0, 0]
    # a click inside the stage keeps it
    live.evaluate("document.querySelector('#t-host .wpl-step[data-node=export]').click()")
    live.evaluate("document.querySelector('#t-host .wpl-stagebox').click()")
    assert slid(live)[0]
    assert_clean(live, "the slide")


def test_the_slide_is_300ms_ease_out(live):
    setup(live)
    t = live.evaluate("""(() => { const s = getComputedStyle(document.querySelector('#t-host .wpl-pipe'));
      return [s.transitionDuration, s.transitionTimingFunction]; })()""")
    assert t[0] == "0.3s" and t[1] == "cubic-bezier(0.2, 0.7, 0.2, 1)", t


def test_every_step_is_reachable_and_openable_from_the_keyboard(live):
    setup(live)
    tabbable = live.evaluate("[...document.querySelectorAll('#t-host .wpl-step')].every((l) => l.tabIndex === 0"
                             " && l.getAttribute('role') === 'button' && l.getAttribute('aria-label'))")
    assert tabbable
    live.evaluate("document.querySelector('#t-host .wpl-step[data-node=surface]').focus()")
    live.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', bubbles: true}))")
    assert slid(live)[0]
    assert live.evaluate("window.__view.state.selected") == "surface"
    live.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true}))")
    assert live.evaluate("[window.__view.state.selected, document.activeElement.dataset.node]") == ["volume", "volume"]
    live.evaluate("document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key: ' ', bubbles: true}))")
    assert live.evaluate("window.__view.state.selected") == "volume"
    live.evaluate("document.querySelector('#t-host .wpl-x').focus()")
    live.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
    assert slid(live)[0] is False
    assert live.evaluate("document.activeElement.dataset.node") == "volume", "focus goes back to the step"


def test_the_step_panel_gets_fresh_files_and_tells_a_place(live):
    setup(live)
    live.evaluate("document.querySelector('#t-host .wpl-step[data-node=export]').click()")
    n = live.evaluate("window.__calls.filter((c) => c[0] === 'graph').length")
    fresh = live.evaluate("window.__panelOpts.freshFiles({id: 'export'}).then((x) => x && x.id)")
    assert fresh == "export"
    assert live.evaluate("window.__calls.filter((c) => c[0] === 'graph').length") == n + 1, "read anew from the server"
    got = live.evaluate("""(() => { let d = null;
      document.getElementById('t-host').addEventListener('wpl-place', (e) => { d = e.detail; }, {once: true});
      window.__panelOpts.onPlace({node: {id: 'check'}, finding: {code: 'open_edges'}, place: {at: [12, 4, 30]}});
      return d && [d.node.id, d.finding.code, d.place.at]; })()""")
    assert got == ["check", "open_edges", [12, 4, 30]]
