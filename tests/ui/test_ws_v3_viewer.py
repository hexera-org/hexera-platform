# Responsibility: Verify the v3 Viewer (v2 mocks c / c2 / c3, approved 21 Dec) in a real browser on a real FEA mesh:
#                 the measure picker on the card's heading lists the build's own measures (the quality route) and
#                 recolours the mesh, the heading naming the choice; the long thin bar's limit mark sits where the data
#                 puts it; a worst area's row selects that place and never moves the camera; a measure where higher is
#                 worse is red on its high side; the one ramp is amber up to the limit and red only past it.
# Boundaries: the shipped viewer.js and shape_ramp.js; the payload is the worker's own (engines/fea_view_quality over a
#             gmsh bracket) and the quality route's answers are render/quality_metrics' own. Only the network is stood in.
from __future__ import annotations

import base64
import json

import numpy as np
import pytest
from _v3_viewer_kit import bracket_payload, open_viewer, quality_answers
from conftest import assert_clean

pytestmark = pytest.mark.ui

JOB = "v3view"
H = f"window._vdbg['{JOB}:heat']"


@pytest.fixture
def bracket(live):
    # the 5 mm bracket, with the user's typed "aspect ratio under 3" (a measure where higher is worse, faces past it)
    surf_json = bracket_payload(5.0, 3.0)
    surf = json.loads(surf_json)
    q = quality_answers(surf)
    open_viewer(live, JOB, surf_json, q)
    return surf, q


def _heading(live) -> str:
    return live.evaluate(f"document.querySelector('#viewer-{JOB} .rp-card .rp-pick .rp-pick-l').textContent")


def _open_menu(live) -> list:
    live.evaluate(f"document.querySelector('#viewer-{JOB} .rp-card .rp-pick').click(); true")
    live.wait_for(f"{H}.menu()", timeout=10, what="the measure list")
    return live.evaluate(f"{H}.menu()")


def _click_row(live, key: str) -> None:
    live.evaluate(f"document.querySelector('#viewer-{JOB} .rp-menu .rm-row[data-key=\"{key}\"]').click(); true")
    live.wait_for(f"{H}.active() === '{key}'", timeout=15, what=f"the mesh coloured by {key}")
    live.settle(0.2)


def _values(field: dict, key: str) -> dict:
    return {p: np.frombuffer(base64.b64decode(row[f"{key}_b64"]), dtype="<f4") for p, row in field["patches"].items()}


def _face(vals: dict, test) -> tuple[str, int, float]:
    for p, a in vals.items():
        hit = np.flatnonzero(test(a))
        if len(hit):
            return p, int(hit[0]), float(a[hit[0]])
    raise AssertionError("no face matches")


def _colour(live, patch: str, cid: int) -> list:
    return live.evaluate(f"{H}.colorOf('{patch}', {cid})")


def _red(c) -> bool:
    return c[0] > 120 and c[0] > 2.2 * c[1] and c[0] > 2.2 * c[2]


def _amber(c) -> bool:
    return c[0] > 180 and 120 < c[1] < 200 and c[2] < 130


# ------------------------------------------------------------------------------------------------- the picker


def test_the_picker_lists_the_builds_measures_and_recolours(live, bracket):
    surf, q = bracket
    listed = q[""]["metrics"]
    assert _heading(live) == "Element shape"
    rows = _open_menu(live)
    keys = [r["key"] for r in rows]
    # every measure the build has, those with a limit first then the sizes, each once - and the size this page measures
    with_limit = [e["key"] for e in listed if e["better"] and e["limit"] is not None]
    sizes = [e["key"] for e in listed if not (e["better"] and e["limit"] is not None)]
    assert keys[:len(with_limit)] == with_limit, keys
    assert keys[len(with_limit):len(with_limit) + len(sizes)] == sizes, keys
    assert keys[len(with_limit) + len(sizes):] == ["size"], keys
    # each in the route's own words, with its worst from the route's range
    by = {e["key"]: e for e in listed}
    for r in rows:
        if r["key"] in by:
            assert r["label"] == by[r["key"]]["label"], r
    sj = next(r for r in rows if r["key"] == "scaled_jacobian")
    sj_min = by["scaled_jacobian"]["range"]["min"]
    assert sj["worst"] == f"worst {float(f'{sj_min:.3g}'):g}", sj
    # nothing colours the mesh yet: no row is on, and no "Part colours"
    assert not any(r["on"] for r in rows) and None not in keys

    # a measure the payload does not carry: asked for by key, then the mesh wears it and the heading names it
    _click_row(live, "max_dihedral")
    assert "max_dihedral" in live.evaluate("window.__qualityAsks"), live.evaluate("window.__qualityAsks")
    assert _heading(live) == "Largest angle between faces"
    assert live.evaluate(f"{H}.menu()") is None              # the list shut on the choice
    assert live.evaluate(f"!!document.querySelector('#viewer-{JOB} .v-key.kb')")
    # the card under the heading is that measure's: its worst and its limit
    big = live.evaluate(f"document.querySelector('#viewer-{JOB} .rp-card .rc-big').textContent")
    assert "limit 170" in big, big

    # back to the element shape from the list: the row is on, then Part colours lets the mesh go plain
    rows = _open_menu(live)
    assert [r["key"] for r in rows if r["on"]] == ["max_dihedral"] and rows[-1]["key"] is None, rows
    _click_row(live, "scaled_jacobian")
    assert _heading(live) == "Element shape"
    _open_menu(live)
    live.evaluate(f"document.querySelector('#viewer-{JOB} .rp-menu .rm-part').click(); true")
    live.wait_for(f"{H}.active() === null", what="the parts' own colours")
    assert _heading(live) == "Element shape"                 # the card still names the element shape
    assert_clean(live, "the measure picker")


def test_the_picker_closes_on_escape_and_outside(live, bracket):
    _open_menu(live)
    live.press("Escape", vk=27)
    live.wait_for(f"{H}.menu() === null", what="the list shut by Esc")
    _open_menu(live)
    live.evaluate(f"document.getElementById('v-canvas-{JOB}').dispatchEvent(new PointerEvent('pointerdown', {{bubbles: true}})); true")
    live.wait_for(f"{H}.menu() === null", what="the list shut by a press outside")


def test_a_pure_hex_mesh_offers_only_its_own_measures(live, tmp_path):
    # a flow mesh of hexahedra (the snappy reader's own payload): no tetrahedron's measure is offered
    from test_heatmap import _payload
    surf = _payload(tmp_path)
    q = quality_answers(surf)
    open_viewer(live, JOB, json.dumps(surf), q)
    # in the workspace a mesh without an element shape shows its first measure with a limit on the card
    keys = [r["key"] for r in _open_menu(live)]
    assert not {"scaled_jacobian", "min_dihedral", "max_dihedral", "min_face_angle"} & set(keys), keys
    assert {e["key"] for e in q[""]["metrics"]} <= set(keys), keys
    _click_row(live, keys[0])
    assert live.evaluate(f"!!document.querySelector('#viewer-{JOB} .v-key.kb')")
    assert_clean(live, "a pure-hex mesh's picker")


# ------------------------------------------------------------------------------------------------- the bar


def _bar(live) -> dict:
    return live.evaluate(f"""(() => {{ const k = document.querySelector('#viewer-{JOB} .v-key.kb');
      const t = (s) => [...k.querySelectorAll(s)].map((e) => ({{t: e.textContent, at: parseFloat(e.style.bottom)}}));
      const r = k.getBoundingClientRect(), c = document.getElementById('v-canvas-{JOB}').getBoundingClientRect();
      return {{lo: parseFloat(k.dataset.lo), hi: parseFloat(k.dataset.hi), ends: t('.ticks .end'), lim: t('.ticks .lim'), round: t('.ticks .t'), mark: parseFloat(k.querySelector('.bar > i').style.bottom),
               bg: k.querySelector('.bar').style.background, name: k.querySelector('.kb-name').textContent,
               h: r.height, ch: c.height, w: r.width}}; }})()""")


def _stops(bg: str) -> list:
    import re
    return [(tuple(int(x) for x in m.group(1).split(",")), float(m.group(2)))
            for m in re.finditer(r"rgb\(([\d, ]+)\)\s+([\d.]+)%", bg)]


def test_the_bar_marks_the_limit_where_the_data_puts_it(live, bracket):
    surf, q = bracket
    by = {e["key"]: e for e in q[""]["metrics"]}
    live.evaluate(f"{H}.choose('scaled_jacobian')")
    live.wait_for(f"{H}.active() === 'scaled_jacobian'")
    b = _bar(live)
    # long and thin: most of the canvas tall, a few px wide; the name along it
    assert b["h"] > 0.5 * b["ch"] and b["name"].startswith("Element shape") and "1 is ideal" in b["name"], b
    # 0 at the foot, 1 at the top (a 0-1 measure where 1 is ideal), the limit at its own height
    assert [(e["t"], e["at"]) for e in b["ends"]] == [("1", 100.0), ("0", 0.0)], b
    lim = by["scaled_jacobian"]["limit"]
    assert b["lim"][0]["t"] == "0.10" and abs(b["mark"] - 100 * lim) < 0.11 and abs(b["lim"][0]["at"] - 100 * lim) < 0.11, b
    # round numbers between, and red only under the limit: the foot red, the stop just over the limit amber
    assert [r["t"] for r in b["round"]] == ["0.25", "0.50", "0.75"], b
    st = _stops(b["bg"])
    assert _red(st[0][0]) and all(not _red(c) for c, at in st if at > 100 * lim + 0.01), st

    # a measure where higher is worse (the largest angle between faces): the ends are the data's, red at the top
    live.evaluate(f"{H}.choose('max_dihedral')")
    live.wait_for(f"{H}.active() === 'max_dihedral'", timeout=15)
    b = _bar(live)
    lo, hi, lim, rg = b["lo"], b["hi"], by["max_dihedral"]["limit"], by["max_dihedral"]["range"]
    # the bar spans the measure's own values (taking in the limit), lowest at the foot
    assert lo <= lim <= hi and lo <= rg["min"] + 1 and hi >= min(rg["max"], lim) - 1, (b, rg)
    want = 100 * (lim - lo) / (hi - lo)
    assert abs(b["mark"] - want) < 0.06 and b["lim"][0]["t"] == "170°", (b, want)
    # each end said is the data's own number at its own end
    for e in b["ends"]:
        assert abs(float(e["t"].rstrip("°")) - (hi if e["at"] == 100 else lo)) < 1, b
    st = _stops(b["bg"])
    assert _red(st[-1][0]) and all(not _red(c) for c, at in st if at < want - 0.1), st
    assert_clean(live, "the colour bar")


# ------------------------------------------------------------------------------------------------- the worst areas


def test_a_worst_area_click_selects_it_and_never_moves_the_camera(live, bracket):
    live.evaluate(f"{H}.choose('scaled_jacobian')")
    live.wait_for(f"{H}.active() === 'scaled_jacobian' && {H}.areas().length > 0", what="the worst areas")
    rows = live.evaluate(f"document.querySelectorAll('#viewer-{JOB} .rp-card .v-area').length")
    assert 0 < rows <= 5
    before = live.evaluate(f"{H}.camera()")
    live.evaluate(f"document.querySelector('#viewer-{JOB} .rp-card .v-area').click(); true")
    live.settle(1.5)                                          # longer than any glide (FLY_MS 1000)
    got = live.evaluate(f"""({{cam: {H}.camera(), sel: {H}.selection(), flying: {H}.flying(),
      pressed: document.querySelector('#viewer-{JOB} .rp-card .v-area').getAttribute('aria-pressed')}})""")
    assert got["cam"] == before, (got["cam"], before)
    assert not got["flying"] and got["pressed"] == "true", got
    assert got["sel"]["key"].startswith("area:scaled_jacobian:") and (got["sel"]["outlined"] + got["sel"]["points"]) > 0, got
    # the same row again lets it go - and the camera still has not moved
    live.evaluate(f"document.querySelector('#viewer-{JOB} .rp-card .v-area').click(); true")
    live.settle(1.5)
    assert live.evaluate(f"{H}.selection()") is None
    assert live.evaluate(f"{H}.camera()") == before
    assert_clean(live, "a worst area chosen")


def _in_place(live, click: str, release_by_esc: bool) -> dict:
    """Click `click` (a JS expression for the element), check it chose elements in place - outlined or ringed, the rest
    dimmed, nothing flying, the camera exactly as it was - then release it (Esc, or the same click again) and check
    the camera still has not moved. Returns the selection."""
    before = live.evaluate(f"{H}.camera()")
    live.evaluate(f"({click}).click(); true")
    live.settle(1.5)                                          # longer than any glide (FLY_MS 1000)
    got = live.evaluate(f"({{cam: {H}.camera(), sel: {H}.selection(), flying: {H}.flying(),"
                        f" hint: document.getElementById('v-hint-{JOB}').textContent}})")
    assert got["cam"] == before and got["flying"] is False, (got, before)
    assert got["sel"] and (got["sel"]["outlined"] + got["sel"]["points"]) > 0 and "Esc to go back" in got["hint"], got
    if release_by_esc:
        live.press("Escape", vk=27)
    else:
        live.evaluate(f"({click}).click(); true")
    live.settle(1.5)
    assert live.evaluate(f"{H}.selection()") is None
    assert live.evaluate(f"{H}.camera()") == before
    return got["sel"]


def test_a_histogram_bar_click_chooses_its_elements_and_never_moves_the_camera(live, bracket):
    live.evaluate(f"{H}.choose('scaled_jacobian')")
    live.wait_for(f"{H}.active() === 'scaled_jacobian'")
    s = live.evaluate(f"{H}.spread('scaled_jacobian')")
    assert s and any(s["counts"]), s
    i = max(k for k, c in enumerate(s["counts"]) if c)        # a bar that holds elements
    bar = f"document.querySelector('#viewer-{JOB} .rp-card .v-hist .hb[data-i=\"{i}\"]')"
    sel = _in_place(live, bar, release_by_esc=True)
    assert sel["key"] == f"bar:scaled_jacobian:{i}", sel
    sel = _in_place(live, bar, release_by_esc=False)          # and a second click on the bar releases it
    assert_clean(live, "a histogram bar chosen in place")


def test_a_typed_limit_row_click_chooses_its_elements_and_never_moves_the_camera(live):
    # the user's own limits on tetrahedra (test_typed_limits' payload: the worker's rows, linked as the route links them)
    from test_typed_limits import _fea_tets
    surf, rep = _fea_tets()
    open_viewer(live, JOB, json.dumps(surf), quality_answers(surf))
    live.evaluate(f"document.querySelector('#viewer-{JOB} .rp-notes').open = true; true")
    row = f"document.querySelector('#viewer-{JOB} button.rp-past[data-row=asked_r1]')"
    sel = _in_place(live, row, release_by_esc=True)
    assert sel["key"] == "asked_r1" and sel["points"] == rep[0]["outside"], sel
    _in_place(live, row, release_by_esc=False)
    # the corner-angle row (no map colours it: its elements are ringed) - in place as well
    _in_place(live, f"document.querySelector('#viewer-{JOB} button.rp-past[data-row=asked_r2]')", release_by_esc=True)
    assert_clean(live, "a typed-limit row chosen in place")


def test_no_places_no_list(live, tmp_path):
    # a mesh of perfect cubes: nothing near any limit, so no worst-area list at all
    from test_heatmap import _payload
    surf = _payload(tmp_path, shear=0.0)
    open_viewer(live, JOB, json.dumps(surf), quality_answers(surf))
    live.evaluate(f"{H}.choose({H}.cardMeasure())")
    live.settle(0.3)
    assert live.evaluate(f"document.querySelectorAll('#viewer-{JOB} .rp-card .v-area').length") == 0


# ------------------------------------------------------------------------------------------------- the ramp


def test_higher_is_worse_is_red_on_its_high_side_and_lower_is_worse_on_its_low_side(live, bracket):
    surf, q = bracket
    pats = surf["quality_fields"]["patches"]
    vals = lambda k: {p: np.frombuffer(base64.b64decode(r[k + "_b64"]), dtype="<f4")   # noqa: E731
                      for p, r in pats.items() if k + "_b64" in r}
    # aspect ratio, the user's limit 3 (higher is worse; the route says red "above"): red over 3, amber just under it
    assert next(e for e in q[""]["metrics"] if e["key"] == "aspect_ratio")["past"] == "above"
    _open_menu(live)
    _click_row(live, "aspect_ratio")
    ar = vals("aspect_ratio")
    past, near, calm = (_face(ar, lambda a: a > 3.05), _face(ar, lambda a: (a > 2.85) & (a <= 3.0)),
                        _face(ar, lambda a: a < 1.3))
    assert _red(_colour(live, *past[:2])), past
    assert _amber(_colour(live, *near[:2])) and not _red(_colour(live, *near[:2])), (near, _colour(live, *near[:2]))
    assert not _red(_colour(live, *calm[:2])) and not _amber(_colour(live, *calm[:2])), calm

    # the element shape (lower is worse; "below"): red under 0.10, amber just over it, calm when good
    live.evaluate(f"{H}.choose('scaled_jacobian')")
    live.wait_for(f"{H}.active() === 'scaled_jacobian'")
    sj = vals("scaled_jacobian")
    low, good = _face(sj, lambda a: a < 0.1), _face(sj, lambda a: a > 0.85)
    assert _red(_colour(live, *low[:2])), low
    assert not _red(_colour(live, *good[:2])) and not _amber(_colour(live, *good[:2])), good

    # a measure asked for by key (not in the payload) where higher is worse: no surface face passes its limit, so
    # none is red; its worst faces warm toward amber
    _open_menu(live)
    _click_row(live, "max_dihedral")
    md = _values(q["max_dihedral"]["field"], "max_dihedral")
    worst = max(((p, int(a.argmax()), float(a.max())) for p, a in md.items()), key=lambda x: x[2])
    assert worst[2] < 170 and not _red(_colour(live, *worst[:2])), worst


def test_the_ramp_is_amber_just_inside_the_limit_and_red_past_it(live):
    got = live.evaluate("""(async () => {
      const R = await import('/static/js/workspace/compare/shape_ramp.js');
      const at = (rp, v) => { const o = [0, 0, 0]; rp.color(v, o, 0); return o.map(Math.round); };
      // the element shape (lower is worse, limit 0.10): held turned over, as the Viewer and Compare both hold it
      const sj = R.flipFor({limit: 0.1, low: true, best: 1, min: 0.02});
      const a = R.shapeRamp(sj);
      // aspect ratio (higher is worse, limit 5, from 1)
      const ar = R.flipFor({limit: 5, max: 12, floor: 1});
      const b = R.shapeRamp(ar);
      return {sjIn: at(a, sj.flip(0.101)), sjAt: at(a, sj.flip(0.1)), sjPast: at(a, sj.flip(0.099)), sjFar: at(a, sj.flip(0.02)),
              sjGood: at(a, sj.flip(0.95)), arIn: at(b, 4.98), arPast: at(b, 5.02), arGood: at(b, 1.2)};
    })()""")
    assert _amber(got["sjIn"]) and _amber(got["sjAt"]), got
    assert _red(got["sjPast"]) and _red(got["sjFar"]), got
    assert not _red(got["sjGood"]) and not _amber(got["sjGood"]), got
    assert _amber(got["arIn"]) and _red(got["arPast"]) and not _red(got["arGood"]), got
