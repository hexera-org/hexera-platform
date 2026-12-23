# Responsibility: THE PLAN CARD'S PROCEED ON A PART OPUS OWNS, between the card and the job, as values (split out of
#   agents/intake/message.py's arm_for_press and agents/intake/approval.py's create_for_engineer and _open_transaction,
#   text unchanged but for the clock): the confirmed selection and the approval record's fields made from the pressed
#   card's payload, the gate the press re-armed, and the gate with the approval dispatched to its job.
# Owns: nothing durable - every function reads values it is given.
# Boundaries: pure - no store, no session row, no lock. The clock and new ids are handed in (`selection_now`,
#   `selection_id`, `pressed_at`, `now`); the callers read time.time() and uuid.uuid4().hex in the order they always did.
#   What approval.py holds itself - engineer_payload, create (create_at), rearm (rearm_at) and its constants - the
#   callers compute with approval.py and hand in. The source reference arrives as its identity()
#   (admission_token._Identified).
"""THE PROCEED OF OPUS'S PLAN CARD, as values (see agents/intake/message.arm_for_press)."""
from __future__ import annotations

from typing import Any


def engineer_record_at(*, owner_id: str, session_id: str, payload: dict, source_identity: dict | None, revision: str,
                       proposal_msg_count: int, token_id: str, selection_now: float,
                       selection_id: str) -> tuple[dict, dict]:
    """approval.create_for_engineer's selection and record, the clock and ids given: (its confirmed engine selection,
    made at `selection_now` with the id `selection_id`; the keyword arguments of approval.create for the record, which
    reads its own clock and id after these). `token_id`: approval.ENGINEER_TOKEN. The source reference as its
    identity() (None: none)."""
    from meshpipeline.agents.intake import admission_token as at
    from meshpipeline.agents.intake import engine_selection as es
    source_ref = None if source_identity is None else at._Identified(source_identity)
    sel = es.select_from_structured_input_at(payload["mesh_engine"], session_id=str(session_id),
                                             owner_id=str(owner_id), revision=str(revision),
                                             now=selection_now, new_id=selection_id)
    canon = at.canonical_payload(payload["mesh_engine"], payload["purpose"], payload["input_kind"],
                                 payload["dimensionality"], payload["patches"], payload["engine_params"])
    intent = at.approved_intent_canonical(
        engine=payload["mesh_engine"], purpose=payload["purpose"], input_kind=payload["input_kind"],
        dimensionality=payload["dimensionality"], patches=payload["patches"], engine_params=payload["engine_params"],
        requested_mesh_fidelity=payload["mesh_fidelity"], requested_extents=payload.get("requested_extents"),
        reference_length_m=payload.get("reference_length_m"), flow_axis=payload.get("flow_axis"),
        requirements_strict=bool(payload.get("requirements_strict") or False),
        request_txt=payload["request_txt"], source_ref=source_ref)
    return sel, {"owner_id": str(owner_id), "session_id": str(session_id), "selection_id": sel["id"],
                 "token_id": token_id, "canonical": canon, "fingerprint": at.fingerprint(canon),
                 "intent_canonical": intent, "intent_fingerprint": at.fingerprint(intent), "payload": dict(payload),
                 "summary": "",  # Opus's card shows the plan
                 "proposal_revision": str(revision), "proposal_msg_count": int(proposal_msg_count)}


def user_count(messages: Any) -> int:
    """How many of the conversation's messages are the user's (what a re-armed plan expects the next of)."""
    return sum(1 for m in messages if isinstance(m, dict) and m.get("role") == "user")


def plan_at_press(approval: dict | None, reopened_key: str) -> bool:
    """Whether the press has a plan to arm: an approval with a payload, its part not reopened since (`reopened_key`:
    approval.PART_REOPENED)."""
    return not (not approval or not approval.get("payload") or approval.get(reopened_key))


def pressed_gate_at(gate: dict, approval: dict, rearmed: dict, *, pressed_at: float, selection_now: float) -> dict:
    """THE PRESS IS THE CONSENT: the gate with the plan the press re-armed (`rearmed`: approval.rearm of `approval`)
    stamped with the press's time `pressed_at` and, when the gate's confirmed selection is the approval's, that
    selection kept for an hour from `selection_now` (read after it). A new gate; the one given is left as it was."""
    from meshpipeline.agents.intake import engine_selection as es
    gate = dict(gate)
    gate["approval"] = {**rearmed, "pressed_at": pressed_at}
    # THE PRESS IS THE USER'S CONFIRMATION (18 Dec, Areen on dev): the engine confirmed for this plan stays confirmed
    # for its press however long the first mesh and the talk about it took - a confirmed selection lapses an hour
    # after it was confirmed, and Proceed on a change to mesh #1 was refused "no longer confirmed"
    sel = gate.get("selection")
    if isinstance(sel, dict) and sel.get("id") and sel.get("id") == approval.get("selection_id") \
            and sel.get("state") == es.CONFIRMED:
        gate["selection"] = {**sel, "expires_at": selection_now + es.CONFIRMED_TTL_S}
    return gate


def dispatched_gate_at(gate: dict, snapshot: dict, job_id: str, now: float, card: dict | None = None, *,
                       status: str, card_key: str) -> dict:
    """awaiting_confirmation -> dispatched: the gate with the approval `snapshot` given the status `status`
    (approval.DISPATCHED) and its job `job_id` at `now`, the plan card as approved beside it under `card_key`
    (approval.APPROVED_CARD) when there is one. A new gate; the one given is left as it was."""
    gate = dict(gate)
    gate["approval"] = {**snapshot, "status": status,
                        "job_id": str(job_id), "dispatched_at": now,
                        **({card_key: card} if card else {})}
    return gate


__all__ = ["dispatched_gate_at", "engineer_record_at", "plan_at_press", "pressed_gate_at", "user_count"]
