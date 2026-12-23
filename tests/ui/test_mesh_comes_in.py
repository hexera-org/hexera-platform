# Responsibility: Verify in a real browser that a mesh is drawn as it comes in (22 Dec: 12 s of nothing before a 5.6 M-cell
#   mesh): the part is on the screen before its measures are here, with how much has come in words; then everything the
#   JSON form of the same payload gives, number for number; a load that breaks off in between says so and can be tried
#   again; and a solid's inside is drawn before its colours, which follow, from the new file and from one stored before.
# Boundaries: the payload is the backend's own for a small gmsh block, sent by the product's own reply; only the network
#   is stood in for - its stream stops where the test holds it.
from __future__ import annotations

import base64
import gzip
import json
import struct
from types import SimpleNamespace

import numpy as np
import pytest
from test_section_inside import JOB, T, _at, _block, _section_on

pytestmark = pytest.mark.ui


def _as_it_travels(payload: dict) -> bytes:
    from meshpipeline.api.v1 import mesh_reply as R
    from meshpipeline.application.held_payload import Held
    from meshpipeline.render import mesh_wire as MW
    held, out = Held(json.dumps({"surface": payload}).encode()), []
    real, R.in_pieces = R.in_pieces, lambda _r, chunks, **_k: out.extend(chunks)
    try:
        R.mesh_reply(SimpleNamespace(headers={"accept": MW.MEDIA_TYPE}), held, held.data["surface"])
    finally:
        R.in_pieces = real
    return b"".join(out)


def _first(raw: bytes) -> int:
    """Where the first picture's arrays end."""
    n = struct.unpack_from("<I", raw, 4)[0]
    head = json.loads(raw[8:8 + n])
    assert 0 < head["first"] < len(head["parts"])
    return 8 + n + sum(p["bytes"] for p in head["parts"][:head["first"]])


@pytest.fixture(scope="module")
def solid(tmp_path_factory, request):
    from meshpipeline.application import held_payload
    was, held_payload.LONG = held_payload.LONG, 64            # (a small block's arrays are short: sent as a big mesh's are)
    request.addfinalizer(lambda: setattr(held_payload, "LONG", was))
    payload, section = _block(tmp_path_factory.mktemp("block"))
    raw = _as_it_travels(payload)
    return SimpleNamespace(payload=payload, raw=raw, cut=_first(raw), section=base64.b64decode(section))


def _network(page, solid, section: bytes | None = None) -> None:
    """The mesh and its inside, each stream held at its cut until window.__go[name] is called ('' sends the rest, 'break'
    drops the line); window.__plain: the JSON form instead."""
    section = section or solid.section
    page.evaluate("""(() => {
      const of = (b) => Uint8Array.from(atob(b), (c) => c.charCodeAt(0));
      const FILES = { surface: [of(__RAW__), __CUT__, 'application/x-hexera-mesh'], section: [of(__SEC__), __SCUT__, 'application/octet-stream'] };
      const real = window.fetch.bind(window); window.__go = {}; window.__asked = {}; window.__plain = false;
      const held = (name) => { const [b, cut, type] = FILES[name];
        return new Response(new ReadableStream({ start(c) {
          c.enqueue(b.slice(0, 5)); c.enqueue(b.slice(5, cut));
          window.__go[name] = (how) => { if (how === 'break') return c.error(new TypeError('network error'));
            if (typeof how === 'number') return c.enqueue(b.slice(cut, cut + how));
            for (let i = cut; i < b.length; i += 999) c.enqueue(b.slice(i, i + 999)); c.close(); }; } }),
          { status: 200, headers: { 'Content-Type': type } }); };
      window.fetch = async (u, o) => { const s = String(u);
        if (s.includes('/section.bin')) return held('section');
        if (s.includes('/surface')) { window.__asked = (o && o.headers) || {};
          return window.__plain ? new Response(__JSON__, { headers: { 'Content-Type': 'application/json' } }) : held('surface'); }
        if (s.includes('/client-config')) return new Response('{}', { status: 200 });
        return real(u, o); };
      return true; })()""".replace("__RAW__", json.dumps(base64.b64encode(solid.raw).decode())).replace("__CUT__", str(solid.cut))
                  .replace("__SEC__", json.dumps(base64.b64encode(section).decode()))
                  .replace("__SCUT__", str(_first(section) if section[:4] == b"HXMW" else len(section)))
                  .replace("__JSON__", json.dumps(json.dumps(solid.payload))), timeout=60)


def _open(page) -> None:
    page.evaluate(f"""(async () => {{ const {{ openViewer }} = await import('/static/js/viewer/viewer.js');
      openViewer('{JOB}', document.getElementById('stage'), {{ metrics: {{ pass: true }} }});
      document.getElementById('viewer-{JOB}').scrollIntoView(); return true; }})()""", timeout=60)


SEEN = f"!document.getElementById('v-load-{JOB}') && !!document.querySelector('#v-canvas-{JOB} canvas')"
COUNT = f"document.getElementById('v-count-{JOB}').textContent"
WHOLE = f"""(() => {{ const h = window._vdbg['{JOB}:heat'], t = {T}; return {{ metrics: h.metrics, visible: t.visible(),
  areas: h.totalAreas(), at: ['Face_1', 'Part_1_Face_1', t.visible()[0]].map((p) => h.probe(p, 3)).filter(Boolean),
  count: {COUNT}, panel: document.querySelector('#viewer-{JOB} .v-bar').innerText.replace(/\\s+/g, ' ') }}; }})()"""


def test_the_part_is_on_the_screen_before_its_measures_and_then_nothing_is_missing(live, solid):
    _network(live, solid)
    _open(live)
    live.wait_for(SEEN, timeout=60, what="the part")
    assert "x-hexera-mesh" in live.evaluate("window.__asked.Accept")
    assert live.evaluate(f"!{T}") is True                                   # its measures are not here
    live.settle(0.6)
    live.evaluate("window.__go.surface(4000); true")
    live.wait_for(f"/^Loading its colours… \\d+%$/.test({COUNT})", timeout=20, what="how much has come")
    live.evaluate("window.__go.surface('break'); true")
    live.wait_for(f"!!document.querySelector('#v-load-{JOB} button')", timeout=30, what="the break to be said")
    said = live.evaluate(f"document.getElementById('v-load-{JOB}').innerText")
    assert "The 3D view could not load" in said and "It stopped part of the way" in said, said
    assert live.evaluate(COUNT) == "" and live.evaluate(f"document.querySelectorAll('#v-canvas-{JOB} canvas').length") == 0
    # tried again, it opens; and it is what the JSON form of the payload gives
    live.evaluate(f"document.querySelector('#v-load-{JOB} button').click(); true")
    live.wait_for(SEEN, timeout=60, what="the part again")
    live.evaluate("window.__go.surface(); true")
    live.wait_for(T, timeout=60, what="everything")
    packed = live.evaluate(WHOLE)
    live.evaluate(f"document.getElementById('viewer-{JOB}').remove(); delete window._vdbg['{JOB}:tools']; window.__plain = true")
    _open(live)
    live.wait_for(T, timeout=60, what="the JSON form")
    plain = live.evaluate(WHOLE)
    assert packed == plain and packed["at"] and packed["metrics"], (packed, plain)


def _first_form(section: bytes) -> bytes:
    """The file a job stored before 22 Dec, of the same solid."""
    from tests import fea_section_readback as SRB
    v = SRB.unpack(gzip.compress(section))
    head = json.dumps({"version": 1, "n_points": len(v["points"]), "n_tets": len(v["tets"]),
                       "metrics": list(v["values"]), "patches": v["patches"]}).encode()
    head += b" " * (-len(head) % 4)
    return b"".join([b"HXSV", struct.pack("<I", len(head)), head, v["points"].tobytes(), v["tets"].tobytes(),
                     v["nbr"].astype("<i4").tobytes(), *(a.tobytes() for a in v["values"].values())])


CUT = f"(() => {{ const c = {T}.cut(); return [c.mode, c.cutFaces, c.skinFaces]; }})()"
MIDDLE = f"{T}.snapshot({{points: [[20, 10, 6], [20, 4, 3], [20, 15, 9]]}})"


def test_the_inside_is_drawn_before_its_colours_and_an_older_file_is_the_same_inside(live, solid):
    note = f"document.getElementById('v-cut-note-{JOB}')"
    pictures = []
    for stored in (solid.section, _first_form(solid.section)):
        _network(live, solid, stored)
        live.evaluate(f"document.getElementById('viewer-{JOB}')?.remove(); window._vdbg && delete window._vdbg['{JOB}:tools']; window.__plain = true")
        _open(live)
        live.wait_for(T, timeout=60, what="the viewer")
        live.evaluate(f"window._vdbg['{JOB}:heat'].set('scaled_jacobian'); true")
        _section_on(live)
        if stored[:4] == b"HXMW":
            live.wait_for(f"{T}.cut().mode === 'volume'", timeout=30, what="the elements")
            assert live.evaluate(f"!{note}.hidden && {note}.textContent") == "Loading the colours of the elements inside…"
        live.evaluate("window.__go.section(); true")
        live.wait_for(f"{T}.cut().mode === 'volume' && {note}.hidden", timeout=30, what="their colours")
        live.evaluate(f"""(() => {{ document.getElementById('v-{JOB}-vt-view').click();
          document.querySelector('#viewer-{JOB} .vo-item[data-view=side]').click(); {T}.close(); }})()""")
        seen = []
        for pct in (30, 50, 81):
            _at(live, pct)
            seen.append(live.evaluate(CUT))
        _at(live, 50)
        shot = live.evaluate(MIDDLE, timeout=30)
        assert all(px[:3] != shot["corner"][:3] for px in shot["at"])
        pictures.append((seen, shot["at"]))
    assert pictures[0] == pictures[1] and pictures[0][0][0][1] > 20, pictures


def test_colours_of_the_inside_that_do_not_come_say_so(live, solid):
    _network(live, solid)
    live.evaluate("window.__plain = true")
    _open(live)
    live.wait_for(T, timeout=60, what="the viewer")
    _section_on(live)
    live.wait_for(f"{T}.cut().mode === 'volume'", timeout=30, what="the elements")
    note = f"document.getElementById('v-cut-note-{JOB}')"
    live.evaluate("window.__go.section('break'); true")
    live.settle(0.3)
    assert live.evaluate(f"{note}.hidden") is True                          # no colour is asked for: nothing is missing
    live.evaluate(f"window._vdbg['{JOB}:heat'].set('scaled_jacobian'); true")
    said = live.evaluate(f"{note}.innerText")
    assert said.startswith("The colours of the elements inside could not be loaded. It stopped part of the way.") and "Try again" in said, said
    assert live.evaluate(f"{T}.cut().mode") == "volume"
    live.evaluate(f"{note}.querySelector('button').click(); true")
    live.wait_for(f"{T}.cut().mode === 'volume'", timeout=30, what="the elements again")
    live.evaluate("window.__go.section(); true")
    live.wait_for(f"{note}.hidden", timeout=30, what="their colours")


def test_the_page_works_out_each_neighbour_as_the_server_would(live):
    from tests import fea_section_readback as SRB
    from tests.unit.engines.test_fea_section import _block as cubes

    from meshpipeline.engines import fea_section as FS
    pts, tets, patches = cubes(5)
    v = SRB.unpack(FS.pack(pts, tets, patches[:4]))                         # (two sides on no patch)
    nbr = v["nbr"].reshape(-1)
    skin = np.where(nbr == -1, -1, -2 - nbr)[nbr < 0]
    got = live.evaluate(f"""(async () => {{ const {{ across }} = await import('/static/js/viewer/section_volume.js');
      return Array.from(across(new Uint32Array({json.dumps(v['tets'].reshape(-1).tolist())}), {len(v['tets'])}, {len(v['points'])},
        new Int32Array({json.dumps(skin.tolist())}))); }})()""", timeout=30)
    assert got == nbr.tolist() and {-1, -2, -3, -4, -5} == {n for n in got if n < 0}
