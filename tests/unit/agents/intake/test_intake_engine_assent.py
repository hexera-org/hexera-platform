# Responsibility: Verify the assent and refusal grammar the engine readers share (plain_assent, declines): a shortened
#   name said as a plain yes is no switch (switch_by_words), and a "no" to an engine is never a choice of it.
# Boundaries: the grammar only (it reads any engine's name: a kept-route user may type any of them). The engine is
#   chosen by the application with no question (wave 10 decision 4); there is no proposal to confirm.
from __future__ import annotations

import pytest

import meshpipeline.agents.intake.engine_selection as es

# the grammar

@pytest.mark.parametrize("said", [
    "yes", "Yes.", "ok", "OK", "okay", "sure", "Sure!", "fine", "go ahead", "go with that",
    "yes please", "Yes, snappyHexMesh.", "select snappyHexMesh", "use it", "yes, go ahead",
    "yes - proceed", "sounds good, yes", "confirmed",
])
def test_a_plain_yes_is_assent(said):
    assert es.plain_assent("snappy", said) is True


@pytest.mark.parametrize("said", [
    "maybe", "I think so", "not sure", "hmm", "what is snappyHexMesh?", "no", "not that one",
    "yes, but the inlet is 40 mm", "yes but use cfmesh", "the wall is called pipe", "",
])
def test_anything_else_is_not_assent(said):
    assert es.plain_assent("snappy", said) is False


@pytest.mark.parametrize("said", [
    "no", "No.", "nope", "not that one", "no thanks", "don't", "no, don't use snappyHexMesh",
    "definitely not", "I don't think so", "please don't", "wait, what?", "stop",
    "I'd rather not", "don't select it", "yes, but I don't want snappyHexMesh",
    "I don't want to use it", "can't use that", "I won't go with it", "absolutely not, thanks",
    "yes, I don't think so", "hmm, not really", "I don't want this engine",
    "don't want that one", "I've changed my mind", "yes, forget it", "forget about it",
    "yes, forget it then", "forget snappyHexMesh", "forget about snappyHexMesh",
    "forget the engine", "forget all that", "yes - actually, forget it, let me think",
    "Forget it entirely; I only said yes earlier", "forget that I said yes",
    "forget the whole thing", "forget that I said yes to it",
    # the last word wins: a retraction after a choice takes it back, and a later choice that is
    # negated or qualified does not undo a retraction
    "use snappyHexMesh - actually, forget it", "forget it, I won't use snappyHexMesh",
    "forget it, I'll use snappyHexMesh some other time",
    "forget it; I won't ever use snappyHexMesh", "forget it; maybe use snappyHexMesh",
    "forget it; I'd rather use snappyHexMesh later",
    # a negation still reaches its verb across an adverb
    "I won't ever use snappyHexMesh", "yes, but I don't really want snappyHexMesh",
    "I don't even want it",
])
def test_a_refusal_is_read_as_one(said):
    # A negation anywhere refuses, whatever assent words sit beside it: "no, don't use
    # snappyHexMesh" contains "use" and is still a no.
    assert es.declines("snappy", said) is True


@pytest.mark.parametrize("said", ["no problem, go ahead", "yes, why not", "sure, no worries"])
def test_an_idiom_that_means_yes_is_not_a_refusal(said):
    assert es.declines("snappy", said) is False


@pytest.mark.parametrize("said", [
    "yes, use snappyHexMesh, but don't worry about mesh density",
    "ok, but do not add a ground patch",
    "yes - the wall is not smooth, by the way",
    "yes, don't go overboard on the layers",
    "yes, I don't need anything else",
    "yes, not sure about the units though",
    "yes, but I don't want that ground patch",
    "sure - I don't want this run to take hours",
    "yes, but not yet on the refinement",
    "yes, I changed my mind about the ground patch",
    "ok - not really sure the inlet is 40 mm, check it",
    "yes, but forget the ground patch",
    "Forget the ground patch; yes, use snappyHexMesh",
    "forget about the ground patch, yes go ahead",
    "yes, use snappyHexMesh, but forget that the ground patch exists",
    "yes, and forget the right-hand outlet",
    "ok, forget the y+ target of 30",
    "yes, forget that I said yes to the ground patch",
    "yes, forget it, but actually use snappyHexMesh",
    "forget it - go with snappyHexMesh instead",
])
def test_a_negation_aimed_at_another_clause_is_not_a_refusal(said):
    # The user accepted the engine and went on to say something else with a "not" in it. The
    # engine answer is the yes; the negation belongs to the other clause.
    assert es.declines("snappy", said) is False


def test_a_yes_with_more_than_a_yes_is_not_plain_assent():
    assert es.plain_assent("snappy", "yes, use snappyHexMesh, but don't worry about mesh density") is False
