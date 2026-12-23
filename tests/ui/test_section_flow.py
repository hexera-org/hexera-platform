# Responsibility: Verify in a real browser that Section on a flow mesh cuts through its cells (Areen, 22 Dec: it looked
#   hollow): the plane is filled with the cells' own faces at every place, on every axis and either side, the boundary
#   layers have a colour of their own, the walls go with the cells, "Colour by" colours the cut, only pieces of the stored
#   inside are fetched, and the page says it when the inside is on its way, could not be made, or was never stored.
# Boundaries: small generated meshes; the payload is the product's own viewer's and the inside the product's own file; only
#   the network is stood in for.
from __future__ import annotations

import base64
import json

import numpy as np
import pytest
from conftest import assert_clean
from tests.flow_grid_case import layered, write_flow_grid
from tests.flow_section_readback import Inside

pytestmark = pytest.mark.ui

JOB = "flow-job"
T = f"window._vdbg['{JOB}:tools']"
LAST = 65_534
CHANNEL = {"xs": np.linspace(0, 0.06, 13), "ys": layered(0.04, 0.0008, 3, 8), "zs": layered(0.04, 0.0008, 3, 8)}
ROUND = {"xs": np.linspace(0, 1.0, 21), "ys": np.linspace(0, 0.8, 17), "zs": np.linspace(0, 0.8, 17),
         "body": ((9, 11), (7, 9), (7, 9))}


def _case(tmp_path, grid, roles):
    from meshpipeline.engines import flow_section as FS
    from meshpipeline.engines.bodyfit.viewer import polymesh_viewer
    write_flow_grid(tmp_path, **grid)
    payload = polymesh_viewer(tmp_path, roles=roles, units="m")
    payload.update(is_mesh=True, section={"volume": True})
    assert FS.write(tmp_path)
    return payload, tmp_path / FS.INSIDE_FILE


def _open(live, payload: dict, inside) -> None:
    raw = base64.b64encode(inside.read_bytes()).decode() if inside else ""
    live.evaluate("""(async () => {
      const PAYLOAD = __PAYLOAD__, FILE = Uint8Array.from(atob(__FILE__), c => c.charCodeAt(0));
      const real = window.fetch.bind(window), N = FILE.length ? new DataView(FILE.buffer).getUint32(4, true) : 0;
      window.__asked = [];
      const plain = (a, n) => new Response(new Blob([FILE.slice(a, a + n)]).stream().pipeThrough(new DecompressionStream('gzip')),
        {status: 200, headers: {'Content-Type': 'application/octet-stream'}});
      const said = (status, detail) => new Response(JSON.stringify({detail}), {status, headers: {'Content-Type': 'application/json'}});
      window.fetch = async (u, o) => {
        const s = String(u), json = (b) => new Response(JSON.stringify(b), {status: 200, headers: {'Content-Type': 'application/json'}});
        if (s.includes('/simulation/__JOB__/section.bin')) {
          const q = new URL(s, location.href).searchParams, at = q.get('at');
          window.__asked.push(at === null ? 'head' : `${at}+${q.get('bytes')}`);
          if (window.__making) return said(202, 'being made');
          if (window.__none) return said(404, window.__none);
          if (window.__fail && at !== null) return said(500, 'no');
          return at === null ? plain(8, N) : plain(Number(at), Number(q.get('bytes')));
        }
        if (s.includes('/simulation/__JOB__/surface')) return json(PAYLOAD);
        if (s.includes('/client-config')) return json({});
        return real(u, o);
      };
      const { openViewer } = await import('/static/js/viewer/viewer.js');
      await openViewer('__JOB__', document.getElementById('stage'), {metrics: {pass: true}});
      document.getElementById('viewer-__JOB__').scrollIntoView();
    })()""".replace("__PAYLOAD__", json.dumps(payload)).replace("__FILE__", json.dumps(raw)).replace("__JOB__", JOB),
                  timeout=60)
    live.wait_for(T, timeout=90, what="the viewer toolbar")


def _section_on(live, axis="x"):
    live.evaluate(f"""(() => {{ document.getElementById('v-{JOB}-vt-section').click();
      const on = document.getElementById('v-cut-on-{JOB}'); if (!{T}.cut().on) on.click(); }})()""")
    _axis(live, axis)


def _axis(live, axis):
    live.evaluate(f"""document.querySelector('#viewer-{JOB} .v-ov-section .vo-seg[data-seg="cut-axis"] button[data-v="{axis}"]').click()""")


def _at(live, pct):
    live.evaluate(f"""(() => {{ const s = document.getElementById('v-cut-at-{JOB}'); s.value = {pct};
      s.dispatchEvent(new Event('input', {{bubbles: true}})); }})()""")
    live.settle(0.3)


def _note(live) -> str:
    return live.evaluate(f"""(() => {{ const n = document.getElementById('v-cut-note-{JOB}');
      return n.hidden ? '' : n.textContent; }})()""")


def _camera(live):
    return live.evaluate(f"(() => {{ const c = {T}.camera ? {T}.camera() : null; return c; }})()")


@pytest.mark.parametrize("grid, roles", [(CHANNEL, {"inlet": "inlet", "outlet": "outlet"}), (ROUND, {"farfield": "farfield"})],
                         ids=["inside", "outside"])
def test_the_cut_is_the_stored_faces_at_every_place_axis_and_side(live, tmp_path, grid, roles):
    payload, file = _case(tmp_path, grid, roles)
    inside = Inside(file)
    _open(live, payload, file)
    assert live.evaluate("window.__asked.length") == 0                       # nothing is fetched until Section is on
    before = _camera(live)
    _section_on(live)
    live.wait_for(f"{T}.cut().mode === 'volume'", timeout=30, what="the cells inside")
    assert _camera(live) == before                                          # the view stays where it was
    for k, axis in enumerate("xyz"):
        _axis(live, axis)
        for pct in (0, 31, 50, 77.5, 100):
            _at(live, pct)
            p = round(pct / 100 * LAST)
            live.wait_for(f"{T}.cut().cutFaces === {len(inside.cut(k, p))}", timeout=10, what=f"the cut at {axis} {pct}")
            got = live.evaluate(f"{T}.cut()")
            kept = int((inside.skin[k] <= p).sum())
            assert got["skinFaces"] == kept and got["surfaceShown"] == 0 and got["lines"] == 0, (axis, pct, got)
            assert all(n == 0 for n in got["planes"]), got
    # flipped, the other side's cells and walls: the same faces between them
    _at(live, 50)
    live.evaluate(f"document.getElementById('v-cut-flip-{JOB}').click()")
    live.settle(0.3)
    got, p = live.evaluate(f"{T}.cut()"), round(0.5 * LAST)
    assert got["flip"] and got["cutFaces"] == len(inside.cut(2, p)), got
    assert got["skinFaces"] == int((inside.skin[2] > p).sum()), got
    # no piece was asked for twice, and Section off brings the whole surface back
    asked = live.evaluate("window.__asked")
    assert asked[0] == "head" and len(asked) == len(set(asked)), asked
    live.evaluate(f"document.getElementById('v-cut-on-{JOB}').click()")
    off = live.evaluate(f"{T}.cut()")
    assert off["mode"] == "clip" and off["surfaceShown"] == len(payload["patches"]), off
    assert _note(live) == ""
    assert_clean(live, "the section through a flow mesh")


def _seen(live, points) -> list:
    return live.evaluate(f"{T}.snapshot({{points: {json.dumps(points)}}})", timeout=30)["at"]


def test_the_layers_have_a_colour_of_their_own_and_a_measure_replaces_all(live, tmp_path):
    payload, file = _case(tmp_path, CHANNEL, {"inlet": "inlet", "outlet": "outlet"})
    _open(live, payload, file)
    _section_on(live)
    live.wait_for(f"{T}.cut().mode === 'volume'", timeout=30, what="the cells inside")
    live.evaluate(f"""(() => {{ document.getElementById('v-{JOB}-vt-view').click();
      document.querySelector('#viewer-{JOB} .vo-item[data-view=side]').click(); {T}.close(); }})()""")
    live.settle(0.4)
    ys, zs, x = CHANNEL["ys"], CHANNEL["zs"], 0.03

    def middle(j, k):
        return [x, float(ys[j] + ys[j + 1]) / 2, float(zs[k] + zs[k + 1]) / 2]
    core, layer = _seen(live, [middle(7, 7), middle(2, 7)])
    assert core[:3] != layer[:3] and sum(core[:3]) < sum(layer[:3]) < 3 * 200, (core, layer)
    # "Colour by": the cells of the cut take the measure's colours, with the part's walls
    asked = live.evaluate("window.__asked.length")
    live.evaluate(f"(() => {{ const h = window._vdbg['{JOB}:heat']; h.set('aspect_ratio'); }})()")
    live.wait_for(f"window.__asked.length > {asked}", timeout=10, what="the figure's piece")
    live.settle(0.5)
    core2, layer2 = _seen(live, [middle(7, 7), middle(2, 7)])
    assert core2[:3] != core[:3] and layer2[:3] != layer[:3] and core2[:3] != layer2[:3]
    live.evaluate(f"window._vdbg['{JOB}:heat'].set(null)")
    live.settle(0.4)
    assert [c[:3] for c in _seen(live, [middle(7, 7), middle(2, 7)])] == [core[:3], layer[:3]]
    assert_clean(live, "the colours of a cut flow mesh")


def test_the_page_says_the_inside_is_on_its_way_and_then_shows_it(live, tmp_path):
    payload, file = _case(tmp_path, ROUND, {"farfield": "farfield"})
    _open(live, payload, file)
    live.evaluate("window.__making = true")
    _section_on(live)
    live.settle(0.5)
    assert _note(live) == "The inside is on its way. Until it is here, only the surface is cut."
    assert live.evaluate(f"{T}.cut().mode") == "clip"
    live.evaluate("window.__making = false")
    live.wait_for(f"{T}.cut().mode === 'volume'", timeout=15, what="the inside, once it is there")
    live.settle(0.3)
    assert _note(live) == ""


def test_the_page_says_why_there_is_no_inside(live, tmp_path):
    payload, file = _case(tmp_path, ROUND, {"farfield": "farfield"})
    _open(live, payload, file)
    live.evaluate("window.__none = 'The inside of this mesh could not be made.'")
    _section_on(live)
    live.settle(0.5)
    assert _note(live) == "The inside of this mesh could not be made. Only the surface is cut."
    assert live.evaluate(f"{T}.cut().mode") == "clip"


def test_a_mesh_stored_before_says_so_and_asks_for_nothing(live, tmp_path):
    payload, file = _case(tmp_path, ROUND, {"farfield": "farfield"})
    payload.pop("section")
    _open(live, payload, file)
    _section_on(live)
    live.settle(0.5)
    assert _note(live) == "This mesh was stored without its inside. A new build has it. Only the surface is cut."
    assert live.evaluate(f"{T}.cut().mode") == "clip" and live.evaluate("window.__asked.length") == 0


def test_a_mesh_with_no_inside_on_record_says_so(live, tmp_path):
    payload, file = _case(tmp_path, ROUND, {"farfield": "farfield"})
    payload["section"] = {"volume": False}
    _open(live, payload, file)
    _section_on(live)
    live.settle(0.5)
    assert _note(live) == "There is no inside stored for this mesh. Only the surface is cut."
    assert live.evaluate("window.__asked.length") == 0


def test_a_piece_that_fails_can_be_asked_for_again(live, tmp_path):
    payload, file = _case(tmp_path, ROUND, {"farfield": "farfield"})
    _open(live, payload, file)
    live.evaluate("window.__fail = true")
    _section_on(live)
    live.settle(0.8)
    assert _note(live).startswith("The cells inside could not be loaded, so only the surface is cut."), _note(live)
    live.evaluate("window.__fail = false")
    live.evaluate(f"document.querySelector('#v-cut-note-{JOB} button').click()")
    live.wait_for(f"{T}.cut().mode === 'volume'", timeout=15, what="the inside, asked for again")
    live.settle(0.3)
    assert _note(live) == ""
