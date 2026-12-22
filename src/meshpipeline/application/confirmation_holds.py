# Responsibility: WHAT HOLDS PROCEED ON THE STAGE (split out of application/geometry_confirmation.py, text unchanged):
#   the quick preview still standing, a flow the user stated in words that the form would replace, and "the fluid
#   flows through it" on a part with no way through or a broken surface.
# Owns: the hold lines and the stage's flow question (INS-3, INS-7, FLOW-said, VER-hold).
# Boundaries: pure - the clock comes in as `now`; no store, no session. api/v1/geometry.confirm_check raises them.
"""WHAT HOLDS PROCEED (see application/geometry_confirmation.py for the confirmation as a whole)."""
from __future__ import annotations

#: THE FLOW KIND BY RULE (INS-3, docs/RULES.md). A flow through the part needs an inside with a way
#: in and a way out. When the user says the fluid flows through a part whose inside-space map
#: (cad/inside_space) finds no passage with two mouths, and fewer than two openings are confirmed
#: on it, the stage asks one plain question - with the one-click way out of flowing around it -
#: instead of a job that can only fail.
NO_INSIDE_QUESTION = "This part has no openings or inside for fluid. Did you mean flow around it?"
ONE_MOUTH_QUESTION = ("The space inside this part has only one opening, so the fluid has no way through it. "
                      "Did you mean flow around it?")

#: FLOW-said (docs/RULES.md): A FLOW THE USER STATED IS NEVER SILENTLY REPLACED. The stage opens on a preview of the part
#: before it is measured, drawn as a body in a flow ("around the part", no openings) because nothing is measured yet;
#: pressed then, Proceed declared flow around it although the user had typed "the flow inside this pipe elbow" and the
#: chat had said "with the flow through the part" (dev, 10 Dec, case 6: an outside-flow mesh, nothing said). The
#: preview's "around" is nobody's answer: while the part is still measured, a stated inside flow holds Proceed with one
#: plain line; once measured, the check's proposal follows the words (FLOW-1) and a flip the user makes is theirs.
#: VER-hold: Proceed on the stage's unmeasured preview is held this long from the preview's writing (the stage's
#: own wait, apps/console/public/static/js/viewer/geometry_stage.HOLD_MS); past it the user was told what is not known yet and goes on
PREVIEW_HOLD_S = 60.0
#: CHAT-N8 (dev, 12 Dec, the first case after a deploy, exercise_jion for FEA): "Could not confirm: Still measuring
#: your part - a few seconds. Proceed again when its openings show." - on an FEA part, which has no openings, and for
#: about 4 minutes, not a few seconds. The words name what is still measured ON THIS ROUTE and how long Proceed can be
#: held at most; the hold is counted from when the preview was first stored (`preview_at`), never from the check's
#: latest write (a naming landed on the preview, the size choice stored on it: each rewrite restarted the minute)
STILL_MEASURING = ("Still measuring your part: its openings and the clean check are not in yet. It goes on by itself "
                   "in {s} s at most, with or without them.")
STILL_MEASURING_FEA = ("Still measuring your part: its walls and the clean check are not in yet. It goes on by itself "
                       "in {s} s at most, with or without them.")


def preview_hold(stored_check: dict | None, now: float, *, fea: bool = False) -> str:
    """VER-hold: the line that holds Proceed while the stored check is still the stage's quick preview - its
    "solid body, flow around it, no openings" are defaults, nobody's answer (case 6, 10 Dec) - for PREVIEW_HOLD_S
    from when the preview was first stored; "" once the full reading landed, the preview was left standing ("kept":
    nothing more is coming), or the wait is over. `fea`: an FEA part's words (its walls, no openings)."""
    check = stored_check if isinstance(stored_check, dict) else {}
    facts = check.get("facts") if isinstance(check.get("facts"), dict) else {}
    if facts.get("preview") is not True or check.get("preview") == "kept":
        return ""
    try:
        since = float(check.get("preview_at") or check.get("written_at") or 0.0)
    except (TypeError, ValueError):
        since = 0.0
    left = PREVIEW_HOLD_S - (now - since)
    if not since or left <= 0:
        return ""
    import math
    return (STILL_MEASURING_FEA if fea else STILL_MEASURING).format(s=max(1, math.ceil(left)))


SAID_INSIDE_STILL_MEASURING = ("You said the fluid flows inside the part, and its open ends are still being found. "
                               "It goes on by itself once they show; the panel beside this chat switches it to flow "
                               "around the part if the flow outside it was meant.")
SAID_INSIDE_NO_ENDS = ("You said the fluid flows inside the part, but its open ends were not found. Marking where the "
                       "fluid goes in and out on the panel beside this chat lets it go on; the panel also switches it "
                       "to flow around the part, to mesh the flow outside it instead.")


def _user_words(messages) -> str:
    return " ".join(str((m or {}).get("content") or "") for m in messages or ()
                    if isinstance(m, dict) and m.get("role") == "user")


def said_flow_held(flow: str | None, openings, stored_check: dict | None, messages) -> str:
    """FLOW-said: the one plain line that holds Proceed when the form would replace a flow the user stated in words,
    else "". Held: flow "around" while the part is still being measured (the preview's default, not an answer), and
    flow "through" with fewer than two open ends on a part with a way through it (the ends cannot be guessed)."""
    from meshpipeline.application.flow_kind import INTERNAL, words_reading
    said = words_reading(_user_words(messages))
    if said.tier != "said" or said.kind != INTERNAL:
        return ""
    check = stored_check if isinstance(stored_check, dict) else {}
    facts = check.get("facts") if isinstance(check.get("facts"), dict) else {}
    # still measured: the preview is up and the full reading has not landed (a reading that failed leaves the
    # preview "kept": nothing more is coming, so nothing is waited for)
    measuring = facts.get("preview") is True and check.get("preview") != "kept"
    if flow == "external":
        return SAID_INSIDE_STILL_MEASURING if measuring else ""
    if flow == "internal" and not measuring:
        def role(o) -> str:
            return str((o.get("role") if isinstance(o, dict) else getattr(o, "role", "")) or "")
        ports = [o for o in openings or () if role(o) in ("inlet", "outlet")]
        inside = facts.get("inside") if isinstance(facts.get("inside"), dict) else {}
        if len(ports) < 2 and inside.get("has_inside"):
            return SAID_INSIDE_NO_ENDS
    return ""


#: INS-7: an internal-flow part with no way through whose surface is open or in loose pieces is
#: told what is open and the way on (a closed version), never offered flow around it (a broken surface is no part to flow
#: round either). The repair stage closes it; this stage only says what it found.
CAD_REPAIR_MESSAGE = ("This part's surface is not closed in one piece ({what}), so the space the fluid "
                      "fills cannot be found. To go on, upload a version with those gaps closed and the "
                      "pieces joined: it is checked again as soon as it arrives.")


def needs_cad_repair(surface: dict | None) -> str:
    """INS-7's words for a surface with open edges that edge no opening, or loose pieces, else ""."""
    if not isinstance(surface, dict):
        return ""
    what = []
    stray, pieces = int(surface.get("open_edges_not_openings") or 0), int(surface.get("pieces") or 1)
    if stray:
        what.append(f"{stray} open edge{'s' if stray != 1 else ''} that edge no opening")
    if pieces > 1:
        what.append(f"{pieces} loose pieces")
    return CAD_REPAIR_MESSAGE.format(what=" and ".join(what)) if what else ""


def flow_question(inside: dict | None, openings, surface: dict | None = None) -> str:
    """The stage's question when "the fluid flows through it" cannot be meshed as said, else "".
    `inside` is the check's map facts (scout `inside`); `openings` the openings as confirmed (dicts
    or rows with a `role`). A part the map could not read is never questioned: the intake asks."""
    def role(o) -> str:
        return str((o.get("role") if isinstance(o, dict) else getattr(o, "role", "")) or "")
    ports = [o for o in openings or () if role(o) in ("inlet", "outlet")]
    if len(ports) >= 2 or not isinstance(inside, dict) or inside.get("mapped") is False:
        return ""
    if inside.get("has_inside"):
        return ""                 # there is a way through: the openings are the user's to place
    broken = needs_cad_repair(surface)
    if broken:
        return broken             # INS-7: said, never healed; no "flow around it" for a broken surface
    mouths = max([int(n) for n in inside.get("mouths_per_passage") or []] or [0])
    return ONE_MOUTH_QUESTION if mouths == 1 else NO_INSIDE_QUESTION


__all__ = ["CAD_REPAIR_MESSAGE", "NO_INSIDE_QUESTION", "ONE_MOUTH_QUESTION", "PREVIEW_HOLD_S", "SAID_INSIDE_NO_ENDS",
           "SAID_INSIDE_STILL_MEASURING", "STILL_MEASURING", "STILL_MEASURING_FEA", "flow_question",
           "needs_cad_repair", "preview_hold", "said_flow_held"]
