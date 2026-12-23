# Responsibility: Run the intake conversation and produce a typed, approved job.
# Owns: system-prompt composition, the conversation turn, and the node's state patch.
# Boundaries: it establishes intent; it never meshes, and it never proceeds past an unconfirmed geometry scale.
# Collaborates with: agents/intake/approval.py, engine_selection.py and unit_clarification.py.

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import Mapping
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import meshpipeline.settings.policy as polcfg
from meshpipeline.agents.intake import approval as ap
from meshpipeline.agents.intake import engine_selection as es
from meshpipeline.agents.intake import flow, measured_choice, plan_submission, refusal, turn
from meshpipeline.agents.intake import settings as icfg
from meshpipeline.agents.intake.agent_case import case_from_words as _case_from_words  # noqa: F401
from meshpipeline.agents.intake.agent_case import declared_case as _declared_case  # noqa: F401
from meshpipeline.agents.intake.agent_case import thermal_declared as _thermal_declared  # noqa: F401
from meshpipeline.agents.intake.agent_messages import (  # noqa: F401 - re-exported: its callers read them here
    MAX_TURN_PICTURES,
    NO_VISION_LINE,
    PICKED_LINE,
    PICKED_NUMBERS,
)
from meshpipeline.agents.intake.agent_messages import build_llm_messages as _build_llm_messages  # noqa: F401
from meshpipeline.agents.intake.agent_messages import mark_of_turn as _mark_of_turn  # noqa: F401
from meshpipeline.agents.intake.agent_messages import picks_named as _picks_named  # noqa: F401
from meshpipeline.agents.intake.agent_messages import pictures_of as _pictures_of  # noqa: F401
from meshpipeline.agents.intake.agent_messages import shows_a_picture as _shows_a_picture  # noqa: F401
from meshpipeline.agents.intake.agent_messages import with_no_vision_line as _with_no_vision_line  # noqa: F401
from meshpipeline.agents.intake.agent_messages import with_part_views as _with_part_views  # noqa: F401
from meshpipeline.agents.intake.agent_messages import with_pictures as _with_pictures  # noqa: F401
from meshpipeline.agents.intake.agent_prompt import (  # noqa: F401 - re-exported: its callers read them here
    APP_REACH,
)
from meshpipeline.agents.intake.agent_prompt import block_ask_plainly as _block_ask_plainly  # noqa: F401
from meshpipeline.agents.intake.agent_prompt import (
    block_attachments_and_faces as _block_attachments_and_faces,  # noqa: F401
)
from meshpipeline.agents.intake.agent_prompt import block_geometry_check as _block_geometry_check  # noqa: F401
from meshpipeline.agents.intake.agent_prompt import block_plain_text as _block_plain_text  # noqa: F401
from meshpipeline.agents.intake.agent_prompt import block_propose_first as _block_propose_first  # noqa: F401
from meshpipeline.agents.intake.agent_prompt import block_quality_criteria as _block_quality_criteria  # noqa: F401
from meshpipeline.agents.intake.agent_prompt import block_thermal_model as _block_thermal_model  # noqa: F401
from meshpipeline.agents.intake.agent_prompt import block_user_notes as _block_user_notes  # noqa: F401
from meshpipeline.agents.intake.agent_runs import SESSION_COLUMN_OF as _SESSION_COLUMN_OF  # noqa: F401
from meshpipeline.agents.intake.agent_runs import approved_last_time as _approved_last_time  # noqa: F401
from meshpipeline.agents.intake.agent_runs import confirmation_block as _confirmation_block  # noqa: F401
from meshpipeline.agents.intake.agent_runs import previous_run_block as _previous_run_block  # noqa: F401
from meshpipeline.agents.intake.agent_tools import (  # noqa: F401 - re-exported: its callers read them here
    INTAKE_TOOLS,
    LOOK_UP_MESH_TOOL,
    SEND_BACK_CHANGE_TOOL,
)
from meshpipeline.agents.intake.agent_tools import submit_fields as _submit_fields  # noqa: F401
from meshpipeline.agents.intake.executor import (
    IntakeExecutionState,
    IntakeToolExecutor,
    fea_path,
)
from meshpipeline.agents.intake.loop_policy import IntakeLoopPolicy
from meshpipeline.agents.intake.validation import (
    normalise_submission,  # noqa: F401
)

# The submit-validation if-forest lives in its own module; the tool SCHEMA below
# reuses its role/dimensionality vocab so the contract and the checks never drift.
from meshpipeline.contracts import model_inference as llm_router

logger = logging.getLogger(__name__)

from meshpipeline.agents.loop.diagnostics import sanitized as _sanitize_run_record  # noqa: E402
from meshpipeline.agents.loop.runner import run_agent_loop  # noqa: E402
from meshpipeline.agents.loop.tracing import TraceContext  # noqa: E402
from meshpipeline.contracts.agent_loop import (
    LoopExit as _LoopExit,
)
from meshpipeline.contracts.agent_loop import (
    LoopLimits as _LoopLimits,
)
from meshpipeline.trace.sink import PublicTraceSink  # noqa: E402


def _implemented_engine_names() -> list[str]:
    from meshpipeline.engines.registry import engine_names
    return engine_names()


_IMPLEMENTED_ENGINES = _implemented_engine_names()


# PipelineState is the inter-node contract (defined in graph.py). Imported under
# TYPE_CHECKING only - annotations are strings here, so this adds typing/IDE support
# without a runtime import (which would cycle: graph imports these node modules).
if TYPE_CHECKING:
    from meshpipeline.contracts.pipeline_state import PipelineState


def _intake_sees_pictures() -> bool:
    from meshpipeline.agents.intake.settings import INTAKE_ROUTE
    from meshpipeline.contracts.model_routing import Capability
    return Capability.MULTIMODAL in INTAKE_ROUTE.required_capabilities


# intake system-prompt composition
# The system prompt = the static prompt file + DECLARED blocks. Every block is
# registered here with a name and its purpose - features must add blocks via
# this registry (tests/test_data_contract.py enforces it), never by ad-hoc
# `system += ...` appends whose intent gets lost.


def _block_engine_first() -> str:
    from meshpipeline.engines.registry import ENGINE_CATALOG, catalog_menu, engine_label
    native_qs = "\n".join(
        f"  [{engine_label(sp.name)}] {sp.intake_guidance}"
        for sp in ENGINE_CATALOG.values() if sp.implemented and sp.intake_guidance)
    declared_params = "\n".join(
        f"  [{engine_label(sp.name)}] {p.key} ({' | '.join(p.values)}): {p.ask}"
        for sp in ENGINE_CATALOG.values() if sp.implemented
        for p in sp.intake_params)
    advisories = "\n".join(
        f"  [{engine_label(sp.name)}] {a}"
        for sp in ENGINE_CATALOG.values() if sp.implemented
        for a in sp.intake_advisories)
    return (
        "\n\nENGINE FIRST - QUESTION-ORDER POLICY (this is the single authority for how the engine "
        "is settled; it overrides any general ordering hint elsewhere in the prompt):\n"
        "  1. The engine is a DIRECT USER INPUT, never inferred and never inferred FROM (do not "
        "     read the engineering purpose off the engine name - a mesher's name does not imply a use case).\n"
        "  2. If the user has ALREADY named an engine (in their message or earlier in the chat), "
        "     that answer is AUTHORITATIVE: ACCEPT it (engine_source=user_direct) and do NOT ask "
        "     them to choose or confirm it again - never re-derive or second-guess it from the "
        "     geometry, and never silently change it.\n"
        "  3. If the user has NOT named an engine, the APPLICATION CHOOSES IT - nobody is asked. As "
        "     soon as you know what the mesh is for (the purpose), BEFORE any engine-specific "
        "     parameter, call propose_engine_selection with the engine you would use for THIS case "
        "     and a short `reason`; the application selects the best engine for the part (its "
        "     measured choice wins over yours) and tells you which. Never ask the user which engine, "
        "     never offer a list of engines, and never mention lab evidence (pass rates, runs, "
        "     percentages) - the plan card names the engine (engine_source=suggested_confirmed). "
        "     Only the user's own words change it ('use cfMesh'). When a MEASURED ENGINE "
        "     RECOMMENDATION block follows, propose ITS recommended engine. Without one, pick from "
        "     this catalog, judged against the purpose, the geometry check and what the user said. "
        "     Each engine's 'Takes' line is a hard limit: propose only one that takes the uploaded "
        "     file (a CAD solid, or a surface mesh such as an STL) for this flow - the application "
        "     refuses any other. Its 'Delivers' line is what the user gets: when the case needs the "
        "     wall resolved (forces, wall shear, heat transfer, a y+ target), prefer an engine that "
        "     delivers a body-fitted wall with near-wall prism layers:\n"
        + catalog_menu() + "\n"
        "  4. Ask only ONE substantive question per turn; if a prerequisite (e.g. the purpose) is "
        "     needed to explain a compatibility conflict, ask the minimum necessary question.\n"
        "  5. Never name an engine unprompted. Do NOT list, compare or rank engines unless the user "
        "     explicitly asks for a recommendation.\n"
        "  6. THE ENGINE IS NEVER AN ASSUMPTION. Never go on with an engine the application has not "
        "     selected, and never write one into your reply as 'assumed', 'unconfirmed', 'not "
        "     stated' or 'carried forward' - if it is not settled, settle it (rule 3).\n"
        "  7. ONCE SETTLED, LEAVE IT ALONE. After the user named the engine or the application selected it, do not "
        "     mention it again - no 'for the X setup', no 'using X', no recap - unless the user "
        "     asks about it, a check refuses it, or a soft limitation needs its one 'Heads-up:' "
        "     line. The summary the user approves shows it. The application sends back a reply "
        "     that breaks this or rule 6.\n"
        "  8. WHAT 'REQUIRED' MEANS: only the fields submit_requirements marks required. A question "
        "     about anything else (what else might be inside the geometry, how a target will be met, "
        "     a preference) is a courtesy, never a reason to withhold a submission. When the user "
        "     tells you to proceed with standard defaults, or that everything needed is already "
        "     stated, every such courtesy question is ANSWERED: note the assumption in request_txt "
        "     (not in your reply) and move on. And never ask again for a value the user has already "
        "     given - exact port coordinates ARE their locations.\n"
        "Once the engine is settled, ask your follow-up questions in THAT ENGINE'S native concepts "
        "- the way its users think - not through a generic abstraction, and without naming the "
        "engine:\n" + native_qs + "\n"
        "FALLBACK - only when you cannot yet tell what kind of case it is: ask the objective-"
        "level question first (a body in a far-field vs a coupled multi-region assembly vs an "
        "internal passage), then propose as in rule 3. The selected engine is ALWAYS shown on the "
        "plan card and the user's own words override it; nobody is asked to agree to it "
        "(engine_source=suggested_confirmed). If the engine the user chose looks ill-suited (judge "
        "against the catalog gists), say so ONCE with your reasoning and ask them to "
        "confirm (do NOT name a replacement engine unless they ask); if they confirm, their word "
        "is final - the pipeline honors it.\n"
        "Each engine DECLARES the parameters you must settle with the user "
        "before submitting (engine_params in submit_requirements - validated "
        "mechanically against the chosen engine; answers for an abandoned "
        "engine choice do not carry over):\n" + declared_params
        + "\n\nSOFT LIMITATIONS - a HEADS-UP, never a gate. Distinct from the hard "
        "impossibilities above (a mesher that physically cannot produce the purpose's "
        "mesh - those are REJECTED). These are things the chosen engine CAN hit but does "
        "not always hit; whether they bite depends on the specific geometry. When the "
        "user's engine + purpose + the geometry they describe fall into one of these - "
        "judge it yourself, using these declared tendencies AND your own meshing "
        "knowledge (web_search if unsure) - raise it ONCE, in one line that starts 'Heads-up:', "
        "BEFORE submitting: "
        "say what may fall short and why, note it MIGHT be fine for their case, and that they can "
        "switch engines if they prefer - but recommend a SPECIFIC alternative engine only if they "
        "ask. Then let them decide - "
        "you do NOT block, downgrade their choice, or refuse to submit. Do NOT recite a "
        "limitation that is irrelevant to their geometry. The declared tendencies:\n"
        + advisories
    )


def _block_purpose_map() -> str:
    # The words for what the mesh is for are routed by the application (application/purpose_map),
    # not guessed here: a 60-phrase audit on shared dev (2026-10-19) found thermal answers reached
    # no thermal path at all (0 of 6) and unclear ones defaulted to CFD without asking.
    from meshpipeline.application import purpose_map as pm
    return (
        "\n\nPURPOSE MAP - THE APPLICATION ROUTES WHAT THE MESH IS FOR:\n"
        "The application reads the user's answer and sends the job down one path: CFD (a fluid "
        "through or around the part), FEA (the part's own strength, stress or vibration), or "
        "electronics cooling. When the words did not say, it asked ONE short question with two "
        f"buttons - '{pm.DOMAIN_QUESTION}' or '{pm.THERMAL_QUESTION}' - and the user's "
        "answer to it is their purpose. Never ask it again, in any wording.\n"
        "- Electronics cooling (cooling, a fan, a heat sink, a chip, a board): the purpose is "
        "conjugate heat transfer when the geometry check confirmed an assembly of solid parts; "
        "otherwise it is the cooling air through or around the part, as the check confirmed. "
        "Never structural.\n"
        "- Heat moving through a solid part (conduction, the temperature inside the part, thermal "
        "stress or expansion) is the FEA path's 'heat in a solid part', which is coming "
        "soon: the part is meshed as for static stress (purpose Structural / FEA) - say so in one plain "
        "line if the user asks for it, and never set it up as a flow.\n"
        "- An ECXML upload is always the electronics thermal model (its own block above)."
    )


def _block_fea_path() -> str:
    # The audit's bracket chat proposed '1 kN downward on the opposite end face' and 'steel
    # E=210 GPa' that nobody had said, and promised refinement the engine could not do. FEA
    # version 1 asks ONE thing (design section 3.2): every face is named for the user's solver.
    from meshpipeline.application import purpose_map as pm
    soon = ", ".join(pm.ANALYSIS_LABELS[k].lower() for k in pm.ANALYSIS_KEYS if k not in pm.V1_ANALYSES)
    return (
        "\n\nTHE FEA PATH - ONE QUESTION, NOTHING INVENTED:\n"
        "When the 'GEOMETRY CHECK (confirmed by the user):' message continues "
        "'a solid part for structural analysis (FEA)', the user confirmed their part, its unit "
        "and its size on the FEA stage. The case is settled: purpose Structural / FEA, input kind "
        "Solid body, dimensionality 3D. Never ask about any of it, about a fluid, openings, a flow "
        "direction or a far field. When it says the part is an assembly of several parts and how "
        "they are connected (bonded or contact), that is settled on the stage too: it is still one "
        "structural solid case - never a thermal or multi-region fluid model - and never ask again "
        "how the parts are joined. When it says 'Meshed as: a shell' or 'Meshed as: a solid', that "
        "was settled on the stage too (SHSTAGE-5): never ask shell or solid, and keep dimensionality 3D "
        "(the shell is the part's own mid-surface, made by the application).\n"
        "- The analysis is static stress unless the user said another (vibration / modal, buckling). "
        "Never ask which analysis: the user's own words set it, and saying nothing means static. "
        f"These are coming soon: {soon}. If the user picks one, say in one plain line that it is "
        "coming soon and the part is meshed as for static stress (the same solid mesh, every face "
        "named), and carry on.\n"
        "- Supports, loads and materials are OPTIONAL. Never ask for them, never propose them, and "
        "never invent one: no forces, pressures, fixed faces or materials the user did not state, "
        "in a reply, in request_txt or in review_brief_txt. Every face of the part is kept as a "
        "named group in the delivered file, so the user applies supports and loads in their own "
        "solver. A support or load the user states themselves is recorded as they said it.\n"
        "- patches: [] (every face is named by the mesher), unless the user named faces with a "
        "role themselves.\n"
        "- Never promise refinement the engine does not do ('I will refine around the holes'): "
        "the mesh is sized from the part.\n"
        "- Never ask about a detail level, an element count or mesh fidelity: an FEA part gets the mesh "
        "its rules recommend (there is no detail level), held under the element limit by the plan.\n"
        "- The ENGINE and the ELEMENT ORDER are settled on the FEA path: call "
        "propose_engine_selection once (the application selects the solid mesher without a "
        "question) and use element_order 2 - quadratic 10-node tetrahedra. Never ask which engine "
        "or mesher, never ask first-order or second-order, and never speak of near-wall or prism "
        "layers, a far field or flow - a solid mesh has none of them.\n"
        "- request_txt says: the part, its unit and size, the analysis type, a solid mesh of "
        "quadratic tetrahedra with every face named, and any support, load or material ONLY if "
        "the user stated it. review_brief_txt describes mesh quality only: the solid meshed whole, "
        "every face present as a named group, well-shaped elements, thin walls and small features "
        "kept."
    )


INTAKE_PROMPT_BLOCKS: tuple = (
    ("quality_criteria", "evidence-backed production-grade bars the intake can cite",
     _block_quality_criteria),
    ("engine_first", "engine as direct user input; an unnamed engine is chosen by the application, nobody is asked; a typed engine wins; once settled never restated; native follow-ups",
     _block_engine_first),
    ("geometry_check", "facts the user confirmed on the geometry-check picture are declared; never re-asked",
     _block_geometry_check),
    ("thermal_model", "a whole thermal model confirmed on its panel: the case, engine and level are settled; nothing is asked; no generic-CFD words",
     _block_thermal_model),
    ("purpose_map", "the application routes what the mesh is for (CFD, FEA, electronics cooling, heat in a solid); unclear words got its one two-button question; never asked again",
     _block_purpose_map),
    ("fea_path", "an FEA part confirmed on its stage: the analysis type is the only required question; supports, loads and materials are optional, never asked or invented; coming-soon types meshed as static",
     _block_fea_path),
    ("propose_first", "every question carries a proposed answer read from what is known; 'ok' or 'I do not know' accepts it; one unclear reply and the model moves on; no question twice; the engine is never asked, the unit is asked",
     _block_propose_first),
    ("ask_plainly", "one clear thing per reply in plain words, a short numbered list when values are confirmed together; nothing settled is restated; no 'assumption' bookkeeping in chat",
     _block_ask_plainly),
    ("user_notes", "the notes are the plan card's box, kept verbatim; the model quotes requirement messages, maps a note onto declared fields only, never asks for notes itself",
     _block_user_notes),
    ("attachments_and_faces", "an attached file's text counts as the user's words; a number only seen in a picture is asked to be typed; a size typed with picked faces applies to those faces only",
     _block_attachments_and_faces),
    ("plain_text", "replies are plain text: no LaTeX or math markup; Unicode for superscripts, symbols and units; backticks only for patch and file names",
     _block_plain_text),
)


def compose_intake_system() -> str:
    system = polcfg.prompts.intake_system
    for _name, _purpose, build in INTAKE_PROMPT_BLOCKS:
        system += build()
    return system


def _execute_intake_tool(name: str, args: dict,
                         search_events: list | None = None) -> str:
    if name == "web_search":
        query = args.get("query", "")
        if not query:
            return "No query provided."
        import asyncio as _asyncio
        try:
            from meshpipeline.agent_tools.shared.web_search import web_search
            # no job exists during intake - the collector carries the search
            # record through the intake-events channel into events.jsonl
            result = _asyncio.run(web_search(query, collector=search_events))
            return result or "No relevant examples found."
        except Exception as exc:
            logger.warning("Intake: web_search tool failed: %s", exc)
            return f"web_search failed: {exc}"
    return f"Unknown tool: {name}"


def _extract_reply(result: dict) -> str:
    msgs = result.get("messages") or []
    assistant_msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") == "assistant"]
    if not assistant_msgs:
        logger.warning("_extract_reply: no assistant messages in intake result")
        return ""
    content = assistant_msgs[-1].get("content", "")
    if not content:
        logger.warning("_extract_reply: assistant message has empty content")
    return content


async def _measured_recommendation(state, state_messages):
    """The measured engine recommendation for this conversation's upload, or None: when the engine
    is already settled (pinned on the session, or confirmed), when no flow is known yet, or when no
    uploaded file is staged to measure (nothing to compare with the lab's shapes)."""
    if state.get("engine"):
        return None
    gate = state.get("intake_gate") if isinstance(state.get("intake_gate"), Mapping) else {}
    if es.state_of((gate or {}).get("selection")) == es.CONFIRMED:
        return None
    declared = _declared_case(state_messages)
    purpose = declared[0] if declared else str(state.get("purpose") or "")
    kind = declared[1] if declared else str(state.get("input_kind") or "")
    if not purpose:
        # NO STAGE WAS CONFIRMED (the part check did not finish, and the user carried on without it): the engine
        # is still RANKED on what is known - the flow the user's words name and the file itself - never left to
        # the model's guess (dev-areen 2026-12-01: a clean closed tail plane, "external flow around", got the
        # model's cfMesh instead of the ENG-12 pick)
        purpose, kind = _case_from_words(state_messages)
    if not purpose:
        return None
    if purpose == "structural" and kind in ("solid-body", ""):
        # AN FEA PART'S ENGINE IS SETTLED ON THE FEA PATH (agents/intake/executor.fea_path), so
        # there is nothing to rank - and measuring the upload here, inside the API, ran a 5.9 MB,
        # 1,478-face sheet-metal STEP out of the container's memory on every retry of its confirm
        # (dev-areen, 2026-10-22: ten OOM kills in ten minutes, each dropping every request in
        # flight on that instance).
        return None
    import asyncio

    from meshpipeline.engines.capability import flow_of
    from meshpipeline.pipeline.geometry_state import geometry_ref
    ref = geometry_ref(state)
    sid = str(state.get("session_id") or "")
    # API-NO-CAD: NOTHING IS FETCHED OR MEASURED IN A TURN (the yacht's confirm, 11 Dec: the measuring ran past the
    # request's 300 s and the confirm died with 503) - the traits the geometry worker kept, else none
    traits = await asyncio.to_thread(measured_choice.kept_traits, sid, flow_of(purpose), kind)
    # CHAT-N7: what the part check already counted (loose faces, open edges) where the kept traits lack it - so a file
    # that is not one closed solid gets its first pick at the plan, as the run's own measuring gives it
    traits = await asyncio.to_thread(measured_choice.with_check_facts, traits, sid, flow_of(purpose), kind)
    form = await asyncio.to_thread(measured_choice.upload_form, ref, sid)
    try:
        return measured_choice.rank(
            purpose=purpose, input_kind=kind, form=form, engines=_IMPLEMENTED_ENGINES,
            patches=list(state.get("intake_patches") or []), said="\n".join(turn.user_texts(state_messages)),
            source_format=measured_choice.source_format_of(getattr(ref, "suffix_hint", ""),
                                                           getattr(ref, "original_filename", "")),
            traits=traits, dimensionality=str(state.get("dimensionality") or ""))
    except Exception as exc:  # noqa: BLE001 - advice never breaks a turn
        logger.warning("Intake: engine recommendation unavailable (%s: %s)", type(exc).__name__, str(exc)[:200])
        return None


def _opus_part(state: Mapping, source_ref: Any) -> bool:
    """OPUS'S PART: application/engineer_chat.owns - the one check - read on the turn's session as the card reads it
    (reply_writer.card_session_of) with the upload's reference. Its plan and every line about it are Opus's: none of
    this turn's older lines (the conditions asked or said back after the plan, the analysis said back, the plan's
    lead) is written for it. (The chat hands Opus every message of such a part before this turn - api/v1/chat
    _opus_turn: this holds if one gets here all the same.) Never raises: unknown is Opus's once there is an upload (wave 5
    decision 2), as owns reads it."""
    from meshpipeline.agents.intake import reply_writer as _rw
    from meshpipeline.application import engineer_chat as EC
    session = _rw.card_session_of(state)
    session.geometry_source = source_ref
    return EC.owns(session)


def _tripwire_turn(what: str, state: Mapping) -> None:
    """pipeline/opus_run.never_on_opus on this turn's session as _opus_part reads it (the upload's reference from the
    turn's state)."""
    from meshpipeline.agents.intake import reply_writer as _rw
    from meshpipeline.pipeline import opus_run
    from meshpipeline.pipeline.geometry_state import geometry_ref
    try:
        session = _rw.card_session_of(state)
        session.geometry_source = geometry_ref(state)
    except Exception:  # noqa: BLE001 - the tripwire's own lookup never stops a turn
        return
    opus_run.never_on_opus(what, session)


def _thermal_names(session_id: str) -> tuple[str, ...]:
    """Every name the thermal model's file gives, as the geometry check read it; () when the
    check cannot be read (the vocabulary check then reads the reply whole)."""
    from meshpipeline.application.thermal_wording import file_names

    try:
        from meshpipeline.application.geometry_check import read_check

        view = (read_check(session_id) or {}).get("thermal") if session_id else None
    except Exception:  # noqa: BLE001 - the check without names is stricter, never looser
        return ()
    return tuple(file_names(view)) if isinstance(view, dict) else ()


async def node_intake(state: PipelineState) -> dict:
    job_id = state.get("job_id", "unknown")
    # The chat turn's keys beyond PipelineState's declared ones (previous_run, intake_gate) read
    # through a plain mapping view: same object, values typed Any instead of `object`.
    _view: Mapping[str, Any] = state

    # `awaiting_confirmation` is the CHAT turn after submit_requirements, where the user answers
    # "shall I proceed?". Intake must run then: its reply may agree, may agree AND change
    # something, may ask a question, may refuse. Only a model that reads the whole conversation can
    # tell those apart. (The pipeline GRAPH calls this node with request_txt already set and no
    # flag - it still short-circuits, as intake runs once per job.)
    _awaiting_confirmation = bool(state.get("awaiting_confirmation"))
    if state.get("request_txt") and not _awaiting_confirmation:
        logger.debug("Intake: request_txt already set - skipping - job_id=%s", job_id)
        return {}

    logger.info("Intake: starting - job_id=%s session_id=%s confirming=%s",
                job_id, state.get("session_id", ""), _awaiting_confirmation)
    # THE TRIPWIRE: the older intake's turn runs only off Opus's parts (api/v1/chat._opus_turn answers Opus's first)
    await asyncio.to_thread(_tripwire_turn, "the older intake (agents/intake/agent.node_intake)", state)

    system = compose_intake_system()
    if _awaiting_confirmation:
        system += _confirmation_block(state)
    elif state.get("previous_run"):
        # the conversation's run has ended and this turn starts another; once the new
        # requirements are submitted the confirmation block above takes over
        system += _previous_run_block(state)
    # CHAT-llm10: THE DELIVERED MESH, on every turn after a run (as measured, the asks and what each became, the
    # reviewer's notes, a revision's before and after, the earlier runs summarised) - never a gate
    _run_job = str((_view.get("previous_run") or {}).get("job_id") or "") if not _awaiting_confirmation else ""
    _change_faces: list = []
    if _run_job:
        from meshpipeline.application import run_context as _rc
        # CHAT-llm13: the faces or bodies picked on this message - that place's numbers from the delivered mesh
        _last_user = next((m for m in reversed(list(state.get("messages") or []))
                           if isinstance(m, Mapping) and m.get("role") == "user"), {})
        system += _rc.block_text(await _rc.for_chat(_run_job, str(state.get("session_id") or ""),
                                                    notes=state.get("user_notes"),
                                                    picked=_last_user.get("faces"),
                                                    mark=_mark_of_turn(state, _last_user), this_turn=True,
                                                    earlier_job_id=str((_view.get("previous_run") or {})
                                                                       .get("earlier_job_id") or "")))
        _change_faces = [f for f in (_last_user.get("faces") or ()) if isinstance(f, Mapping) and f.get("id")]
    # THE MEASURED RECOMMENDATION. While the engine is unsettled, the uploaded geometry is measured
    # and every engine that can take it is ranked by its lab record on shapes like it; the model
    # reads the ranking, and the one engine question proposes its best engine with the evidence.
    _recommendation = await _measured_recommendation(state, state.get("messages", []))
    system += measured_choice.prompt_block(_recommendation, settled=False)
    # WHAT THE APPLICATION KNOWS, on every turn: the user's notes, the delivered files' unit and the
    # mesh's size (or that it is not computed yet) - the chat answers from these, never a guess
    from meshpipeline.agents.intake import chat_facts
    system += chat_facts.facts_block(state)
    # CHAT-llm13: what this console can act on, as a fact on every turn (the after-run turn was asked the weather and
    # asked back for a location - the plan step's writer has had this since CHAT-llm12)
    system += APP_REACH
    # CHAT-llm3: with the plan standing, the answer ends on the next step in its own words (no fixed line appended)
    from meshpipeline.agents.intake import reply_writer as _rw
    _part = await asyncio.to_thread(_rw.part_facts, str(state.get("session_id") or "")) \
        if state.get("session_id") else {}
    # CHAT-llm11: what the part check settled and each part's treatment by name (a mixed model said as it is)
    _part = (await _rw.with_part_check({"part": _part} if _part else {}, state.get("messages") or [],
                                       str(state.get("session_id") or ""))).get("part") or {}
    system += _rw.intake_next_step_block(state, _part)
    if state.get("session_id") and not _run_job:
        # CHAT-llm13: a model of bricks (or shells and solids) - the plan's engine and elements as the card names them
        system += _rw.model_engine_block(await asyncio.to_thread(_rw.model_plan, SimpleNamespace(
            id=str(state.get("session_id")), messages=list(state.get("messages") or []),
            user_notes=list(state.get("user_notes") or [])), None))
        if state.get("request_txt"):
            # CHAT-N11: at the plan step, the plan card as it is on screen and the check's state - the same facts the
            # reply writer gets (the yacht's "which mesher will you use, and why?" is the intake's to answer)
            _card_s = _rw.card_session_of(state)
            system += _rw.plan_card_block(
                await asyncio.to_thread(_rw.plan_card_said, _card_s),
                await asyncio.to_thread(_rw.check_state, _card_s.id, _card_s.messages, planned=True))
    state_messages = state.get("messages", [])
    llm_messages = _build_llm_messages(system=system, state_messages=state_messages, place_held=bool(_run_job))

    _budget = turn.assess_budget(state_messages, awaiting_confirmation=_awaiting_confirmation)
    if _budget.exhausted:
        logger.warning("Intake: MAX_TURNS=%d reached - nudging toward closure (fail-safe, never "
                       "forcing a submit) - job_id=%s", turn.MAX_TURNS, job_id)
        llm_messages, state_messages = turn.apply_budget_nudge(llm_messages, state_messages)
    if turn.defers_to_default(turn.latest_user_text(state_messages)):
        # "I do not know, use a sensible default and continue" is an answer: the value is the
        # model's to choose. Said here, in code, before the model can ask the question again or
        # reply that the value "cannot be selected by default".
        logger.info("Intake: the user left the open question to the model - take the default "
                    "- job_id=%s", job_id)
        llm_messages, state_messages = turn.apply_default_nudge(llm_messages, state_messages)
    elif turn.answers_notes_question(state_messages):
        # The answer to the application's notes question - details or a plain no - closes it:
        # said here, in code, so the turn goes on to the summary rather than chatting about it.
        logger.info("Intake: the user answered the notes question - on to the summary - "
                    "job_id=%s", job_id)
        llm_messages, state_messages = turn.apply_notes_nudge(llm_messages, state_messages)

    _ctx = turn.hydrate(state, state_messages)
    # "use cfMesh" over the engine the application chose: the user's words win, read here before the model runs
    _picked = es.switch_by_words(
        _ctx.selection, session_id=_ctx.session_id, owner_id=_ctx.owner_id,
        revision=_ctx.revision, latest_user_message=_ctx.latest_user_msg)
    if _picked is not None:
        logger.info("Intake: engine selection CONFIRMED - the user picked %s "
                    "- job_id=%s", _picked["engine"], job_id)
        _ctx = dataclasses.replace(_ctx, selection=_picked)
    # A JobPublisher only exists once a job does - and Intake runs BEFORE one. Rather than mint a
    # fake job id or instantiate a worker-owned publisher in the request path, the turn collects
    # the same typed events through a sink and returns them with the response.
    _trace_publisher = state.get("publish") or state.get("_publisher") or PublicTraceSink()

    _exec_state = IntakeExecutionState(
        session_id=_ctx.session_id, owner_id=_ctx.owner_id, revision=_ctx.revision,
        user_msg_count=_ctx.user_msg_count, latest_user_msg=_ctx.latest_user_msg,
        user_texts=turn.user_texts(state_messages),
        conversation=tuple(state_messages),
        declared_case=_declared_case(state_messages),
        thermal=_thermal_declared(state_messages),
        source_ref=_ctx.source_ref, rec_authorized=_ctx.rec_authorized,
        pending=_ctx.pending, selection=_ctx.selection, approval=_ctx.approval,
        recommendation=_recommendation,
        # a question about the run that ended is answered, never made another run
        answer_only=(not _awaiting_confirmation
                     and chat_facts.asks_about_last_run(state, _ctx.latest_user_msg)))
    # CHAT-llm13: the delivered run the look_up_mesh tool reads (none before a run)
    _prev_run = state.get("previous_run")
    _exec_state.delivered_job = str(_prev_run.get("job_id") or "") if isinstance(_prev_run, Mapping) else ""
    _exec_state.earlier_job = str(_prev_run.get("earlier_job_id") or "") if isinstance(_prev_run, Mapping) else ""
    # ...unless a family's or study's build delivered the part's newest mesh (no job: application/build_mesh, 19 Dec):
    # that one is read, and the run's own mesh is the one before it
    if _ctx.session_id:
        from meshpipeline.application import build_mesh as _BM
        _newest = await _BM.adelivered_ref(str(_ctx.session_id), _exec_state.delivered_job)
        if _newest != _exec_state.delivered_job:
            _exec_state.delivered_job, _exec_state.earlier_job = _newest, _exec_state.delivered_job
    # CHAT-llm13: the faces this message carries on the delivered mesh - where a change asked in words would go
    _exec_state.change_faces = list(_change_faces)
    _executor = IntakeToolExecutor(
        state=_exec_state, job_id=str(job_id), implemented_engines=_IMPLEMENTED_ENGINES,
        search_tool=_execute_intake_tool, trace=_trace_publisher)
    _policy = IntakeLoopPolicy(
        exec_state=_exec_state, executor=_executor,
        # INTAKE_MAX_ROUNDS is the ONLY Intake bound. No tool-call cap, no category cap, no
        # deadline, and no no-progress threshold: progress is counted and reported, never
        # enforced, because no measured Intake distribution justifies a value.
        limits_=_LoopLimits(max_rounds=icfg.INTAKE_MAX_ROUNDS),
        # What has already been asked, so a reply that asks it again is caught inside the loop.
        prior_questions=turn.prior_assistant_texts(state_messages),
        # A whole thermal model's own names, which its vocabulary check leaves alone.
        thermal_names=_thermal_names(str(state.get("session_id") or "")) if _exec_state.thermal else (),
        # The engine is asked once and then left alone - except in the turn after a run has
        # ended, where what the last run's engine did is the subject.
        engine_guard=not (state.get("previous_run") and not _awaiting_confirmation))

    async def _intake_provider(*, messages, tools, job_id, user_id, tool_choice="auto"):
        # No on_reasoning here on purpose: intake's route is not streamed, so it has no reasoning
        # deltas to forward. Declaring the argument to ignore it would tell the round that this
        # provider streams, and the round only offers the sink to one that says it does.
        return await llm_router.call_intake_model(
            messages=messages, job_id=job_id, user_id=user_id, name="Intake", tools=tools)

    # THE QUESTIONNAIRE'S ORDER IS THE APPLICATION'S (agents/intake/flow). On a route it owns (an FEA
    # part, a "Repair CAD only" part; never a 3D flow, which is Opus's) the plan is submitted by the application itself, through
    # the executor's own tools, once it is due; a user's question is answered by the model in words
    # only (no tool that changes anything), and the plan or the open step's own words follow it.
    _said = list(state.get("messages", []) or [])
    _plan_open = not state.get("previous_run") and not _exec_state.thermal and not _exec_state.answer_only
    _mode = flow.turn_mode(_said, approval_live=ap.is_live(_ctx.approval)) if _plan_open else flow.MODE_FREE
    _script = plan_submission.ScriptedPlanTurn(exec_state=_exec_state, messages=_said, model=_intake_provider, mode=_mode)
    if _mode != flow.MODE_FREE:
        logger.info("Intake: the questionnaire owns this turn (%s) - job_id=%s", _mode, job_id)

    # THE CANONICAL INTAKE LOOP
    # One loop, shared with Builder and Reviewer. It owns rounds, tool-call accounting, malformed
    # representation, the round limit and the run record; everything about REQUIREMENTS and
    # AUTHORIZATION belongs to the Intake policy and executor.
    # the newest turn's pictures, placed last (after any nudge): read from the store in a thread
    if any(_pictures_of(m) for m in state_messages):
        from meshpipeline.application.chat_attachments import data_url
        _sid = str(state.get("session_id") or "")
        llm_messages = await asyncio.to_thread(
            _with_pictures, llm_messages, state_messages, vision=_intake_sees_pictures(),
            load=lambda row: data_url(_sid, row))
    _pictures_shown = _shows_a_picture(llm_messages)
    # CHAT-llm9: THE PART'S OWN RENDERS on the turns they help (the first message, a question about the part's shape),
    # when the intake route sees pictures - placed after the check above, so the user's own pictures are judged as
    # before. The stored understanding (part.seen) is in the system text on every turn; these are the pictures.
    if state.get("session_id") and _intake_sees_pictures() and _rw.wants_views(_ctx.latest_user_msg, state_messages):
        from meshpipeline.application import part_seen as _ps
        llm_messages = _with_part_views(llm_messages, await asyncio.to_thread(_ps.view_urls,
                                                                              str(state.get("session_id"))))
    # CHAT-llm10: THE DELIVERED MESH'S OWN PICTURES (the reviewer's, with captions) on a turn about how it came out
    if _run_job and _intake_sees_pictures() and _rw.wants_mesh_views(_ctx.latest_user_msg):
        from meshpipeline.application import chat_views as _cv
        _shots = await asyncio.to_thread(_cv.view_urls, _run_job)
        llm_messages = _with_part_views(llm_messages, [u for _c, u in _shots],
                                        caption="Pictures of the delivered mesh, from the AI reviewer's look at it: "
                                                + "; ".join(f"{i + 1}. {c}" for i, (c, _u) in enumerate(_shots)))
    _loop_result = await run_agent_loop(
        driver=_policy, provider_call=_script, messages=llm_messages,
        tools=INTAKE_TOOLS + [SEND_BACK_CHANGE_TOOL] if _change_faces else INTAKE_TOOLS,
        job_id=str(job_id), user_id=_ctx.owner_id,
        append_tool_result=lambda m, cid, c: m.append(
            {"role": "tool", "tool_call_id": cid, "content": c}),
        on_round=_policy.note_round,
        # PUBLIC TRACE. Intake runs in the API request path and has no job publisher of its own
        # until a job exists, so the trace is published only when one was handed in - the
        # conversation itself is already the user's account of this stage.
        trace=TraceContext(publisher=_trace_publisher, job_id=str(job_id),
                           role="intake", attempt=1),
        # Intake runs in the API request path, where the worker is the sole corpus writer. The
        # record is captured here and transported as its own `agent_run` event.
        record_sink=lambda _r: None)

    if _loop_result.exit is _LoopExit.provider_failed:
        return turn.provider_failure_patch(_loop_result.failure_marker,
                                           _sanitize_run_record(_loop_result.record))
    if _exec_state.send_back is not None:
        # CHAT-llm13: A CHANGE ASKED IN WORDS ON THE DELIVERED MESH - the route sends it the send-back way and the
        # reply is that path's own (one model-written reply): this turn says nothing of its own and stores nothing
        logger.info("Intake: a change on the delivered mesh, sent the send-back way (%s) - job_id=%s",
                    _exec_state.send_back.get("understood", "")[:80], job_id)
        return {"send_back_change": dict(_exec_state.send_back),
                "_public_trace": _public_trace_of(_trace_publisher)}

    # THE PLAN AFTER THE ANSWER (agents/intake/flow): the model answered what the user asked - or read a
    # change to a plan that stood and did not submit it - and the plan is due: the application submits it
    _answered_then_planned = ""
    if (_mode == flow.MODE_ANSWER_THEN_PLAN and not _exec_state.submit_args
            and not ap.is_live(_exec_state.approval) and _loop_result.exit is not _LoopExit.terminal_action):
        _answer = str(_loop_result.payload or "").strip()
        if await _script.run_plan(_executor) and _exec_state.submit_summary:
            _answered_then_planned = (f"{_answer}\n\n" if _answer else "") + _exec_state.submit_summary

    # A terminal action carries the APPLICATION's own rendered text; a completed turn carries the
    # model's conversational reply. Round exhaustion carries neither - it says nothing at all,
    # and a turn that says nothing is given one honest sentence below, after the refusal rewrite
    # has had its chance (a refusal is never silent, so the two cannot collide).
    assistant_text = _answered_then_planned or str(_loop_result.payload or "")

    # An admission refusal the model did not repair ends with the model's OWN reply - it had the
    # finding as a tool result and wrote with it in hand. That reply is checked before it goes
    # out: one that names another engine, asks nothing, or does not exist (the loop ran out of
    # rounds) is replaced by the rendered finding. Not when the user asked for a comparison (the
    # engines named are the answer), and not when the turn ended on the application's own text.
    if (_exec_state.admission_refusal is not None and not _exec_state.recommended_this_turn
            and _loop_result.exit is not _LoopExit.terminal_action):
        _settled = refusal.settle(assistant_text, _exec_state.admission_refusal)
        assistant_text = _settled.text
        logger.info("Intake: refusal delivered %s - job_id=%s", _settled.source, job_id)
    _in_tokens, _out_tokens = _policy.input_tokens, _policy.output_tokens
    _said_nothing = not assistant_text.strip()
    if not assistant_text.strip():
        # The loop ran out of rounds (or time, or progress) without a reply, or the model
        # returned empty content. A blank assistant message is not a turn: the user saw an empty
        # bubble and the next call handed the model an empty assistant turn as history.
        assistant_text = turn.unsettled_reply(_exec_state, _loop_result.exit)
    if _loop_result.exit is not _LoopExit.terminal_action:
        # THE MODEL'S OWN WORDS HELD TO THE FACTS: a cell count the application did not compute,
        # or a file unit other than the delivered one, is replaced by the fact
        _held = chat_facts.hold_to_facts(assistant_text, state)
        if _held.changed:
            logger.warning("Intake: reply held to the facts - %d sentence(s) replaced: %s - job_id=%s",
                           len(_held.dropped), " | ".join(d[:80] for d in _held.dropped[:4]), job_id)
            assistant_text = _held.text
    if (_loop_result.exit is not _LoopExit.terminal_action and not _exec_state.submit_args
            and (_mode != flow.MODE_FREE or ap.is_live(_exec_state.approval))):
        # BACK TO THE SAME STEP (agents/intake/flow): an answer to an off-script message closes with
        # the open step's own line - the plan's, or the FEA analysis question with its buttons
        _appr = _exec_state.approval
        _live = ap.is_live(_appr) or (
            _appr is not None and not _turn_moved_the_summary(_exec_state)
            and ap.revivable(_appr, user_msg_count=_ctx.user_msg_count))
        _back = flow.return_line(_said, approval_live=_live, silent=_said_nothing)
        if _back and _live and not _said_nothing and ap.is_live(
                (_view.get("intake_gate") or {}).get("approval")):
            # CHAT-llm3: THE PLAN STANDS and the model answered: its own words steer back to the plan (the system's
            # next-step block) - the fixed plan line is no longer pasted under every answer
            logger.info("Intake: the answer ends in its own words, no plan line appended (CHAT-llm3) - job_id=%s",
                        job_id)
            _back = ""
        if _back:
            # a turn that said nothing is the step's own line alone, never "I could not settle this"
            assistant_text = _back if _said_nothing else flow.closed_with(assistant_text, _back)
    # OPUS'S PART (engineer_chat.owns): none of the older lines below is written for it
    _opus = bool(_exec_state.submit_args) and await asyncio.to_thread(_opus_part, state, _exec_state.source_ref)
    if _exec_state.submit_args and fea_path(_exec_state) and not _opus:
        # A "COMING SOON" ANALYSIS is said with the plan it is meshed by (as for static stress): the
        # plan's line is the application's, and a note the model wrote beside it would be lost. Never on Opus's part:
        # the analysis there is Opus's reading of the words, not purpose_map.analysis_of's regex (wave-2 15)
        from meshpipeline.application import purpose_map as _pm
        _note = _pm.coming_soon_note(flow.analysis_said(_said))
        if _note and _note not in assistant_text and not any(
                _note in str(m.get("content") or "") for m in _said if isinstance(m, dict)):
            assistant_text = f"{_note}\n\n{assistant_text}"
        if _mode != flow.MODE_FREE and assistant_text.rstrip().endswith(ap.PROCEED_ASK):
            # CFDREQ-37: A TYPED ANALYSIS IS SAID BACK ("a modal one please" to "What will you analyze?", or "make
            # it buckling" at the plan) - the analysis the plan carries, before the plan's lines, in one short
            # sentence the model writes under a guard; a click on an analysis button adds nothing
            from meshpipeline.agents.intake import step_ack as _SA
            _f = _SA.analysis_facts(_said, _exec_state.submit_args)
            if _f:
                _ack = await _SA.sentence(_f, session_id=_ctx.session_id, user_id=_ctx.owner_id)
                assistant_text = _SA.before_plan_line(assistant_text, _ack)
    if (_exec_state.submit_args and fea_path(_exec_state) and _mode != flow.MODE_FREE
            and not state.get("request_txt") and assistant_text.strip() in ap.PROCEED_ASKS
            and not _opus):
        # CHAT-llm6: THE FIRST PLAN IS SAID IN THE MODEL'S OWN WORDS - one or two sentences on what the plan is, from
        # its own numbers, before the plan's line (nothing when the model cannot: the line alone, as before)
        _lead = await _rw.plan_lead(_said, session_id=_ctx.session_id, user_id=_ctx.owner_id,
                                    notes=list(state.get("user_notes") or []))
        if _lead:
            assistant_text = f"{_lead}\n\n{assistant_text.strip()}"
    # (no flow conditions are asked or said back here: a 3D flow is Opus's, and Opus settles the fluid, the speed
    # and the wall itself, in its plan - wave 11, lead decision 1)
    if (_exec_state.submit_args and fea_path(_exec_state) and _mode != flow.MODE_FREE and not _opus
            and state.get("previous_run") and assistant_text.lstrip().startswith("Changed from the last run")):
        # CHAT-llm12: A CHANGE ASKED AFTER DELIVERY IS ANSWERED BY THE MODEL - what will change and where, from the
        # delivered mesh's numbers and the card's rows for this message - before the plan line (the app's "Changed
        # from the last run: ..." line alone when it cannot)
        _head, _sep, _plan = assistant_text.strip().rpartition("\n\n")
        _prev_run = state.get("previous_run")
        _prev_job = str(_prev_run.get("job_id") or "") if isinstance(_prev_run, Mapping) else ""
        _rev = await _rw.revision_reply(
            _said, SimpleNamespace(id=_ctx.session_id, owner_id=_ctx.owner_id, messages=_said,
                                   user_notes=list(state.get("user_notes") or []), job_id=None,
                                   intake_gate=None),
            job_id=_prev_job, user_id=_ctx.owner_id)
        if _rev and _sep:
            assistant_text = f"{_rev}\n\n{_plan}"
    # CHAT-llm11: the stage's stored record (read by this loop) is never words for the user - a paragraph quoting it
    # is left out of the answer
    if _rw.leaks(assistant_text):
        _kept = _rw.without_internal(assistant_text)
        logger.warning("Intake: the answer quoted the app's internal record ('%s'); that part left out (CHAT-llm11) - "
                       "job_id=%s", _rw.leaks(assistant_text), job_id)
        assistant_text = _kept or turn.unsettled_reply(_exec_state, _loop_result.exit)
    # a picture the model did not see is said by the application, in one line, never left to the model
    assistant_text = _with_no_vision_line(assistant_text, state_messages, shown=_pictures_shown)
    _had_usage = bool(_in_tokens or _out_tokens)
    _record = turn.TurnRecord(
        finish_reason=_policy.finish_reason or "unknown",
        usage=({"prompt_tokens": _in_tokens,
                "completion_tokens": _out_tokens,
                "total_tokens": _in_tokens + _out_tokens}
               if _had_usage else None),
        agent_run=_sanitize_run_record(_loop_result.record),
        search_events=_exec_state.search_events,
        public_trace=_public_trace_of(_trace_publisher),
        budget=_budget, assistant_text=assistant_text,
        transcript=turn.serialise_transcript(llm_messages, assistant_text),
        system_snapshot=system)
    # The gate sub-records the executor may have advanced during the loop.
    _ctx = dataclasses.replace(_ctx, selection=_exec_state.selection,
                               pending=_exec_state.pending, approval=_exec_state.approval)

    logger.info("Intake: response turn=%d finish_reason=%s chars=%d - job_id=%s",
                _budget.turn_number, _record.finish_reason, len(assistant_text), job_id)

    if _exec_state.submit_args:
        _requirements = normalise_submission(_exec_state.submit_args)
        logger.info(
            "Intake: submit_requirements complete - domain=%r engine=%r params=%r "
            "dimensionality=%s patches=%d request=%d chars review_brief=%d chars - job_id=%s",
            _requirements.domain, _requirements.mesh_engine, _requirements.engine_params,
            _requirements.dimensionality, len(_requirements.intake_patches),
            len(_requirements.request_txt), len(_requirements.review_brief_txt), job_id)
        return turn.completed_patch(_ctx, _record, _requirements, _exec_state.user_notes)

    if (_ctx.approval is not None and not _turn_moved_the_summary(_exec_state)
            and ap.revivable(_ctx.approval, user_msg_count=_ctx.user_msg_count)):
        # THE SUMMARY STANDS AGAIN: this turn's message withdrew it as a change, yet the turn
        # changed nothing - the intake answered and submitted nothing new - so the user's next
        # yes lands on the summary they are looking at, instead of being asked it again
        logger.info("Intake: the turn changed nothing - the summary %s stands again - job_id=%s",
                    (_ctx.approval or {}).get("id"), job_id)
        _ctx = dataclasses.replace(_ctx, approval=ap.revive(_ctx.approval,
                                                            user_msg_count=_ctx.user_msg_count))
    logger.info("Intake: asking question turn=%d - job_id=%s: %s",
                _budget.turn_number, job_id, assistant_text[:120])
    return turn.continuing_patch(_ctx, _record)


def _turn_moved_the_summary(st: IntakeExecutionState) -> bool:
    """Whether the turn moved anything a summary stands on: a submission, the engine selection
    made again, or the application's own question asked in place of a summary."""
    return (bool(st.submit_args) or st.notes_prompt is not None
            or "propose_engine_selection" in st.tools_invoked)


def _public_trace_of(publisher) -> list:
    drain = getattr(publisher, "session_events", None)
    if drain is None:
        return []
    try:
        return drain()
    except Exception:
        return []
