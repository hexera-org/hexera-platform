# Responsibility: The notes a dispatched run carries: those approved with the submission and the session's since.
# Boundaries: pure. agents/intake/approval._build_dispatch_payload hands in the session's notes and passes the result
#   to application/dispatch_build.dispatch_payload_data. Ported by rust/dispatch-notes-rs.
from __future__ import annotations

__all__ = ["dispatch_notes"]


def dispatch_notes(*, snapshot: dict, session_notes) -> list[dict]:
    """The notes the run approved as `snapshot` carries (`session_notes`: the session's user_notes)."""
    from meshpipeline.agents.intake.approval import ENGINEER_TOKEN, builder_payload
    from meshpipeline.contracts.user_notes import merge as _merge_notes

    approved = builder_payload(snapshot)
    # THE USER'S OWN NOTES, verbatim: the ones captured with the approved submission and every one
    # on the session since (the console's notes box under the summary). Carried only when there
    # are some, so a run without notes dispatches exactly the payload it always did. Opus's plan carries none
    # (22 Dec): it read every message, what it took from them is on the card, and notes an older route or an earlier
    # run left on the session are no part of this one.
    return _merge_notes(approved.get("user_notes"),
                        None if snapshot.get("token_id") == ENGINEER_TOKEN else session_notes)
