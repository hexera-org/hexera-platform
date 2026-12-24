# Responsibility: Verify ONE TRUTH about the clean check on an assembly (Areen, live 21 Dec, assembly_9.stp, 9 bodies: the
#                 panel said "Check: Clean", the Health legend "4 other problems the check found" and Opus "the check
#                 found overlapping bodies"). Closed solids of a CAD assembly passing into each other are its joins
#                 (application/fea_check.assembly_codes), so the stage's line, the Health places (stored and served) and
#                 the card's repair fact all leave them out; on a single part, or a triangle file, they stay problems.
# Boundaries: pure functions and the store stood in for; no CAD is read.
from __future__ import annotations

import json

from meshpipeline.application import card_press as CP
from meshpipeline.application import fea_check as FC
from meshpipeline.application import geometry_check as GC
from meshpipeline.cad import edge_health as EH

OVERLAP = {"code": "bodies_overlap", "severity": "error",
           "places": [{"at": [float(k), 0.0, 0.0]} for k in range(4)]}
GAP = {"code": "loose_tolerance", "severity": "error", "places": [{"at": [9.0, 9.0, 9.0]}]}


def _facts(solids: int = 9, reasons=(OVERLAP,), fmt: str = "step", kind: str = "brep") -> dict:
    return {"solids": solids, "source_format": fmt,
            "validity": {"clean": False, "kind": kind, "summary": "", "reasons": [dict(r) for r in reasons]}}


def test_an_assemblys_parts_passing_into_each_other_are_its_own_not_a_problem():
    assert FC.assembly_codes(_facts()) == {"bodies_overlap"}
    assert FC.problem_codes(_facts()) == set()
    assert FC.problem_codes(_facts(reasons=(OVERLAP, GAP))) == {"loose_tolerance"}
    # one body, or a triangle file: an overlap is still a problem
    assert FC.problem_codes(_facts(solids=1)) == {"bodies_overlap"}
    assert FC.problem_codes(_facts(fmt="stl", kind="triangles")) == {"bodies_overlap"}


def test_the_health_places_leave_an_assemblys_overlaps_out_when_stored(monkeypatch):
    stored: dict = {}
    monkeypatch.setattr(GC, "_store_json", lambda key, payload: stored.update({key: payload}))
    facts = _facts(reasons=(OVERLAP, GAP))
    facts[EH.PAYLOAD_KEY] = {"counts": {"open": 0}, "place_scale": 0.001}
    GC._keep_edge_health("sess-one-truth", facts)
    payload = stored[facts[EH.FACT_KEY]["object_key"]]
    assert [s["code"] for s in payload["spots"]] == ["loose_tolerance"]
    assert payload["counts"]["check_spots"] == 1 and facts[EH.FACT_KEY]["check_spots"] == 1
    # the chat's fact line says the same count
    assert "1 other place the clean check flagged" in EH.words(facts[EH.FACT_KEY])
    # a single part keeps them
    one = _facts(solids=1)
    one[EH.PAYLOAD_KEY] = {"counts": {}, "place_scale": 0.001}
    GC._keep_edge_health("sess-one-part", one)
    assert one[EH.FACT_KEY]["check_spots"] == 4


def test_a_payload_stored_before_is_served_without_an_assemblys_overlaps(monkeypatch):
    from meshpipeline.api.v1 import geometry as API
    # stored before the fix: its places carry no code, only their words
    old = EH.with_check_places({"counts": {"open": 0}, "place_scale": 0.001},
                               _facts(reasons=(OVERLAP, GAP))["validity"])
    for s in old["spots"]:
        s.pop("code")
    assert old["counts"]["check_spots"] == 5
    raw = json.dumps(old).encode()
    monkeypatch.setattr(GC, "read_check", lambda sid: {"facts": _facts(reasons=(OVERLAP, GAP))})
    shown = json.loads(API._health_shown("sess", raw))
    assert shown["counts"]["check_spots"] == 1 and [s["words"] for s in shown["spots"]] == [EH.SPOT_WORDS["loose_tolerance"]]
    # a single part: the bytes as stored
    monkeypatch.setattr(GC, "read_check", lambda sid: {"facts": _facts(solids=1, reasons=(OVERLAP, GAP))})
    assert API._health_shown("sess", raw) is raw


def test_the_cards_repair_fact_says_no_overlapping_bodies_on_a_clean_assembly(monkeypatch):
    monkeypatch.setattr(GC, "read_check", lambda sid: {"facts": _facts()})
    assert CP.repair_hint("sess") == (False, "")
    monkeypatch.setattr(GC, "read_check", lambda sid: {"facts": _facts(reasons=(OVERLAP, GAP))})
    assert CP.repair_hint("sess") == (True, "The part check found gaps.")
    monkeypatch.setattr(GC, "read_check", lambda sid: {"facts": _facts(solids=1)})
    assert CP.repair_hint("sess") == (True, "The part check found overlapping bodies.")


def test_the_panel_the_legend_and_the_repair_fact_agree_on_sim1(monkeypatch):
    """ASM9 as it was live: 9 bodies, the repair's inspection clean, cad/validity listing the parts' overlaps."""
    from meshpipeline.application import intake_cad_check as ICC
    facts = {**_facts(), ICC.FACT_KEY: {"clean": True, "count": 0, "summary": ICC.CLEAN_SUMMARY}}
    view = FC.fea_view(facts, opus=True)
    assert view["clean"] is True and view["clean_short"] == "No problem found"
    payload = EH.with_check_places({"counts": {}, "place_scale": 0.001}, facts["validity"], skip=FC.assembly_codes(facts))
    assert payload["counts"]["check_spots"] == 0
    monkeypatch.setattr(GC, "read_check", lambda sid: {"facts": facts})
    assert CP.repair_hint("sess") == (False, "")
