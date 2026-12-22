# Responsibility: Say in one word how a finished run's review came out, and count and say the typed asks it missed.
# Owns: the review outcomes, the caveat kinds they are read from, and the words for asks not met.
# Boundaries: pure over a stored final_result. Whether a caveat is added is application/final_result.py's; what an ask
#             measured is engines/mesh_requirements.py's.
"""HOW A RUN'S REVIEW CAME OUT, read from its record alone - the one reading the API, the console's lists, the build
ledger, the mesh report and the result message share."""
from __future__ import annotations

from collections.abc import Mapping

#: The caveat kind a delivery carries when its review did not finish.
REVIEW_INCONCLUSIVE = "review_inconclusive"

#: The caveat kind a delivery carries when its review CONCLUDED with points left open - findings
#: that did not pass but do not make the mesh the wrong problem. The mesh is delivered with them
#: listed; it is never reported as having passed.
REVIEW_CONCERNS = "review_concerns"

#: The caveat kind that carries the measured verdict on a delivery the limits decided: the outcome,
#: the VER rule, and each production limit missed as measured vs limit. Present on every such
#: delivery, a clean pass included, so a persisted record says which authority decided it.
MEASURED_VERDICT = "measured_verdict"

#: The caveat kind of a sound mesh a check refused, delivered because no retry or other engine could
#: change the refusal (pipeline/engine_fallback.GATE_CONCERN, LAD-cfd-8).
GATE_CONCERN = "gate_concern"

#: The caveat kind a delivery carries when its mesh was built on a WRAPPED wall the engine laid over the CAD (the hex
#: core's wrapped wall, engines/bodyfit/wrapped_run, WRAP-6; the inside wrap's fluid wall, cad/alpha_wrap/inside_stage,
#: WRAP-8). Both write {"wrap": {"wrapped": True, ...}} into the delivered mesh's quality record. A wall re-meshed from
#: a clean triangle file (wrap.direct, LAD-cfd-tmp15) is no wrap and carries no note.
WRAPPED_SURFACE = "wrapped_surface"

#: how a row nobody typed (`proposed`) is led on the result ("Default: ...", "Defaults, not typed by you: ..."); records
#: from before 20 Dec led it "Our default", and every reader of the lead still takes that (DEFAULT_LEADS)
DEFAULT_LEAD = "Default"
DEFAULT_LEADS = (DEFAULT_LEAD, "Our default")

#: What the API says about a finished run's review, in one word the console can show (review_outcome_of): "passed",
#: "passed_with_notes", "asks_not_met", "delivered_with_concerns", "delivered_not_reviewed", "review_inconclusive",
#: "wrong_problem". A delivered mesh whose review left points open is never "passed".
#: "passed_with_notes": the measured limits decided and the mesh is valid with some figures past a
#: limit - said "Passed, with notes" on the job and on the result screen alike
#: "asks_not_met" (WORD-tmp1): a valid mesh delivered with something the user typed not met - never a pass; the
#: count is the job's `review_asks` (asks_of)
#: "delivered_not_reviewed" (R9 / application R16): a valid mesh nobody reviewed (a safety mesh Opus never looked at,
#: a mesh on Opus's run another mesher built) - never "passed"
#: the measured verdict's key that carries the plain line of a mesh nobody reviewed
NOT_REVIEWED = "not_reviewed"
#: the measured verdict's key that carries what Opus's own checker found not met on the mesh it delivered anyway
#: (wave 7 end_to_end R1) - a delivery with concerns, never "passed"
OPUS_UNMET = "opus_unmet"


def asks_of(fr: Mapping | None) -> dict | None:
    """WORD-tmp1: {"missed", "total"} of the typed asks a delivered run's record carries, or None with none typed. A
    record from before the tally counts its missed rows the user typed (a row labelled "Default" or, older, "Our
    default" is nobody's ask: DEFAULT_LEADS), total unknown (0)."""
    if not isinstance(fr, Mapping):
        return None
    measured = next((c for c in fr.get("requirement_caveats") or []
                     if isinstance(c, Mapping) and c.get("kind") == MEASURED_VERDICT), None)
    if measured is None:
        return None
    got = measured.get("asks")
    if isinstance(got, Mapping) and int(got.get("total") or 0) > 0:
        return {"missed": int(got.get("missed") or 0), "total": int(got.get("total") or 0),
                # NOTE-33: asks the run could not check, said so (asks_missed_words)
                **({"unchecked": int(got["unchecked"])} if int(got.get("unchecked") or 0) else {})}
    typed = [r for r in measured.get("missed") or [] if isinstance(r, Mapping)
             and str(r.get("key") or "").startswith("asked_") and not str(r.get("label") or "").startswith(DEFAULT_LEADS)]
    return {"missed": len(typed), "total": 0} if typed else None


def review_outcome_of(fr: Mapping | None) -> str | None:
    """The review outcome of a persisted final_result, or None when no review outcome applies.

    A record the measured limits decided (it carries a measured_verdict caveat) is read from that
    verdict ONLY: the review's verdict is never read for it. Records from before the limits
    decided keep their review-led reading."""
    if not isinstance(fr, Mapping):
        return None
    caveats = [c for c in (fr.get("requirement_caveats") or []) if isinstance(c, Mapping)]
    kinds = {c.get("kind") for c in caveats}
    status, verdict = fr.get("status"), fr.get("reviewer_verdict")
    measured = next((c for c in caveats if c.get("kind") == MEASURED_VERDICT), None)
    if GATE_CONCERN in kinds and status == "succeeded":
        # RESULT-1: a check refused this mesh and it was delivered because no retry could change that (LAD-cfd-8): a
        # check did not pass, so it is never "passed", with notes or without (dev-areen windsor, 3 Dec)
        return "delivered_with_concerns"
    if measured is not None and status == "succeeded":
        # WORD-tmp1: A TYPED ASK MISSED IS NEVER A PASS (3 Dec: "Passed with notes." over a 3 mm cap broken on 55% of the
        # elements) - "with notes" stays only for our own limits, a shell's aims and our proposals
        asks = asks_of(fr)
        if asks and asks["missed"]:
            return "asks_not_met"
        if measured.get(NOT_REVIEWED):
            # R9 / application R16: nobody reviewed this mesh - never "passed", with notes or without
            return "delivered_not_reviewed"
        if measured.get(OPUS_UNMET):
            # wave 7 end_to_end R1: Opus's own checker left a line open and Opus delivered anyway - concerns
            return "delivered_with_concerns"
        if REVIEW_INCONCLUSIVE in kinds:
            # wave 13 decision 5: a review that did not finish is never "passed", even when the measured limits held
            return "review_inconclusive"
        # WRAP-told: a mesh built on a wrapped surface is never a plain pass - it passes with its wrap note
        return ("passed_with_notes" if measured.get("outcome") == "concerns" or WRAPPED_SURFACE in kinds
                else "passed")
    if status == "succeeded":
        if REVIEW_INCONCLUSIVE in kinds:
            return "review_inconclusive"
        if verdict == "failed" or REVIEW_CONCERNS in kinds:
            return "delivered_with_concerns"
        if verdict == "passed":
            return "passed_with_notes" if WRAPPED_SURFACE in kinds else "passed"
        repair = fr.get("repair")
        if isinstance(repair, Mapping) and repair.get("choice") == "standalone":
            return None                 # a repaired CAD file, no mesh: no mesh review applies
        # A DELIVERED MESH WITH NO VERDICT AND NO MEASURED DECISION (console R2, server half): nobody's review is on
        # record, so it is "delivered, not reviewed" - never empty, which a page could read as a pass
        return "delivered_not_reviewed"
    if fr.get("failure_category") == "review_rejected":
        return "wrong_problem"
    return None


def asks_missed_words(missed: int, total: int = 0, unchecked: int = 0) -> str:
    """WORD-tmp1: the typed asks the built mesh missed, in the words the headline, the review line and the closing
    message share: "1 of the 3 things you asked for was not met" ("2 things you asked for were not met" when the
    total is not known). NOTE-33: asks the run could not check at all are said so ("the 2 things you asked for could
    not be checked") - never a pass. "" with none missed. (apps/console/public/static/js/render/outcome.js asksWords says the same.)"""
    n, of, u = int(missed or 0), int(total or 0), max(0, min(int(unchecked or 0), int(missed or 0)))
    if n <= 0:
        return ""
    if u:
        if u == n:
            if of == n:
                return ("the one thing you asked for could not be checked" if n == 1 else
                        f"the {n} things you asked for could not be checked")
            return f"{n} of the {of} things you asked for could not be checked" if of > n else \
                f"{n} thing{'' if n == 1 else 's'} you asked for could not be checked"
        miss = n - u
        head = f"{miss} of the {of} things you asked for" if of >= n else f"{miss} thing{'' if miss == 1 else 's'} you asked for"
        return f"{head} {'was' if miss == 1 else 'were'} not met and {u} could not be checked"
    verb = "was" if n == 1 else "were"
    if of == 1 and n == 1:
        return "the one thing you asked for was not met"
    if of >= n:
        return f"{n} of the {of} thing{'' if of == 1 else 's'} you asked for {verb} not met"
    return f"{n} thing{'' if n == 1 else 's'} you asked for {verb} not met"


__all__ = ["DEFAULT_LEAD", "DEFAULT_LEADS", "GATE_CONCERN", "MEASURED_VERDICT", "NOT_REVIEWED", "OPUS_UNMET",
           "REVIEW_CONCERNS", "REVIEW_INCONCLUSIVE", "WRAPPED_SURFACE", "asks_missed_words", "asks_of",
           "review_outcome_of"]
