# Responsibility: The light stage views in a real browser (js/workspace/pipeline/stage_views_light.js, reached through
#   stage_pictures.js's call site for kinds it does not know) on all sorts of geometry - a thin shell, a long tube, a
#   9-body assembly, a flow case in its far-field box, a hex-core part and a family of three: on a finished build every
#   step that ran has a picture (a skipped repair none, as the approved mockup), each one the real part framed by the
#   build's one camera, a volume of any cells cut open with the half facing the camera, a flow case's far field and
#   layers pictured; and the ?mock=1 Pipeline has no empty slot on a finished FEA, flow or family build.
# Boundaries: the shipped modules; payloads are engineer/stage_views' own output on the fixtures' volumes
#   (tests/ui/fixtures/stage_pictures.light_case), handed to the page through the module's fetch hook.
from __future__ import annotations

import base64
import importlib.util
import json
import os
from pathlib import Path

import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

_spec = importlib.util.spec_from_file_location("stage_pictures_fixtures_sv",
                                               Path(__file__).parent / "fixtures" / "stage_pictures.py")
F = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(F)

SHOTS = Path(os.environ.get("SHOTS_DIR", str(Path.home() / "ui" / "shots" / "v3-stage-views")))
LIGHT = set(F.LIGHT_KINDS)
CHOSEN = {"thin_shell": "review", "long_tube": "volume", "assembly_9": "volume", "cfd_case": "layers",
          "hex_core": "volume", "family": "volume"}
LIB = "/static/js/workspace/pipeline/stage_views_light.js"


def _open(page, base_url, width=1440, height=900):
    page._send("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1,
                                                       "mobile": False})
    page.open(f"{base_url}/static/stage_pictures.html", ready="window.__ready === true")


def _send_files(page, files):
    for url, v in files.items():
        body = json.dumps(base64.b64encode(v).decode()) if isinstance(v, bytes) else json.dumps(json.dumps(v))
        parse = "" if isinstance(v, bytes) else "JSON.parse"
        page.evaluate(f"window.__files[{json.dumps(url)}] = {parse}({body}); true", timeout=60)


def _show(page, base_url, name, chosen=None, width=1440, height=900, c=None):
    _open(page, base_url, width, height)
    c = c or F.light_case(name)
    _send_files(page, c["files"])
    members = json.dumps({str(k): g for k, g in c.get("members", {}).items()}) if c.get("members") else "null"
    got = page.evaluate(f"window.__show({json.dumps(c['graph'])}, {json.dumps(chosen)}, {members}, "
                        f"{json.dumps('Pipeline · ' + name.replace('_', ' '))})", timeout=240)
    return c, got


def _shot(page, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.settle(0.3)
    data = page._send("Page.captureScreenshot", {"format": "png"}, timeout=60)["data"]
    (SHOTS / f"{name}.png").write_bytes(base64.b64decode(data))


def _fills(rect, what, margin=0.015, least=0.4):
    assert rect, f"{what}: nothing drawn"
    x0, y0, x1, y1 = rect
    assert x0 >= margin and y0 >= margin and x1 <= 1 - margin and y1 <= 1 - margin, f"{what} touches the edge: {rect}"
    assert max(x1 - x0, y1 - y0) >= least, f"{what} is small in its picture: {rect}"


def _same_camera(cams, what):
    first = cams[0]
    for c in cams[1:]:
        for k in ("position", "focal", "up"):
            assert all(abs(a - b) < 1e-6 * max(1.0, abs(a)) for a, b in zip(c[k], first[k])), (what, k, c, first)


def _expected(g):
    """every step that ran (a skipped one has nothing to picture)"""
    return sorted(n["id"] for n in g["nodes"] if n.get("status") == "done")


@pytest.mark.parametrize("name", ["thin_shell", "long_tube", "assembly_9", "cfd_case", "hex_core"])
def test_every_step_of_a_finished_build_has_a_picture(page, base_url, name):
    c, got = _show(page, base_url, name, CHOSEN[name])
    _shot(page, f"{name}_1440")
    ent = got["entries"]
    assert sorted(ent) == _expected(c["graph"]), (sorted(ent), _expected(c["graph"]))
    # the steps the stored views never pictured are now pictured by their own light view
    light = {nid: e["view"] for nid, e in ent.items() if e["view"] in LIGHT}
    assert light.get("review") == "round_quality", light
    if name in ("cfd_case", "hex_core"):
        assert light.get("volume") == "volume_cut", light
    if name == "cfd_case":
        assert light.get("far_field") == "far_field_box" and light.get("layers") == "layer_cover", light
        assert ent["far_field"]["domain"], "the far field's box was not handed over"
    for nid, e in ent.items():
        if e["view"] != "export":
            _fills(e["rects"][0], f"{name}/{nid}", least=0.35 if e["view"] in ("section", "volume_cut") else 0.6)
    _same_camera([e["camera"] for e in ent.values() if e.get("camera")], name)
    assert got["stack"]["big"] and got["stack"]["big"]["shown"] == CHOSEN[name], got["stack"]
    assert_clean(page, f"the light stage views of {name}")


@pytest.mark.parametrize("name", ["cfd_case", "hex_core", "assembly_9"])
def test_the_cut_keeps_the_half_facing_the_camera(page, base_url, name):
    c, got = _show(page, base_url, name)
    url = next(v["url"] for n in c["graph"]["nodes"] for v in n.get("views", []) if v["kind"] == "volume_cut")
    p = c["files"][url]
    cam = got["entries"]["volume"]["camera"] if got["entries"]["volume"]["view"] == "volume_cut" else None
    keep = page.evaluate(f"""import("{LIB}").then((m) => {{ const p = {json.dumps(p)};
      const parts = p.surfaces.filter((s) => s.role === "part").map(m.decodeSurface);
      return m.keptSide(parts, p.cut.axis); }})""")
    ax, at = p["cut"]["axis"], p["cut"]["at"]
    if cam is None:                     # a tetrahedral build is pictured by its stored section; draw the cut alone
        layers = page.evaluate(f"""import("{LIB}").then((m) => m.lightView("volume_cut", {json.dumps(p)}, {{}}).layers
          .map((l) => [l.colour.length, l.part]))""")
        assert layers, "the cut drew nothing"
        return
    assert (cam["position"][ax] > at) == (keep == -1), (name, keep, cam, p["cut"])
    # whole cells on the plane: the cut surface is kept, and a flow cut's cells beyond the part do not frame it
    assert any(s["role"] == "cut" and s["n"] > 0 for s in p["surfaces"]), p["surfaces"]
    assert p["cut"]["flow"] == (name == "cfd_case")


def test_family_every_finished_member_step_has_a_picture(page, base_url):
    c, got = _show(page, base_url, "family", "volume")
    _shot(page, "family_1440")
    for nid, e in got["entries"].items():
        has = [m["has"] for m in e["members"]]
        done = [not c["members"][m["number"]].get("live")
                and any(n["id"] == nid and n.get("status") == "done" for n in c["members"][m["number"]]["nodes"])
                for m in e["members"]]
        # a finished member has every step it ran; the one still running only its CAD's (no mesh mid-run)
        assert has == done or nid in ("cad", "check"), (nid, has, done)
    for nid in ("surface", "volume", "quality", "review"):
        assert nid in got["entries"], got["entries"].keys()
    assert_clean(page, "a family's light stage views")


def test_layers_are_counted_and_coloured(page, base_url):
    c = F.light_case("cfd_case")
    url = next(v["url"] for n in c["graph"]["nodes"] for v in n.get("views", []) if v["kind"] == "layer_cover")
    p = c["files"][url]
    assert p["measure"]["asked"] == 5 and 50 < p["cover_pct"] <= 100, (p["measure"], p.get("cover_pct"))
    _open(page, base_url)
    got = page.evaluate(f"""import("{LIB}").then((m) => {{ const r = m.lightView("layer_cover", {json.dumps(p)}, {{}});
      const rgb = r.layers[0].rgb; const seen = new Set();
      for (let i = 0; i < rgb.length; i += 3) seen.add(rgb[i] + "," + rgb[i + 1] + "," + rgb[i + 2]);
      return {{n: rgb.length / 3, colours: seen.size}}; }})""")
    assert got["n"] == p["surfaces"][0]["n"] and got["colours"] >= 2, got


@pytest.mark.parametrize("name", ["thin_shell", "assembly_9", "cfd_case", "hex_core", "long_tube", "family"])
def test_screens_at_1920(page, base_url, name):
    _show(page, base_url, name, CHOSEN[name], width=1920, height=1080)
    _shot(page, f"{name}_1920")


@pytest.mark.parametrize("chosen", ["far_field", "volume", "surface", "quality"])
def test_flow_steps_selected(page, base_url, chosen):
    _show(page, base_url, "cfd_case", chosen)
    _shot(page, f"cfd_case_{chosen}_1440")


# ------------------------------------------------------------------------------------------------ the ?mock=1 page
def _mock_slots(live):
    from test_ws_pipeline_pictures import _slots
    return _slots(live)


@pytest.mark.parametrize("which", ["fea", "cfd", "family"])
def test_mock_pipeline_has_no_empty_slot_on_a_finished_build(live, base_url, which):
    """Every step that ran on a finished build has its picture on the real Pipeline tab: a skipped step alone has none
    (and no frame); a family's finished members likewise, its running member's mesh steps waiting."""
    from test_ws_pipeline_frame import PANE
    from test_ws_pipeline_frame import _open as open_pipeline
    from test_ws_pipeline_pictures import CFD, _graphs
    from test_ws_pipeline_v3 import STUDY, member_graphs
    if which == "family":
        builds = [{"number": n, "status": st, "study_id": "st_41", "study_kind": "family", "slot": i, "slot_name": nm,
                   "try": 1} for i, (n, st, nm) in enumerate([(14, "passed", "coarse"), (15, "building", "medium"),
                                                               (16, "passed", "fine")])]
        open_pipeline(live, base_url, study=STUDY, builds=builds, size=(1440, 900))
        _graphs(live, member_graphs())
        live.evaluate("window.__reg.openWindow('pipeline', {study: 'st_41'}); true")
    else:
        open_pipeline(live, base_url, **({"graph": CFD} if which == "cfd" else {}), size=(1440, 900))
    live.wait_for(f"[...{PANE}.querySelectorAll('.wpl-pic img.sp-part')].length >= 6 && [...{PANE}"
                  ".querySelectorAll('.wpl-pic img.sp-part')].every((i) => i.complete && i.naturalWidth > 0)",
                  timeout=90, what="the pictures")
    live.evaluate("new Promise((r) => setTimeout(r, 1500))")
    slots = _mock_slots(live)
    steps = live.evaluate(f"""[...{PANE}.querySelectorAll('.wpl-step')].map((s) => [s.dataset.node,
      s.classList.contains('is-skipped') || /skipped/i.test(s.textContent.split('\\n')[0] || '')])""")
    skipped = {n for n, sk in steps if sk}
    empty = [x for x in slots if not x[7] and x[0] not in skipped and x[2] != "dashed"]
    assert not empty, (empty, skipped)
    if which != "family":
        assert not [x for x in slots if x[2] == "dashed"], slots
    import _shots
    _shots.SHOTS = SHOTS
    _shots.screenshot(live, f"mock_{which}_1440x900.png")
