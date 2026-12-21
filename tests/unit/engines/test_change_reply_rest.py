# Responsibility: Verify that the reply before a change run never promises the rest of the mesh stays as it is (the
# result measures it), and that a model reply promising it is named by the change request's own truth check.
# Boundaries: pure - the change facts and the reply check; no gmsh, no mesher, no model.
from __future__ import annotations

from meshpipeline.agents.intake import change_reply as CHR
from meshpipeline.application import change_request as CR


def _facts() -> dict:
    return CR.ChangeFacts(kind=CR.KIND_CHANGE, words="finer here", faces=[{"id": "Face_2", "label": "Face_2"}],
                          marks=1).as_dict()


def test_the_plain_reply_never_promises_the_rest():
    facts = _facts()
    assert "local_only" not in facts and facts["rest_of_mesh"] == CR.REST_OF_MESH
    assert CR.REST_SAID in facts["plain_version_that_is_exactly_right"]


def test_a_model_reply_promising_the_rest_is_refused():
    where = _facts()["message"]["faces_picked"][0]
    # (one card, 18 Dec: only the card's Proceed starts the run, so every reply sends the user there)
    promise = f"Finer mesh on {where} only; the rest stays as it is. {CR.ON_THE_CARD}."
    hedge = f"Finer mesh on {where} only; the rest should stay as it is, and I'll tell you if it moved. {CR.ON_THE_CARD}."
    assert CHR.own_check(promise, _facts()) == ("it promises the rest of the mesh stays as it is, but the whole part "
                                                "is meshed again")
    assert CHR.own_check(hedge, _facts()) == ""
    # a reply that says a run starts by itself, with no word of the card's Proceed, is named too
    assert CHR.own_check(f"Finer mesh on {where} only. Starting a new run now.", _facts()) == (
        "it says the run starts, but only Proceed on the card starts it (did_this_turn)")
