# Responsibility: Verify the notes' reading on a kept route's plan step (NOTE-4/5, before approval), information only
#                 (wave 5, console D9): its poll follows the reading and brings the chat's replies, nothing of it is
#                 drawn in the page (no rows, chips or "Reading your notes…" in a hidden box), the parts the notes mean
#                 are coloured on the intake's ONE viewer beside the conversation (never a second one in the card), a
#                 click on that model never picks a part for a request, the viewer goes when the run starts, and
#                 nothing at all shows when the notes name no part.
# Boundaries: the console's own modules in the page; the network is a stub object handed to the card. It reads the DOM,
#             never pixels.
from __future__ import annotations

import pytest

pytestmark = pytest.mark.ui

# THE PARTS CHECKLIST IS A KEPT ROUTE'S (the rule reader of the notes): a shell part's card here, and a 2D flow part's
# for the flow card - on Opus's part the server serves no checklist (api/v1/geometry _opus_reads) and no such card
VIEW = """{status:'done', picture:'', parts:[{id:'Part_1', n:'1', name:'Bolt', colour:'#4E79A7'},
  {id:'Part_2', n:'2', name:'', colour:'#F28E2B'}, {id:'Part_3', n:'3', name:'Rail', colour:'#59A14F'}],
  rows:[{phrase:0, words:'3-4 mm for the frame rail', quote:'3-4 mm for the frame rail', parts:['Part_3'],
         parts_text:'part 3', size:'3–4 mm'}],
  unsure:[{phrase:1, words:'Refine the bracket', quote:'Refine the bracket',
           text:'Couldn\\u2019t tell which part is “Refine the bracket”', size:'finer'}]}"""


#: what of the reading the page draws: nothing - no hidden host, no rows, chips, picture or "Reading your notes…"
DRAWN = "document.querySelectorAll('#plan-notes, .rc-pm, .rc-pm-row, .rc-pm-chip, .rc-pm-wait, .rc-pm-pic').length"


def test_the_reading_is_polled_and_its_reply_comes_to_the_chat_with_nothing_drawn(live):
    out = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      Stage.mount();
      const done = {...__VIEW__, reply: 'Noted for the frame rail.'};
      let gets = 0;
      const parts = {get: async () => (++gets < 2 ? {status: 'reading'} : done)};
      Stage.brief({purpose:'structural', mesh_as:'shell', engine:'gmsh', user_notes:[{text:'3-4 mm for the frame rail'}],
                   part_matches:{status:'reading'}}, async () => {}, parts);
      const waiting = Stage.chat('assistant', 'Reading…'); Stage.replyLater(waiting);
      await new Promise(r => setTimeout(r, 6500));
      return {gets, drawn: __DRAWN__, said: [...document.querySelectorAll('#cc .im .txt')].map(t => t.textContent.trim()),
              waiting: waiting.isConnected};
    })()""".replace("__VIEW__", VIEW).replace("__DRAWN__", DRAWN), timeout=40)
    assert out["gets"] >= 2, out
    assert out["drawn"] == 0, "nothing of the reading is drawn in the page"
    assert out["said"][-1] == "Noted for the frame rail.", out["said"]
    assert out["waiting"] is False and "Reading…" not in out["said"], out


def test_no_parts_in_the_notes_shows_nothing(live):
    out = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      Stage.mount();
      Stage.brief({purpose:'structural', mesh_as:'shell', engine:'gmsh', user_notes:[{text:'static stress'}]}, async () => {});
      return __DRAWN__ + document.querySelectorAll('.iv-parts').length;
    })()""".replace("__DRAWN__", DRAWN))
    assert out == 0


def test_a_reading_the_card_is_handed_is_followed_with_no_finalize_button(live):
    """NOTE-18: each message at the plan step is read as it is sent - the card has no Finalize notes; a reading still
    going when the reply came is followed (polled), nothing of it is drawn, and nothing is said again."""
    out = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      Stage.mount();
      const done = __VIEW__;
      let polls = 0;
      const parts = {get: async () => { polls++; return done; }};
      Stage.brief({purpose:'structural', mesh_as:'shell', engine:'gmsh', user_notes:[{text:'3-4 mm for the frame rail'}],
                   proceed_ask: "Here's the plan. Press Proceed on the card to start it.", part_matches:{status:'ready'}}, null, parts);
      const text = document.querySelector('.req-card').innerText;
      Stage.brief({purpose:'structural', mesh_as:'shell', engine:'gmsh', user_notes:[{text:'3-4 mm for the frame rail'}],
                   proceed_ask: "Here's the plan. Press Proceed on the card to start it.", part_matches:{status:'reading'}}, null, parts);
      await new Promise(r => setTimeout(r, 3200));
      const lines = [...document.querySelectorAll('#cc .im .txt')].map(t => t.textContent.trim());
      return {text, polls, drawn: __DRAWN__, btn: document.querySelectorAll('.rc-fin-btn').length, lines};
    })()""".replace("__VIEW__", VIEW).replace("__DRAWN__", DRAWN), timeout=30)
    assert "Finalize notes" not in out["text"], out
    assert out["polls"] >= 1 and out["drawn"] == 0 and out["btn"] == 0, out
    assert out["lines"] == [], "the plan step is never asked twice"


MODEL = """
      // two boxes side by side, part 1 and part 2, as the server's parts model
      const P = [], T = [], part = [];
      const box = (x0, k) => { const b = P.length / 3;
        for (let i = 0; i < 8; i++) P.push(x0 + (i & 1), (i >> 1) & 1, (i >> 2) & 1);
        [[0,1,3],[0,3,2],[4,6,7],[4,7,5],[0,4,5],[0,5,1],[2,3,7],[2,7,6],[0,2,6],[0,6,4],[1,5,7],[1,7,3]]
          .forEach(t => { T.push(b + t[0], b + t[1], b + t[2]); part.push(k); }); };
      box(0, 1); box(2, 2);
      const b64 = (a) => btoa(String.fromCharCode(...new Uint8Array(a.buffer)));
      const model = {order: ['Part_1', 'Part_2'], points_b64: b64(Float32Array.from(P)),
        normals_b64: b64(new Float32Array(P.length)), tris_b64: b64(Uint32Array.from(T)),
        part_b64: b64(Uint16Array.from(part)), edges_b64: '', spots: []};
      const done = {status: 'done', order: ['Part_1', 'Part_2'], model: true,
        parts: [{id: 'Part_1', n: '1', name: ''}, {id: 'Part_2', n: '2', name: ''}],
        rows: [{phrase: 0, words: 'the rail', quote: 'the rail', parts: ['Part_1'], parts_text: 'part 1', size: '3 mm'}],
        unsure: []};
"""


def _stage_under(live):
    """The settled geometry stage the parts model is drawn over, as in the product (its own mouse is live under it)."""
    import json

    from test_geometry_stage import _check, _skin
    live.evaluate("""(async () => {
      const SKIN = __SKIN__;
      const real = window.fetch.bind(window);
      window.fetch = (u, o) => String(u).includes('/check/skin')
        ? Promise.resolve(new Response(JSON.stringify(SKIN), {status: 200, headers: {'Content-Type': 'application/json'}}))
        : real(u, o);
      const { openGeometryStage } = await import('/static/js/viewer/geometry_stage.js');
      const st = await openGeometryStage('pm-under', __CHECK__, async () => ({message: 'ok'}),
        {anchorEl: document.getElementById('stage')});
      st.settle();
    })()""".replace("__SKIN__", json.dumps(_skin())).replace("__CHECK__", json.dumps({**_check(), "opus": False})), timeout=60)
    live.wait_for("window._vdbg && window._vdbg['gstage:pm-under']", timeout=60, what="the geometry stage")


def _mount_on_the_viewer(live):
    live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      const { mountPartsView } = await import('/static/js/viewer/parts_view.js');
      const { partsHost, dropPartsHost } = await import('/static/js/viewer/intake_view.js');
      Stage.mount();
      __MODEL__
      window.__picks = []; window.__view = null;
      const parts = {get: async () => done, model: async () => model,
                     // (a pick the card would ask for is recorded: none is ever asked for)
                     pick: async (i, ids) => { window.__picks.push([i, ids]); return null; },
                     mount: async (h, m, o) => (window.__view = await mountPartsView(h, m, o)),
                     host: () => partsHost(), drop: (el) => dropPartsHost(el)};
      Stage.brief({purpose: 'structural', mesh_as: 'shell', engine: 'gmsh', user_notes: [{text: 'the rail'}], part_matches: done},
                  async () => {}, parts);
    })()""".replace("__MODEL__", MODEL), timeout=40)
    live.wait_for("window.__view && window.__view.debug.ready()", timeout=40, what="the parts model to be drawn")


def test_the_model_is_drawn_on_the_one_viewer_beside_the_conversation(live):
    _mount_on_the_viewer(live)
    out = live.evaluate("""(() => ({
      inCard: document.querySelectorAll('.req-card canvas, .req-card .rc-pm-fig').length,
      onViewer: document.querySelectorAll('#workbench .viewer .iv-parts canvas').length,
      viewers: document.querySelectorAll('#workbench .viewer').length,
      split: document.getElementById('app').classList.contains('intake'),
      divider: !!document.querySelector('#workbench .iv-split'),
      tris: window.__view.debug.triangles, tags: window.__view.debug.tags(),
      // (the view runs under the chat: the chat is the left part of it, and most of the view is clear)
      chatLeft: document.getElementById('stage').getBoundingClientRect().left <= document.getElementById('workbench').getBoundingClientRect().left + 1
                && document.getElementById('stage').getBoundingClientRect().right < document.getElementById('workbench').getBoundingClientRect().right * .6}))()""")
    assert out["inCard"] == 0, "no second viewer in the chat card"
    assert out["onViewer"] == 1 and out["viewers"] == 1, out
    assert out["split"] and out["divider"] and out["chatLeft"], out
    assert out["tris"] == 24 and out["tags"] == ["1"], "the row's part carries its number; the grey part none"


# where on the page a part is seen: the middle of its pixels in the viewer's id pass
SEEN_AT = """(() => {
  const r = document.querySelector('.iv-parts').getBoundingClientRect(), v = window.__view.debug;
  let sx = 0, sy = 0, n = 0;
  for (let y = r.top + 2; y < r.bottom - 2; y += 6) for (let x = r.left + 2; x < r.right - 2; x += 6)
    if (v.slotAt(x, y) === __SLOT__) { sx += x; sy += y; n++; }
  return n ? [sx / n, sy / n] : null;
})()"""


def test_a_click_on_the_model_never_picks_a_part_for_a_request(live):
    # wave 5 (console D9): a click on a part of the intake's viewer once made an unseen row active, and the next clicks
    # changed which parts a size request applied to - with no row in view. The model is information only now.
    _mount_on_the_viewer(live)
    xy = live.evaluate(SEEN_AT.replace("__SLOT__", "2"))
    assert xy, "part 2 is seen on the model"
    for _ in range(3):
        live.wait_for("window.__view.debug.ready()", timeout=10)
        live.click(xy[0], xy[1])
    live.evaluate("new Promise(r => setTimeout(r, 900))")
    assert live.evaluate("window.__picks") == [], "no part is picked for a request"
    assert live.evaluate(DRAWN) == 0
    # the requests' colours stay on the model: the rail's part carries its number
    assert live.evaluate("window.__view.debug.tags()") == ["1"]


def test_the_viewer_goes_when_the_run_starts(live):
    _mount_on_the_viewer(live)
    out = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      const { endIntake } = await import('/static/js/viewer/intake_view.js');
      // what attachJob does as the mesher starts
      Stage.mount(); endIntake();
      const app = document.getElementById('app');
      return {viewers: document.querySelectorAll('#workbench .viewer').length,
              parts: document.querySelectorAll('.iv-parts').length, wb: app.classList.contains('wb'),
              split: app.classList.contains('intake'), divider: !!document.querySelector('.iv-split')};
    })()""")
    assert out == {"viewers": 0, "parts": 0, "wb": False, "split": False, "divider": False}, out


def test_a_change_typed_on_a_finished_mesh_keeps_the_mesh_on_screen(live):
    """Areen, 14 Dec: a change typed on a finished mesh swapped the mesh for the bare part, painted in a row's colour -
    the rows' parts model took the viewer over. A viewer already on screen (here a finished run's mesh) stays: the
    parts model is never mounted over it."""
    out = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      const IV = await import('/static/js/viewer/intake_view.js');
      Stage.mount();
      let wb = document.getElementById('workbench');
      if (!wb) { wb = document.createElement('div'); wb.id = 'workbench'; document.getElementById('app').appendChild(wb); }
      const mesh = document.createElement('div'); mesh.className = 'viewer mesh-viewer'; wb.appendChild(mesh);
      const done = {status: 'done', model: true, order: ['Part_1'], parts: [{id: 'Part_1', n: '1', name: ''}],
        rows: [{phrase: 0, words: 'fine on the edges', quote: 'fine on the edges', parts: ['Part_1'],
                parts_text: 'part 1', size: 'finer'}], unsure: []};
      let mounted = 0;
      const parts = {get: async () => done, model: async () => ({}),
                     host: () => IV.partsHost(), mount: async () => { mounted++; return null; },
                     drop: (el) => IV.dropPartsHost(el)};
      Stage.brief({purpose: 'structural', mesh_as: 'shell', engine: 'gmsh', user_notes: [{text: 'fine on the edges'}],
                   proceed_ask: "Here's the plan.", part_matches: done}, async () => {}, parts);
      await new Promise(r => setTimeout(r, 2000));
      return {meshShown: mesh.isConnected && !mesh.hidden, mounted,
              shown: [...wb.querySelectorAll('.viewer')].filter(v => !v.hidden).length,
              drawn: document.querySelectorAll('.iv-parts, .rc-pm-fig, .rc-pm canvas').length};
    })()""", timeout=30)
    # the mesh stays the one viewer shown, and the parts model is drawn nowhere (not even out of sight)
    assert out == {"meshShown": True, "mounted": 0, "shown": 1, "drawn": 0}, out


def test_a_flow_cards_reading_is_followed_with_nothing_drawn_and_no_finalize_button(live):
    """NOTES-CFD-1 with NOTE-18: a CFD request card with notes and no parts to name follows its reading (polled) as on
    FEA, with no Finalize notes to press; the reader's lines are the server's to say in the chat, never a hidden list."""
    out = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      Stage.mount();
      const done = {status: 'done', rows: [], unsure: [],
                    lines: ['From your notes: 5 boundary layers on the wall.', 'From your notes: at most 2 million cells.']};
      let polls = 0;
      const parts = {get: async () => { polls++; return done; }};
      Stage.brief({purpose: 'internal flow', dimensionality: '2D', engine: 'snappy', user_notes: [{text: '5 layers, under 2M cells'}],
                   proceed_ask: "Here's the plan. Press Proceed on the card to start it.", part_matches: {status: 'reading'}}, null, parts);
      await new Promise(r => setTimeout(r, 3200));
      return {polls, btn: document.querySelectorAll('.rc-fin-btn').length, drawn: __DRAWN__,
              said: [...document.querySelectorAll('#cc .im .txt')].map(t => t.textContent.trim()).pop()};
    })()""".replace("__DRAWN__", DRAWN), timeout=30)
    assert out["polls"] >= 1 and out["btn"] == 0 and out["drawn"] == 0, out
    assert out.get("said") is None, "the plan step is never asked twice, as on FEA"
