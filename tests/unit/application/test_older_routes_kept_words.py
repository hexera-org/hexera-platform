# Responsibility: Verify the kept routes' fixed lines speak in the product's plain voice (wave 6 F2, decision 3): the
#   part-check hold, the FEA purpose notes, the flow-said holds, the change request's code sentences, the mark rows'
#   tips, a mark's words mapped to nothing, the change spec's flow line and the FEA stage's way-ons never say "I",
#   never tell the user to type, say, tell or ask for something, and never hand them a phrase in quotes to type.
# Boundaries: pure - the constants and the code sentences built from plain dataclasses; no API, no storage, no model.
from __future__ import annotations

import re

import pytest

from meshpipeline.application import change_request as CR
from meshpipeline.application import change_spec as CS
from meshpipeline.application import fea_check, surface_check
from meshpipeline.application import geometry_confirmation as GC
from meshpipeline.application import geometry_hold as gh
from meshpipeline.application import mark_intent as MI
from meshpipeline.application import mark_results as MRS
from meshpipeline.application import purpose_map as pm

#: what the voice rule forbids in a product line: first person, an instruction to type / say / tell / ask, a quoted
#: phrase to type, or a run again ("the result will say" is the product's own result, not an instruction)
_FORBIDDEN = re.compile(r"\bI\b|\bI'(?:ll|ve|m|d)\b|(?<!will )\bsay\b|\b(?:type|typing|tell me|ask for)\b|\bYou can try\b"
                        r"|\bsend (?:it|them) again\b|\"", re.I)


def _lines() -> dict[str, str]:
    face = [{"id": "Face_66", "label": "Face 66"}]
    facts = {
        "review": CR.ChangeFacts(kind=CR.KIND_REVIEW, words="", faces=face, marks=1, spots=1),
        "review, no face": CR.ChangeFacts(kind=CR.KIND_REVIEW, words="", faces=[], marks=1, spots=1),
        "ask": CR.ChangeFacts(kind=CR.KIND_ASK, words="finer", faces=[], marks=1, spots=1),
        "change on a face": CR.ChangeFacts(kind=CR.KIND_CHANGE, words="finer", faces=face, marks=1, spots=1),
        "read on a face": CR.ChangeFacts(kind=CR.KIND_CHANGE, words="shell", faces=face, marks=1, spots=1,
                                         read_by_run=True),
        "read": CR.ChangeFacts(kind=CR.KIND_CHANGE, words="shell", faces=[], marks=0, spots=0, read_by_run=True),
        "kept": CR.ChangeFacts(kind=CR.KIND_CHANGE, words="y+ 1", faces=[], marks=0, spots=0),
        "marks lost": CR.ChangeFacts(kind=CR.KIND_CHANGE, words="finer", faces=[], marks=1, spots=1, marks_lost=True),
        "untied": CR.ChangeFacts(kind=CR.KIND_CHANGE, words="finer", faces=face, marks=2, spots=2,
                                 untied=[{"mark": 2}]),
    }
    out = {f"change_request.plain_reply ({k})": CR.plain_reply(f) for k, f in facts.items()}
    out |= {"geometry_hold.HOLD_REPLY": gh.HOLD_REPLY, "purpose_map.FEA_HOLD": pm.FEA_HOLD,
            "purpose_map.COMING_SOON": pm.COMING_SOON, "purpose_map.HEAT_IN_SOLID_NOTE": pm.HEAT_IN_SOLID_NOTE,
            "purpose_map.ELECTRONICS_NOTE": pm.ELECTRONICS_NOTE,
            "geometry_confirmation.SAID_INSIDE_STILL_MEASURING": GC.SAID_INSIDE_STILL_MEASURING,
            "geometry_confirmation.SAID_INSIDE_NO_ENDS": GC.SAID_INSIDE_NO_ENDS,
            "change_request.UPLOAD_GONE": CR.UPLOAD_GONE, "change_request.ACCEPT_REPLY": CR.ACCEPT_REPLY,
            "change_request.REST_SAID": CR.REST_SAID, "mark_intent.MARK_CAN": MI.MARK_CAN,
            "change_spec.FLOW_WAY": CS.FLOW_WAY, "change_spec.UNREAD_WORDS": CS.UNREAD_WORDS,
            "fea_check.WAY_OUT_SOLID": fea_check.WAY_OUT_SOLID, "surface_check.GAP_WAY_OUT": surface_check.GAP_WAY_OUT,
            "surface_check.UNREAD_WAY_OUT": surface_check.UNREAD_WAY_OUT}
    out |= {f"mark_results.TRY[{k}]": v for k, v in MRS.TRY.items()}
    row = {"measured": [{"unit": "mm", "before": 0.2, "after": 0.17}]}
    out |= {f"mark_results.try_words({k}, measured)": MRS.try_words(k, row) for k in MRS.TRY_STEP}
    return out


@pytest.mark.parametrize("name", sorted(_lines()))
def test_a_kept_route_line_is_said_plainly(name):
    line = _lines()[name]
    assert line and not _FORBIDDEN.search(line), (name, line)


def test_what_the_reply_model_is_told_of_each_change_kind_has_no_product_we():
    # wave 10 voice (application_a D3): "we/our/us" only in support lines, text to a model included
    face = [{"id": "Face_66", "label": "Face 66"}]
    for kind in (CR.KIND_CHANGE, CR.KIND_ASK, CR.KIND_CANNOT, CR.KIND_REVIEW):
        said = CR.ChangeFacts(kind=kind, words="finer", faces=face, marks=1, spots=1).as_dict()["what_happens"]
        assert not re.search(r"\b(?:we|our|us)\b", said, re.I), (kind, said)


def test_the_hold_line_is_the_same_on_every_route_that_has_a_part_panel():
    assert gh.HOLD_REPLY == f"{gh.DRAWING_MARK} {pm.FEA_HOLD}" and gh.WAIT_REPLY == gh.FEA_WAIT_REPLY == gh.HOLD_REPLY


def test_the_worked_out_tip_still_carries_the_size_measured_there():
    row = {"measured": [{"unit": "mm", "before": 0.2, "after": 0.17}]}
    assert "0.34 mm" in MRS.try_words("coarser", row) and "0.085 mm" in MRS.try_words("finer", row)
