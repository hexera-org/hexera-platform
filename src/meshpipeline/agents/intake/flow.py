# Responsibility: Own the intake's standard questionnaire - the fixed steps of each route, in order, their fixed words and buttons, which of them comes next, and the plan the application submits itself - so the order of a chat is the application's, never the model's mood.
# Owns: the flow-kind question, the reading of its answer, and the line an off-script answer returns to.
# Boundaries: pure over the conversation, except geometry_flow_facts, which reads the stored geometry check once its naming has landed. It stores nothing.
# Collaborates with: agents/intake/plan_submission.py (the plan built from what is read here, and the turn that submits it), agents/intake/agent.py (runs the turn), agents/intake/message.py (asks the application's own questions), application/purpose_map.py (the purpose and analysis questions), agents/intake/approval.py (the plan line).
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

import re
from collections.abc import Iterable, Mapping
from typing import Any

from meshpipeline.application import flow_kind as _fk

ROUTE_FEA, ROUTE_CFD = "fea", "cfd"

_DIGIT = re.compile(r"\d")


def found(rx: re.Pattern, text: Any) -> re.Match | None:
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

OK_WORDS = re.compile(r"^\s*(ok|okay|yes|yep|fine|sure|sounds good|looks good|go ahead|that'?s fine|correct|"
                 r"default|use (?:the )?defaults?)\b[.! ]*$", re.I)



def is_conditions_question(text: Any) -> bool:
    """Whether a stored message is the old CFD conditions question (EARLIER_LEADS): read only, never asked."""
    t = str(text or "").strip()
    return any(t.startswith(lead) or ("\n\n" + lead) in t for lead in EARLIER_LEADS)




def _upload_greeting() -> str:
    from meshpipeline.application.purpose_map import UPLOAD_ACKNOWLEDGEMENT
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
    from meshpipeline.application.geometry_declaration import is_declaration

    for m in reversed([m for m in messages or () if isinstance(m, dict)]):
        if is_declaration(m):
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

def stage_continue() -> str:
    from meshpipeline.application.geometry_hold import CONTINUE_TEXT
    return CONTINUE_TEXT


def analysis_buttons() -> set[str]:
    from meshpipeline.application import purpose_map as pm
    return {str(c.get("send") or "").strip() for c in pm.choices_for(pm.ANALYSIS_QUESTION)}


def step_buttons() -> set[str]:
    return set(EARLIER_CONDITIONS_SENDS) | {send for _l, send in FLOW_KIND_CHOICES}


def user_texts(messages) -> list[str]:
    return [str(m.get("content") or "").strip() for m in messages or ()
            if isinstance(m, dict) and m.get("role") == "user"]


def latest_user(messages: Iterable[Any]) -> str:
    said = user_texts(messages)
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

    skip = step_buttons() | {stage_continue()}
    picked = ""
    for content in user_texts(messages):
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
SPECIFIC_WORDS = re.compile(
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
    if t == stage_continue() or t in analysis_buttons() or t in step_buttons():
        return True
    words = re.findall(r"[\w'-]+", t)
    return bool(pm.analysis_of(t)) and len(words) <= 4 and "?" not in t and found(_DIGIT, t) is None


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
    skip = analysis_buttons() | {stage_continue()} | set(EARLIER_CONDITIONS_SENDS)
    mine = {s for _l, s in FLOW_KIND_CHOICES}
    return [t for t in user_texts(messages) if t in mine or (t not in skip and not asks_something(t))]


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
    return bool(decl) and found(_REPAIR_ONLY, decl) is not None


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


#: The turn's modes (agents/intake/agent.py picks one; plan_submission.ScriptedPlanTurn runs it).
MODE_FREE, MODE_PLAN, MODE_ANSWER, MODE_ANSWER_THEN_PLAN = ("free", "plan", "answer", "answer_then_plan")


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


__all__ = ["DEFAULT_ANALYSIS", "EARLIER_CONDITIONS_SENDS", "EARLIER_LEADS", "FLOW_KIND_CHOICES",
           "FLOW_KIND_QUESTION", "MODE_ANSWER", "MODE_ANSWER_THEN_PLAN", "MODE_FREE", "MODE_PLAN", "ROUTE_CFD",
           "ROUTE_FEA", "analysis_buttons", "analysis_said", "asks_something", "closed_with", "fea_plan_due",
           "flow_kind_question_due", "geometry_flow_facts", "geometry_flow_kind", "is_conditions_question",
           "is_upload_greeting", "latest_declaration", "latest_user", "owned", "plain_step_answer", "plan_due",
           "plan_line", "repair_only", "repair_plan_due", "return_line", "route_answer_asks_more", "route_of",
           "route_question", "stage_continue", "stage_flow", "stated_flow_kind", "step_buttons", "turn_mode",
           "user_texts"]
