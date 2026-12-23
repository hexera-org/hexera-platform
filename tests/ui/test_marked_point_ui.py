# Responsibility: Verify in a real browser that a click on the finished mesh carries its place: the point under the mouse
# and how wide the view was there go with the picked face into the message's body; a click on a cut element inside the
# mesh, on no face, or on a part with no face map is a chip by its point; and no click moves the view.
# Boundaries: the shipped viewer on a small gmsh block (test_section_inside.py's); the network is stood in for.
from __future__ import annotations

import json

import pytest
from conftest import assert_clean
from test_section_inside import JOB, T, _at, _block, _open, _section_on

pytestmark = pytest.mark.ui

#: the server's answer for the block's top: its two triangles, metres
FACE = """(() => { const b64 = (a) => btoa(String.fromCharCode(...new Uint8Array(a.buffer)));
  return {id: 'Face_6', label: 'Face 6 · flat 40 × 20 mm', highlight: {
    points_b64: b64(new Float32Array([0,0,.012, .04,0,.012, .04,.02,.012, 0,.02,.012])), tris_b64: b64(new Uint32Array([0,1,2, 0,2,3]))}}; })()"""


def _stub(live) -> None:
    live.evaluate("""(async () => { const real = window.fetch; window.__asked = []; window.__body = null; window.__answer = __FACE__;
      window.fetch = (u, o) => { const s = String(u);
        const json = (b, status = 200) => Promise.resolve(new Response(JSON.stringify(b), {status, headers: {'Content-Type': 'application/json'}}));
        if (s.includes('/faces/at')) { window.__asked.push(JSON.parse(o.body)); return window.__answer ? json(window.__answer) : json({detail: 'no map'}, 404); }
        if (s.includes('/chat/message')) { window.__body = JSON.parse(o.body); return json({reply: ''}); }
        return real(u, o); };
      window.__chips = await import('/static/js/shell/chips.js'); window.__api = await import('/static/js/api/endpoints.js'); })()"""
                  .replace("__FACE__", FACE))


def _click(live, at: list[float], chips: int) -> dict:
    """A click where this point of the block (mm) is on the page; the newest chip's value."""
    live.evaluate(f"""(() => {{ const p = {T}.screenOf({json.dumps(at)}), el = document.elementFromPoint(p[0], p[1]);
      for (const t of ['pointerdown', 'pointerup']) el.dispatchEvent(new PointerEvent(t, {{bubbles: true, cancelable: true,
        clientX: p[0], clientY: p[1], button: 0, pointerId: 1, isPrimary: true}})); }})()""")
    live.wait_for(f"window.__chips.items('chat').length === {chips}", timeout=10, what=f"chip {chips}")
    return live.evaluate("window.__chips.payload('chat').faces.slice(-1)[0]")


def test_a_click_carries_its_point_and_the_width_of_the_view(live, tmp_path):
    payload, section = _block(tmp_path)
    _open(live, payload, section)
    _stub(live)
    live.evaluate(f"(() => {{ document.getElementById('v-{JOB}-vt-view').click(); document.querySelector('#viewer-{JOB} .vo-item[data-view=top]').click(); {T}.close(); }})()")
    live.settle(0.5)
    before = live.evaluate(f"{T}.camera()")
    got = _click(live, [31.0, 7.0, 12.0], 1)
    assert got["id"] == "Face_6" and got["point_m"] == pytest.approx([0.031, 0.007, 0.012], abs=2e-4), got
    # the whole 40 mm block is in view, and not much more
    assert 0.04 < got["view_m"] < 0.4, got
    # A PLACE ON NO FACE: by its point and the mesh's patch under it
    live.evaluate("window.__answer = {id: null}")
    place = _click(live, [9.0, 13.0, 12.0], 2)
    assert place["id"] == "" and place["point_m"] == pytest.approx([0.009, 0.013, 0.012], abs=2e-4) and place["patch"], place
    # A PART WITH NO FACE MAP: asked for once, then every click is its point
    live.evaluate("window.__answer = null")
    asked = live.evaluate("window.__asked.length")
    _click(live, [20.0, 5.0, 12.0], 3)
    last = _click(live, [5.0, 5.0, 12.0], 4)
    assert last["id"] == "" and last["point_m"] == pytest.approx([0.005, 0.005, 0.012], abs=2e-4), last
    assert live.evaluate("window.__asked.length") == asked + 1
    # nothing moved the view
    assert live.evaluate(f"{T}.camera()") == before
    # the message's body carries all of it
    live.evaluate("window.__api.sendMessage('s', 'finer here', window.__chips.payload('chat'))")
    faces = live.evaluate("window.__body.faces")
    assert [f["id"] for f in faces] == ["Face_6", "", "", ""] and faces[0] == got and faces[3] == last
    # a place kept with its message is shown again after a reload, as a face is
    again = live.evaluate("""(async () => (await import('/static/js/core/conversation.js')).carried(
      {role: 'user', content: '', faces: [{id: 'Face_6'}], places: [{id: '', label: 'A place in the mesh'}]}).faces.length)()""")
    assert again == 2
    assert_clean(live, "places clicked on the finished mesh")


def test_a_click_on_a_cut_element_is_a_place_inside_the_mesh(live, tmp_path):
    payload, section = _block(tmp_path)
    _open(live, payload, section)
    _stub(live)
    live.evaluate(f"(() => {{ document.getElementById('v-{JOB}-vt-view').click(); document.querySelector('#viewer-{JOB} .vo-item[data-view=side]').click(); {T}.close(); }})()")
    _section_on(live)
    _at(live, 50)
    live.wait_for(f"{T}.cut().mode === 'volume'", timeout=30, what="the elements to be read")
    live.evaluate(f"{T}.close()")
    x = live.evaluate(f"{T}.dir()[0]")
    if x > 0:                                            # seen from the low side: keep the far half instead
        live.evaluate(f"document.getElementById('v-cut-flip-{JOB}').click()")
    live.settle(0.4)
    got = _click(live, [20.0, 10.0, 6.0], 1)
    # in the middle of the block, on the elements at the plane (whole ones, so within one element of it)
    assert got["id"] == "" and got["point_m"] == pytest.approx([0.020, 0.010, 0.006], abs=5e-3), got
    assert live.evaluate("window.__asked.length") == 0
    assert_clean(live, "a place clicked inside the mesh")
