# Responsibility: Verify in a real browser how strong a mesh's lines are drawn (viewer/edge_strength.js): a dense mesh seen
#   whole reads as the part in its colour, not as a black shape; the same mesh seen close, and a coarse mesh at any
#   distance, are drawn exactly as with every line at full strength.
# Boundaries: a flat plate of squares made here; the network is stood in for.
from __future__ import annotations

import base64
import json

import numpy as np
import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

JOB = "lines-job"
T = f"window._vdbg['{JOB}:tools']"


def _plate(n: int) -> dict:
    """A 1 m plate of n x n squares."""
    g = np.linspace(0, 1, n + 1)
    x, y = np.meshgrid(g, g)
    pts = np.stack([x.ravel(), np.zeros(x.size), y.ravel()], axis=1).astype("<f4")
    i = (np.arange(n)[:, None] * (n + 1) + np.arange(n)).ravel()
    polys = np.stack([np.full(n * n, 4), i, i + 1, i + n + 2, i + n + 1], axis=1).astype("<u4")
    return {"kind": "polymesh", "mesh_units": "m", "is_mesh": True, "cell_count": n * n, "patches": [
        {"name": "wall", "type": "wall", "face_count": n * n, "points_b64": base64.b64encode(pts.tobytes()).decode(),
         "polys_b64": base64.b64encode(polys.tobytes()).decode()}]}


def _seen(live, n: int, *, full: bool, closer: float = 0.0, flat: bool = False) -> np.ndarray:
    """The plate's own pixels (R, G, B) along a line across it, looked at straight on (`flat`: the View menu's flat
    camera)."""
    live.evaluate("""(async () => {
      const PAYLOAD = __PAYLOAD__; window.__real ??= window.fetch.bind(window);
      window.fetch = (u, o) => String(u).includes('/surface') ? Promise.resolve(new Response(JSON.stringify(PAYLOAD), {status: 200}))
        : String(u).includes('/client-config') ? Promise.resolve(new Response('{}', {status: 200})) : window.__real(u, o);
      document.getElementById('viewer-__JOB__')?.remove(); window._vdbg && delete window._vdbg['__JOB__:tools'];
      const { openViewer } = await import('/static/js/viewer/viewer.js');
      openViewer('__JOB__', document.getElementById('stage'), {metrics: {pass: true}});
      document.getElementById('viewer-__JOB__').scrollIntoView(); return true; })()"""
                  .replace("__PAYLOAD__", json.dumps(_plate(n))).replace("__JOB__", JOB), timeout=60)
    live.wait_for(T, timeout=90, what="the viewer")
    live.evaluate(f"""(() => {{ document.getElementById('v-{JOB}-vt-view').click();
      document.querySelector('#viewer-{JOB} .vo-item[data-view=front]').click(); {T}.close(); }})()""")
    live.settle(0.5)
    live.evaluate(f"""(async () => {{ (await import('/static/js/viewer/edge_strength.js')).all.full = {json.dumps(full)};
      window._vdbg['{JOB}'].closer({closer}, {json.dumps(flat)}); return true; }})()""")
    at = [[0.5 + 0.31 * k / 400 * (1 - closer), 0, 0.5 + 0.17 * k / 400 * (1 - closer)] for k in range(-200, 200)]
    shot = live.evaluate(f"{T}.snapshot({{points: {json.dumps(at)}}})", timeout=60)
    return np.array([px[:3] for px in shot["at"]], dtype=float)


@pytest.mark.parametrize("flat", [False, True], ids=["perspective", "flat"])
def test_a_dense_mesh_seen_whole_keeps_the_parts_colour(live, flat):
    far = -1.5                                                                   # (from 2.5 times as far)
    plain = np.median(_seen(live, 4, full=False, closer=far, flat=flat), axis=0).mean()   # a face with hardly a line on it
    dark = _seen(live, 300, full=True, closer=far, flat=flat).mean()
    now = _seen(live, 300, full=False, closer=far, flat=flat).mean()
    assert dark < 0.45 * plain, (dark, plain)                                    # (as it was: a black shape)
    assert 0.6 * plain < now < plain, (now, plain)
    assert_clean(live, "a dense mesh seen whole")


def test_the_lines_cost_no_second_copy_of_the_mesh(live):
    """4 bytes a cell, or a line when the cells have different numbers of sides, where a copy of the lines takes 12 an end."""
    got = live.evaluate("""(async () => { const { lay } = await import('/static/js/viewer/edge_strength.js');
      const P = Float32Array.from([0,0,0, 2,0,0, 2,2,0, 0,2,0, 0,0,4]);
      const at = (t, b) => { const c = [...t.bytes.slice(4 * b, 4 * b + 4)];
        return {n: c.slice(0, 3).map((v) => Math.round(v / 127.5 - 1)), much: c[3] ? 2 ** (t.from + t.span * c[3] / 255) : 0}; };
      const quads = lay(P, Uint32Array.from([4,0,1,2,3, 4,0,3,2,1])), tris = lay(P, Uint32Array.from([3,0,1,2, 3,0,3,4, 3,0,0,1]));
      const mixed = lay(P, Uint32Array.from([4,0,1,2,3, 3,0,3,4, 3,0,1,2])), some = lay(P, Uint32Array.from([3,0,1,2, 3,0,3,4]), 4);
      return {each: [quads.each, tris.each, mixed.each], size: quads.bytes.length / quads.high, q: [at(quads, 0), at(quads, 1)],
              t: [at(tris, 0), at(tris, 1), at(tris, 2)], m: [...Array(10).keys()].map((b) => at(mixed, b).much), some: [at(some, 0), at(some, 1)]}; })()""", timeout=30)
    assert got["each"] == [8, 6, 2] and got["size"] == 4 * 2048
    assert [c["n"] for c in got["q"]] == [[0, 0, 1], [0, 0, -1]]
    assert all(abs(c["much"] - 1.0) < 0.03 for c in got["q"])                    # 8 m of line, half of it its own, on 4 m2
    one, two = (4 + 8**0.5) / 4, (2 + 4 + 20**0.5) / 8
    assert [c["n"] for c in got["t"][:2]] == [[0, 0, 1], [1, 0, 0]] and got["t"][2]["much"] == 0   # (the last has no area)
    assert abs(got["t"][0]["much"] / one - 1) < 0.03 and abs(got["t"][1]["much"] / two - 1) < 0.03
    assert np.allclose(got["m"], [1.0] * 4 + [two] * 3 + [one] * 3, rtol=0.03)      # (each line by its own cell)
    assert abs(got["some"][0]["much"] / one - 1) < 0.03 and got["some"][1]["much"] == 0


@pytest.mark.parametrize("n, closer", [(4, 0.0), (20, 0.0), (300, 0.97)], ids=["coarse", "20 across", "dense, close"])
def test_lines_that_can_be_told_apart_are_at_full_strength(live, n, closer):
    was, now = _seen(live, n, full=True, closer=closer), _seen(live, n, full=False, closer=closer)
    assert np.ptp(was) > 60, was                                                 # lines and faces, both in it
    assert np.abs(was - now).max() <= 1
