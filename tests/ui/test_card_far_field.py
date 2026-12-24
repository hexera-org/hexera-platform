"""The far field on the plan card is the box drawn round the part, as typed (Areen, 22 Dec)."""
from __future__ import annotations

import json

import pytest
from _shots import screenshot
from conftest import assert_clean

pytestmark = pytest.mark.ui
FAR = {"upstream": 10, "downstream": 20, "sides": 10, "top": 10}


def _flow(one_mm, axis="+x", **far):
    """What the card tells the views (js/core/card_flow.flowOfCard)."""
    return {"axis": axis, "up": "+z", "grounded": False, "far": {**FAR, "one_mm": one_mm, **far}}


def _box(live, sid):
    return live.evaluate(f"(() => {{ const h = window._vdbg['gstage:{sid}']; return {{far: h.farField(), framed: h.framed()}}; }})()")


def test_the_cards_far_field_is_drawn_round_the_part_and_follows_it(live):
    from test_info_only_panel import _internal, _size, _watch
    sid = "far-1"
    _size(live)
    skin, check = _internal()               # (the part check guessed "through the part": the plan's word stands)
    _watch(live, sid, skin, check)
    was = _box(live, sid)
    assert was["far"] is None
    part = was["framed"]
    L = part[1] - part[0]
    FLOW = _flow(1000 * L)
    live.evaluate(f"import('/static/js/core/card_flow.js').then((m) => m.tellCardFlow('{sid}', {json.dumps(FLOW)}))")
    live.settle(0.6)
    got = _box(live, sid)
    # the check's inlet and outlet stickers go: the flow is round the part
    assert live.evaluate(f"[...document.querySelectorAll('#gstage-{sid} .gc-pin')].filter((e) => e.checkVisibility({{visibilityProperty: true, opacityProperty: true}})).length") == 0
    far = got["far"]
    assert abs((far[1] - far[0]) - 31 * L) < 0.02 * L and got["framed"] == far, (got, part)
    # turned round and in mm
    live.evaluate(f"import('/static/js/core/card_flow.js').then((m) => m.tellCardFlow('{sid}', {json.dumps(_flow(1, '-x', upstream=100, downstream=300, sides=100, top=100))}))")
    live.settle(0.4)
    far = _box(live, sid)["far"]
    assert abs((part[0] - far[0]) - 0.3) < 1e-6 and abs((far[1] - part[1]) - 0.1) < 1e-6, (far, part)
    live.evaluate(f"import('/static/js/core/card_flow.js').then((m) => m.tellCardFlow('{sid}', {json.dumps(FLOW)}))")
    live.settle(0.6)
    screenshot(live, "card_far_field.png")
    # another conversation's card says nothing about this part
    live.evaluate(f"import('/static/js/core/card_flow.js').then((m) => m.tellCardFlow('other', {json.dumps(FLOW)}))")
    live.settle(0.4)
    assert _box(live, sid)["far"] is None
    live.evaluate(f"import('/static/js/core/card_flow.js').then((m) => m.tellCardFlow('{sid}', {json.dumps(FLOW)}))")
    live.settle(0.4)
    # Fit to screen is the part again
    live.evaluate(f"document.getElementById('gs-fit-{sid}').click()")
    live.settle(0.3)
    assert _box(live, sid)["framed"] != far
    assert_clean(live, "the card's far field on the part")


def test_the_cards_numbers_as_typed(live):
    got = live.evaluate("""(async () => { const m = await import('/static/js/core/card_flow.js');
      const n = (await import('/static/js/workspace/chat/live_card.js')).numOf;
      const row = (id, value, unit) => ({id, value, unit, lengths_mm: {x: 1, y: 250, z: 3}});
      const card = {form: {settings: [row('flow.direction', '+y', ''), ...['upstream', 'downstream', 'sides', 'top']
        .map((k) => row('domain.' + k, 5, 'body lengths'))]}};
      return [m.flowOfCard(card, new Map([['domain.downstream', '12']]), n), m.flowOfCard({form: {settings: []}}, null, n)]; })()""")
    # (which way is up and the ground are not chosen here: nothing is said for them)
    assert got[0] == {"axis": "+y", "up": "", "grounded": None, "floor_mm": 0,
                      "far": {"one_mm": 250, "upstream": 5, "downstream": 12, "sides": 5, "top": 5}}
    assert got[1] is None
