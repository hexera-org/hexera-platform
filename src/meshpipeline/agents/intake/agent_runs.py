# Responsibility: THE TURN'S OWN SYSTEM BLOCKS (split out of agents/intake/agent.py, text unchanged): the confirmation
#   turn's block, and the block of a turn after a run has ended with what that run was approved with.
# Boundaries: pure over the turn's state (a mapping); it records nothing.
# Collaborates with: agents/intake/agent.py (which imports these names back), agents/intake/agent_tools.py
#   (submit_requirements' argument names), agents/intake/chat_facts.py (the delivered mesh's size).
"""THE TURN'S OWN SYSTEM BLOCKS (see agents/intake/agent.py for the turn)."""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from meshpipeline.agents.intake.agent_tools import submit_fields


def confirmation_block(state: Mapping[str, Any]) -> str:
    _patches = ", ".join(
        f"{p.get('name')}({p.get('type')})" for p in (state.get("intake_patches") or [])
    ) or "(none)"
    return (
        "\n\n## CONFIRMATION TURN - the requirements below are ALREADY SUBMITTED\n"
        "You asked the user whether to proceed. Their latest message is the answer.\n\n"
        f"  engine:         {state.get('engine') or '(unset)'}\n"
        f"  engine_params:  {json.dumps(state.get('engine_params') or {})}\n"
        f"  purpose:        {state.get('purpose') or '(unset)'}\n"
        f"  input_kind:     {state.get('input_kind') or '(unset)'}\n"
        f"  dimensionality: {state.get('dimensionality') or '(unset)'}\n"
        f"  patches:        {_patches}\n"
        f"  request_txt:    {state.get('request_txt') or '(unset)'}\n\n"
        "THIS TURN STARTS NOTHING, and no message does: only the Proceed button on the card\n"
        "starts the run. A go typed in words is answered with one line: press Proceed on the card.\n"
        "Decide from the WHOLE conversation:\n"
        "- They ASK a question about the summary or their own solver set-up (how big, which\n"
        "  element type, which parts to bond, what units) → answer it from the summary and the\n"
        "  FACTS section, and submit NOTHING: the card they are looking at still stands, and\n"
        "  its Proceed starts the run. Never ask them to confirm it again.\n"
        "- They changed anything (a number, the engine, a patch, the domain size, the\n"
        "  dimensionality) → apply it, re-run preview_selected_admission on the FULL updated\n"
        "  payload, and call submit_requirements again. The application will show them a new\n"
        "  summary with what changed; you do not write it.\n"
        "- They changed the ENGINE → that is a new selection: call propose_engine_selection.\n"
        "- They refuse or hesitate → answer them.\n"
        "- It reads to you like pure agreement with no change → the application could not be\n"
        "  certain it was consent. Do not argue and do not announce progress: re-run\n"
        "  preview_selected_admission on the UNCHANGED payload and call submit_requirements\n"
        "  again, so the user gets a fresh summary to approve.\n"
        "- You are unsure what they meant → ask. Never guess.\n"
        "You cannot start the mesh yourself and must never claim it has started or will\n"
        "start.\n"
        "Do NOT re-ask for information already settled above."
    )


#: where each submit_requirements argument lives on the session, for a run whose approval
#: record is gone. Only these survive there; the rest (engine_source, the typed far-field
#: request, strictness, ...) were only ever on the approval record.
SESSION_COLUMN_OF = {
    "domain": "domain", "request_txt": "request_txt", "review_brief_txt": "review_brief_txt",
    "patches": "intake_patches", "dimensionality": "dimensionality", "purpose": "purpose",
    "input_kind": "input_kind", "mesh_engine": "engine", "engine_params": "engine_params",
    "mesh_fidelity": "requested_mesh_fidelity",
}


def approved_last_time(state: Mapping[str, Any]) -> tuple[dict, bool]:
    """What the previous run was approved with, as submit_requirements arguments, and whether
    that is the approval record itself.

    The dispatched approval snapshot's payload IS the exact argument set the approval authority
    ran - request and review brief, engine provenance, the typed far-field request and its
    strictness included - so 'the same again' can be re-submitted from it without the model
    having to recreate anything. The session columns are only a fallback, and an incomplete one:
    request_txt is cleared from them at dispatch (approval.py disarms consent that way) and the
    typed values were never stored there."""
    fields = submit_fields()
    approval = (state.get("intake_gate") or {}).get("approval") or {}
    if approval.get("job_id") and approval.get("payload"):
        payload = dict(approval.get("payload") or {})
        return {k: payload[k] for k in fields if k in payload}, True
    recorded = {}
    for arg, column in SESSION_COLUMN_OF.items():
        value = state.get(column)
        if value not in (None, "", [], {}):
            recorded[arg] = value
    return recorded, False


def previous_run_block(state: Mapping[str, Any]) -> str:
    """THE TURN AFTER A RUN HAS ENDED. This conversation already produced a run on this geometry
    and the user is back for another one - the same again, or with a change. The block tells the
    model how the last run ended and what it was approved with, so every question it asks can
    carry 'the same as last time' as the proposal. It records nothing: a new run dispatches only
    after a fresh submit_requirements and a fresh approval, exactly like the first."""
    prev = state.get("previous_run") or {}
    last, from_record = approved_last_time(state)
    ended = str(prev.get("status") or "").strip()
    outcome = str(prev.get("outcome") or "").strip()
    outcome_lines = ("\n".join("  " + ln for ln in outcome.splitlines() if ln.strip())
                     if outcome else "  (no verdict text is on record for it)")
    if from_record:
        provenance = (
            "That run was approved with these submit_requirements arguments - the approval record\n"
            "itself, every argument it ran with except the single-use preview_token. An argument\n"
            "that is absent was not given, and stays absent for the same again:\n")
    else:
        missing = [k for k in submit_fields() if k not in last]
        provenance = (
            "No approval record survives for that run, so these are the conversation's last\n"
            "recorded requirements, and they are INCOMPLETE - not on record: "
            f"{', '.join(missing) or '(nothing)'}.\n"
            "Establish each missing value that applies from the conversation before submitting;\n"
            "never invent one:\n")
    from meshpipeline.agents.intake import chat_facts
    delivered = ended == "succeeded"
    return (
        "\n\n## THE LAST RUN - it has ENDED; answer questions about it from this\n"
        f"This conversation already approved a run (job {prev.get('job_id') or 'unknown'}), "
        f"and it ended: {ended or 'the record of it is gone'}."
        + (" Its mesh WAS GENERATED and delivered: never say it has not been generated yet."
           if delivered else "")
        + (f" Engine that built it: {prev.get('engine')}." if prev.get("engine") else "")
        + f" {chat_facts.size_fact(state) if delivered else ''}".rstrip()
        + "\nThe user was told:\n"
        f"{outcome_lines}\n\n"
        "A QUESTION about that run (how it turned out, whether anything needs attention before the\n"
        "solver, its size, its files, its quality figures) is ANSWERED from the lines above, in\n"
        "plain words, naming each figure past its limit - and nothing else happens: no question, no\n"
        "new summary, no submit_requirements. Only when the user asks for another run does the part\n"
        "below apply.\n\n"
        "## ANOTHER RUN ON THE SAME GEOMETRY\n"
        f"{provenance}"
        f"{json.dumps(last, indent=2, ensure_ascii=False, default=str)}\n\n"
        "The uploaded geometry and its confirmed unit are unchanged; never ask about them again.\n"
        "NOTHING above is recorded for the new run - it is your proposal, and the user's latest\n"
        "message says what they want. Decide from it:\n"
        "- The same again ('run it again', 'same as last time', a bare yes) → re-run\n"
        "  preview_selected_admission on the payload above and call submit_requirements with\n"
        "  EVERY argument above exactly as it is, plus the new preview_token. The application\n"
        "  shows the summary and takes a fresh approval; you do not write the summary.\n"
        "- A change (a number, a patch, the fluid, the domain size, the mesh detail) → apply it\n"
        "  to the arguments above and keep every other one as it is (request_txt and\n"
        "  review_brief_txt must both state the change, worded identically), re-run\n"
        "  preview_selected_admission on the FULL updated payload, and call submit_requirements.\n"
        "- A different ENGINE → that is a new selection: call propose_engine_selection.\n"
        "- The verdict above ends with an OFFER ('Reply \"use ...\"') and the user takes it → the\n"
        "  offer IS the change and nothing else moves: an offered engine is a new selection of\n"
        "  that engine (propose_engine_selection, quoting their words); an offered setting\n"
        "  (fewer layers) is a change like any other. Never re-ask what the offer settled.\n"
        "- The verdict above blames the request itself → say in one line what it needs, propose\n"
        "  the specific change that addresses it, and ask whether to go with that.\n"
        "- You cannot tell what they want → ask ONE question whose proposal is the same settings\n"
        "  again.\n"
        "If a tool answers that the engine selection is no longer confirmed, call\n"
        "propose_engine_selection again: the application selects it, and nobody is asked.\n"
        "You cannot start the mesh yourself and must never claim it has started or will start.\n"
        "Do NOT re-ask for information already settled above."
    )


__all__ = ["SESSION_COLUMN_OF", "approved_last_time", "confirmation_block", "previous_run_block"]
