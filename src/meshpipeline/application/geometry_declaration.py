# Responsibility: Read the geometry stage's declaration back from a conversation: which message is one, what case, unit
# and reasons it states, and the conversation with a new one in its place.
# Boundaries: pure over the messages. The declaration's words are written by application/geometry_confirmation from what the
# user confirmed; the marks and leads both sides share are here.
"""THE DECLARATION, READ BACK. The stage leaves one sentence of what the user confirmed in the conversation; every later step
reads the case from that sentence's own words, so the marks it begins with live here, beside their readers."""
from __future__ import annotations

import re

#: How the confirmation announces itself in the conversation; the intake prompt block names it.
CONFIRMED_MARK = "GEOMETRY CHECK (confirmed by the user):"
#: How the declaration says why the openings have their roles, when the uploaded file declares them;
#: the brief reads it back from here (application/intake_brief).
ROLES_MARK = "Roles as the file declares them:"
_ROLES_RE = re.compile(re.escape(ROLES_MARK) + r" ([^.]+)\.")


_OPENINGS_RE = re.compile(r"Openings: ([^\n]*?)\.(?: |$)")
_ROW_RE = re.compile(r"([^\s;(]+) \((inlet|outlet|wall)\)")


#: How the declaration says what the check told the user about the part (CHECK-1, CHECK-3); the brief reads it back
#: for the plan card (application/intake_brief, `check_said_of`).
CHECK_MARK = "The check told the user:"
#: each line quoted whole, so the brief reads them back one by one whatever they say
CHECK_RE = re.compile(re.escape(CHECK_MARK) + r"((?: \"[^\"]+\")+)\.")



#: HOW A THERMAL MODEL'S DECLARATION BEGINS, after the mark: the console says it was confirmed on
#: the thermal model panel (render/geometry_form.js displayText mirrors this), and the intake reads
#: the case from it (`declared_case`, `thermal_declared`).
THERMAL_LEAD = "the thermal model"
THERMAL_CASE = "input_kind solid-assembly, for a conjugate heat-transfer solve."


#: HOW AN FEA PART'S DECLARATION BEGINS, after the mark: the part itself for structural analysis
#: (application/purpose_map routed the words to the FEA path). The console says it was confirmed on
#: the stage (render/geometry_form.js displayText), and the intake reads the case from it.
FEA_LEAD = "a solid part for structural analysis (FEA)"
#: The check mode a confirmation carries for an FEA part (set by the server, never the form).
FEA_CHECK = "fea"
FEA_CASE = "input_kind solid-body: the part itself is meshed, with no fluid around it."


def roles_reason_of(messages, assignments=None) -> str:
    """The reason the latest declaration gives for its openings' roles, or ''. With `assignments`
    (the brief's [{name, role}]), only while every declared opening is still there with its
    declared role - a role changed in the chat afterwards is the user's, not the file's."""
    for m in reversed(list(messages or [])):
        if isinstance(m, dict) and is_declaration(m):
            text = str(m.get("content") or "")
            found = _ROLES_RE.search(text)
            if not found:
                return ""
            if assignments is not None:
                rows = _OPENINGS_RE.search(text)
                declared = dict(_ROW_RE.findall(rows.group(1))) if rows else {}
                now = {str(a.get("name")): str(a.get("role") or a.get("type") or "")
                       for a in assignments or [] if isinstance(a, dict)}
                if not declared or any(now.get(n) != r for n, r in declared.items()):
                    return ""
            return found.group(1).strip()
    return ""


def check_said_of(messages) -> list[str]:
    """The lines the latest declaration carries from the check (`check_said`), in order, or []."""
    for m in reversed(list(messages or [])):
        if isinstance(m, dict) and is_declaration(m):
            found = CHECK_RE.search(str(m.get("content") or ""))
            return re.findall(r"\"([^\"]+)\"", found.group(1)) if found else []
    return []


def fea_declared(messages: list[dict] | None) -> bool:
    """Whether the conversation's declaration (its latest one) is an FEA part's."""
    for m in reversed(list(messages or [])):
        if isinstance(m, dict) and is_declaration(m):
            return str(m.get("content", "")).startswith(f"{CONFIRMED_MARK} {FEA_LEAD}")
    return False


def thermal_declared(messages: list[dict] | None) -> bool:
    """Whether the conversation's declaration is a whole thermal model's (its latest one)."""
    for m in reversed(list(messages or [])):
        if isinstance(m, dict) and is_declaration(m):
            return str(m.get("content", "")).startswith(f"{CONFIRMED_MARK} {THERMAL_LEAD}")
    return False


def is_declaration(m: dict) -> bool:
    return m.get("role") == "assistant" and str(m.get("content", "")).startswith(CONFIRMED_MARK)


_DECLARED = re.compile(
    r"input_kind (body-surface|fluid-domain|solid-body|solid-assembly); the fluid flows (through|around) it\.")
#: A thermal model's case, as `thermal_confirmation_message` states it.
_THERMAL_DECLARED = re.compile(re.escape(THERMAL_CASE))


#: A user message that says what the file is or how the fluid moves - after the stage, a correction
#: the stage's sentence no longer speaks for. These are the common words for it; a correction in any
#: other words is the user's too, and is kept when the model quotes it (agents/intake/executor KIND-1).
#: The air or fluid space by name ("the upload already includes the air box") and a box the user says
#: not to add ("without adding another box") speak of what the file is (review on #465).
_RESTATES = re.compile(
    r"fluid[ -]?(?:volume|domain|region)|body[ -]?surface|solid[ -]?body|input[ _-]?kind|"
    r"\b(?:air|water|gas|coolant)[ -]?(?:box|volume|domain|region|enclosure)\b|"
    r"\b(?:another|second|extra|outer|own|new)\s+(?:air\s+|fluid\s+|flow\s+)?(?:box|far[ -]?field|enclosure)\b|"
    r"\b(?:file|part|geometry|model|it|this)(?:'s| is| was)\s+(?:actually\s+|really\s+)?(?:the |a |an |just )?"
    r"(?:wall|walls|solid|surface|skin|shell|fluid|hollow|filled)\b|"
    r"\bnot the (?:fluid|wall|solid|surface)|\b(?:internal|external) (?:flow|cfd)\b|"
    r"flows? (?:through|around|over|past|inside)", re.IGNORECASE)


def declared_case(messages: list[dict] | None) -> tuple[str, str] | None:
    """(purpose, input kind) as the user confirmed them on the stage - read back from this module's
    own sentence: a fluid flowing through the part is internal CFD, around it external CFD, and an
    assembly of solid parts with the fluid among them is conjugate heat transfer - the one purpose
    a multi-region input is meshed for. None
    when nothing was confirmed there, or when a later message of the user's speaks about what the
    file is or how the fluid moves: the chat may have corrected the stage, and then the stage's
    sentence is not the last word. What an engine the model proposes on its own must mesh."""
    msgs = list(messages or [])
    for i in range(len(msgs) - 1, -1, -1):
        m = msgs[i]
        if isinstance(m, dict) and is_declaration(m):
            text = str(m.get("content", ""))
            found = _DECLARED.search(text)
            # a whole thermal model says its case in its own words: an assembly of parts with the
            # air among them, for a conjugate heat-transfer solve
            thermal = found is None and text.startswith(f"{CONFIRMED_MARK} {THERMAL_LEAD}") \
                and _THERMAL_DECLARED.search(text) is not None
            # an FEA part says its case in its own words too: the solid part, for structural work
            fea = found is None and text.startswith(f"{CONFIRMED_MARK} {FEA_LEAD}") and FEA_CASE in text
            if not found and not thermal and not fea:
                return None
            if any(isinstance(later, dict) and later.get("role") == "user"
                   and _RESTATES.search(str(later.get("content", ""))) for later in msgs[i + 1:]):
                return None
            if thermal:
                return "conjugate_heat_transfer", "solid-assembly"
            if fea:
                return "structural", "solid-body"
            assert found is not None
            kind, flow = found.groups()
            if kind == "solid-assembly":
                return "conjugate_heat_transfer", kind
            return ("internal_cfd" if flow == "through" else "external_cfd"), kind
    return None


def declared_unit(messages: list[dict] | None) -> str:
    """The file's unit as the user confirmed it on the stage (a LengthUnit value) - read back from
    unit_sentence's own words in the latest declaration; "" when it states none."""
    from meshpipeline.contracts.unit_plausibility import UNIT_WORDS

    by_words = {words: unit.value for unit, words in UNIT_WORDS.items()}
    for m in reversed(list(messages or [])):
        if isinstance(m, dict) and is_declaration(m):
            found = re.search(r"The file is in (" + "|".join(map(re.escape, by_words)) + r")\b",
                              str(m.get("content", "")))
            return by_words[found.group(1)] if found else ""
    return ""


def with_declaration(messages: list[dict] | None, message: str) -> list[dict]:
    """The conversation with this confirmation as its only one: an earlier confirmation is
    replaced, not joined, so a retry or a change of mind leaves one declaration for the intake."""
    kept = [m for m in (messages or []) if not is_declaration(m)]
    return [*kept, {"role": "assistant", "content": message}]


def replace_declaration(messages: list[dict] | None, message: str) -> list[dict]:
    """The conversation with its declaration re-worded WHERE IT STANDS - for a unit changed after
    the confirmation, whose sizes are re-read but whose place in the conversation is unchanged.
    Appended when there was none."""
    out, done = [], False
    for m in messages or []:
        if is_declaration(m):
            if not done:
                out.append({"role": "assistant", "content": message})
                done = True
            continue
        out.append(m)
    return out if done else [*out, {"role": "assistant", "content": message}]


__all__ = ["CHECK_MARK", "CONFIRMED_MARK", "FEA_CHECK", "FEA_LEAD", "ROLES_MARK", "THERMAL_LEAD", "check_said_of", "declared_case",
           "declared_unit", "fea_declared", "is_declaration", "replace_declaration", "roles_reason_of",
           "thermal_declared", "with_declaration"]
