# Responsibility: Verify the v3 step panel (workspace/pipeline/step_panel.js) in a real browser: mounted for every node
#   kind of the mock graphs (an FEA build reviewed and fixed once, a CFD build with a repair, far field and layers, a
#   build still running), each kind draws its own real fields; a field the data lacks draws nothing (no
#   placeholder, no "undefined"); the sub-step bars are as long as each step took and sit where it ran; Opus's review
#   shows each round before -> after; an export link is read again at the click; a finding's
#   place goes out through onPlace. Screenshots of each kind at the panel's width in p3_step_selected, and composites.
# Boundaries: the module alone on the console page, charcoal and dark as the live workspace; the graphs are the
#   server's own (tests/unit/workspace/build_graph_records.py writes them through graph_of).
from __future__ import annotations

import json
import os
from pathlib import Path

import _shots
import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

#: the panel's width under the stage stack in p3_step_selected at 1440 wide
PANEL_W = 484
SHOTS = Path(os.environ.get("SHOTS_DIR", str(Path.home() / "ui" / "shots" / "v3-step-panels")))
GRAPHS = ("build_graph", "build_graph_cfd", "build_graph_live")

SETUP = """
  (async () => {
    document.documentElement.dataset.viewport = 'charcoal';
    document.documentElement.dataset.theme = 'dark';
    const G = {};
    for (const name of __GRAPHS__) {
      G[name] = await (await fetch(`/static/js/api/mock_data/${name}.json`)).json();
    }
    window.__G = G;
    const mod = await import('/static/js/workspace/pipeline/step_panel.js');
    window.__sp = mod;
    window.__mount = (graph, id, opts = {}, width = __W__, node = null) => {
      let host = document.getElementById('sp-host');
      if (!host) {
        host = document.createElement('div'); host.id = 'sp-host';
        document.body.appendChild(host);
      }
      host.style.cssText = `position:fixed;left:0;top:0;width:${width}px;padding:24px;box-sizing:content-box;`
        + 'z-index:99999;background:var(--background);max-height:none';
      const g = G[graph];
      const n = node || g.nodes.find((x) => x.id === id);
      host.replaceChildren(mod.stepPanel(n, g, opts));
      return true;
    };
    // what a panel says, as rows and sections, read back from the page
    window.__read = () => {
      const p = document.querySelector('#sp-host .sp');
      const rows = [...p.querySelectorAll('.sp-row')].map((r) => [
        (r.querySelector('.sp-k') || {}).textContent || '', (r.querySelector('.sp-v') || {}).textContent || '',
        r.querySelector('.sp-dot') ? [...r.querySelector('.sp-dot').classList].find((c) => c.startsWith('is-')) : null]);
      return {kind: p.dataset.kind, empty: p.hasAttribute('data-empty'), text: p.textContent,
              secs: [...p.querySelectorAll('.sp-sec')].map((s) => s.dataset.sec),
              asides: Object.fromEntries([...p.querySelectorAll('.sp-sec')].map((s) =>
                [s.dataset.sec, (s.querySelector('.sp-aside') || {}).textContent || ''])),
              facts: Object.fromEntries([...p.querySelectorAll('.sp-facts .sp-fact')].map((x) => [x.dataset.k, x.querySelector('.sp-v').textContent])),
              found: [...p.querySelectorAll('.sp-find-w')].map((x) => [x.textContent, [...x.querySelector('.sp-dot').classList].find((c) => c.startsWith('is-'))]),
              folded: [...p.querySelectorAll('.sp-more .sp-sec')].map((x) => x.dataset.sec), open: !!p.querySelector('.sp-more[open]'),
              rows, children: p.children.length};
    };
    return true;
  })()
"""


def setup(live) -> None:
    live.evaluate(SETUP.replace("__GRAPHS__", json.dumps(list(GRAPHS))).replace("__W__", str(PANEL_W)))


def mount(live, graph: str, node_id: str, **kw) -> dict:
    live.evaluate(f"window.__mount({json.dumps(graph)}, {json.dumps(node_id)})")
    return live.evaluate("window.__read()")


def mount_node(live, graph: str, node: dict) -> dict:
    live.evaluate(f"window.__mount({json.dumps(graph)}, null, {{}}, {PANEL_W}, {json.dumps(node)})")
    return live.evaluate("window.__read()")


def rows(got: dict) -> dict:
    return {k: v for k, v, _ in got["rows"]}


def graph(live, name: str) -> dict:
    return live.evaluate(f"window.__G[{json.dumps(name)}]")


# ------------------------------------------------------------------------------------------------ every kind
def test_every_kind_draws_its_own_real_fields(live):
    setup(live)
    cad = mount(live, "build_graph", "cad")
    r = rows(cad)
    assert r["Name"] == "bracket_v4.step" and r["Format"] == "STEP AP214" and r["Size"] == "2.4 MB", r
    assert r["Units"] == "mm from the file" and r["Read by"] == "gmsh 4.15.2 \u00b7 OpenCASCADE 7.8.1", r
    assert r["Bounding box"] == "120 \u00d7 40 \u00d7 30 mm" and r["Diagonal"] == "130 mm", r
    assert (r["Bodies"], r["Faces"], r["Edges"], r["Bonded"]) == ("1", "48", "126", "no"), r

    # (the check belongs to a repair: the CFD build asked for one)
    chk = mount(live, "build_graph_cfd", "check")
    r = rows(chk)
    assert chk["facts"] == {"Problems found": "3", "Faces": "62", "Edges": "171", "Time": "4 s"}, chk["facts"]
    # each finding once, its count in its own words; an error is a warning dot, never red: the check is not a failure
    assert chk["found"] == [["2 gaps between faces", "is-warn"], ["1 sliver face", "is-warn"]], chk["found"]
    assert "at 182, 40.5, 61 mm" in chk["text"], chk["text"]
    # the rest of what it measured is folded away, closed, in plain words
    assert "Measured" in chk["folded"] and not chk["open"] and r["Check version"] == "clean-1", chk
    assert " measured" not in " ".join(r), r

    surf = mount(live, "build_graph", "surface")
    r = rows(surf)
    assert r["Triangles"] == "51,230" and r["Edge lengths"] == "0.61 \u2013 3.4 mm median 2.7 mm", r
    assert "Quads" not in r, r                              # no quads made: no row
    assert r["In"] == "1 body \u00b7 48 faces from CAD in", r    # no repair: the part comes as read
    asked = [(k, v) for k, v, _ in surf["rows"] if k == "Size"]
    assert asked == [("Size", "3 mm everywhere"), ("Size", "0.6 mm on 2 faces")], asked
    assert "finer on the holes' rims" in surf["text"]

    vol = mount(live, "build_graph", "volume")
    r = rows(vol)
    assert "Delaunay fills a bracket this size fastest" in vol["text"], vol["text"]
    assert "Worked out: \u201cone solid, 48 faces, about 400k elements\u201d" in vol["text"]
    assert vol["asides"]["Why this tool"] == "Opus", vol["asides"]
    assert r["Mesher"] == "gmsh 4.15.2 \u00b7 Delaunay" and r["Threads"] == "16", r
    assert vol["facts"]["Quadratic tetrahedra"] == "412,377" and r["Nodes"] == "598,870", r
    assert r["In"] == "51,230 triangles from Surface mesh" and r["Elements asked"] == "tetrahedra, order 2", r
    assert r["Mesher's own time"] == "4 min 49 s", r

    q = mount(live, "build_graph", "quality")               # (of the mesh handed over)
    assert q["facts"]["Worst"] == "0.21 limit 0.1" and q["asides"]["Each limit"] == "5 of 5 pass", q
    q = mount(live, "build_graph_live", "quality")          # (of the first one, while its fix is at work)
    r = rows(q)
    assert q["facts"]["Worst"] == "0.04 limit 0.1", q["facts"]
    assert r["Under the limit"] == "37 elements", r
    assert [m for k, _, m in q["rows"] if k == "Under the limit"] == ["is-bad"]
    assert q["asides"]["Each limit"] == "1 of 3 pass", q["asides"]
    assert (r["Worst 1 %"], r["Median"]) == ("0.31", "0.71"), r
    assert r["rib"] == "0.04", r                            # the worst spot, named by the part it is in

    ex = mount(live, "build_graph", "export")
    files = live.evaluate("""[...document.querySelectorAll('#sp-host a.sp-file')].map((a) => [
      a.querySelector('.sp-k').textContent, a.querySelector('.sp-v').textContent, a.getAttribute('href'),
      a.hasAttribute('download')])""")
    g = graph(live, "build_graph")
    urls = [f["url"] for f in next(n for n in g["nodes"] if n["id"] == "export")["detail"]["files"]]
    assert [f[2] for f in files] == urls and all(f[3] for f in files), files
    assert files[0][:2] == ["CalculiX / Abaqus deck (.inp)mesh.inp", "41.2 MB"], files
    assert ex["asides"]["Files"] == "3 files \u00b7 80.3 MB", ex["asides"]
    assert rows(ex)["Formats"] == ".inp, .bdf", ex

    # the CFD build: a repair that ran, the far-field box, the layers
    rep = mount(live, "build_graph_cfd", "repair")
    r = rows(rep)
    assert "Sewed two gaps on the mirror's lip (0.04 mm and 0.03 mm)" in rep["text"]
    assert r["Largest change"] == "0.09 mm allowed 2.4 mm" and r["Volume"] == "\u22120.002 %", r
    assert r["Meshes with Hexera"] == "yes" and rep["facts"]["Problems fixed"] == "3 of 3", rep
    assert r["Out"] == "Repaired" and r["Engine"] == "CAD repair", r
    assert "Steps, from the log" in rep["secs"], rep["secs"]

    ff = mount(live, "build_graph_cfd", "far_field")
    r = rows(ff)
    assert ff["facts"] == {"Size": "2,200 \u00d7 1,100 \u00d7 1,100 mm", "Flow": "external"}, ff["facts"]
    assert r["Patches"] == "inlet, outlet, farfield, mirror", r
    assert r["Flow"] and "You said: \u201cair comes along x\u201d" in ff["text"], ff["text"]
    assert "three lengths ahead and six behind" in ff["text"]

    lay = mount(live, "build_graph_cfd", "layers")
    r = rows(lay)
    assert [lay["facts"][k] for k in ("Wall with every layer", "With fewer", "With none")] == ["91.2 %", "4.3 %", "4.5 %"], lay["facts"]
    assert r["Layers, on average"] == "4.7" and r["Top layer jump"] == "1.6 median \u00b7 warns above 2.5", r
    assert r["Wall"] == "94.1 % 4 faces \u00b7 5 asked", r
    assert r["Layers"] == "5, first 0.05 mm, growth 1.2 on 4 faces", r

    cvol = mount(live, "build_graph_cfd", "volume")
    r = rows(cvol)
    assert cvol["facts"]["Linear elements"] == "2,184,330" and r["Hexahedra"] == "1,987,740" and r["Prisms"] == "196,590", r
    assert "snappyHexMesh gives hex cells with wall layers" in cvol["text"]
    assert_clean(live, "every kind's panel")


def test_no_panel_says_undefined_or_guesses(live):
    setup(live)
    every = live.evaluate("""(() => { const out = [];
      for (const [name, g] of Object.entries(window.__G)) for (const n of g.nodes) {
        window.__mount(name, n.id); const r = window.__read(); out.push([name, n.id, r.text, r.empty]); }
      return out; })()""")
    assert len(every) >= 20, len(every)
    for name, nid, text, empty in every:
        assert not empty, (name, nid)
        for bad in ("undefined", "NaN", "null", "[object Object]", "Infinity"):
            assert bad not in text, (name, nid, bad, text)
    assert_clean(live, "every node of every mock graph")


def test_missing_fields_draw_nothing(live):
    setup(live)
    # a CAD in that only knows its file's name: one row, no units, no box, no counts
    got = mount_node(live, "build_graph", {"id": "cad", "kind": "cad", "detail": {"file": "a.step"}})
    assert got["rows"] == [["Name", "a.step", None]] and got["secs"] == ["File"], got
    # a volume mesh with no mesher recorded and no Opus note: no Mesher row, no Why section
    g = graph(live, "build_graph")
    vol = next(n for n in g["nodes"] if n["id"] == "volume")
    bare = {**vol, "detail": {"elements": 398112}}
    got = mount_node(live, "build_graph", bare)
    r = rows(got)
    assert "Mesher" not in r and "Nodes" not in r and "Why this tool" not in got["secs"], got
    assert got["facts"] == {"Elements": "398,112"}, got
    # a quality step with no numbers draws no worst value, no "Under the limit"
    got = mount_node(live, "build_graph", {"id": "quality", "kind": "quality", "detail": {"floor": 0.1}})
    assert got["facts"] == {} and "Under the limit" not in rows(got), got
    # a step the records hold nothing for is an empty panel, not a placeholder
    got = mount_node(live, "build_graph", {"id": "x", "kind": "volume"})
    assert got["empty"] and got["children"] == 0 and got["text"] == "", got
    got = mount_node(live, "build_graph", {"id": "e", "kind": "export", "detail": {"files": [{"label": "Mesh report"}]}})
    assert live.evaluate("document.querySelectorAll('#sp-host a').length") == 0, got   # no url: not a link
    assert rows(got) == {"Mesh report": ""} or got["rows"][0][0] == "Mesh report", got
    assert_clean(live, "missing fields")


def test_sub_step_bars_follow_the_seconds_and_the_clock(live):
    setup(live)
    mount(live, "build_graph", "volume")
    bars = live.evaluate("""[...document.querySelectorAll('#sp-host .sp-step')].map((s) => ({key: s.dataset.key,
      seconds: Number(s.dataset.seconds), time: s.querySelector('.sp-v').textContent,
      track: s.querySelector('.sp-track').getBoundingClientRect().width,
      w: s.querySelector('.sp-fill').getBoundingClientRect().width,
      x: s.querySelector('.sp-fill').getBoundingClientRect().left - s.querySelector('.sp-track').getBoundingClientRect().left}))""")
    assert [b["key"] for b in bars] == ["volume", "optimising", "curving", "writing"], bars
    assert [b["time"] for b in bars] == ["1 min 53 s", "35 s", "15 s", "4 s"], bars
    total = sum(b["seconds"] for b in bars)                 # the four ran back to back: 167 s
    for b in bars:
        assert b["w"] == pytest.approx(b["track"] * b["seconds"] / total, abs=1.0), b
    # each bar starts where the one before it ended (the step's own clock)
    for a, b in zip(bars, bars[1:], strict=False):
        assert b["x"] == pytest.approx(a["x"] + a["w"], abs=1.0), (a, b)
    assert live.evaluate("document.querySelector('#sp-host [data-sec=\"Steps, from the log\"] .sp-aside').textContent") \
        == "2 min 47 s"
    # while a build runs: the step at work is drawn up to the graph's own "now", and says it is running
    mount(live, "build_graph_live", "fix:2")
    live_bars = live.evaluate("""[...document.querySelectorAll('#sp-host .sp-step')].map((s) => ({key: s.dataset.key,
      running: s.hasAttribute('data-running'), seconds: Number(s.dataset.seconds),
      text: s.querySelector('.sp-v').textContent,
      end: (s.querySelector('.sp-fill').getBoundingClientRect().right
            - s.querySelector('.sp-track').getBoundingClientRect().left) / s.querySelector('.sp-track').getBoundingClientRect().width}))""")
    assert [b["running"] for b in live_bars] == [False, False, True], live_bars
    g = graph(live, "build_graph_live")
    step = next(n for n in g["nodes"] if n["id"] == "fix:2")["steps"][-1]
    from datetime import datetime
    elapsed = (datetime.fromisoformat(g["now"]) - datetime.fromisoformat(step["started_at"])).total_seconds()
    assert live_bars[-1]["seconds"] == pytest.approx(elapsed) and live_bars[-1]["end"] == pytest.approx(1.0, abs=0.01)
    assert live_bars[-1]["text"].startswith("running "), live_bars
    assert_clean(live, "the sub-step bars")


def test_opus_review_shows_each_round_before_and_after(live):
    setup(live)
    look = """[...document.querySelectorAll('#sp-host .sp-round')].map((r) => ({
      head: r.querySelector('.sp-round-h').textContent,
      secs: [...r.querySelectorAll('.sp-sec')].map((s) => s.dataset.sec),
      ba: [...r.querySelectorAll('.sp-ba')].map((x) => [x.dataset.k, x.querySelector('.sp-was').textContent,
            (x.querySelector('.sp-now') || {}).textContent || null]),
      changes: [...r.querySelectorAll('[data-change]')].map((c) => c.textContent),
      text: r.textContent}))"""
    # (each review speaks of its own mesh, by the name the page has for it; what is still open stands first)
    first = mount(live, "build_graph", "review")
    rounds = live.evaluate(look)
    assert first["secs"][0] == "Still open" and first["rows"][0][:2] == [
        "every element's scaled Jacobian at least 0.1", "limit 0.1, built 0.04"], first
    last = mount(live, "build_graph", "review:last")
    assert "Still open" not in last["secs"], last
    rounds += live.evaluate(look)
    assert [r["head"] for r in rounds] == ["First meshRebuild", "Fix 1Deliver"], rounds
    one, two = rounds
    assert ["Worst shape", "0.04", "0.21"] in one["ba"] and ["Under the limit", "37", "0"] in one["ba"], one["ba"]
    assert ["Elements", "398,112", "412,377"] in one["ba"], one["ba"]
    assert "Before \u2192 after" in one["secs"] and "Measured" in two["secs"], rounds
    assert all(x[2] is None for x in two["ba"]), two["ba"]     # the last round has no after: only what it measured
    assert one["changes"][0].startswith("Size on 2 faces0.8 mm \u2192 0.6 mm"), one["changes"]
    assert "finer on the holes' rims" in one["changes"][0] and "lift the slivers at the rib" in one["changes"][1]
    assert "37 slivers at the rib root: a netgen pass there" in one["text"]
    assert ["every element's scaled Jacobian at least 0.1", "0.04 limit 0.1"] in [x[:2] for x in first["rows"]], first["rows"]
    # the fix round says why it was asked for and its numbers before and after
    fx = mount(live, "build_graph", "fix:b2")
    assert "37 flat slivers where the rib meets the plate" in fx["text"] and "Before \u2192 after" in fx["secs"], fx
    assert fx["asides"]["Checks"] == "5 of 5 pass", fx["asides"]
    assert_clean(live, "Opus review")


def test_export_reads_the_link_again_at_the_click_and_a_place_goes_out(live):
    setup(live)
    out = live.evaluate("""(async () => {
      const seen = []; const asked = [];
      const orig = HTMLAnchorElement.prototype.click;
      HTMLAnchorElement.prototype.click = function () { seen.push([this.href, this.getAttribute('download')]); };
      const g = window.__G.build_graph;
      window.__mount('build_graph', 'export', {freshFiles: async (n) => { asked.push(n.id);
        return n.detail.files.map((f) => ({...f, url: f.url.replace('0f3a', 'fresh')})); }});
      document.querySelector('#sp-host a.sp-file').dispatchEvent(new MouseEvent('click', {bubbles: true,
        cancelable: true}));
      await new Promise((r) => setTimeout(r, 50));
      HTMLAnchorElement.prototype.click = orig;
      const places = [];
      window.__mount('build_graph_cfd', 'check', {onPlace: (p) => places.push([p.node.id, p.finding.code, p.place.at])});
      document.querySelector('#sp-host .sp-place').click();
      return {seen, asked, places};
    })()""")
    assert out["asked"] == ["export"], out
    assert out["seen"] == [["https://storage.example/jobs/4f1c0e2a/mesh.inp?X-Goog-Expires=3600&X-Goog-Signature=fresh",
                            "mesh.inp"]], out
    assert out["places"] == [["check", "gaps", [182.0, 40.5, 61.0]]], out
    assert_clean(live, "export and places")


# ----------------------------------------------------------------------------------------------------- pictures
SHOT_SET = [("build_graph", "cad"), ("build_graph_cfd", "check"), ("build_graph_cfd", "repair"),
            ("build_graph", "surface"), ("build_graph_cfd", "far_field"), ("build_graph", "volume"),
            ("build_graph_cfd", "volume"), ("build_graph_cfd", "layers"), ("build_graph", "quality"),
            ("build_graph", "review"), ("build_graph", "fix:b2"), ("build_graph", "export"),
            ("build_graph_live", "fix:2")]


def test_screenshots_of_each_kind(live, monkeypatch):
    monkeypatch.setattr(_shots, "SHOTS", SHOTS)
    setup(live)
    for graph_name, nid in SHOT_SET:
        mount(live, graph_name, nid)
        hgt = live.evaluate("Math.ceil(document.getElementById('sp-host').getBoundingClientRect().height)")
        _shots.set_viewport(live, 1440, max(900, hgt + 20))
        live.settle(0.2)
        name = f"{graph_name.replace('build_graph', 'fea').replace('fea_', '')}_{nid.replace(':', '_')}.png"
        _shots.screenshot(live, name, "#sp-host", pad=0)
    # the colours are the live workspace's: the page behind the panel is the charcoal background, nothing bluish
    bg = live.evaluate("getComputedStyle(document.getElementById('sp-host')).backgroundColor")
    assert bg == "rgb(12, 12, 12)", bg
    for size in ((1440, 900), (1920, 1080)):
        _shots.set_viewport(live, *size)
        live.evaluate(f"""(() => {{
          const host = document.getElementById('sp-host');
          host.style.cssText = 'position:fixed;inset:0;z-index:99999;background:var(--background);padding:28px;'
            + 'display:grid;grid-template-columns:repeat({3 if size[0] == 1440 else 4}, minmax(0,1fr));gap:40px;'
            + 'overflow:hidden;align-items:start';
          host.replaceChildren();
          const picks = [['build_graph','volume'],['build_graph','review'],['build_graph_cfd','layers'],
                         ['build_graph','export']].slice(0, {3 if size[0] == 1440 else 4});
          for (const [g, id] of picks) {{
            const n = window.__G[g].nodes.find((x) => x.id === id);
            const col = document.createElement('div');
            const t = document.createElement('div'); t.textContent = n.label;
            t.style.cssText = 'color:var(--text-bright);font-size:15px;margin:0 0 16px';
            col.append(t, window.__sp.stepPanel(n, window.__G[g]));
            host.append(col);
          }}
          return true; }})()""")
        live.settle(0.3)
        _shots.screenshot(live, f"composite_{size[0]}x{size[1]}.png")
    assert_clean(live, "the screenshots")


def test_the_checks_words_are_a_persons(live):
    setup(live)
    got = live.evaluate("""['the surface passes through itself: 4 pair(s) of faces cross', '1 pair(s) of separate bodies pass into each other',
      '224 edge(s)/vertex(es) carry a tolerance', '1,024 face(s) are tiny', ''].map(window.__sp.plain)""")
    assert got == ["The surface passes through itself: 4 pairs of faces cross", "1 pair of separate bodies pass into each other",
                   "224 edges/vertices carry a tolerance", "1,024 faces are tiny", ""], got


def test_the_count_beside_the_checks_says_how_many_nobody_judged(live):
    """A mesh made after the one handed over is measured, not judged: "1 of 1 pass" over its open lines claims too much."""
    setup(live)
    product = {"name": "Product check", "result": "passed", "passed": 1, "of": 1, "by": "product"}
    line = {"name": "Skew", "result": "not_judged", "value": 75.7, "bar": "limit 70 degrees", "built": "75.7 degrees", "by": "opus"}
    fix = {"id": "fix:b2", "kind": "fix", "label": "Fix 1", "status": "done", "checks": [product, line, {**line, "name": "Shape"}]}
    assert "1 of 1 pass, 2 not judged" in mount_node(live, "build_graph", fix)["asides"].values()
    judged = {**fix, "checks": [product, {**line, "result": "failed", "passed": 0, "of": 1}]}
    assert "1 of 2 pass" in mount_node(live, "build_graph", judged)["asides"].values()
