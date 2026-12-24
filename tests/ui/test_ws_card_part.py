# Responsibility: Verify the part's own rows on the plan's card in the shipped page on ?mock=1 (22 Dec: everything
#   configurable is on the card): the unit, the file, the flow, the reference length, the openings, and the direction
#   and far field with their defaults, drawn from application/card_part's own rows; an edit of one lights Save, holds
#   Proceed and is posted as its op; a card that waits for its inlet and outlet stays open with the rows to set them; a
#   unit change's Save (its card taken back) leaves the slot. Pictures into SHOTS_DIR when CARD_SHOTS is set.
# Boundaries: the harness is test_ws_chat_live_card's; the server is stood in for at the /chat/card requests.
# ruff: noqa: F811 - the fixture `chat` is imported from the harness
from __future__ import annotations

import pytest
from conftest import assert_clean
from test_ws_chat_live_card import READ, _card, _click, _pick, _sent, _server, _shot, _type, chat  # noqa: F401

from meshpipeline.application import card_form as CF
from meshpipeline.application import card_part as CARD

pytestmark = pytest.mark.ui

CONTROLS = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 12.0},
            {"id": "C2", "op": "layers", "where": ["all"], "count": 7, "first_mm": 0.05, "growth": 1.2}]
AROUND = {"input_kind": "solid-assembly", "flow": "external", "flow_axis": "+x", "size_mm": [820.0, 760.0, 210.0],
          "reference_length_mm": 820.0}
SEEN = {"from": "pictures", "why": "the nose is at the low x end"}
#: how the flow meets it, as Opus sets it in every plan round a part
LIES = [{"id": "L1", "op": "flow", "direction": "+x", "sources": {"direction": SEEN}},
        {"id": "L2", "op": "ground", "up": "+z", "on": False, "sources": {"up": SEEN, "on": SEEN}},
        {"id": "L3", "op": "domain", "unit": "lengths", "upstream": 10, "downstream": 20, "sides": 10, "top": 10}]
THROUGH = {"input_kind": "body-surface", "flow": "internal", "size_mm": [40.0, 40.0, 200.0],
           "openings": [{"id": 1, "name": "inlet", "role": "inlet"}, {"id": 2, "name": "side port", "role": "inlet"}]}


def _flow_card(stage, unit="mm", engine="bodyfit", controls=CONTROLS, assumed=None, **more):
    if stage["flow"] == "external":
        controls = [*(c for c in LIES if c["op"] not in {x["op"] for x in controls}), *controls]
    form = CF.plan_form({"engine": engine, "controls": controls,
                         "card_plan": "Hexahedra round the body, layers on the whole wall."}, purpose="cfd",
                        flow=stage["flow"])
    form = CF.with_live(form, CARD.live_rows(None, form, {"stage": stage, "unit": unit, "assumed": assumed}))
    return _card("plan", "Single mesh", 3, rows=[["Plan", "Hexahedra"]], form={**CF.page_form(form), "revision": 3},
                 repair={"choice": "direct", "suggested": False, "why": "", "locked": False}, **more)


def _stages(page):
    return page.evaluate("""[...document.querySelectorAll('#live-card [data-sec=Settings] .lc-r[data-row] .lc-c1')]
        .map((e) => e.textContent).filter(Boolean)""")


def test_a_flow_round_a_part_has_every_setting_on_the_card_and_an_edit_waits_for_save(chat):
    _server(chat, "(kind) => [500, {}]", _flow_card(AROUND))
    got = chat.evaluate(READ)
    assert got["mode"] == "card" and got["save"] is False and got["inside"], got
    assert got["rows"][1:6] == ["part.unit", "part.flow", "part.up", "part.reference", "mesher"], got
    assert got["rows"][-6:] == ["flow.direction", "ground", "domain.upstream", "domain.downstream", "domain.sides",
                                "domain.top"], got
    # each stage is named once
    assert _stages(chat) == ["CAD", "Part", "Mesher", "Sizes", "Layers", "Flow", "Far field"]
    _shot(chat, "card_part_around")
    chat.evaluate("(() => { const b = document.querySelector('#live-card .lc-body'); b.scrollTop = b.scrollHeight; })()")
    _shot(chat, "card_part_around_end")
    now = _pick(chat, '#live-card [data-pick="flow.direction"]', "+y")
    assert now["changed"] == ["flow.direction"] and now["save"] and now["off"], now
    now = _type(chat, "domain.downstream", "30")
    assert now["changed"] == ["flow.direction", "domain.downstream"] and now["was"] == ["+x", "20"], now
    # (the old value beside a long one gives way: no row runs off the card)
    assert chat.evaluate("(() => { const b = document.querySelector('#live-card .lc-body'); return b.scrollWidth <= b.clientWidth; })()")
    _shot(chat, "card_part_changed")
    _click(chat, "#live-card .lc-save")
    chat.settle(0.5)
    ((kind, body),) = _sent(chat)
    assert kind == "save" and body["ops"] == [{"op": "set", "key": "flow.direction", "value": "+y"},
                                              {"op": "set", "key": "domain.downstream", "value": 30}], body


def test_a_card_that_waits_for_its_outlet_stays_open_with_the_openings_on_it(chat):
    due = CARD.SET_OPENINGS.format(due="an outlet")
    card = _flow_card(THROUGH, can_approve=False, missing=due, missing_row=CARD.OPENING)
    _server(chat, "(kind) => [500, {}]", card)
    got = chat.evaluate(READ)
    assert got["mode"] == "card" and got["foot"] == due and got["off"], got
    assert "part.opening@1" in got["rows"] and "part.opening@2" in got["rows"], got
    assert not [r for r in got["rows"] if r.startswith(("domain.", "flow."))], got
    assert _stages(chat)[:3] == ["CAD", "Part", "Openings"] and got["word"] == "Waits for you", got
    _shot(chat, "card_part_through")
    now = _pick(chat, '#live-card [data-pick="part.opening@2"]', "Outlet")
    assert now["changed"] == ["part.opening@2"] and now["save"], now
    assert_clean(chat, "the openings on the card")


def test_an_assumed_unit_says_so_with_the_length_and_proceed_is_open(chat):
    _server(chat, "(kind) => [500, {}]", _flow_card(AROUND, unit="", assumed={"unit": "mm", "longest_mm": 820.0}))
    got, beside = chat.evaluate(READ), "document.querySelector('#live-card [data-row=\"part.unit\"] .lc-assumed')"
    assert not got["off"] and got["word"] == "Waits for Proceed", got
    assert chat.evaluate(f"{beside}.textContent") == "assumed, 820 mm long"
    assert chat.evaluate("document.querySelector('#live-card [data-pick=\"part.unit\"]').selectedOptions[0].textContent") == "Millimetres"
    assert chat.evaluate(FITS) == [True, []]
    _shot(chat, "card_unit_assumed")
    # (once it is changed here it is no longer the assumed one)
    now = _pick(chat, '#live-card [data-pick="part.unit"]', "Inches")
    assert now["changed"] == ["part.unit"] and not chat.evaluate(f"{beside}.checkVisibility()"), now
    assert_clean(chat, "the assumed unit")


HOLED = {**THROUGH, "leaks": {"found": 2, "close_up_to_mm": 0.5}, "perforated": "plate", "openings": [
    {"id": 1, "name": "inlet", "role": "inlet", "set": True, "diameter_mm": 40.0}, {"id": 2, "name": "outlet", "role": "outlet", "set": True, "diameter_mm": 40.0},
    *({"id": k, "role": "not_an_opening"} for k in range(3, 9))]}


def test_what_the_mesher_picks_by_itself_is_on_the_card_marked_and_can_be_changed(chat):
    _server(chat, "(kind) => [500, {}]", _flow_card(AROUND, controls=[]))
    layers = [f"layers.{k}@all" for k in ("count", "first", "growth", "total")]
    got = chat.evaluate(READ)
    assert ["size.base", *layers] == [r for r in got["rows"] if r.startswith(("size.", "layers."))] and not got["off"], got
    said = "Object.fromEntries([...document.querySelectorAll('#live-card [data-row]')].map((r) => [r.dataset.row, (r.querySelector('.lc-assumed') || {}).textContent]))"
    beside = chat.evaluate(said)
    assert beside["size.base"] == CARD.ABOUT and beside[layers[0]] == CARD.ASSUMED and _stages(chat)[3:5] == ["Sizes", "Layers"], beside
    assert chat.evaluate(FITS) == [True, []]
    chat.evaluate("document.querySelector('#live-card [data-row=\"size.base\"]').scrollIntoView({ block: 'start' })")
    _shot(chat, "card_layers_assumed")
    now = _type(chat, layers[1], "0.05")
    assert now["changed"] == [layers[1]] and now["save"], now
    _click(chat, "#live-card .lc-save")
    chat.settle(0.5)
    assert _sent(chat)[0][1]["ops"] == [{"op": "set", "key": "layers.first", "where": ["all"], "value": 0.05}]
    assert_clean(chat, "the mesher's own layers")


def test_a_number_only_the_build_finds_is_an_empty_field_that_says_so(chat):
    _server(chat, "(kind) => [500, {}]", _flow_card(HOLED, engine="netgen", controls=[]))
    first = "document.querySelector('#live-card [data-row=\"layers.first@all\"]')"
    assert chat.evaluate(f"[{first}.querySelector('input').value, {first}.querySelector('input').placeholder, {first}.querySelector('.lc-assumed').textContent]") \
        == ["", "Automatic", CARD.LATER]
    assert chat.evaluate(FITS) == [True, []] and not chat.evaluate(READ)["changed"]
    chat.evaluate(f"{first}.scrollIntoView({{ block: 'end' }})")
    _shot(chat, "card_layers_later")


def test_the_holes_the_run_closes_are_one_line_until_it_is_opened(chat):
    _server(chat, "(kind) => [500, {}]", _flow_card(HOLED))
    line = f'#live-card [data-more="fold:{CARD.CLOSED_HOLES}"]'
    rows = chat.evaluate(READ)["rows"]
    assert {"part.holes", "part.gaps", "part.opening@1", "part.opening@2"} <= set(rows) and "part.opening@3" not in rows, rows
    assert chat.evaluate(f"document.querySelector('{line}').textContent.trim()") == f"{CARD.CLOSED_HOLES}6"
    _shot(chat, "card_closed_holes")
    _click(chat, line)
    chat.settle(0.2)
    assert {f"part.opening@{k}" for k in range(3, 9)} <= set(chat.evaluate(READ)["rows"])
    _shot(chat, "card_closed_holes_open")
    now = _pick(chat, '#live-card [data-pick="part.opening@4"]', "Outlet")
    assert now["changed"] == ["part.opening@4"] and now["save"], now
    # (one that is changed keeps the line open)
    _click(chat, line)
    chat.settle(0.2)
    assert "part.opening@4" in chat.evaluate(READ)["rows"] and chat.evaluate(FITS) == [True, []]
    assert_clean(chat, "the closed holes")


def test_a_saved_unit_change_takes_the_card_away_until_opus_has_planned_again(chat):
    _server(chat, "(kind, body) => [200, { card: null, part_reading: null }]", _flow_card(AROUND))
    _pick(chat, '#live-card [data-pick="part.unit"]', "Inches")
    _click(chat, "#live-card .lc-save")
    chat.settle(0.6)
    got = chat.evaluate(READ)
    assert not got["shown"] and _sent(chat)[0][1]["ops"] == [
        {"op": "set", "key": "part.unit", "value": "in"}], got


MM = "Object.fromEntries([...document.querySelectorAll('#live-card [data-mm]')].map((e) => [e.dataset.mm, e.textContent]))"
FITS = """(() => { const b = document.querySelector('#live-card .lc-body');
    const cut = [...b.querySelectorAll('.lc-mm, .lc-assumed, .lc-hint, .lc-num, .lc-sel')].filter((e) => e.scrollWidth > e.clientWidth + 1
        || e.getBoundingClientRect().right > b.getBoundingClientRect().right).map((e) => e.className + ' ' + e.textContent);
    return [b.scrollWidth <= b.clientWidth, cut]; })()"""


def test_the_far_field_says_its_mm_and_a_direction_change_is_seen_in_them(chat):
    _server(chat, "(kind) => [500, {}]", _flow_card(AROUND))
    down = "(() => { const b = document.querySelector('#live-card .lc-body'); b.scrollTop = b.scrollHeight; })()"
    assert chat.evaluate(MM) == {"domain.upstream": "= 8,200 mm", "domain.downstream": "= 16,400 mm",
                                 "domain.sides": "= 8,200 mm", "domain.top": "= 8,200 mm"}
    label = "document.querySelector('#live-card [data-row=\"domain.top\"] .lc-c2').textContent"
    assert chat.evaluate(label) == "Above and below"
    # the flow along the height: a body length is another length (a plate facing the flow is measured across it)
    _pick(chat, '#live-card [data-pick="flow.direction"]', "+y")
    assert chat.evaluate(MM)["domain.upstream"] == "= 7,600 mm"
    for i, side in enumerate(("domain.upstream", "domain.downstream", "domain.sides", "domain.top")):
        _type(chat, side, str(12.25 + i))
    assert chat.evaluate(MM)["domain.top"] == "= 11,590 mm"
    chat.evaluate(down)
    _shot(chat, "card_far_field_changed")
    # (every one changed at once at 1440: the old value, the number, its unit and its mm all fit)
    assert chat.evaluate(FITS) == [True, []]
    _type(chat, "domain.top", "")
    assert chat.evaluate(MM)["domain.top"] == ""


def test_a_mesher_shows_its_own_rows_and_says_what_it_does_not_use(chat):
    more = [*CONTROLS, {"id": "C3", "op": "growth", "rate": 1.2},
            {"id": "C4", "op": "auto_refinement", "on": True, "where": ["all"], "points_per_circle": 36},
            {"id": "C5", "op": "size", "where": ["F12"], "size_mm": 3.0},
            {"id": "C6", "op": "quality_limits", "max_non_ortho": 65}]
    card = _flow_card(AROUND, controls=more)
    got = {"now": None}
    _server(chat, "(kind) => [500, {}]", card)
    assert {"growth", "refinement@all", "size.local@F12"} <= set(chat.evaluate(READ)["rows"])
    snappy = _flow_card(AROUND, engine="snappy", controls=more)
    got = snappy["form"]
    assert "does not use: Growth, Automatic refinement, Elements round a circle" in got["left_out"]
    _server(chat, "(kind) => [500, {}]", {**snappy, "id": "c_other"})
    now = chat.evaluate(READ)
    assert not {"growth", "refinement@all"} & set(now["rows"]), now
    assert {"size.base", "size.local@F12"} <= set(now["rows"]), now
    assert chat.evaluate("document.querySelector('#live-card .lc-left').textContent") == got["left_out"]
    assert chat.evaluate(FITS)[0]
    _shot(chat, "card_mesher_left_out")
