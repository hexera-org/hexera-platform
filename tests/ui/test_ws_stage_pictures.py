# Responsibility: The pipeline's stage pictures in a real browser (js/workspace/pipeline/stage_pictures.js) on all
#   sorts of geometry - a thin shell, a long tube, a 9-body assembly, a flow case in its far-field box, a hex-core part
#  : every stage's part fills its picture within margins, one camera for every stage of a build,
#   the flow part is framed (not the box), a running build has no mesh picture.
# Boundaries: the module and its viewer readers as shipped; the payloads are tests/ui/fixtures/stage_pictures.py's, in
#   the formats the real endpoints serve, handed to the page through the module's fetch hook.
from __future__ import annotations

import base64
import importlib.util
import json
import os
from pathlib import Path

import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

_spec = importlib.util.spec_from_file_location("stage_pictures_fixtures",
                                               Path(__file__).parent / "fixtures" / "stage_pictures.py")
F = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(F)

SHOTS = Path(os.environ.get("SHOTS_DIR", str(Path.home() / "ui" / "shots" / "v3-stage-pictures")))
MESH = {"surface_mesh", "section", "quality_colours"}
#: the stack's chosen step per case: the stage that shows each part best
CHOSEN = {"thin_shell": "volume", "long_tube": "quality", "assembly_9": "volume", "cfd_case": "far_field",
          "hex_core": "surface", "running": "check"}


def _open(page, base_url, width=1440, height=900):
    page._send("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1,
                                                       "mobile": False})
    page.open(f"{base_url}/static/stage_pictures.html", ready="window.__ready === true")


def _send_files(page, files):
    for url, v in files.items():
        body = json.dumps(base64.b64encode(v).decode()) if isinstance(v, bytes) else json.dumps(json.dumps(v))
        parse = "" if isinstance(v, bytes) else "JSON.parse"
        page.evaluate(f"window.__files[{json.dumps(url)}] = {parse}({body}); true", timeout=60)


def _show(page, base_url, name, chosen=None, width=1440, height=900):
    _open(page, base_url, width, height)
    c = F.case(name)
    _send_files(page, c["files"])
    title = f"Pipeline · {name.replace('_', ' ')}"
    got = page.evaluate(f"window.__show({json.dumps(c['graph'])}, {json.dumps(chosen)}, "
                        f"{json.dumps(title)})", timeout=180)
    return c, got


def _shot(page, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.settle(0.2)
    data = page._send("Page.captureScreenshot", {"format": "png"}, timeout=60)["data"]
    (SHOTS / f"{name}.png").write_bytes(base64.b64decode(data))


def _fills(rect, what, margin=0.015, least=0.72):
    """The part is inside the picture with a margin, and fills it along at least one of its two sides."""
    assert rect, f"{what}: nothing drawn"
    x0, y0, x1, y1 = rect
    assert x0 >= margin and y0 >= margin and x1 <= 1 - margin and y1 <= 1 - margin, f"{what} touches the edge: {rect}"
    assert max(x1 - x0, y1 - y0) >= least, f"{what} is small in its picture: {rect}"


def _direction(cam):
    d = [p - f for p, f in zip(cam["position"], cam["focal"])]
    n = sum(x * x for x in d) ** 0.5
    return [x / n for x in d]


def _cut_faces_camera(cut, cam, what):
    """The half kept is the one whose cut face looks at the camera."""
    ax, at = cut["axis"], cut["at"]
    assert (cam["position"][ax] > at) == (cut["kept"] == "below"), (what, cut, cam)


def _same_camera(cams, what):
    first = cams[0]
    for c in cams[1:]:
        for k in ("position", "focal", "up"):
            assert all(abs(a - b) < 1e-6 * max(1.0, abs(a)) for a, b in zip(c[k], first[k])), (what, k, c, first)
        assert c["angle"] == first["angle"] and abs(c["aspect"] - first["aspect"]) < 1e-9


@pytest.mark.parametrize("name", ["thin_shell", "long_tube", "assembly_9", "hex_core"])
def test_every_stage_fills_its_picture_with_one_camera(page, base_url, name):
    c, got = _show(page, base_url, name, CHOSEN[name])
    _shot(page, f"{name}_1440")
    with_view = [n["id"] for n in c["graph"]["nodes"] if n.get("views")]
    assert sorted(got["entries"]) == sorted(with_view), (got["entries"].keys(), with_view)
    for nid, e in got["entries"].items():
        # the volume picture is the part cut open across its length: half of it, framed by the build's one camera
        _fills(e["rects"][0], f"{name}/{nid}", least=0.4 if e["view"] == "section" else 0.72)
    _same_camera([e["camera"] for e in got["entries"].values()], name)
    # the chosen stage forward and large, every stage of the build behind it, seen from the same direction
    assert got["stack"]["big"] and got["stack"]["back"] == list(got["entries"]), got["stack"]
    one = _direction(next(iter(got["entries"].values()))["camera"])
    big = _direction(got["stack"]["big"]["camera"])
    assert all(abs(a - b) < 1e-6 for a, b in zip(one, big)), (one, big)
    if "volume" in got["entries"]:
        e = got["entries"]["volume"]
        _cut_faces_camera(e["cut"], e["camera"], name)
    assert_clean(page, f"the stage pictures of {name}")


def test_nodes_without_a_view_have_no_picture(page, base_url):
    c, got = _show(page, base_url, "thin_shell")
    bare = {n["id"] for n in c["graph"]["nodes"] if not n.get("views")}
    assert bare == {"review", "export"} and not bare & set(got["entries"]), got["entries"].keys()
    assert got["entries"]["repair"]["view"] == "repair_surfaces" and got["entries"]["check"]["view"] == "findings"
    assert got["entries"]["volume"]["view"] == "section" and got["entries"]["quality"]["view"] == "quality_colours"


def test_a_view_kind_it_does_not_know_goes_to_the_light_views_or_shows_nothing(page, base_url):
    """an unknown view kind is handed to stage_views_light.js (another helper's module); with no such module, or a kind
    it does not draw, the step has no picture and every other picture is drawn as before"""
    _open(page, base_url)
    c = F.case("thin_shell")
    _send_files(page, c["files"])
    g = json.loads(json.dumps(c["graph"]))
    for n in g["nodes"]:
        if n["id"] == "review":
            n["views"] = [{"kind": "zz_light_test_kind", "url": "/fixture/zz_light_test_kind.json"}]
    page.evaluate("window.__files['/fixture/zz_light_test_kind.json'] = {patches: []}; true")
    got = page.evaluate(f"window.__show({json.dumps(g)}, null, null, 'light views')", timeout=180)
    ent = got["entries"]
    assert "review" not in ent, ent.keys()
    assert {"cad", "check", "repair", "surface", "volume", "quality"} <= set(ent), ent.keys()
    # until the light views module lands its import 404s: that, and nothing else, may fail
    page.settle()
    assert not page.page_errors, page.page_errors
    assert not [e for e in page.console_errors if "stage_views_light.js" not in e], page.console_errors
    assert not [r for r in page.failed_requests if "stage_views_light.js" not in r], page.failed_requests


def test_flow_part_is_framed_not_its_far_field_box(page, base_url):
    c, got = _show(page, base_url, "cfd_case", "far_field")
    _shot(page, "cfd_case_1440")
    wing = got["entries"]["quality"]
    assert wing["domain"], "the far-field box was not read"
    b, d = wing["bounds"], wing["domain"]
    # the box is many times the part, and the part still fills its picture
    assert (d[1] - d[0]) > 10 * (b[1] - b[0]), (b, d)
    for nid in ("surface", "quality"):
        _fills(got["entries"][nid]["rects"][0], f"cfd/{nid}")
    _same_camera([e["camera"] for e in got["entries"].values()], "cfd")
    # a thumbnail is the part alone; the far field is drawn once, whole and labelled, in the large stack
    assert page.evaluate("document.querySelectorAll('#rows img.sp-domain, #rows .sp-domain').length") == 0
    stack = page.evaluate("""(() => { const f = document.querySelector('#stack .sp-domain');
      const from = document.querySelector('#stack .sp-from');
      return {box: !!(f && f.querySelector('img')), cap: f ? f.querySelector('figcaption').textContent : '',
              from: from ? from.textContent : ''}; })()""")
    assert stack["box"] and stack["cap"].startswith("Far field \u00b7 2.4 \u00d7 1.4 \u00d7 0.9 m"), stack
    # the far field keeps no picture of its own: the part as the surface mesh left it, said so
    assert got["stack"]["big"]["shown"] == "surface" and stack["from"] == "The part as after Surface mesh", stack
    assert_clean(page, "the flow case's stage pictures")


def test_running_build_shows_no_mesh(page, base_url):
    c, got = _show(page, base_url, "running", CHOSEN["running"])
    _shot(page, "running_1440")
    assert {e["view"] for e in got["entries"].values()} <= {"cad_skin", "findings", "repair_surfaces"}, got["entries"]
    assert not MESH & {e["view"] for e in got["entries"].values()}
    # the graph named a surface mesh on its done surface step: the page never even asked for it
    asked = page.evaluate("window.__asked")
    assert not any(u.endswith("surface.json") for u in asked), asked
    assert "surface" not in got["entries"] and "volume" not in got["entries"]


def test_one_renderer_for_every_picture(page, base_url):
    _show(page, base_url, "assembly_9", "volume")
    n = page.evaluate("document.querySelectorAll('canvas').length")
    assert n == 1, f"{n} canvases: the pictures must share one offscreen renderer"


@pytest.mark.parametrize("name", ["thin_shell", "assembly_9", "cfd_case"])
def test_screens_at_1920(page, base_url, name):
    _show(page, base_url, name, CHOSEN[name], width=1920, height=1080)
    _shot(page, f"{name}_1920")


def test_a_fine_mesh_is_one_picture_that_fills_its_room_and_shows_its_lines(page, base_url):
    """Areen, 21 Dec: "remove the closeups. Just fill in the frame"; and a fine surface mesh must not look like the bare CAD."""
    _c, got = _show(page, base_url, "fine", "surface")
    _shot(page, "fine_1440")
    assert page.evaluate("document.querySelectorAll('.sp-near, .sp-close, .sp-spot').length") == 0
    differ = """(async () => { const px = async (id) => { const im = document.querySelector(`#rows [data-node=${id}] img`); await im.decode();
        const k = document.createElement('canvas'); k.width = im.naturalWidth; k.height = im.naturalHeight;
        const g = k.getContext('2d'); g.drawImage(im, 0, 0); return g.getImageData(0, 0, k.width, k.height).data; };
      const a = await px('cad'), b = await px('surface'); let n = 0, m = 0;
      for (let i = 0; i < a.length; i += 4) if (a[i + 3] > 200 && b[i + 3] > 200) { m++; if (Math.abs(a[i] - b[i]) > 6) n++; }
      return n / m; })()"""
    assert page.evaluate(differ) > 0.2
    room = """(() => { const s = document.querySelector('.sp-stack').getBoundingClientRect(),
        b = document.querySelector('.sp-big').getBoundingClientRect(); return [b.left - s.left, s.right - b.right]; })()"""
    for case, node in (("fine", "surface"), ("hex_core", "surface"), ("long_tube", "volume")):
        _c, got = _show(page, base_url, case, node)
        assert all(abs(v) <= 1 for v in page.evaluate(room)), case
    # a cut half stands in the middle of its picture
    x0, y0, x1, y1 = got["stack"]["big"]["rects"][0]
    assert abs((x0 + x1) / 2 - 0.5) < 0.06 and abs((y0 + y1) / 2 - 0.5) < 0.06, got["stack"]["big"]["rects"]
    assert_clean(page, "a fine mesh")
