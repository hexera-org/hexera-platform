# Responsibility: Verify an FEA part's stage shows EVERY hot spot its measurement found: a part with
# hundreds of them (Areen's F1 car had 208) has a mark on the part for each and a line for each in the
# panel, in the one "Features" section (chat flow, 20 Dec), grouped by kind - fillets, holes, sharp inside corners,
# notches - each kind its own row with its count and range, opening on a click; clicking a mark opens the folds its line sits in and lights
# it. THE MARKS ARE QUIET: small flat marks of a fixed size on screen, shown only while their lines show
# in the panel (or a line is pointed at), merged into one mark with a count where they would overlap -
# which splits as the user zooms in - and what a mark is shows beside it only when pointed at or chosen.
# Boundaries: the skin is built through the worker's own code from a tube made here; the FEA view is
# the server's shape, built here. Only the network is stood in for.
from __future__ import annotations

import math

import pytest
from conftest import assert_clean
from test_geometry_stage_open_ends import LENGTH, ORIGIN, R_IN, R_OUT, _open, _skin, _tube

pytestmark = pytest.mark.ui

KINDS = (("sharp_corner", "inside corner", 174), ("notch", "notch", 1), ("fillet", "fillet", 29), ("hole", "hole", 4))


def _spots(n_by_kind) -> list[dict]:
    """Hot spots spread along the tube's outer wall, sharpest first, the way the server sends them."""
    out, i = [], 0
    total = sum(n for _t, _s, n in n_by_kind)
    ox, oy, oz = ORIGIN
    for t, shape, n in n_by_kind:
        for _ in range(n):
            i += 1
            a = 2 * math.pi * i / total
            at = [1000 * (ox + LENGTH * i / (total + 1)), 1000 * (oy + R_OUT * math.cos(a)), 1000 * (oz + R_OUT * math.sin(a))]
            h = {"id": f"H{i}", "type": t, "shape": shape, "at_mm": at, "faces": [f"Face_{i}"],
                 "capped": t == "sharp_corner"}
            h.update({"angle_deg": 90.0} if t == "sharp_corner" else {"radius_mm": 2.0})
            out.append(h)
    return out


def _fea_check(spots: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for h in spots:
        counts[h["type"]] = counts.get(h["type"], 0) + 1
    return {"status": "ready", "named": True, "skin": True, "pictures": [], "proposal": {
        "part": "tube", "input_kind": "body-surface", "size_mm": [300.0, 100.0, 100.0], "unit": "mm",
        "unit_basis": "file", "notes": [], "openings": [], "faces": [], "holes": []},
        "fea": {"question": "Is this your part and are the units right?", "bodies": 1, "clean": True,
                "clean_summary": "watertight", "single_part_only": "", "can_proceed": True,
                "measure": {"measured": True, "basis": "cad", "thickness_min_mm": 10.0, "thickness_face": "Face_1",
                            "hot_spots": spots, "counts": counts, "more": 0, "summary": "many hot spots",
                            "notes": []}}}


def _state(live, sid: str) -> dict:
    return live.evaluate(f"""(() => {{
      const root = document.getElementById('gstage-{sid}');
      const marks = [...root.querySelectorAll('.fea-spot')];
      const rows = [...root.querySelectorAll('.fea-spot-row')];
      const sec = root.querySelector('.fea-sec-spots');
      return {{marks: marks.length, rows: rows.length, shown: rows.filter((r) => !r.closest('[hidden]')).length,
               groups: [...root.querySelectorAll('.fea-spot-group')].map((g) =>
                 [g.dataset.type, Number(g.querySelector('.fea-spot-n').textContent)]),
               open: [...root.querySelectorAll('.fea-spot-group.open')].map((g) => g.dataset.type),
               sums: [...root.querySelectorAll('.fea-spot-sum')].map((b) => b.textContent),
               head: [...sec.querySelectorAll('.fea-sec-title > span')].map((e) => e.textContent),
               secOpen: !sec.closest('[hidden]'), wall: root.querySelector('.fea-wall').textContent,
               unsent: !!root.querySelector('.fea-spot-unsent')}}; }})()""")






def test_holes_of_every_shape_are_one_line(live):
    """s06 (3 Dec): an L bracket's 2 round holes and 3 slots read "Notches and grooves 6" and "Holes 2". A hole is
    any loop through the wall: one "Holes" line counting each shape. What the mesh does at them is the chat's to
    say: the section's header says nothing of it (chat flow, 20 Dec)."""
    sid = "feaslots"
    spots = _spots((("hole", "hole", 2), ("hole", "slot", 3), ("fillet", "fillet", 1)))
    check = _fea_check(spots)
    check["fea"]["measure"]["refine_words"] = "your 3 mm size is used everywhere"
    _open(live, sid, _skin(_tube(R_OUT, R_IN)), check)
    s = _state(live, sid)
    assert s["groups"] == [["fillet", 1], ["hole", 5]]
    assert s["sums"] == ["r 2 mm", "2 round, 3 slots · r 2 mm"]
    assert s["head"] == ["Features"]
    live.evaluate(f"""document.querySelector('#gstage-{sid} .fea-spot-group[data-type="hole"] .fea-grp-btn').click()""")
    line = live.evaluate(f"""document.querySelector('#gstage-{sid} .fea-spot-row[data-spot="H3"]').textContent""")
    assert " ".join(line.split()) == "H3slot · r 2 mm"
    assert_clean(live, "an FEA stage with slots")


def _marks(live, sid: str) -> dict:
    return live.evaluate(f"window._vdbg['gstage:{sid}'].marks()")
