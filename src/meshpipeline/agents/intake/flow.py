# Responsibility: Own the intake's standard questionnaire - the fixed steps of each route, in order, their fixed words and buttons, which of them comes next, and the plan the application submits itself - so the order of a chat is the application's, never the model's mood.
# Owns: (the step ids and the tests' reading of a conversation back into steps are tests/unit/agents/intake/flow_steps.py) the flow-kind question and the reading of its answer, the FEA and repair-only plans built from what the user confirmed, and the line an off-script answer returns to. No 3D flow is planned here: every 3D flow on an upload is Opus's (wave 11, lead decision 1).
# Boundaries: pure over the conversation, except ScriptedPlanTurn, which only ever calls the intake executor's own tools (every gate - selection, admission token, validation, approval - still applies), and geometry_flow_facts, which reads the stored geometry check once its naming has landed. It stores nothing.
# Collaborates with: agents/intake/agent.py (runs the turn), agents/intake/message.py (asks the application's own questions), application/purpose_map.py (the purpose and analysis questions), agents/intake/approval.py (the plan line).
"""THE STANDARD QUESTIONNAIRE.

Every chat is the same short questionnaire. The application asks every step in fixed words, reads the
answers, and submits the plan itself; the model only answers what the user asks off-script (and reads
a correction to a plan that stands):

    FEA           purpose -> stage -> confirmed -> analysis -> plan -> started
    Repair only   purpose -> stage -> confirmed -> plan     -> started

A 3D flow is never planned here (wave 11, lead decision 1): every 3D flow on an upload is Opus's, and a part
an older route answered comes back to Opus when the user asks for a flow (purpose_map._route_back_to_opus). The
CFD flow-conditions question asked under the old scripted CFD plan (CFDREQ-37) is gone; its words are still
recognised in stored conversations (is_conditions_question).

`purpose`         "Geometry received. What are you meshing this for?" (the upload's greeting)
`purpose_clarify` the one two-button question when the words did not say CFD or FEA (or cooling)
`flow_kind`       CFD, once the naming has landed, only when the flow-kind authority still says
                  "undecided" and no words of the user's decided it (application/flow_kind, FLOW-4):
                  "Is the flow through the inside or around the outside?" with two buttons, asked
                  beside the open stage. The answer sets the stage's "The fluid flows" before
                  Proceed, and the stage line follows (purpose -> stage -> flow_kind -> stage -> ...)
`stage`           "Checking your part. It goes on by itself once the check is done; anything I need from you, I'll ask here."
                  The read-only panel shows the part, its unit and (internal flow) its openings; the chat box
                  stays open - every decision is made in the chat (INFO-ONLY, 17 Dec).
`confirmed`       the short "Confirmed: <part>" card the stage leaves in the chat when it goes on by itself
`analysis`        FEA: "What will you analyze?" with its buttons
`plan`            the plan card - the mesh plan, the notes box, and Proceed - under one fixed line
`started`         the run starts

A step the user answered early is skipped (an analysis named in the first message). Off-script words are answered briefly and the chat returns to the same
step in the same words (`return_line`). Nothing else is ever asked.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from meshpipeline.application import flow_kind as _fk

ROUTE_FEA, ROUTE_CFD = "fea", "cfd"

_DIGIT = re.compile(r"\d")
_SIZE = re.compile(r"Part size: (\d+) x (\d+) x (\d+) mm")
_UNIT = re.compile(r"The file is in ([a-z]+)")
_BODIES = re.compile(r"(\d+) bodies\.")


def _found(rx: re.Pattern, text: Any) -> re.Match | None:
    """The first place `rx` matches in `text` (None when nowhere)."""
    return next(rx.finditer(str(text or "")), None)


# ------------------------------------------------------------- stored CFD conditions question ----

#: THE FLOW-CONDITIONS QUESTION's leads, as a stored conversation carries them: the old scripted CFD plan asked it
#: (CFDREQ-37) until wave 11 (lead decision 1: a 3D flow is Opus's), and before that in the first person - read only,
#: never asked (reply_writer.check_state reads a stored conversation with them)
EARLIER_LEADS = ("For the flow around it, the plan assumes", "For the flow through it, the plan assumes",
                 "For the flow around it, the plan uses", "For the flow through it, the plan uses",
                 "What flows around it, and how fast?", "What flows through it, and how fast?",
                 "For the flow around it, I've assumed", "For the flow through it, I've assumed",
                 "For the flow around it, I'm using", "For the flow through it, I'm using")
#: what its two buttons sent, so a stored press is still read as a step's button (never a note)
EARLIER_CONDITIONS_SENDS = frozenset({"OK", "Resolve the wall (y⁺ ≈ 1)"})

# --------------------------------------------------------------------------- the flow-kind question ----

#: THE FLOW-KIND QUESTION, asked only when neither the geometry nor the words decide it - the
#: flow-kind authority's own words (FLOW-4), one string in one place. Whatever its buttons send is
#: read back there as the user's stated words (FLOW-1).
FLOW_KIND_QUESTION = _fk.QUESTION
#: the question now and the words it was asked in before (render first, 10 Dec)
FLOW_KIND_ASKED = (_fk.QUESTION, *_fk.EARLIER_QUESTIONS)
#: (no longer drawn - render first, 10 Dec: the question is a plain sentence - but a press in an earlier conversation
#: still reads back as the words it sent)
FLOW_KIND_CHOICES = (("Through the inside", "The flow goes through the inside"),
                     ("Around the outside", "The flow goes around the outside"))

_OK = re.compile(r"^\s*(ok|okay|yes|yep|fine|sure|sounds good|looks good|go ahead|that'?s fine|correct|"
                 r"default|use (?:the )?defaults?)\b[.! ]*$", re.I)


def is_conditions_question(text: Any) -> bool:
    """Whether a stored message is the old CFD conditions question (EARLIER_LEADS): read only, never asked."""
    t = str(text or "").strip()
    return any(t.startswith(lead) or ("\n\n" + lead) in t for lead in EARLIER_LEADS)


def _upload_greeting() -> str:
    from meshpipeline.api.v1.upload import UPLOAD_ACKNOWLEDGEMENT
    return UPLOAD_ACKNOWLEDGEMENT


def is_upload_greeting(text: Any) -> bool:
    """The upload's greeting (said only on an upload no Opus path owns: api/v1/upload.upload_greeting)."""
    return str(text or "").strip() == _upload_greeting()


def plan_line(messages: Iterable[Any] = (), payload: Any = None) -> str:
    """The plan step's one line: a "Repair CAD only" plan's never asks for mesh requirements. Which plan it is follows
    the card (intake_brief.repair_goal_of): the submitted plan's `repair_goal` when it carries one - a goal changed in
    the chat - else the stage's declaration."""
    from meshpipeline.agents.intake.approval import PROCEED_ASK, REPAIR_PROCEED_ASK
    said = str(payload.get("repair_goal") or "").strip().lower() if isinstance(payload, dict) else ""
    standalone = said == "standalone" if said in ("meshing", "standalone", "off") else repair_only(messages)
    return REPAIR_PROCEED_ASK if standalone else PROCEED_ASK


def _ends_with(text: Any, line: str) -> bool:
    t = str(text or "").strip()
    return bool(line) and (t == line or t.endswith("\n\n" + line))


def latest_declaration(messages) -> str:
    """The stage's latest declaration in the conversation ("" when no part was confirmed)."""
    from meshpipeline.application.geometry_confirmation import _is_declaration

    for m in reversed([m for m in messages or () if isinstance(m, dict)]):
        if _is_declaration(m):
            return str(m.get("content") or "")
    return ""


def route_of(messages: Iterable[Any]) -> str:
    """The route the conversation is on: FEA or CFD (by the stage's declaration, else the words)."""
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.application.geometry_confirmation import fea_declared

    msgs = [m for m in messages or () if isinstance(m, dict)]
    if latest_declaration(msgs):
        return ROUTE_FEA if fea_declared(msgs) else ROUTE_CFD
    return ROUTE_FEA if pm.reading_for(msgs).route == pm.ROUTE_FEA else ROUTE_CFD


# ---------------------------------------------------------------------------- the user's words ----

def _stage_continue() -> str:
    from meshpipeline.application.geometry_hold import CONTINUE_TEXT
    return CONTINUE_TEXT


def _analysis_buttons() -> set[str]:
    from meshpipeline.application import purpose_map as pm
    return {str(c.get("send") or "").strip() for c in pm.choices_for(pm.ANALYSIS_QUESTION)}


def _step_buttons() -> set[str]:
    return set(EARLIER_CONDITIONS_SENDS) | {send for _l, send in FLOW_KIND_CHOICES}


def _users(messages) -> list[str]:
    return [str(m.get("content") or "").strip() for m in messages or ()
            if isinstance(m, dict) and m.get("role") == "user"]


def latest_user(messages: Iterable[Any]) -> str:
    said = _users(messages)
    return said[-1] if said else ""


def asks_something(text: Any) -> bool:
    """Whether the user's message asks something (it then gets a brief answer first)."""
    t = str(text or "")
    return "?" in t or bool(re.match(r"\s*(what|why|how|which|when|where|who|can|could|does|do|is|are|will|"
                                     r"should|would)\b", t, re.IGNORECASE))


def analysis_said(messages: Iterable[Any]) -> str:
    """The FEA analysis the user has given (a key of purpose_map.ANALYSES), or "". The first message
    that names one gives it; a later one changes it only when it is an answer of its own ("Buckling",
    "make it modal") or names the analysis outright ("a modal analysis") - never a note that merely
    mentions a load. Never the words a purpose button sent, and never a question that names analyses
    ("what is the difference between modal and static?")."""
    from meshpipeline.application import purpose_map as pm

    skip = _step_buttons() | {_stage_continue()}
    picked = ""
    for content in _users(messages):
        if content in skip or asks_something(content):
            continue
        got = pm.analysis_of(content)
        if got and (not picked or plain_step_answer(content) or pm.named_analysis(content).analysis):
            picked = got
    if not picked and _fea_confirmed(messages):
        # RENDER FIRST (Areen, 10 Dec): the analysis is never asked - a part confirmed for FEA with no analysis in the
        # user's words is static stress, said on the plan, and their own words change it at any time
        picked = DEFAULT_ANALYSIS
    return picked


def _fea_confirmed(messages: Iterable[Any]) -> bool:
    from meshpipeline.application.geometry_confirmation import fea_declared
    return fea_declared([dict(m) for m in messages or () if isinstance(m, Mapping)])


#: the analysis a part confirmed for FEA takes when the user's words name none - the one the submission falls back to
DEFAULT_ANALYSIS = "static"
#: Words that say something specific about the mesh or the simulation - a message carrying one is
#: kept as the user's note when the application submits the plan itself.
_SPECIFIC = re.compile(
    r"\d|\b(mm|cm|metres?|meters?|inch|element|elements|mesh|size|sizes|refine\w*|finer|coarser|layers?|"
    r"fixed|fix|load\w*|support\w*|material|steel|alumin\w*|solver|nastran|abaqus|ansys|calculix|femap|fluent|"
    r"openfoam|star-?ccm\+?|bolt\w*|holes?|fillets?|contact|bonded|second[- ]order|first[- ]order|quadratic|"
    r"linear|hex\w*|tet\w*|prism|wake|bend|gap|cells?|turbulen\w*|k-?(?:omega|epsilon|ω|ε)|sst)\b",
    re.IGNORECASE)


def plain_step_answer(text: Any) -> bool:
    """Whether a user message is only the answer to a standard step - the stage's Proceed, a step's
    button, or a few words naming the analysis - with nothing else for the model to read."""
    from meshpipeline.application import purpose_map as pm

    t = " ".join(str(text or "").split())
    if not t:
        return False
    if t == _stage_continue() or t in _analysis_buttons() or t in _step_buttons():
        return True
    words = re.findall(r"[\w'-]+", t)
    return bool(pm.analysis_of(t)) and len(words) <= 4 and "?" not in t and _found(_DIGIT, t) is None


# ------------------------------------------------------------------------- the flow-kind seam ----

def geometry_flow_facts(session_id: str) -> dict:
    """THE SEAM to the geometry check: the stored check's facts ONCE THE NAMING HAS LANDED, else {}. The
    flow-kind authority's record (`facts["flow_kind"]`: kind, flow, best_guess, confidence, by, rule,
    reasons, question, input_kind, geometry) is rewritten at the naming with the user's first words and
    the pictures (application/geometry_check._name_after_wait), so the scout's earlier record is never
    the one asked about. A whole thermal model declares its regions (FLOW-5): nothing to ask."""
    try:
        from meshpipeline.application.geometry_check import read_check
        stored = read_check(session_id) or {}
    except Exception:  # noqa: BLE001 - a check we cannot read decides nothing
        return {}
    facts: dict = stored["facts"] if isinstance(stored.get("facts"), dict) else {}
    if stored.get("status") != "ready" or not stored.get("named") or not isinstance(facts.get("flow_kind"), dict):
        return {}
    return {} if facts.get("check_mode") == "thermal" else facts


def _flow_words(messages) -> list[str]:
    """The user's messages that can state a flow: never another step's button, the stage's own turn, or a
    question (the flow-kind question's own buttons are statements)."""
    skip = _analysis_buttons() | {_stage_continue()} | set(EARLIER_CONDITIONS_SENDS)
    mine = {s for _l, s in FLOW_KIND_CHOICES}
    return [t for t in _users(messages) if t in mine or (t not in skip and not asks_something(t))]


def _short_answers_spelled_out(messages) -> list:
    """RENDER FIRST (10 Dec): the through-or-around question is a plain sentence, so its answer may be as short as
    "around" or "inside". Right after the question such an answer stands for the full words it means (what the old
    buttons sent), so a reload reads it as the turn did; anywhere else it says nothing about a flow."""
    out: list = []
    asked = False
    for m in messages or ():
        if isinstance(m, Mapping) and m.get("role") == "user":
            text = str(m.get("content") or "")
            if asked and _fk.words_reading(text).tier != "said":
                short = _fk.answer_reading(text)
                if short.tier == "said":
                    m = {**m, "content": FLOW_KIND_CHOICES[0 if short.kind == _fk.INTERNAL else 1][1]}
            asked = False
        elif isinstance(m, Mapping) and m.get("role") == "assistant":
            asked = any(q in str(m.get("content") or "") for q in FLOW_KIND_ASKED)
        out.append(m)
    return out


def stated_flow_kind(facts: dict, messages: Iterable[Any]) -> dict | None:
    """A FLOW THE USER STATED BEATS THE STORED VERDICT (FLOW-1): the latest of the user's messages that
    states where the fluid goes - a button of the flow-kind question, or their own words at any time - is
    decided again over the same facts (application/flow_kind.answer). None when no message states one,
    or before the naming has landed."""
    record = facts.get("flow_kind") if isinstance(facts, dict) else None
    if not isinstance(record, dict):
        return None
    for text in reversed(_flow_words(_short_answers_spelled_out(messages))):
        if _fk.words_reading(text).tier == "said":
            return _fk.answer(record, facts, text)
    return None


def geometry_flow_kind(facts: dict, messages: Iterable[Any] = ()) -> dict:
    """The flow kind that stands for this conversation: a flow the user stated (stated_flow_kind), else
    the record the naming wrote; {} before the naming has landed."""
    record = facts.get("flow_kind") if isinstance(facts, dict) else None
    if not isinstance(record, dict):
        return {}
    return stated_flow_kind(facts, messages) or record


def stage_flow(record: dict) -> dict:
    """What the stage's form takes from a record: "The fluid flows" (`flow`) and "The file is"
    (`input_kind`) - set before Proceed, so the user confirms what they answered."""
    return {"flow": str(record.get("flow") or ""), "input_kind": str(record.get("input_kind") or "")}


def flow_kind_question_due(messages: Iterable[Any], record: dict) -> bool:
    """The flow-kind step is next: the route is CFD, the record the naming wrote (with any flow the user
    stated since) is "undecided" and no words of the user's decided it - `by` "words" never asks -, no
    part is confirmed yet, and the question was never asked."""
    from meshpipeline.application import purpose_map as pm

    msgs = [m for m in messages or () if isinstance(m, dict)]
    rec = record if isinstance(record, dict) else {}
    if rec.get("kind") != _fk.UNDECIDED or rec.get("by") == "words":
        return False
    reading = pm.reading_for(msgs)
    return (reading.route == pm.ROUTE_FLOW and not reading.topology and not latest_declaration(msgs)
            and not any(m.get("role") == "assistant" and any(_ends_with(m.get("content"), q) for q in FLOW_KIND_ASKED)
                        for m in msgs))


# ------------------------------------------------------------------------------- what is due ----

def fea_plan_due(messages: Iterable[Any], *, approval_live: bool) -> bool:
    """The FEA route's plan is the next step: the part is confirmed on the FEA stage, the analysis is
    known, and no plan stands yet."""
    from meshpipeline.application.geometry_confirmation import fea_declared

    msgs = [m for m in messages or () if isinstance(m, dict)]
    return fea_declared(msgs) and not approval_live and bool(analysis_said(msgs))


#: "REPAIR CAD ONLY" chosen on the stage: its declaration carries the form's repair sentence
#: (application/geometry_confirmation.REPAIR_CHOICE_WORDS["standalone"]).
_REPAIR_ONLY = re.compile(r"\(repair_goal standalone\)")


def repair_only(messages: Iterable[Any]) -> bool:
    """A part confirmed on the stage for "Repair CAD only" (CRS v5 beta, Decision 1): the run repairs the CAD and
    hands back a STEP, and meshes nothing. Its plan asks nothing a mesh needs - no analysis, no openings or patch
    names - so the plan follows the confirmation at once."""
    decl = latest_declaration(messages)
    return bool(decl) and _found(_REPAIR_ONLY, decl) is not None


def repair_plan_due(messages: Iterable[Any], *, approval_live: bool) -> bool:
    """The repair-only route's plan is the next step: the part is confirmed for "Repair CAD only" and no plan stands."""
    msgs = [m for m in messages or () if isinstance(m, dict)]
    return repair_only(msgs) and not approval_live


def plan_due(messages: Iterable[Any], *, approval_live: bool) -> bool:
    return (repair_plan_due(messages, approval_live=approval_live)
            or fea_plan_due(messages, approval_live=approval_live))


def owned(messages: Iterable[Any]) -> bool:
    """Whether the conversation is on a step the questionnaire owns: a part confirmed for FEA or for "Repair CAD
    only", or the purpose question still open before any route - never a 2D case, and never a part confirmed for a
    3D flow (wave 11, lead decision 1: that is Opus's; the questionnaire plans no 3D flow)."""
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.application.geometry_confirmation import fea_declared

    msgs = [m for m in messages or () if isinstance(m, dict)]
    if pm.two_d_set(msgs):
        # A 2D CASE OPUS HANDED OVER (set_route two_d, wave 4 decision 4): the questionnaire's plans are 3D, so the
        # intake's own model sets the 2D case up (its dimensionality 2D, the 2D engines) - never a scripted 3D plan
        return False
    if latest_declaration(msgs):
        return fea_declared(msgs) or repair_only(msgs)
    return not pm.reading_for(msgs).settled


def return_line(messages: Iterable[Any], *, approval_live: bool, silent: bool = False) -> str:
    """The fixed words an off-script answer closes with, so the chat returns to the step it left:
    the plan's when a plan stands. "" when nothing is open - an FEA part's analysis never is (analysis_said: static unless the words
    say another). (`silent`: the model said nothing - the same line.)"""
    msgs = [m for m in messages or () if isinstance(m, dict)]
    if approval_live:
        return plan_line(msgs)
    # RENDER FIRST (Areen, 10 Dec): no route yet is no question - the part is on screen and the user says what they
    # want in their own time; the one question waits for a go that cannot start without it (message._settle_geometry_hold)
    return ""


def closed_with(reply: str, line: str) -> str:
    """The reply closed with the step's line (once - never twice)."""
    r = str(reply or "").strip()
    if not line or _ends_with(r, line):
        return r or line
    if r.endswith(line):
        r = r[: -len(line)].rstrip()
    return f"{r}\n\n{line}" if r else line


# ------------------------------------------------------------------- the plan, by the application ----

def _declaration(messages) -> str:
    return latest_declaration(messages)


def fea_part_words(messages) -> dict:
    """What the declaration says of the part: its name, size and unit, as written there."""
    from meshpipeline.application.geometry_confirmation import FEA_LEAD

    text = _declaration(messages)
    name = ""
    if FEA_LEAD in text:
        m = re.match(r"\s*\(([^()]*)\)", text.split(FEA_LEAD, 1)[1])
        name = m.group(1).strip() if m else ""
    else:
        m = _found(re.compile(r"the file is [^,(]*\(([^()]*)\), input_kind"), text)
        name = m.group(1).strip() if m else ""
    size = _found(_SIZE, text)
    unit = _found(_UNIT, text)
    bodies = _found(_BODIES, text)
    return {"name": name, "size": "x".join(size.groups()) if size else "",
            "unit": unit.group(1) if unit else "", "bodies": int(bodies.group(1)) if bodies else 1}


def _quotes(messages) -> list[str]:
    skip = _analysis_buttons() | _step_buttons() | {_stage_continue()}
    return [t for t in _users(messages) if t not in skip and _found(_SPECIFIC, t) is not None
            and not _found(_OK, t)]


def _part_phrase(part: dict, default: str) -> tuple[str, str]:
    what = part["name"] or default
    size = f", {part['size'].replace('x', ' x ')} mm" if part["size"] else ""
    unit = f" (the file is in {part['unit']})" if part["unit"] else ""
    return what, f"{size}{unit}"


def fea_submission(messages, *, engine: str, engine_params: dict) -> dict:
    """The FEA plan's submit_requirements arguments, written by the application from the
    declaration and the analysis - the FEA path asks nothing else and invents nothing: no support,
    load or material is stated; every face is a named group for the user's solver. The user's own
    specific words are quoted, so they are kept as notes word for word."""
    from meshpipeline.application import purpose_map as pm
    from meshpipeline.application.shell_check import KEPT_SOLID_PLAN, declared_kept_solid, declared_shell, shell_summary

    part = fea_part_words(messages)
    analysis = analysis_said(messages) or "static"
    label = pm.ANALYSIS_LABELS.get(analysis, "Static stress")
    soon = analysis not in pm.V1_ANALYSES
    what, where = _part_phrase(part, "the assembly" if part["bodies"] > 1 else "the part")
    # NOTE-spec7: a shell of a solid part says, in one sentence, that what cannot be a shell stays solid and is named
    kept = f" {KEPT_SOLID_PLAN}" if declared_kept_solid(messages) else ""
    mesh = (f"The mesh is {shell_summary(messages)}.{kept}" if declared_shell(messages) else
            "The mesh is a solid mesh of second-order 10-node elements (element_order 2) with every face kept as "
            "a named group.")
    analysis_words = (f"{label} analysis (coming soon - meshed as for static stress)" if soon
                      else f"{label.lower()} analysis")
    request = (f"Structural FEA of {what}{where}, confirmed by the user on the FEA stage. "
               f"The user will run a {analysis_words}. {mesh} "
               "No supports, loads or materials were stated in the chat: the user sets them in their own "
               "solver on the named faces. The user's own words are kept as notes, word for word.")
    review = ("The part is meshed whole, with no region missing. Every face of the part is present as a "
              "named group. Elements are well shaped, with no inverted or degenerate elements. Thin walls "
              "and small features are kept.")
    domain = " ".join(f"{part['name'] or ('assembly' if part['bodies'] > 1 else 'part')} {label} FEA".split()[:8])
    out = {"domain": domain[:80], "request_txt": request, "review_brief_txt": review, "patches": [],
           "dimensionality": "3D", "purpose": _display("PURPOSE", "structural"),
           "input_kind": _display("INPUT_KIND", "solid-body"),
           "mesh_engine": engine, "engine_source": "suggested_confirmed", "engine_params": dict(engine_params)}
    quotes = _quotes(messages)
    if quotes:
        out["user_note_quotes"] = quotes
    return out


#: THE REPAIR-ONLY CASE. The run meshes nothing (graph: a standalone repair ends at node_repair_deliver), but a plan
#: still crosses the same engine, admission and approval gates as every other. The solid-part shape is the one that
#: needs nothing a mesh asks for - no openings, patches or far field - so a part confirmed on the flow stage is
#: planned the same way, and the customer is asked none of it.
REPAIR_CASE = {"purpose": "structural", "input_kind": "solid-body", "patches": [], "extra": {},
               "repair_only": True}


def repair_submission(messages, *, engine: str, engine_params: dict) -> dict:
    """The repair-only plan's submit_requirements arguments, written by the application: repair the CAD, hand back a
    STEP and a repair report, mesh nothing. `repair_goal` carries the choice into the run (pipeline/repair_goal)."""
    part = fea_part_words(messages)
    what, where = _part_phrase(part, "the assembly" if part["bodies"] > 1 else "the part")
    request = (f"Repair the CAD of {what}{where} only, as the user chose on the geometry stage: check it for problems "
               "that stop it meshing, repair what can be repaired, and hand back the repaired STEP with a repair "
               "report. No mesh is made. The user's own words are kept as notes, word for word.")
    review = ("The repaired part is one valid solid per body, with no problem left that the repair could fix, and no "
              "change larger than the review threshold applied without the user's approval.")
    domain = " ".join(f"{part['name'] or 'part'} CAD repair".split()[:8])
    out = {"domain": domain[:80], "request_txt": request, "review_brief_txt": review, "patches": [],
           "dimensionality": "3D", "purpose": _display("PURPOSE", "structural"),
           "input_kind": _display("INPUT_KIND", "solid-body"), "repair_goal": "standalone",
           "mesh_engine": engine, "engine_source": "suggested_confirmed", "engine_params": dict(engine_params)}
    quotes = _quotes(messages)
    if quotes:
        out["user_note_quotes"] = quotes
    return out


def route_question(text: Any) -> bool:
    """Whether the application's message is one of the route's own questions - what the mesh is for, CFD or FEA,
    the analysis, through or around: an answer to it chooses the route and is no note (contracts/user_notes.capture)."""
    from meshpipeline.application import purpose_map as pm

    t = str(text or "")
    return any(q and q in t for q in ("What are you meshing this for?", pm.DOMAIN_QUESTION, pm.ANALYSIS_QUESTION,
                                      *FLOW_KIND_ASKED))


#: NOTE-29: element-kind words a route answer may carry beside the ones the mesh reader knows
_ORDER_WORDS = re.compile(r"\b(?:quadratic|linear|(?:first|second)[- ]order|\d+[- ]node)\b", re.I)


def route_answer_asks_more(text: Any) -> bool:
    """NOTE-29: whether an answer to a route question ALSO asks something of the mesh, beyond what to mesh the part as:
    once the route words (FEA, CFD, shell, solid, structural, the analysis) and the word "mesh" are taken out of each
    sentence, what is left still names the mesh (elements, sizes, edges, layers, finer...) and is not a plain yes or a
    call for restraint. "FEA shell mesh of this part" asks nothing more; "Fine elements at the trailing edge" does."""
    from meshpipeline.engines import mesh_requirements as MR

    for clause in re.split(r"[.;!?\n]+", str(text or "")):
        rest = MR._MESH_AS.sub(" ", clause)
        rest = " ".join(re.sub(r"\bmesh\w*\b", " ", rest, flags=re.I).split())
        if not rest:
            continue
        if _ORDER_WORDS.search(rest) or (MR._MESH_TERMS.search(rest) and not MR.asks_nothing(rest)):
            return True
    return False


def _engine_defaults(engine: str) -> dict:
    try:
        from meshpipeline.engines.registry import get_spec
        return {p.key: p.default for p in get_spec(engine).intake_params if getattr(p, "default", None)}
    except Exception:  # noqa: BLE001 - an engine without declared defaults takes none
        return {}


#: The turn's modes (agents/intake/agent.py picks one; ScriptedPlanTurn runs it).
MODE_FREE, MODE_PLAN, MODE_ANSWER, MODE_ANSWER_THEN_PLAN = ("free", "plan", "answer", "answer_then_plan")
#: What the model may call while it answers a question: tools that read, or settle the engine the plan
#: names (the engine is chosen, never asked) - never the admission check or the submission, which put
#: a step in front of the user
READ_ONLY_TOOLS = frozenset({"web_search", "recommend_compatible_engines", "propose_engine_selection",
                             "look_up_mesh"})


def turn_mode(messages, *, approval_live: bool) -> str:
    """Who does what this turn. On a route the questionnaire owns:
    - the plan is due and the user asked nothing: the APPLICATION submits it, no model (MODE_PLAN);
    - the user asked something: the model answers in words only, with no tool that changes anything,
      and the plan follows when it is due (MODE_ANSWER_THEN_PLAN) or the open step's own words close
      the answer (MODE_ANSWER).
    Anything else is the model's turn as it always was (MODE_FREE)."""
    msgs = [m for m in messages or () if isinstance(m, dict)]
    if not owned(msgs):
        return MODE_FREE
    latest = latest_user(msgs)
    due = plan_due(msgs, approval_live=approval_live)
    if asks_something(latest):
        return MODE_ANSWER_THEN_PLAN if due else MODE_ANSWER
    if due:
        return MODE_PLAN
    return MODE_FREE


@dataclass
class ScriptedPlanTurn:
    """THE PLAN, SUBMITTED BY THE APPLICATION. In MODE_PLAN the turn's rounds are the application's:
    propose the route's mesher, preview the exact payload, submit it - through the intake executor's
    own tools, so every gate applies; a refusal hands the rest of the turn back to the model, with
    every result in hand. In an answer mode the model is offered no tool that changes anything.
    `run_plan` submits the plan directly after a turn the model answered in (agent.py)."""

    exec_state: Any
    messages: list
    model: Any
    mode: str = MODE_FREE
    active: bool = False
    rounds: int = 0
    handed_back: bool = False
    used: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.active = self.mode == MODE_PLAN

    def _call(self, name: str, args: dict):
        from meshpipeline.contracts.model_inference import ModelRoundResult, ToolCallRequest
        self.rounds += 1
        self.used.append(name)
        return ModelRoundResult(
            tool_calls=(ToolCallRequest(id=f"app-{self.rounds}-{name}", name=name, arguments=json.dumps(args)),),
            assistant_text="", finish_reason="tool_calls")

    def _case(self) -> dict | None:
        from meshpipeline.application.geometry_confirmation import fea_declared
        if repair_only(self.messages):
            return dict(REPAIR_CASE)
        if fea_declared(self.messages):
            return {"purpose": "structural", "input_kind": "solid-body", "patches": [], "extra": {}}
        return None             # no 3D flow is planned here (wave 11, lead decision 1)

    def next_call(self, last_result: str) -> tuple[str, dict] | None:
        """The application's next tool call (name, arguments), from the last tool result; None when the
        plan is submitted or a gate refused it."""
        from meshpipeline.agents.intake import engine_selection as es
        st = self.exec_state
        case = self._case()
        if case is None:
            return None
        last = self.used[-1] if self.used else ""
        if not last:
            return "propose_engine_selection", {"engine": _vocab_display("gmsh")}
        if (last == "propose_engine_selection" and "Engines that can:" in last_result
                and self.used.count("propose_engine_selection") < 2):
            able = last_result.split("Engines that can:", 1)[1].split(".")[0].split(",")[0].strip()
            return "propose_engine_selection", {"engine": able}
        sel = st.selection or {}
        engine = str(sel.get("engine") or "")
        if last == "propose_engine_selection":
            if es.state_of(sel) != es.CONFIRMED or not engine:
                return None
            return "preview_selected_admission", {
                "selected_engine": _vocab_display(engine), "purpose": _display("PURPOSE", case["purpose"]),
                "input_kind": _display("INPUT_KIND", case["input_kind"]), "dimensionality": "3D",
                "patches": case["patches"], "engine_params": _engine_defaults(engine)}
        if last == "preview_selected_admission":
            try:
                token = str(json.loads(last_result.split("\n\n")[-1]).get("preview_token") or "")
            except (ValueError, AttributeError):
                token = ""
            if not token:
                return None
            params = _engine_defaults(engine)
            args = (repair_submission(self.messages, engine=_vocab_display(engine), engine_params=params)
                    if case.get("repair_only") else
                    fea_submission(self.messages, engine=_vocab_display(engine), engine_params=params))
            return "submit_requirements", {**args, "preview_token": token}
        return None

    async def run_plan(self, executor) -> bool:
        """THE PLAN, SUBMITTED DIRECTLY through the executor's own tools (after a turn the model only
        answered in). True when it was submitted."""
        self.used, result = [], ""
        while True:
            call = self.next_call(result)
            if call is None:
                return self.exec_state.submit_args is not None
            name, args = call
            self.used.append(name)
            result = (await executor.run(name, args)).content
            if name == "submit_requirements":
                return self.exec_state.submit_args is not None

    async def __call__(self, *, messages, tools, job_id, user_id, tool_choice="auto"):
        # the provider's own signature, never **kwargs: a round offers a reasoning sink only to a
        # provider that names one, and the intake's does not
        if self.active:
            last = next((str(m.get("content") or "") for m in reversed(list(messages or []))
                         if isinstance(m, dict) and m.get("role") == "tool"), "")
            call = self.next_call(last)
            if call is not None:
                return self._call(*call)
            self.active, self.handed_back = False, True
        if self.mode in (MODE_ANSWER, MODE_ANSWER_THEN_PLAN) and not self.handed_back:
            # AN ANSWER IN WORDS: no tool that changes anything is offered - the order is not the model's
            tools = [t for t in tools or () if (t.get("function") or {}).get("name") in READ_ONLY_TOOLS]
            got = await self.model(messages=messages, tools=tools, job_id=job_id, user_id=user_id,
                                   tool_choice=tool_choice)
            kept = tuple(c for c in got.tool_calls if c.name in READ_ONLY_TOOLS)
            if len(kept) != len(got.tool_calls):
                # a call to a tool it was not offered is never run: its words are the answer
                import dataclasses
                return dataclasses.replace(got, tool_calls=kept, finish_reason=got.finish_reason if kept else "stop")
            return got
        return await self.model(messages=messages, tools=tools, job_id=job_id, user_id=user_id,
                                tool_choice=tool_choice)


def _display(kind: str, key: str) -> str:
    from meshpipeline.agents.intake import vocabulary as _vocab
    return _vocab.to_display(getattr(_vocab, kind), key)


def _vocab_display(engine_or_key: str) -> str:
    from meshpipeline.agents.intake import vocabulary as _vocab
    return _vocab.to_display(_vocab.ENGINE, engine_or_key)


__all__ = ["EARLIER_CONDITIONS_SENDS", "EARLIER_LEADS",
           "FLOW_KIND_CHOICES", "FLOW_KIND_QUESTION", "MODE_ANSWER",
           "MODE_ANSWER_THEN_PLAN", "MODE_FREE", "MODE_PLAN",
           "ROUTE_CFD", "ROUTE_FEA",
           "ScriptedPlanTurn", "analysis_said", "asks_something", "closed_with",
           "fea_part_words", "fea_plan_due", "fea_submission",
           "flow_kind_question_due", "geometry_flow_facts", "geometry_flow_kind", "is_conditions_question",
           "latest_declaration", "latest_user", "owned", "plain_step_answer", "plan_due", "plan_line",
           "repair_only", "repair_plan_due", "repair_submission", "return_line", "route_of", "stage_flow",
           "stated_flow_kind", "turn_mode"]
