# Responsibility: Verify the part panel before the mesh (chat flow, 20 Dec; ~/chatflow/DESIGN.md "Part panel") in a real
# browser: the same glass card as the result panel (one class, one look); the part's name and FEA chip; Size with its
# unit in it; Parts only for more than one; the clean check as one line with its detail behind an expander; the
# thinnest wall; Features - fillets, holes, sharp inside corners, notches - each a row with its count and range that
# opens its places and lights them on the part, kinds with none found never drawn; a small reading status on the panel
# while the part is still read. And what is gone: the Unit row, "Mesh size", the corner and contact footnotes, and the
# whole "Your model" section. A screenshot of the panel is saved (~/chatflow/shots/part_panel.png).
# Boundaries: the skin and the wall map are the server's own builders on a made-up block; the FEA view is the server's
# shape, built here. Only the network is stood in for.
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from _shots import screenshot, set_viewport
from conftest import assert_clean
from test_geometry_stage_health import _clean, _skin
from test_geometry_stage_thickness import _thickness

pytestmark = pytest.mark.ui

VIEWER_JS = Path(__file__).parents[2] / "apps" / "console" / "public" / "static" / "js" / "viewer" / "viewer.js"


def _spot(i: int, kind: str, shape: str, at, face: str, **size) -> dict:
    return {"id": f"H{i}", "type": kind, "shape": shape, "at_mm": at, "faces": [face], **size}


#: the block's places: 3 fillets (r 1.5 to 4 mm), 2 holes (r 3 mm), 1 sharp inside corner (90°) - and no notch
SPOTS = [_spot(1, "fillet", "fillet", [20.0, 0.0, 100.0], "Face_1", radius_mm=1.5),
         _spot(2, "fillet", "fillet", [60.0, 0.0, 100.0], "Face_1", radius_mm=4.0),
         _spot(3, "fillet", "fillet", [100.0, 0.0, 100.0], "Face_3", radius_mm=2.0),
         _spot(4, "hole", "hole", [140.0, 50.0, 100.0], "Face_2", radius_mm=3.0),
         _spot(5, "hole", "hole", [170.0, 50.0, 100.0], "Face_2", radius_mm=3.0),
         _spot(6, "sharp_corner", "inside corner", [200.0, 100.0, 0.0], "Face_4", angle_deg=90.0, capped=True)]


def _check(*, bodies: int = 1, measured: bool = True, progress: dict | None = None) -> dict:
    counts: dict[str, int] = {}
    for h in SPOTS:
        counts[h["type"]] = counts.get(h["type"], 0) + 1
    measure = {"measured": True, "basis": "cad", "thickness_min_mm": 1.2, "thickness_face": "Face_1",
               "hot_spots": SPOTS, "counts": {**counts, "notch": 0}, "more": 0, "summary": "6 hot spots",
               "notes": [], "contacts": 3, "refine_words": "refined automatically"}
    return {"status": "ready", "named": True, "skin": True, "route": "fea", "pictures": [],
            "progress": progress or {"state": "done", "live": False, "current": "Checked in 12 s"},
            "proposal": {"part": "bracket", "input_kind": "solid-body", "size_mm": [200.0, 100.0, 100.0], "unit": "mm",
                         "unit_basis": "file", "notes": [], "openings": [], "faces": [], "holes": []},
            "fea": {"question": "Is this your part and are the units right?", "bodies": bodies, "pieces": bodies,
                    "clean": False, "clean_summary": "238 gaps in the CAD", "single_part_only": "", "can_proceed": True,
                    "clean_short": "238 gaps in the CAD",
                    "clean_details": ["238 gaps between faces, the widest 0.02 mm - we'll still try"],
                    "file_notes": ["2 curves carried as their triangles."],
                    "warnings": [], "measure": measure if measured else None, "plan": None}}


def _open(live, sid: str, check: dict) -> None:
    live.evaluate("""(async () => {
      const SKIN = __SKIN__, THICK = __THICK__, HEALTH = __HEALTH__, CHECK = __CHECK__;
      const json = (b) => Promise.resolve(new Response(JSON.stringify(b), {status: 200, headers: {'Content-Type': 'application/json'}}));
      window.__asked = [];
      const real = window.fetch.bind(window);
      window.fetch = (u, o) => {
        const s = String(u);
        window.__asked.push(s);
        if (s.includes('/geometry/__S__/check/skin')) return json(SKIN);
        if (s.includes('/geometry/__S__/check/edge-health')) return json(HEALTH);
        if (s.includes('/geometry/__S__/check/thickness')) return json(THICK);
        return real(u, o);
      };
      const { openGeometryStage } = await import('/static/js/viewer/geometry_stage.js');
      window.__stage = await openGeometryStage('__S__', CHECK, async () => ({message: ''}),
        {anchorEl: document.getElementById('stage'), fallback: () => { window.__fellBack = true; }});
    })()""".replace("__SKIN__", json.dumps(_skin())).replace("__THICK__", json.dumps(_thickness()))
       .replace("__HEALTH__", json.dumps(_clean())).replace("__CHECK__", json.dumps(check))
       .replace("__S__", sid), timeout=60)
    live.wait_for(f"window._vdbg && window._vdbg['gstage:{sid}']", timeout=90, what="the FEA stage")


def _panel(live, sid: str) -> dict:
    return live.evaluate(f"""(() => {{
      const root = document.querySelector('#gstage-{sid} .fea-panel'), txt = (e) => e ? e.textContent.replace(/\\s+/g, ' ').trim() : null;
      const shown = (e) => !!e && !e.closest('[hidden]') && e.getClientRects().length > 0;
      // what a row shows (its words as read: each shown piece, spaced; an expander's detail is not shown)
      const said = (e) => {{ const w = document.createTreeWalker(e, NodeFilter.SHOW_TEXT), out = [];
        for (let n = w.nextNode(); n; n = w.nextNode()) if (shown(n.parentElement) && n.textContent.trim()) out.push(n.textContent.trim());
        return out.join(' '); }};
      const rows = Object.fromEntries([...root.querySelectorAll('.fea-facts .rc-row')].filter(shown)
        .map((r) => [txt(r.querySelector('.rc-k')), said(r.querySelector('.rc-v'))]));
      const groups = [...root.querySelectorAll('.fea-spot-group')].map((g) => [txt(g.querySelector('.fea-grp-t')),
        Number(txt(g.querySelector('.fea-spot-n'))), txt(g.querySelector('.fea-spot-sum'))]);
      const status = root.querySelector('.fea-reading');
      return {{title: txt(root.querySelector('.fea-title')), chip: txt(root.querySelector('.fea-tag')), rows, groups,
               text: txt(root), html: root.innerHTML, status: shown(status) ? txt(status) : '',
               features: txt(root.querySelector('.fea-sec-spots .fea-sec-title'))}}; }})()""")


def test_the_part_panel_is_the_result_panels_glass_and_says_only_what_an_engineer_needs(live):
    set_viewport(live)
    sid = "cfpanel"
    _open(live, sid, _check())
    s = _panel(live, sid)
    assert s["title"] == "bracket" and s["chip"] == "FEA"
    # the key facts, in the panel's words: Size with the unit in it, one Check line, the thinnest wall
    assert s["rows"] == {"Size": "200 × 100 × 100 mm", "Check": "⚠ 238 gaps in the CAD", "Thinnest wall": "1.2 mm on face 1"}
    # ...and nothing that was removed: no Unit row, no Parts at one part, no mesh size, no footnotes, no "Your model"
    assert "Unit" not in s["rows"] and "Parts" not in s["rows"]
    for gone in ("Mesh size", "Read as", "refinement stops", "where parts touch", "Your model", "refined automatically",
                 "capped", "Hot spots"):
        assert gone not in s["text"], gone
    assert "ms-card" not in s["html"] and "fea-plan" not in s["html"]
    # FEATURES: one row per kind found, with its count and range, in the engineer's order; no notch row (0 found)
    assert s["features"] == "Features"
    assert s["groups"] == [["Fillets", 3, "r 1.5 – 4 mm"], ["Holes", 2, "r 3 mm"], ["Sharp inside corners", 1, "90°"]]
    assert "Notches" not in s["text"]
    # THE GLASS: the result panel's own class and look (refit.css .v-glass), a card floating over the canvas's right as
    # on the mesh view (Areen, live 21 Dec: no slab behind the glass; the part is framed in the gap beside it)
    look = live.evaluate(f"""(() => {{
      const bar = document.querySelector('#gstage-{sid} > .v-bar'), cs = getComputedStyle(bar);
      const probe = document.createElement('div'); probe.className = 'viewer'; probe.innerHTML = '<div class="v-bar v-glass"></div>';
      document.getElementById('workbench').appendChild(probe);
      const ref = getComputedStyle(probe.firstElementChild);
      const pick = (c) => [c.backdropFilter, c.backgroundImage, c.borderTopLeftRadius, c.boxShadow];
      const out = {{glass: bar.classList.contains('v-glass'), same: JSON.stringify(pick(cs)) === JSON.stringify(pick(ref)),
                   blur: cs.backdropFilter, radius: cs.borderTopLeftRadius,
                   over: bar.getBoundingClientRect().right <= document.querySelector('#gstage-{sid} > .v-canvas').getBoundingClientRect().right + 1
                     && bar.getBoundingClientRect().left > document.querySelector('#gstage-{sid} > .v-canvas').getBoundingClientRect().left}};
      probe.remove(); return out; }})()""")
    assert look["glass"] and look["same"], look
    assert "blur(26px)" in look["blur"] and look["radius"] == "14px" and look["over"], look
    assert 'class="v-bar v-glass"' in VIEWER_JS.read_text(), "the result panel no longer wears the shared glass class"
    shot = screenshot(live, "part_panel.png", f"#gstage-{sid} > .v-bar")
    screenshot(live, "part_panel_page.png")
    assert shot.stat().st_size > 5000
    assert_clean(live, "the part panel")


def test_the_check_line_opens_its_detail_and_a_feature_row_lights_its_places(live):
    sid = "cfpanelx"
    _open(live, sid, _check())
    # the check: one line; its detail (the check's words and what reading the file said) behind the expander
    got = live.evaluate(f"""(() => {{
      const c = document.querySelector('#gstage-{sid} .fea-clean'), more = c.querySelector('.fea-clean-more');
      const before = more.hidden; c.querySelector('.fea-clean-btn').click();
      return [before, more.hidden, more.textContent.replace(/\\s+/g, ' ').trim()]; }})()""")
    assert got[0] is True and got[1] is False
    assert "widest 0.02 mm" in got[2] and "2 curves carried as their triangles." in got[2]
    # a feature row: its places hidden until it is opened; opened, they are listed and their marks and faces light
    live.wait_for(f"window._vdbg['gstage:{sid}'].thickness()", timeout=30, what="the wall map (the face map)")
    marks = f"""(() => {{ window._vdbg['gstage:{sid}'].marks();
      return [...document.querySelectorAll('#gstage-{sid} .fea-spot')].filter((m) => m.style.display !== 'none').map((m) => m.dataset.spot).sort(); }})()"""
    assert live.evaluate(marks) == []
    assert live.evaluate(f"window._vdbg['gstage:{sid}'].lit()") == []
    live.evaluate(f"""document.querySelector('#gstage-{sid} .fea-spot-group[data-type="fillet"] .fea-grp-btn').click()""")
    rows = live.evaluate(f"""[...document.querySelectorAll('#gstage-{sid} .fea-spot-group[data-type="fillet"] .fea-spot-row')]
      .filter((r) => !r.closest('[hidden]')).map((r) => [...r.children].map((c) => c.textContent.trim()).join(' '))""")
    assert rows == ["H1 fillet · r 1.5 mm", "H2 fillet · r 4 mm", "H3 fillet · r 2 mm"]
    assert live.evaluate(marks) == ["H1", "H2", "H3"]
    assert sorted(live.evaluate(f"window._vdbg['gstage:{sid}'].lit()")) == ["Face_1", "Face_3"]
    # a row pointed at says which place it is on the part; closed again, nothing stays lit
    live.evaluate(f"""document.querySelector('#gstage-{sid} .fea-spot-row[data-spot="H2"]').dispatchEvent(new MouseEvent('mouseenter'))""")
    assert live.evaluate(f"""(() => {{ window._vdbg['gstage:{sid}'].marks();
      const l = document.querySelector('#gstage-{sid} .fea-spot[data-spot="H2"] .vm-l'); return getComputedStyle(l).display !== 'none'; }})()""")
    live.evaluate(f"""document.querySelector('#gstage-{sid} .fea-spot-row[data-spot="H2"]').dispatchEvent(new MouseEvent('mouseleave'))""")
    live.evaluate(f"""document.querySelector('#gstage-{sid} .fea-spot-group[data-type="fillet"] .fea-grp-btn').click()""")
    assert live.evaluate(f"window._vdbg['gstage:{sid}'].lit()") == []
    assert live.evaluate(marks) == []
    assert_clean(live, "the part panel's expanders")


def test_parts_show_only_for_more_than_one_and_a_unit_said_in_the_chat_moves_every_length(live):
    sid = "cfpanelp"
    _open(live, sid, _check(bodies=3))
    assert _panel(live, sid)["rows"]["Parts"] == "3"
    # "it's in inches" (the file's numbers are inches): the size, the wall and every feature's range are said in it
    live.evaluate("window.__stage.update({proposal: {unit: 'in', unit_basis: 'user_confirmed'}})")
    s = _panel(live, sid)
    assert s["rows"]["Size"] == "200 × 100 × 100 in", s["rows"]
    assert s["rows"]["Thinnest wall"] == "1.2 in on face 1", s["rows"]
    assert s["groups"][1] == ["Holes", 2, "r 3 in"]
    assert_clean(live, "a three-part panel")


def test_a_small_status_says_the_part_is_still_read_on_the_panel_and_goes_when_it_is(live):
    sid = "cfpanelr"
    reading = {"state": "running", "live": True, "current": "Measuring the walls and hot spots…"}
    _open(live, sid, _check(measured=False, progress=reading))
    s = _panel(live, sid)
    assert s["status"] == "Measuring the walls and hot spots…"
    assert s["groups"] == [] and "Thinnest wall" not in s["rows"]
    # nothing about it in the chat
    chat = live.evaluate("document.getElementById('cc') ? document.getElementById('cc').textContent : ''")
    assert "Measuring the walls" not in chat
    # the measurement lands: the status goes, the features come
    done = copy.deepcopy(_check())
    live.evaluate(f"window.__stage.update({json.dumps(done)})")
    s = _panel(live, sid)
    assert s["status"] == "" and len(s["groups"]) == 3 and s["rows"]["Thinnest wall"] == "1.2 mm on face 1"
    assert_clean(live, "the reading status")


def test_a_confirm_taken_before_the_measurement_lands_still_redraws_the_panel_when_it_does(live):
    """The stage sends the facts on by itself while the walls and hot spots are still measured, and the server takes
    them; the measurement lands polls later. The watch (composer.watchGeometryCheck) goes on after the confirm and the
    panel follows: the thinnest wall and the features drawn, the reading status gone - never "Measuring…" for good."""
    sid = "cfpanelwatch"
    reading = {"state": "running", "live": True, "current": "Measuring the walls and hot spots…"}
    live.evaluate("""(async () => {
      const SKIN = __SKIN__, THICK = __THICK__, HEALTH = __HEALTH__, EARLY = __EARLY__, LATE = __LATE__;
      const real = window.fetch.bind(window);
      const json = (x) => Promise.resolve(new Response(JSON.stringify(x), {status: 200, headers: {'Content-Type': 'application/json'}}));
      const W = window.__W = {polls: 0, confirms: 0, landed: false, done: false};
      window.fetch = (u, o) => {
        const s = String(u);
        if (s.includes('/geometry/__S__/check/skin')) return json(SKIN);
        if (s.includes('/geometry/__S__/check/edge-health')) return json(HEALTH);
        if (s.includes('/geometry/__S__/check/thickness')) return json(THICK);
        if (s.includes('/geometry/__S__/check/confirm')) { W.confirms++; return json({ok: true, message: 'confirmed', next: null}); }
        if (s.endsWith('/geometry/__S__/check')) { W.polls++;
          const d = W.landed ? LATE : EARLY;
          return json(W.confirms ? {...d, confirmed: {fea_mesh_as: 'solid'}} : d); }
        return real(u, o);
      };
      const { openGeometryStage } = await import('/static/js/viewer/geometry_stage.js');
      const c = await import('/static/js/shell/composer.js');
      const st = await import('/static/js/core/state.js');
      c.configureComposer({
        notice: {show() {}, clear() {}}, chat() {}, checkProgress() {},
        geometryCheck: async (sid, d, confirm) => openGeometryStage(sid, d, confirm,
          {anchorEl: document.getElementById('stage'), fallback: () => {}}),
      });
      st.set.sessionId('__S__');
      c.watchGeometryCheck('__S__').then(() => { W.done = true; });
    })()""".replace("__SKIN__", json.dumps(_skin())).replace("__THICK__", json.dumps(_thickness()))
       .replace("__HEALTH__", json.dumps(_clean()))
       .replace("__EARLY__", json.dumps({**_check(measured=False, progress=reading), "opus": True}))
       .replace("__LATE__", json.dumps({**_check(), "opus": True})).replace("__S__", sid), timeout=60)
    live.wait_for(f"window._vdbg && window._vdbg['gstage:{sid}']", timeout=90, what="the FEA stage")
    live.wait_for("window.__W.confirms >= 1", timeout=20, what="the facts sent on by themselves while still measured")
    s = _panel(live, sid)
    assert s["status"] == "Measuring the walls and hot spots…" and s["groups"] == [], s
    assert "Thinnest wall" not in s["rows"] and "Still measuring" not in s["text"], s
    # confirmed, the watch goes on: the measurement lands a few polls later and the panel follows
    polls = live.evaluate("window.__W.polls")
    live.wait_for(f"window.__W.polls >= {polls + 1}", timeout=20, what="the watch going on after the confirm")
    assert not live.evaluate("window.__W.done"), "the watch stopped at the confirm"
    live.evaluate("window.__W.landed = true")
    live.wait_for(f"!!document.querySelector('#gstage-{sid} .fea-spot-group')", timeout=20, what="the features drawn")
    live.wait_for(f"document.querySelector('#gstage-{sid} .fea-reading').hidden", timeout=20, what="the status gone")
    s = _panel(live, sid)
    assert s["rows"]["Thinnest wall"] == "1.2 mm on face 1", s["rows"]
    assert s["groups"] == [["Fillets", 3, "r 1.5 – 4 mm"], ["Holes", 2, "r 3 mm"], ["Sharp inside corners", 1, "90°"]]
    assert live.evaluate("window.__W.confirms") == 1
    # everything it waited on in, the watch stops by itself
    live.wait_for("window.__W.done === true", timeout=30, what="the watch to stop once the panel is whole")
    assert_clean(live, "the measurement after the confirm")
