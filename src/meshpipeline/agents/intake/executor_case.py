# Responsibility: THE CASE THE USER WANTS MESHED NOW, as the intake executor reads it from the session: the latest word on
#   the analysis (the stage's case or a later message naming another), the input kind the stage confirmed over the
#   model's word (and the user's own correction of it, KIND-1), a submission told from the one before, and the identity
#   of what the session has authorized.
# Boundaries: pure over the session's fields (plain data); nothing here reads the store, the clock or a model.
# Collaborates with: agents/intake/executor.py (which re-exports it and runs the tools), application/purpose_map.py
#   (what the words name), application/geometry_declaration.py (the stage's case), agents/intake/flow.py.
from __future__ import annotations

from types import SimpleNamespace

from meshpipeline.agents.intake import vocabulary as _vocab

INTAKE_CATEGORIES = {
    "web_search": "research",
    "recommend_compatible_engines": "recommendation",
    "propose_engine_selection": "selection",
    "preview_selected_admission": "admission",
    "submit_requirements": "submission",
    # CHAT-llm13: what the delivered mesh is at a place (read only)
    "look_up_mesh": "research",
    # CHAT-llm13: a change asked in words on the delivered mesh, sent the send-back way (after a run only)
    "send_back_change": "change",
}


def same_submission(a, b) -> bool:
    """The same submission: every value equal, and the same notes in the same words (when a note
    was captured is not part of what was submitted)."""
    def _plain(p):
        p = dict(p or {})
        p["user_notes"] = [n.get("text") for n in p.get("user_notes") or [] if isinstance(n, dict)]
        return p
    return _plain(a) == _plain(b)


def category_of(tool: str) -> str:
    return INTAKE_CATEGORIES.get(tool, "unknown")


def fea_path(st) -> bool:
    """Whether the session is an FEA part: the declared case is the structural purpose (the FEA
    route of the purpose mapping, confirmed on the FEA stage) on a solid body - or, before any
    stage was confirmed, the user's own words take it to the FEA path (application/purpose_map).
    The engine is never a question there, whatever the file's format or whether the stage held.
    The LATEST word on the analysis wins: a user who confirmed a flow on the stage and then asks for
    a stress analysis of the same part is on the FEA path (current_purpose), and the other way round."""
    case = tuple(getattr(st, "declared_case", None) or ())
    if case:
        now = current_purpose(st)
        if now and now != case[0] and (now == "structural") != (case[0] == "structural"):
            return now == "structural"
        return case[0] == "structural" and (len(case) < 2 or case[1] in ("solid-body", ""))
    from meshpipeline.application import purpose_map as pm

    said = [{"role": "user", "content": str(t)} for t in getattr(st, "user_texts", None) or ()]
    return bool(said) and pm.reading_for(said).route == pm.ROUTE_FEA


def said_after_stage(conversation) -> list[str] | None:
    """The user's own messages after the latest stage confirmation, oldest first; None when the conversation holds
    no stage confirmation. The composer is closed while the stage is up, so these are what the user wrote after
    they proceeded - where a correction of the stage can only be."""
    from meshpipeline.application.geometry_confirmation import CONFIRMED_MARK

    msgs = [m for m in (conversation or ()) if isinstance(m, dict)]
    last = max((i for i, m in enumerate(msgs) if m.get("role") == "assistant"
                and str(m.get("content") or "").startswith(CONFIRMED_MARK)), default=None)
    if last is None:
        return None
    return [str(m.get("content") or "") for m in msgs[last + 1:]
            if m.get("role") == "user" and str(m.get("content") or "").strip()]


#: The purpose of a flow whose words say only "a flow" (neither through nor around it): not a PURPOSES key, so no
#: engine is checked against it - it only tells a flow from the FEA path.
SOME_FLOW = "flow"


def plan_line(conversation, payload=None) -> str:
    """The plan step's line for this plan (flow.plan_line: a repair-only one asks for no mesh requirements)."""
    from meshpipeline.agents.intake import flow as _flow
    return _flow.plan_line(conversation or (), payload)


def _flow_purpose(topology: str) -> str:
    return {"internal": "internal_cfd", "external": "external_cfd"}.get(topology, SOME_FLOW)


def current_purpose(st) -> str:
    """WHAT THE USER WANTS THE MESH FOR NOW: a purpose key, SOME_FLOW, or "" when nothing says. The latest word
    on it wins: the case the user confirmed on the stage, unless a later message of theirs NAMES the other path
    outright (purpose_map.named_analysis) - "now a static stress analysis of the same part" after a flow was
    confirmed is structural; "refine the bend" or "it sits in water" names no analysis and changes nothing.
    Words on the stage's side of the FEA line leave the stage's purpose standing. With no stage standing, all the
    user's words read together, as the stage reads them."""
    from meshpipeline.application import purpose_map as pm

    case = tuple(getattr(st, "declared_case", None) or ())
    if case:
        for text in reversed(said_after_stage(getattr(st, "conversation", ())) or []):
            reading = pm.named_analysis(text)
            if not reading.settled:
                continue
            if (reading.route == pm.ROUTE_FEA) == (case[0] == "structural"):
                return case[0]
            return "structural" if reading.route == pm.ROUTE_FEA else _flow_purpose(reading.topology)
        return case[0]
    said = [{"role": "user", "content": str(t)} for t in getattr(st, "user_texts", None) or ()]
    if not said:
        return ""
    reading = pm.reading_for(said)
    if reading.route == pm.ROUTE_FEA:
        return "structural"
    return _flow_purpose(reading.topology) if reading.settled else ""


def case_now(st) -> tuple[str, str] | None:
    """(purpose, input kind) of the case the user wants meshed now: the stage's while it is the latest word on the
    analysis, the part itself for a structural request made since, (purpose, "") for a flow named since; None when
    nothing says (current_purpose)."""
    from meshpipeline.agents.intake import flow as _flow
    from meshpipeline.agents.intake import plan_submission as _plan
    if _flow.repair_only(getattr(st, "conversation", None) or ()):
        # "REPAIR CAD ONLY": the case planned is the repair's own (plan_submission.REPAIR_CASE), whatever the stage
        # declared for a mesh - so no engine is judged, or swapped in, for a flow nobody will mesh
        return str(_plan.REPAIR_CASE["purpose"]), str(_plan.REPAIR_CASE["input_kind"])
    case = tuple(getattr(st, "declared_case", None) or ())
    now = current_purpose(st)
    if case and now == case[0]:
        return case[0], (case[1] if len(case) > 1 else "")
    if now == "structural":
        return "structural", "solid-body"
    from meshpipeline.engines.purposes import PURPOSES

    if now in PURPOSES:
        return now, ""
    return (case[0], case[1]) if case and not now else None


def fea_part_kind(args):
    """A STRUCTURAL request's input kind is the part itself ("solid-body"), whatever the model wrote.
    The FEA path meshes the uploaded part as it is - a solid, or a surface file the shell route reads
    (engines/surface_run) - and no engine meshes a "body-surface" for structural work, so that word
    only ever refused a valid request. The model chose it now and then for a surface STEP (dev-areen,
    12 Nov 2026: one turn repaired itself, the next told the user "requires a Solid body or Planar
    domain"). A flat 2D "planar-domain" is a real structural input and is kept.
    The same held for "solid-assembly": the FEA path meshes a part of several bodies as it is (bonded or in
    contact, as the stage confirmed), and the only engine that takes a solid assembly makes a multi-region
    fluid+solid mesh, never a structural one. The model wrote it for a 5-body knee implant (dev-areen,
    13 Nov 2026) and the gate answered that the mesher "cannot mesh a Solid assembly for FEA". So the rule
    is general: a structural request keeps only "solid-body" and "planar-domain" (STRUCTURAL_KEPT)."""
    if (isinstance(args, dict) and str(args.get("purpose") or "") == "structural"
            and str(args.get("input_kind") or "") not in STRUCTURAL_KEPT):
        return {**args, "input_kind": "solid-body"}
    return args


#: The only input kinds a structural request keeps as written (fea_part_kind). EVERY other word the model
#: may choose - "body-surface", "solid-assembly", "fluid-domain", or one added later - is read as the part
#: itself: no engine meshes them for structural work, so each one only ever refused a valid FEA request,
#: and the next variant must not need its own fix. "" stays "" (not yet declared).
STRUCTURAL_KEPT = ("solid-body", "planar-domain", "")


def stage_part_kind(args, declared_case):
    """THE INPUT KIND THE USER CONFIRMED ON THE STAGE, over any other word the model wrote for it.
    (args, note): the arguments, and a line for the model when the kind was replaced.

    The stage's sentence says what the file is ("input_kind fluid-domain; the fluid flows through
    it") and the user clicked it; declared_case reads it back, and is None once the user restated
    what the file is or how the fluid moves in the chat. While it stands and the payload has the
    stage's purpose, a different kind is the model's word, not the user's, and the stage wins
    ALWAYS. Where the gate refused the model's word it refused a valid run (snappyHexMesh or cfMesh
    with "fluid-domain" for a body the air flows around, Gmsh with "solid-body" for a CAD solid of
    the fluid itself, the multi-region meshers with "solid-body" for a confirmed assembly). Where
    the gate accepted it, it was worse: Gmsh took "body-surface" for a confirmed fluid domain and
    would build a far-field box around the fluid box, and "fluid-domain" for a confirmed part and
    would mesh the metal as the fluid - with nothing said. A kind the engine cannot take as
    confirmed is still refused, with its real reason. A different purpose is never touched here: a
    change of analysis may be said in words the restate check does not catch."""
    if not isinstance(args, dict) or not declared_case:
        return args, ""
    from meshpipeline.engines.purposes import INPUT_KINDS, PURPOSES

    d_purpose, d_kind = (tuple(declared_case) + ("", ""))[:2]
    purpose = str(args.get("purpose") or "").strip()
    kind = str(args.get("input_kind") or "").strip()
    if (not kind or kind == d_kind or purpose != d_purpose or purpose not in PURPOSES
            or d_kind not in INPUT_KINDS):
        return args, ""
    if purpose == "structural" and kind in STRUCTURAL_KEPT:
        # A FLAT 2D PART (plane stress or strain) is a real structural input the FEA stage's sentence
        # cannot say - it always says the solid part - so it is kept, as fea_part_kind keeps it.
        return args, ""
    note = (f"input_kind is '{d_kind}', as the user confirmed on the geometry stage - the payload said "
            f"'{kind}', which the user never said. The stage's kind is what is meshed; keep it as the "
            "stage has it, and do not mention the change unless the user asks. Only if the USER said "
            f"otherwise in the chat after the stage, call again with input_kind '{kind}' and "
            "input_kind_user_words set to their words, copied exactly.")
    return {**args, "input_kind": d_kind}, note


#: The tool argument that carries the user's own words for an input kind other than the stage's (KIND-1).
KIND_WORDS_ARG = "input_kind_user_words"


def _plain_words(text) -> str:
    t = str(text or "").replace("’", "'").replace("‘", "'").casefold()
    return " ".join(t.split()).strip(" \"'.,;:!?")


def kind_said_by_user(args, declared_case, quote, said_after: list[str] | None) -> bool:
    """KIND-1: THE USER'S OWN CORRECTION OF THE STAGE WINS. The stage's input kind stands over the model's word
    (stage_part_kind) - but not over the user's: after proceeding, a user may write "the upload already includes
    the air box; mesh its contents directly", and the model that reads it submits "fluid-domain". That kind is
    kept when the model quotes the user's words for it (`quote`, the KIND_WORDS_ARG) and the words are in a
    message the user wrote AFTER the stage (said_after_stage) - a correction can be said in any words, so no word
    list decides it, and words from before the stage, or words the user never wrote, keep the stage's kind.
    Review on #465: the correction was replaced by the stage's kind and a second far-field box was built."""
    if not isinstance(args, dict) or not declared_case or not said_after:
        return False
    from meshpipeline.engines.purposes import INPUT_KINDS

    d_purpose, d_kind = (tuple(declared_case) + ("", ""))[:2]
    kind = str(args.get("input_kind") or "").strip()
    if str(args.get("purpose") or "").strip() != d_purpose or not kind or kind == d_kind or kind not in INPUT_KINDS:
        return False
    q = _plain_words(quote)
    if len(q) < 8 or len(q.split()) < 2:
        return False
    return any(q in _plain_words(text) for text in said_after)


def authorization_signature_of(selection, pending, approval) -> str:
    """IntakeExecutionState.authorization_signature: the identity of what the session has authorized."""
    pending = pending or {}
    return "|".join([
        str((selection or {}).get("id") or ""),
        str((selection or {}).get("confirmed") or ""),
        str(pending.get("fingerprint") or ""),      # the payload, not the token for it
        str(pending.get("revision") or ""),
        str(pending.get("verdict") or ""),
        str((approval or {}).get("id") or ""),
        str((approval or {}).get("status") or ""),
    ])


def analysis_changed_since_naming(st, engine: str) -> bool:
    """Whether the user wants another case now than when they last named `engine` in their own words: the
    purpose then (current_purpose over the conversation up to that message) is not the purpose now. False
    when the naming is not found in the conversation - the user's word then stands as it always did."""
    from meshpipeline.application.geometry_confirmation import declared_case

    conv = [m for m in (st.conversation or ()) if isinstance(m, dict)]
    at = max((i for i, m in enumerate(conv) if m.get("role") == "user"
              and engine in _vocab.engines_named_in(str(m.get("content") or ""), "")), default=None)
    if at is None:
        return False
    then_conv = conv[:at + 1]
    then = current_purpose(SimpleNamespace(
        declared_case=declared_case(then_conv), conversation=tuple(then_conv),
        user_texts=tuple(str(m.get("content") or "") for m in then_conv if m.get("role") == "user")))
    return then != current_purpose(st)


# #
# the session as plain data, for the ports (rust/executor-case-rs)
# #

def _session(declared_case, conversation, user_texts):
    return SimpleNamespace(declared_case=declared_case, conversation=conversation, user_texts=user_texts)


def current_purpose_data(declared_case: list[str] | None, conversation: list[dict] | None,
                         user_texts: list[str] | None) -> str:
    """`current_purpose` of a session holding these fields."""
    return current_purpose(_session(declared_case, conversation, user_texts))


def fea_path_data(declared_case: list[str] | None, conversation: list[dict] | None,
                  user_texts: list[str] | None) -> bool:
    """`fea_path` of a session holding these fields."""
    return fea_path(_session(declared_case, conversation, user_texts))


def case_now_data(declared_case: list[str] | None, conversation: list[dict] | None,
                  user_texts: list[str] | None) -> tuple[str, str] | None:
    """`case_now` of a session holding these fields."""
    return case_now(_session(declared_case, conversation, user_texts))


def analysis_changed_since_naming_data(declared_case: list[str] | None, conversation: list[dict] | None,
                                       user_texts: list[str] | None, engine: str) -> bool:
    """`analysis_changed_since_naming` of a session holding these fields."""
    return analysis_changed_since_naming(_session(declared_case, conversation, user_texts), engine)


__all__ = ["INTAKE_CATEGORIES", "KIND_WORDS_ARG", "SOME_FLOW", "STRUCTURAL_KEPT", "analysis_changed_since_naming_data",
           "authorization_signature_of", "case_now_data", "category_of", "current_purpose_data", "fea_part_kind",
           "fea_path_data", "kind_said_by_user", "plan_line", "said_after_stage", "same_submission", "stage_part_kind"]
