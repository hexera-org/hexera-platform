"""HOW THE FLOW MEETS THE PART, AS THE CARD HAS IT (Areen, 23 Dec: an F1 wing drawn with y up; "the fluid flow arrow doesn't change
direction", "the far field boxes don't align with that"): the page's box is the box the mesh is laid in, and the arrow, the box
and which way is up follow the card at once - changed by hand, by Opus, before a run and beside a finished mesh."""
from __future__ import annotations

import itertools
import json

import pytest

pytest.importorskip("OCP.STEPControl")

from _shots import screenshot  # noqa: E402
from conftest import assert_clean  # noqa: E402
from test_ws_chat_live_card import _card, _pick, _push, _server, _type, chat  # noqa: E402, F401
from tests import flow_bodies as FB  # noqa: E402

from meshpipeline.application import card_form as CF  # noqa: E402
from meshpipeline.application import card_part as CARD  # noqa: E402

pytestmark = pytest.mark.ui
SID = "mock-wing"
AXES = ("+x", "-x", "+y", "-y", "+z", "-z")
FAR = {"mm": {"upstream": 700, "downstream": 1900, "sides": 510, "top": 640},
       "lengths": {"upstream": 5, "downstream": 15, "sides": 4, "top": 6}}


def _seen(why="the slots open towards the wind", sure=True):
    return {"from": "pictures", "why": why, "sure": sure}


#: a body that only touches the ground along lines when -y is up: its floor lies this share of its height up in it
SHARE = {"-y": 0.03, "+x": 0.0}


def lies(flow, up, on, *, sure=True, unit="lengths", **far):
    """The plan's commands of how the flow meets the part, as Opus sets them (engineer/flow_setup)."""
    got = [{"id": "C1", "op": "flow", "direction": flow, "sources": {"direction": _seen(sure=sure)}},
           {"id": "C2", "op": "ground", "up": up, "on": on, "sources": {"up": _seen("the flat plates stand upright"),
                                                                         "on": _seen("nothing it could stand on")}}]
    return [*got, {"id": "C3", "op": "domain", "unit": unit, **FAR[unit], **far}]


def form_of(size_mm, controls):
    form = CF.plan_form({"engine": "bodyfit", "controls": controls, "card_plan": "Hexahedra round the body."}, purpose="cfd",
                        flow="external")
    part = {"stage": {"flow": "external", "size_mm": size_mm, "input_kind": "solid-body", "openings": [],
                      "floor_share": SHARE}, "unit": "mm"}
    return CF.page_form(CF.with_live(form, CARD.live_rows(None, form, part)))


def card_of(size_mm, controls, rev=3):
    return _card("plan", "Single mesh", rev, rows=[["Plan", "Hexahedra"]], form={**form_of(size_mm, controls), "revision": rev},
                 repair={"choice": "direct", "suggested": False, "why": "", "locked": False})


def mesh_box(bounds, controls):
    """The box a mesh of these commands is laid in: the routes' own (engineer/routes/foam_cfd.far_box), its floor under the body."""
    from meshpipeline.engineer.routes.foam_cfd import far_box
    from meshpipeline.engines.ground_plane import floor_of
    lo, hi = list(bounds[0::2]), list(bounds[1::2])
    g = next(c for c in controls if c["op"] == "ground")
    a, b = far_box({"bbox_min": lo, "bbox_max": hi}, controls, {}, [], up=g["up"])
    if g["on"]:
        k, side = floor_of(g["up"])
        into = SHARE.get(g["up"], 0.0) * (hi[k] - lo[k])
        (a if side == "min" else b)[k] = lo[k] + into if side == "min" else hi[k] - into
    return a, b


@pytest.fixture(scope="module")
def wing(tmp_path_factory):
    """The made-up front wing in its file, y up and the flow along +z: (its triangles in metres, its bounds, its size in mm)."""
    import numpy as np
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.StlAPI import StlAPI_Writer

    from meshpipeline.cad.stl_io import read_stl_triangles
    shape, at = FB.body("wing", "+z", "+y"), tmp_path_factory.mktemp("wing") / "wing.stl"
    BRepMesh_IncrementalMesh(shape, 0.2)
    StlAPI_Writer().Write(shape, str(at))
    tris = np.asarray(read_stl_triangles(at), float).reshape(-1, 3, 3) * 1e-3
    flat = tris.reshape(-1, 3)
    bounds = [float(v) for k in range(3) for v in (flat[:, k].min(), flat[:, k].max())]
    return tris, bounds, [round(1e3 * (bounds[2 * k + 1] - bounds[2 * k]), 3) for k in range(3)]


def test_the_page_s_box_is_the_box_the_mesh_is_laid_in(live, wing):
    cases, want = [], []
    for size in ([213.0, 39.0, 129.0], [420.0, 180.0, 135.0], [600.0, 90.0, 60.0]):
        lo = [-0.1, 0.02, 0.3]
        bounds = [v for k in range(3) for v in (lo[k], lo[k] + size[k] / 1000)]
        for flow, up, on, unit in itertools.product(AXES, AXES, (True, False), FAR):
            if flow[1] == up[1]:
                continue
            controls = lies(flow, up, on, unit=unit)
            cases.append([bounds, {"form": form_of(size, controls)}])
            want.append(mesh_box(bounds, controls))
    got = live.evaluate("""(async () => {
      const f = await import('/static/js/core/far_field.js'), c = await import('/static/js/core/card_flow.js'),
            n = (await import('/static/js/workspace/chat/live_card.js')).numOf;
      return CASES.map(([b, card]) => f.farFieldBox(b, c.flowOfCard(card, null, n))).map((r) => r && [r.lo, r.hi, r.floor]); })()""".replace("CASES", json.dumps(cases)))
    assert len(cases) == 3 * 24 * 2 * 2
    for case, page, mesh in zip(cases, got, want, strict=True):
        assert page, case[1]
        assert max(abs(a - b) for p, m in zip(page[:2], mesh, strict=True) for a, b in zip(p, m, strict=True)) < 2e-6, (page, mesh)


def _open(page, wing, prop):
    from meshpipeline.render.viewer_pack import stl_response
    skin = stl_response({"skin": wing[0].tolist()}, {}, "m")
    skin.update(is_mesh=False, cell_count=0)
    check = {"status": "ready", "named": True, "skin": True, "pictures": [], "go": True, "opus": True, "route": "cfd", "proposal": prop}
    page.evaluate("""(async () => {
      const SKIN = __K__, CHECK = __C__, real = window.fetch;
      window.fetch = (u, o) => String(u && u.url || u).includes('/geometry/__S__/check/skin')
        ? Promise.resolve(new Response(JSON.stringify(SKIN), {status: 200, headers: {'Content-Type': 'application/json'}})) : real(u, o);
      const { openGeometryStage } = await import('/static/js/viewer/geometry_stage.js');
      window.__stage = await openGeometryStage('__S__', CHECK, async () => ({message: 'ok'}), {amendMs: 0, amend: async () => ({ok: true})});
    })()""".replace("__K__", json.dumps(skin)).replace("__C__", json.dumps(check)).replace("__S__", SID), timeout=60)
    page.wait_for(f"window._vdbg && window._vdbg['gstage:{SID}']", timeout=90, what="the part's view")


def _drawn(page, wing):
    """What the view shows now: (the arrow's direction or "", the box or None, the view's own up)."""
    page.settle(0.5)
    ext, far, up = page.evaluate(f"""(() => {{ const h = window._vdbg['gstage:{SID}'];
      return [h.external(), h.farField(), h.cam().getViewUp()]; }})()""")
    way = ""
    if ext["arrow"]:
        d = [ext["arrowPts"][3 + i] - ext["arrowPts"][i] for i in range(3)]
        k = max(range(3), key=lambda i: abs(d[i]))
        way = ("+" if d[k] > 0 else "-") + "xyz"[k]
    k = max(range(3), key=lambda i: abs(up[i]))
    return way, far, ("+" if up[k] > 0 else "-") + "xyz"[k]


def _choose(page, row, value):
    """A row's own menu, by the words the user sees (a minus is the long one)."""
    _pick(page, f'#live-card [data-pick="{row}"]', value.replace("-", "\u2212"))


def _is(page, wing, controls):
    """The arrow, the box and up are the ones of these commands."""
    way, far, up = _drawn(page, wing)
    g = controls[1]
    assert (way, up) == (controls[0]["direction"], g["up"]), (way, up, controls)
    lo, hi = mesh_box(wing[1], controls)
    assert far is not None and max(abs(a - b) for a, b in zip(far, [v for p in zip(lo, hi, strict=True) for v in p], strict=True)) < 2e-5, (far, lo, hi)


#: the part's record as the check has it for a part Opus owns: no direction, no up and no ground of code's
def _record(size):
    return {"part": "", "input_kind": "solid-body", "flow": "external", "openings": [], "size_mm": size, "seed_point_mm": None,
            "notes": [], "grounded": None, "flow_axis": "", "up_axis": ""}


def test_the_arrow_the_box_and_up_follow_the_card_by_hand_and_as_opus_sets_them(chat, wing):  # noqa: F811
    _tris, _bounds, size = wing
    _server(chat, "(kind) => [500, {}]", card_of(size, []))
    _open(chat, wing, _record(size))
    way, far, _up = _drawn(chat, wing)
    assert way == "" and far is None                                     # (nothing is set: nothing is drawn for it)
    # as Opus sets it
    _push(chat, card_of(size, lies("+z", "+y", False), rev=4))
    _is(chat, wing, lies("+z", "+y", False))
    screenshot(chat, "flow_as_set_by_opus.png")
    # by hand, one row after the other, each at once and not saved yet
    _choose(chat, "flow.direction", "-z")
    _is(chat, wing, lies("-z", "+y", False))
    _choose(chat, "part.up", "-y")
    _is(chat, wing, lies("-z", "-y", False))
    chat.evaluate("""(() => { const s = document.querySelector('#live-card [data-pick="ground"]'); s.value = '0';
      s.dispatchEvent(new Event('change', {bubbles: true})); })()""")
    _is(chat, wing, lies("-z", "-y", True))
    # (and the card says why its floor is not at the part's lowest point, for that way up alone)
    floor = "(() => { const e = document.querySelector('#live-card [data-floor]'); return e.hidden ? '' : e.textContent; })()"
    assert f"The floor lies {float(f'{0.03 * size[1]:.4g}'):g} mm up into the part" in chat.evaluate(floor)
    _choose(chat, "part.up", "+y")
    assert chat.evaluate(floor) == ""
    _is(chat, wing, lies("-z", "+y", True))
    _choose(chat, "part.up", "-y")
    # (the reference length nobody typed is the part's own along the way the flow runs, before a Save too)
    ref = "document.querySelector('#live-card [data-edit=\"part.reference\"]').value"
    _choose(chat, "flow.direction", "+x")
    assert float(chat.evaluate(ref)) == pytest.approx(size[0], abs=0.01)
    _is(chat, wing, lies("+x", "-y", True))
    _choose(chat, "flow.direction", "-z")
    assert float(chat.evaluate(ref)) == pytest.approx(size[2], abs=0.01)
    _type(chat, "domain.upstream", "3")
    far = _drawn(chat, wing)[1]
    assert abs((far[5] - wing[1][5]) - 3 * (wing[1][5] - wing[1][4])) < 2e-5, far        # (ahead of a flow along -z is +z)
    # (a reference length typed is what a body length is, in the box and beside each distance)
    _type(chat, "part.reference", "200")
    far = _drawn(chat, wing)[1]
    assert abs((far[5] - wing[1][5]) - 0.6) < 2e-5, far
    assert "= 600 mm" in chat.evaluate("document.querySelector('#live-card [data-mm=\"domain.upstream\"]').textContent")
    screenshot(chat, "flow_as_set_by_hand.png")
    # the user asks in the chat and Opus changes it: the next revision of the card
    _push(chat, None)
    _push(chat, card_of(size, lies("+x", "+z", True, unit="mm", top=400), rev=9))
    _is(chat, wing, lies("+x", "+z", True, unit="mm", top=400))
    # one side missing takes the box away, never the direction with it
    _type(chat, "domain.sides", "")
    way, far, _up = _drawn(chat, wing)
    assert way == "+x" and far is None
    assert_clean(chat, "the flow on the part")


def _finished(page):
    """What is drawn round the finished mesh in the viewer: {arrow, far, bounds}, in the mesh's own unit (the sample's: mm)."""
    page.settle(0.6)
    return page.evaluate("Object.values(window._vdbg).find((h) => h && h.flow).flow()")


def _size(got):
    return [got["bounds"][2 * k + 1] - got["bounds"][2 * k] for k in range(3)]


def test_opus_s_reason_stands_under_a_row_and_goes_when_the_user_changes_it(chat):  # noqa: F811
    size = _size(_finished(chat))
    _server(chat, "(kind) => [500, {}]", card_of(size, lies("+z", "+y", False, sure=False)))
    said = "[...document.querySelectorAll('#live-card .lc-because')].filter((e) => e.checkVisibility()).map((e) => e.textContent.trim())"
    chat.wait_for(said + ".length > 0", timeout=10, what="Opus's reasons on the card")
    assert chat.evaluate(said) == ["The flat plates stand upright", "Please check. The slots open towards the wind",
                                   "Nothing it could stand on"]
    screenshot(chat, "flow_reasons_on_the_card.png")
    _choose(chat, "flow.direction", "-z")
    chat.settle(0.2)
    assert not any("slots" in w for w in chat.evaluate(said))
    assert_clean(chat, "the reasons on the card")


def test_beside_a_finished_mesh_the_arrow_and_the_box_follow_the_card_too(chat, wing):  # noqa: F811
    _server(chat, "(kind) => [500, {}]", card_of([100.0, 40.0, 60.0], lies("+z", "+y", False)))
    chat.evaluate("[...document.querySelectorAll('#cc .wsx-btn')].find((b) => /Viewer/.test(b.textContent)).click()")
    chat.wait_for("Object.values(window._vdbg || {}).some((h) => h && h.flow)", timeout=60, what="the finished mesh in the viewer")

    def camera():
        up, view = chat.evaluate("(() => { const h = Object.values(window._vdbg).find((h) => h && h.flow); return [h.up(), h.view()]; })()")
        return {"up": up, **view}
    # (it stands the way up the card says, as the part did, whichever of the two was there first)
    _finished(chat)
    first = camera()
    assert max(range(3), key=lambda i: abs(first["up"][i])) == 1 and first["up"][1] > 0, first
    # (the sample's mesh is in millimetres: the box is laid in the mesh's own unit, round a card that is this part's)
    got = _finished(chat)
    b, size, lie = got["bounds"], _size(got), lies("+z", "+y", False)
    _push(chat, card_of(size, lie, rev=4))
    got = _finished(chat)
    assert got["arrow"]["dir"] == [0, 0, 1], got

    def same_as_the_mesh(far, lie):
        lo, hi = mesh_box([v / 1e3 for v in b], lie)
        assert max(abs(far[2 * k + i] - 1e3 * (lo, hi)[i][k]) for k in range(3) for i in range(2)) < 1e-3 * max(size), (far, lo, hi)
    same_as_the_mesh(got["far"], lie)
    _choose(chat, "flow.direction", "-x")
    got = _finished(chat)
    assert got["arrow"]["dir"] == [-1, 0, 0], got
    same_as_the_mesh(got["far"], lies("-x", "+y", False))
    screenshot(chat, "flow_beside_a_finished_mesh.png")
    # (a view the user moved is never turned by the card: they may be looking at a place)
    spot = chat.evaluate("""(() => { const c = [...document.querySelectorAll('canvas')].filter((e) => e.checkVisibility())
      .sort((a, b) => b.clientWidth * b.clientHeight - a.clientWidth * a.clientHeight)[0].getBoundingClientRect();
      return [c.left + 0.5 * c.width, c.top + 0.4 * c.height]; })()""")
    for kind, dx in (("mouseMoved", 0), ("mousePressed", 0), *(("mouseMoved", 10 * i) for i in range(1, 7)), ("mouseReleased", 60)):
        chat._send("Input.dispatchMouseEvent", {"type": kind, "x": spot[0] + dx, "y": spot[1] + dx / 3,
                                                **({"button": "left", "buttons": 1, "clickCount": 1} if dx or kind != "mouseMoved" else {})})
    _finished(chat)
    moved = camera()
    assert moved != first
    _choose(chat, "part.up", "+z")
    _finished(chat)
    assert camera() == moved
    # a plan with no flow round the part takes both away
    form = CF.page_form(CF.plan_form({"engine": "gmsh", "controls": [], "card_plan": "Tetrahedra."}, purpose="fea"))
    _push(chat, _card("plan", "Single mesh", 9, rows=[["Plan", "Tetrahedra"]], form={**form, "revision": 9}))
    assert _finished(chat)["arrow"] is None
    assert_clean(chat, "the flow beside a finished mesh")
