# Responsibility: THE CARD'S PROCEED, TAKEN IN A TEST (contracts/start_gate): a test of what comes after the press - a
#   study's first round, a version saved, a run dispatched - makes the press it stands for, around the one call that
#   needs it. Nothing else in the unit tier opens the gate, so a call that starts work without a press is refused there.
# Boundaries: test support only; it grants what one button would and nothing more.
from __future__ import annotations

from meshpipeline.contracts import start_gate as _SG


def study(study_id, session_id: str = ""):
    """The study (or mesh family) card's Proceed: its first round may start."""
    return _SG.pressed(_SG.CARD, session_id=str(session_id), kind="study", ref=str(study_id))


def version(proposal_id, session_id: str = ""):
    """The version card's Proceed: that proposal may be saved."""
    return _SG.pressed(_SG.CARD, session_id=str(session_id), kind="version", ref=str(proposal_id))


def plan(session_id: str = ""):
    """The plan card's Proceed: one run of this part may be dispatched."""
    return _SG.pressed(_SG.CARD, session_id=str(session_id), kind="plan")


__all__ = ["plan", "study", "version"]
