# Responsibility: Verify a count that was asked is held against the count that was built, on every mesher: its row is done only within the platform's one count rule, and a miss is told with both numbers to Opus and to the user.
# Boundaries: rows only; no mesher is run (the sizes a count sets: tests/unit/engines/test_count_sets_sizes.py).
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meshpipeline.engineer.routes.built_sizes import count_told
from meshpipeline.engineer.session import EngineerSession


def _count(n, by="user", quote="", **kw) -> dict:
    return {"id": "C1", "op": "count_target", "elements": n, "sources": {"elements": {"from": by, "quote": quote}}, **kw}


@pytest.mark.parametrize(("asked", "built", "quote", "done"), [
    (40_000_000, 3_530_739, "about 40 million cells", False), (40_000_000, 60_000_000, "", False),
    (1_000_000, 1_100_000, "around a million", True), (1_000_000, 1_100_000, "a million, within 5%", False),
    (1_000_000, 1_000_000, "", True)])
@pytest.mark.parametrize("flow", [True, False])
def test_a_count_is_done_only_when_the_mesh_has_it(asked, built, quote, done, flow):
    rows = [{"id": "C0", "op": "layers", "done": True, "note": "3 layers"},
            {"id": "C1", "op": "count_target", "done": True, "note": "the case is planned for it"}]
    count_told(rows, [_count(asked, quote=quote)], built, flow=flow)
    assert rows[1]["done"] is done and f"{built:,}" in rows[1]["note"] and f"{asked:,}" in rows[1]["note"]
    assert ("cells" if flow else "elements") in rows[1]["note"] and rows[0] == {"id": "C0", "op": "layers", "done": True,
                                                                              "note": "3 layers"}


def test_a_row_a_mesher_refused_keeps_its_reason_and_no_count_says_nothing():
    refused = [{"id": "C1", "op": "count_target", "done": False, "note": "the plan has no cell estimate"}]
    count_told(refused, [_count(5)], 100, flow=True)
    assert refused[0]["note"] == "the plan has no cell estimate"
    rows: list = []
    count_told(rows, [], 100, flow=True)
    assert rows == []


def _session(by: str, lines=(), verdicts=None) -> SimpleNamespace:
    rows = [{"id": "C1", "op": "count_target", "done": True, "note": ""}]
    count_told(rows, [_count(40_000_000, by)], 3_530_739, flow=True)
    ns = SimpleNamespace(purpose="cfd", t={"lines": list(lines)}, s={"builds": {"b1": {
        "applied": rows, "controls": [_count(40_000_000, by)], "verdicts": verdicts or {}, "measured": {}}}})
    for name in ("_not_met", "unmet_of", "_row_said"):
        setattr(ns, name, getattr(EngineerSession, name).__get__(ns))
    return ns


@pytest.mark.parametrize("by", ["user", "card"])
def test_the_user_is_told_a_count_they_asked_for_was_missed(by):
    got = _session(by).unmet_of("b1")
    assert got["asks"] == {"total": 1, "missed": 1}
    assert got["lines"] == ["Not met: about 40,000,000 cells (measured 3,530,739)"]


def test_it_is_told_once_and_never_as_the_users_when_opus_chose_it():
    assert _session("derived").unmet_of("b1") == {}
    line = {"id": "L1", "kind": "asked", "says": "about 40 million cells",
            "measure": {"what": "element_count"}, "min": 3.4e7, "max": 4.6e7}
    got = _session("user", [line], {"L1": False}).unmet_of("b1")
    assert got["asks"]["missed"] == 1 and len(got["lines"]) == 1
