# Responsibility: The Pipeline tab on ?mock=1 with its REAL stage pictures (workspace/pipeline/stage_pictures.js drawn
#   into the spine's slots and the stage stack by pipeline_view.js): every step that has a stored view gets a picture of
#   the real part at its slot's size, a running build has none on a mesh step, a family is drawn in one call (one camera
#   for its meshes), and the large stack of a flow build's far field frames the part with the box drawn whole beside it.
#   Screenshots of idle, running, family and step-selected (Volume mesh; a flow build's Far field) at 1440x900 and
#   1920x1080 go to ~/ui/shots/v3-pipeline/, to be compared with ~/ui/mockups/v3/p3_*.png.
# Boundaries: the shipped page on the shipped mock layer; the views the mock graphs name are served from mock_data/views
#   (tests/ui/fixtures/stage_pictures.write_mock_views: a bracket for the FEA build, a mirror in its box for the flow one).
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from conftest import assert_clean
from test_ws_pipeline_frame import PANE, SIZES, _open
from test_ws_pipeline_v3 import STUDY, member_graphs, running_graph

pytestmark = pytest.mark.ui

SHOTS = Path(os.environ.get("SHOTS_DIR", str(Path.home() / "ui" / "shots" / "v3-pipeline")))
MOCK = Path(__file__).parent / "fixtures" / "static" / "js" / "api" / "mock_data"
CFD = json.loads((MOCK / "build_graph_cfd.json").read_text())
STOP_URL = next(u for u in json.loads((MOCK / "views" / "index.json").read_text()) if u.endswith("/stop"))
PICS = f"[...{PANE}.querySelectorAll('.wpl-pic img.sp-part')]"


def _shoot(live, name):
    import _shots
    _shots.SHOTS = SHOTS
    live.evaluate("""Promise.all(document.getAnimations().filter((a) => a.effect
      && Number.isFinite(a.effect.getComputedTiming().endTime)).map((a) => a.finished.catch(() => null)))
      .then(() => new Promise((r) => setTimeout(r, 200)))""", timeout=15)
    return _shots.screenshot(live, name)


def _graphs(live, graphs):
    live.evaluate(f"globalThis.__WS_GRAPHS__ = {json.dumps(graphs)}; true")


def _pictured(live, n, what):
    live.wait_for(f"{PICS}.length >= {n} && {PICS}.every((i) => i.complete && i.naturalWidth > 0)", timeout=60,
                  what=what)
    return live.evaluate(f"""{PICS}.map((i) => {{ const s = i.closest('.wpl-pic'), r = s.getBoundingClientRect();
      return [s.dataset.node, s.dataset.member || null, Math.round(r.width), Math.round(r.height)]; }})""")


def _slots(live):
    """every picture slot: [node, member, state, left, width, height, border style, has a picture]"""
    return live.evaluate(f"""[...{PANE}.querySelectorAll('.wpl-pic')].map((s) => {{ const r = s.getBoundingClientRect();
      return [s.dataset.node, s.dataset.member || null,
              s.classList.contains('is-empty') ? 'dashed' : s.classList.contains('is-none') ? 'skipped' : 'box',
              Math.round(r.left), Math.round(r.width), Math.round(r.height), getComputedStyle(s).borderTopStyle,
              !!s.querySelector('img.sp-part'), getComputedStyle(s).boxShadow]; }})""")


def _one_box(slots):
    """pictures, waiting slots and empty ones are one box with one left edge"""
    boxes = {(left, w, h) for _node, _m, _st, left, w, h, *_more in slots}
    assert len(boxes) == 1, boxes


def _select(live, node):
    live.evaluate(f"{PANE}.querySelector('.wpl-step[data-node=\"{node}\"]').click()")
    live.wait_for(f"{PANE}.querySelector('.wpl-stagebox .sp-big img.sp-part')", timeout=60, what=f"the {node} stack")
    return live.evaluate(f"""(() => {{ const b = {PANE}.querySelector('.wpl-stagebox'), r = b.getBoundingClientRect();
      const s = b.querySelector('.sp-stack').getBoundingClientRect();
      const f = b.querySelector('.sp-domain figcaption'), from = b.querySelector('.sp-from');
      return {{box: [Math.round(r.width), Math.round(r.height)], stack: [Math.round(s.width), Math.round(s.height)],
               back: b.querySelectorAll('.sp-back .sp-pic').length, domain: f ? f.textContent : '',
               from: from ? from.textContent : ''}}; }})()""")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_idle_and_volume_selected_draw_the_real_part(live, base_url, size):
    _open(live, base_url, size=size)
    got = _pictured(live, 8, "the build's pictures")
    # every step that ran has a picture: CAD in, Check and the delivered fix round by their stored views, the first
    # try's Surface / Volume / Quality and Opus's review of it by that round's own light views (render/stage_views);
    # Export ships the delivered mesh, so it is pictured by the fix round's view; each picture fills its slot
    assert sorted({g[0] for g in got}) == ["cad", "check", "export", "fix:b2", "quality", "review", "surface",
                                           "volume"], got
    srcs = live.evaluate(f"""['fix:b2', 'export'].map((n) => {PANE}.querySelector(`.wpl-pic[data-node="${{n}}"] img.sp-part`).src)""")
    assert srcs[0] == srcs[1], "export is not the delivered fix round's picture"
    # a finished build: a step without a picture shows no frame at all (a dashed slot means "still to come"), and every
    # slot is the picture's own box
    slots = _slots(live)
    assert not [x for x in slots if x[2] == "dashed"], slots
    assert all(x[6] == "none" and x[8] == "none" for x in slots if not x[7]), slots
    _one_box(slots)
    slot = live.evaluate(f"(() => {{ const r = {PANE}.querySelector('.wpl-pic[data-node=cad]').getBoundingClientRect();"
                         " return [Math.round(r.width), Math.round(r.height)]; })()")
    assert all([w, h] == slot for _n, _m, w, h in got), (got, slot)
    _shoot(live, f"idle_{size[0]}x{size[1]}.png")
    st = _select(live, "fix:b2")
    assert st["stack"] == st["box"] and st["back"] == 8, st          # the stack fills the stage area it is given
    _shoot(live, f"step_selected_fix_{size[0]}x{size[1]}.png")
    live.evaluate("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
    live.evaluate("new Promise((r) => setTimeout(r, 400))")
    st = _select(live, "volume")
    # build b1's volume mesh was remade by the fix round, and its own cut was kept: the stack shows that round's
    assert st["from"] == "", st
    _shoot(live, f"step_selected_volume_{size[0]}x{size[1]}.png")
    assert_clean(live, "the Pipeline's pictures")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_running_has_a_picture_of_each_finished_step(live, base_url, size):
    _open(live, base_url, graph=running_graph(), builds=[{"number": 14, "status": "building"}], size=size)
    live.wait_for(f"{PANE}.querySelector('.wpl-step.is-running')", what="the running step")
    got = _pictured(live, 3, "the finished steps' pictures")
    assert sorted({g[0] for g in got}) == ["cad", "check", "surface"], got
    # the step still running waits in a dashed slot; each finished one shows its picture (Areen, 21 Dec)
    slots = _slots(live)
    dashed = {x[0] for x in slots if x[2] == "dashed"}
    assert dashed == {"volume"}, slots
    assert not [x for x in slots if x[7] and x[2] == "dashed"], slots
    _one_box(slots)
    _shoot(live, f"running_{size[0]}x{size[1]}.png")
    assert_clean(live, "the Pipeline's pictures, running")


RED = """(img) => { const c = document.createElement('canvas'); c.width = img.naturalWidth; c.height = img.naturalHeight;
  const x = c.getContext('2d'); x.drawImage(img, 0, 0); const d = x.getImageData(0, 0, c.width, c.height).data; let r = 0, n = 0;
  for (let i = 0; i < d.length; i += 4) { if (d[i + 3] < 128) continue; n++; if (d[i] > 90 && d[i] > 2.2 * d[i + 1] && d[i] > 2.2 * d[i + 2]) r++; }
  return n ? r / n : 0; }"""


@pytest.mark.parametrize("ended", [True, False], ids=["the_run_ended_there", "opus_is_at_it"])
def test_a_stopped_build_shows_what_it_finished_and_where_it_stopped(live, base_url, ended):
    """The surface it had finished keeps its picture, the step it stopped in shows the place in red, and a step with no
    picture shows no frame: dashed while it may still come, nothing at all once the run has ended."""
    g = json.loads(json.dumps(CFD))
    g["nodes"] = [n for n in g["nodes"] if n["id"] in ("cad", "check", "repair", "surface", "far_field", "volume", "layers")]
    ids = {n["id"] for n in g["nodes"]}
    g["edges"] = [e for e in g["edges"] if e["from"] in ids and e["to"] in ids]
    by = {n["id"]: n for n in g["nodes"]}
    by["surface"]["views"] = [v for v in by["surface"]["views"] if v["kind"] == "round_surface"]
    by["volume"].update(status="failed" if ended else "waiting", views=[{"kind": "stopped_at", "url": STOP_URL}])
    by["layers"].update(status="waiting")
    for k in ("far_field", "layers"):
        by[k].pop("views", None)
    g.update(status="not_delivered" if ended else "building", live=not ended)
    if not ended:
        g.pop("ended_at", None)
        g.pop("seconds", None)
    _open(live, base_url, graph=g, builds=[{"number": 14, "status": g["status"]}], size=SIZES[0])
    got = _pictured(live, 5, "the stopped build's pictures")
    assert sorted({x[0] for x in got}) == ["cad", "check", "repair", "surface", "volume"], got
    red = {k: live.evaluate(f"({RED})({PANE}.querySelector('.wpl-pic[data-node={k}] img.sp-part'))") for k in ("surface", "volume")}
    assert red["surface"] == 0 and 0.002 < red["volume"] < 0.2, red
    slots = {x[0]: x for x in _slots(live)}
    for k in ("far_field", "layers"):
        assert slots[k][2] == ("box" if ended else "dashed") and slots[k][8] == "none", slots[k]
        assert slots[k][6] == ("none" if ended else "dashed"), slots[k]
    _one_box(list(slots.values()))
    _shoot(live, f"stopped_{'ended' if ended else 'running'}.png")
    st = _select(live, "volume")
    assert st["stack"] == st["box"], st
    _shoot(live, f"stopped_{'ended' if ended else 'running'}_open.png")
    assert_clean(live, "a stopped build's pictures")


def test_a_picture_kept_after_the_build_ended_still_comes(live, base_url):
    """The last build's pictures are kept while the delivery is written, sometimes after the build row reads finished:
    the page goes on looking for them for a while, without a click or a reload."""
    from datetime import UTC, datetime

    from test_ws_pipeline_v3 import GRAPH
    whole = json.loads(json.dumps(GRAPH))
    whole["ended_at"], whole["live"] = datetime.now(UTC).isoformat(), False
    bare = json.loads(json.dumps(whole))
    for n in bare["nodes"]:
        if n["kind"] == "volume":
            n.pop("views", None)
    _open(live, base_url, graph=bare)
    drawn = f"!!{PANE}.querySelector('.wpl-pic[data-node=\"volume\"] img.sp-part')"
    live.wait_for(f"{PICS}.length >= 4", timeout=60, what="the other pictures")
    assert not live.evaluate(drawn)
    _graphs(live, {"14": whole})
    live.wait_for(drawn, timeout=60, what="the volume's late picture")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_a_familys_mesh_is_pictured_whole(live, base_url, size):
    members = member_graphs()
    builds = [{"number": n, "status": s, "study_id": "st_41", "study_kind": "family", "slot": i, "slot_name": nm, "try": 1}
              for i, (n, s, nm) in enumerate([(14, "passed", "coarse"), (15, "building", "medium"), (16, "passed", "fine")])]
    _open(live, base_url, study=STUDY, builds=builds, size=size)
    _graphs(live, members)
    live.evaluate("window.__reg.openWindow('pipeline', {study: 'st_41'}); true")
    live.wait_for(f"{PANE}.querySelectorAll('.wpl-tree ul ul .wpl-mesh').length === 3",
                  what="the family in the tree")
    # Fine, the newest finished: every step that ran is pictured, in one box size, with no dashed slot
    got = _pictured(live, 6, "Fine's pictures")
    assert {"cad", "check", "volume"} <= {x[0] for x in got}, got
    slots = _slots(live)
    assert not [x for x in slots if x[2] == "dashed"], slots
    _one_box(slots)
    _shoot(live, f"family_{size[0]}x{size[1]}.png")
    assert_clean(live, "the Pipeline's pictures, family")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_flow_far_field_frames_the_part_with_its_box_beside(live, base_url, size):
    _open(live, base_url, graph=CFD, size=size)
    got = _pictured(live, 10, "the flow build's pictures")
    # every step has a picture: the far field, the cut volume and the layers by the build's light views; the delivered
    # mesh is the quality step's (the graph marks it delivered): Export shows it
    assert sorted({g[0] for g in got}) == ["cad", "check", "export", "far_field", "layers", "quality", "repair",
                                           "review", "surface", "volume"], got
    _one_box(_slots(live))
    assert live.evaluate(f"{PANE}.querySelectorAll('.wpl-pic .sp-domain, .wpl-pic img.sp-domain').length") == 0
    _shoot(live, f"cfd_idle_{size[0]}x{size[1]}.png")
    st = _select(live, "far_field")
    assert st["from"] == "", st                        # its own picture: the part in its box
    assert st["domain"] == "Far field \u00b7 2.2 \u00d7 1.1 \u00d7 1.1 m", st
    _shoot(live, f"step_selected_far_field_{size[0]}x{size[1]}.png")
    assert_clean(live, "the Pipeline's pictures, a flow build")
