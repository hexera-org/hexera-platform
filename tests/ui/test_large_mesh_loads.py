# Responsibility: Verify in a real browser that a mesh that does not load SAYS SO (22 Dec: a section the server could not
#   send left a hollow part and no word): the viewer, Section, Colour by and Compare each say what went wrong in plain
#   words - no connection, a reply the front end refused (an empty 500), the server's own sentence, a load that broke off
#   half way - and Try again loads it.
# Boundaries: the network is stood in for; that a long reply arrives at all is tests/unit/api/test_large_replies.py's.
from __future__ import annotations

import json

import pytest
from test_section_inside import JOB, T, _block

pytestmark = pytest.mark.ui

#: how a load goes wrong, and what the page then says of it
WAYS = {
    "refused": "The server could not send it.",
    "said": "The section view is temporarily unavailable",
    "offline": "The connection to the server was lost.",
    "cut": "It stopped part of the way. The connection may have dropped.",
}


def _stand_in(page, payload: dict, section_b64: str = "") -> None:
    """window.__fail[part of a url] = one of WAYS makes that load fail; anything else is answered."""
    page.evaluate("""(async () => {
      const PAYLOAD = __PAYLOAD__, SECTION = Uint8Array.from(atob(__SECTION__), c => c.charCodeAt(0));
      const real = window.fetch.bind(window); window.__fail = {};
      const cut = (type) => new Response(new ReadableStream({ start(c) { c.enqueue(new TextEncoder().encode('{"patches": ['));
        setTimeout(() => c.error(new TypeError('network error')), 30); } }), { status: 200, headers: { 'Content-Type': type } });
      window.fetch = async (u, o) => {
        const s = String(u);
        const how = Object.entries(window.__fail).find(([k]) => s.includes(k));
        if (how) await new Promise((r) => setTimeout(r, 300));           // (a load takes a moment to go wrong)
        if (how && how[1] === 'refused') return new Response('', { status: 500 });
        if (how && how[1] === 'said') return new Response(JSON.stringify({ detail: 'The section view is temporarily unavailable' }), { status: 503 });
        if (how && how[1] === 'offline') throw new TypeError('Failed to fetch');
        if (how && how[1] === 'cut') return cut('application/json');
        if (s.includes('/report.html') || s.includes('/surface.vtk')) return new Response('x', { status: 200 });
        if (s.includes('/section.bin')) return new Response(SECTION, { status: 200 });
        if (s.includes('/surface')) return new Response(JSON.stringify(PAYLOAD), { status: 200 });
        if (s.includes('/client-config')) return new Response('{}', { status: 200 });
        return real(u, o);
      };
    })()""".replace("__PAYLOAD__", json.dumps(payload)).replace("__SECTION__", json.dumps(section_b64)), timeout=60)


def _open(page) -> None:
    page.evaluate(f"""(async () => {{ const {{ openViewer }} = await import('/static/js/viewer/viewer.js');
      openViewer('{JOB}', document.getElementById('stage'), {{ metrics: {{ pass: true }} }});
      document.getElementById('viewer-{JOB}').scrollIntoView(); return true; }})()""", timeout=60)


@pytest.fixture(scope="module")
def solid(tmp_path_factory):
    return _block(tmp_path_factory.mktemp("block"))


@pytest.mark.parametrize("how", list(WAYS))
def test_a_view_that_does_not_load_says_why_and_can_be_tried_again(live, solid, how):
    payload, section = solid
    _stand_in(live, payload, section)
    live.evaluate(f"window.__fail['/surface'] = '{how}'; true")
    _open(live)
    live.wait_for(f"!!document.querySelector('#v-load-{JOB} button')", timeout=60, what="the failure to be said")
    said = live.evaluate(f"document.getElementById('v-load-{JOB}').innerText")
    assert said.split("\n")[0] == "The 3D view could not load" and WAYS[how] in said and "Try again" in said, said
    assert live.evaluate(f"document.getElementById('v-status-{JOB}').textContent") \
        == "The 3D view could not load. The downloads have the full mesh."
    live.evaluate(f"window.__fail = {{}}; document.querySelector('#v-load-{JOB} button').click()")
    live.wait_for(T, timeout=90, what="the mesh, asked for again")
    assert live.evaluate(f"document.getElementById('v-load-{JOB}')") is None


@pytest.mark.parametrize("how", list(WAYS))
def test_a_section_that_does_not_load_says_why_the_part_looks_hollow(live, solid, how):
    payload, section = solid
    _stand_in(live, payload, section)
    _open(live)
    live.wait_for(T, timeout=90, what="the viewer toolbar")
    note = f"document.getElementById('v-cut-note-{JOB}')"
    live.evaluate(f"""window.__fail['/section.bin'] = '{how}'; document.getElementById('v-{JOB}-vt-section').click();
      {note}.hidden && document.getElementById('v-cut-on-{JOB}').click()""")
    assert live.evaluate(f"{note}.textContent") == "Loading the elements inside…"
    live.wait_for(f"!!{note}.querySelector('button')", timeout=30, what="the failure to be said")
    said = live.evaluate(f"{note}.innerText")
    assert said.startswith("The elements inside could not be loaded, so only the surface is cut.") and WAYS[how] in said
    assert live.evaluate(f"{note}.offsetHeight > 0 && {T}.cut().mode === 'clip'")
    # moving the plane does not ask again by itself; Try again does, and the inside is there
    live.evaluate(f"""(() => {{ const s = document.getElementById('v-cut-at-{JOB}'); s.value = 30;
      s.dispatchEvent(new Event('input', {{bubbles: true}})); }})()""")
    live.settle(0.3)
    assert live.evaluate(f"!!{note}.querySelector('button')")
    live.evaluate(f"window.__fail = {{}}; {note}.querySelector('button').click()")
    live.wait_for(f"{T}.cut().mode === 'volume'", timeout=30, what="the elements to be read")
    assert live.evaluate(f"{note}.hidden") is True


def test_a_solid_stored_without_its_inside_says_so(live, solid):
    payload = json.loads(json.dumps(solid[0]))
    payload.pop("section")
    payload["is_mesh"], payload["fea"] = True, {"summary": "solid tetrahedra", "elements": 1000}
    _stand_in(live, payload)
    _open(live)
    live.wait_for(T, timeout=90, what="the viewer toolbar")
    note = f"document.getElementById('v-cut-note-{JOB}')"
    live.evaluate(f"document.getElementById('v-{JOB}-vt-section').click(); {T}.cut().on || document.getElementById('v-cut-on-{JOB}').click()")
    live.wait_for(f"!{note}.hidden", timeout=10, what="the note")
    assert live.evaluate(f"{note}.textContent") == "This mesh was stored without the elements inside, so only the surface is cut."


@pytest.mark.parametrize("how", list(WAYS))
def test_a_file_that_does_not_come_says_why(live, solid, how):
    payload, section = solid
    _stand_in(live, {**payload, "is_mesh": True}, section)
    _open(live)
    live.wait_for(T, timeout=90, what="the viewer toolbar")
    live.evaluate(f"window.__fail['/surface.vtk'] = window.__fail['/report.html'] = '{how}'; true")
    hint = f"document.getElementById('v-hint-{JOB}').textContent"
    for button, words in ((f"v-vtk-{JOB}", "The ParaView file could not be downloaded."),
                          (f"v-report-{JOB}", "The mesh report could not be downloaded.")):
        if not live.evaluate(f"!!document.getElementById('{button}')"):
            assert "report" in button, "the ParaView button is not there"
            continue
        live.evaluate(f"document.getElementById('{button}').click()")
        live.wait_for(f"{hint}.startsWith('{words}')", timeout=20, what=words)
        assert WAYS[how] in live.evaluate(hint)


@pytest.mark.parametrize("how", list(WAYS))
def test_a_pipeline_picture_that_does_not_load_says_why(live, solid, how):
    _stand_in(live, solid[0])
    live.evaluate(f"""(async () => {{ window.__fail['/surface'] = '{how}';
      const {{ stagePictures, stageStack }} = await import('/static/js/workspace/pipeline/stage_pictures.js');
      const graph = {{ nodes: [{{ id: 'mesh', kind: 'volume', label: 'Mesh', status: 'done',
        views: [{{ kind: 'surface_mesh', url: '/api/v1/simulation/{JOB}/surface' }}] }}] }};
      const got = await stagePictures(graph); window.__failed = got.failed.get('mesh') || ''; window.__drawn = got.size;
      const host = document.createElement('div'); host.id = 'stack-host'; host.style.cssText = 'position:fixed;inset:0;z-index:99';
      document.body.append(host); await stageStack(graph, 'mesh', host).ready; return true; }})()""", timeout=90)
    assert live.evaluate("window.__drawn") == 0
    for said in (live.evaluate("window.__failed"), live.evaluate("document.querySelector('#stack-host .sp-failed').textContent")):
        assert said.startswith("The picture could not be loaded.") and WAYS[how] in said, said


def test_a_mesh_compare_could_not_read_says_why(live):
    live.evaluate("""(async () => {
      const { NotLoaded } = await import('/static/js/api/client.js');
      const { compareWindow } = await import('/static/js/workspace/compare/window.js');
      const P = await import('/static/js/workspace/builds/picker.js');
      P.setPart('s-big'); P.setBuilds([{ number: 1, status: 'passed', facts: {} }], []);
      const win = compareWindow({ gridSurface: async () => { throw new NotLoaded('The server could not send it.', 500); },
        buildDetails: async () => null, currentPart: () => 's-big', openWindow: () => {}, loadVtk: async () => true });
      const host = document.createElement('div'); host.style.cssText = 'position:fixed;inset:0;z-index:99'; host.id = 'cmp-host';
      document.body.append(host);
      win.mount(host, { sid: 's-big' }, { sid: 's-big' }); return true; })()""", timeout=60)
    live.wait_for("!!document.querySelector('#cmp-host .ws-cmp-again')", timeout=30, what="the failure to be said")
    assert "Could not be loaded. The server could not send it." in live.evaluate("document.getElementById('cmp-host').innerText")
