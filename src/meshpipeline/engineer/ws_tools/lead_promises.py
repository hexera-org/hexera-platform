# Responsibility: THE LEAD'S WORDS ABOUT WHAT COMES NEXT (Areen, 19 Dec: "I'll come back to those" with no build left
#   and nothing to wake it; a budget of 5 never said in words): the reply_check hook that sends back a reply which
#   promises a later action the lead has no room or tool for, and a reply that leaves out the budget of a study or
#   family put on the card this turn.
# Owns: the "is anything of mine building, with builds left" fact, the budget words a propose tool
#   asked this turn's reply to say (must_say), and the hook's refusals.
# Boundaries: words only; nothing here starts, stops or changes a build. Opus writes every reply and code never edits
#   it: a reply is sent back with the plain reason for Opus to rewrite (the budget once, a promise PROMISE_SEND_BACKS
#   times); past that it goes as Opus wrote it and the record keeps it (t["unchecked_promises"]), as
#   words_start_nothing does. Lead replies only (role "lead"); a worker never talks to the user.
# Collaborates with: engineer/session.py (_t_reply runs the reply_check hook point), engineer/ws_registry.py,
#   application/lead_promises.py (the promise patterns and the number check, on the reply only),
#   application/study_lead.py (the part's studies, their rounds and budgets), engineer/ws_tools/study_lead.py and
#   engineer/ws_tools/versions.py (propose_study / propose_family call must_say).
from __future__ import annotations

import logging
from typing import Any

from meshpipeline.application import lead_promises as RR
from meshpipeline.application import study_lead as LEAD
from meshpipeline.engineer import ws_registry as REG

logger = logging.getLogger(__name__)

#: how many times a reply that promises a later action with no room for it is sent back for Opus to rewrite; then it
#: goes as Opus wrote it, kept in the record (CODE NEVER CUTS OPUS'S WORDS, clean-out 20 Dec: it took the sentence out)
PROMISE_SEND_BACKS = 2

def building_now(session_id: str) -> dict[str, Any] | None:
    """{"name", "left"} of a study or family of this part with a build waiting or building now (its round will wake
    the lead), with the builds left in what the user approved; None when nothing of the part is building."""
    try:
        studies = [LEAD._dict(s) for s in LEAD.engine().list_studies(str(session_id)) or []]
    except Exception:  # noqa: BLE001 - not known: taken as nothing building (the stricter answer)
        logger.info("lead promises: the part's studies were not read - session=%s", session_id, exc_info=True)
        return None
    for st in reversed(studies):
        if st.get("status") != "running":
            continue
        out = any(LEAD._dict(w).get("state") in ("waiting", "working")
                  for r in st.get("rounds") or [] for w in LEAD._dict(r).get("workers") or [])
        if out:
            budget = LEAD._dict(st.get("budget") or {})
            return {"name": str(st.get("name") or ""),
                    "left": int(budget.get("builds") or 0) - int(budget.get("used") or 0)}
    return None


def must_say(session: Any, words: str, *, spare: int) -> None:
    """A propose tool put a study or family on the card this turn: its reply must say the budget in words, and the
    builds past the first round by their number when there are any."""
    t = getattr(session, "t", None)
    if isinstance(t, dict) and words:
        t["must_say"] = {"words": str(words), "spare": int(spare or 0)}


@REG.hook("reply_check")
def reply_check(session: Any, message: str) -> dict[str, Any] | None:
    """THE LEAD'S REPLY, CHECKED BEFORE IT GOES OUT: {"refused": why} to send it back for Opus to rewrite; None when
    it goes as it is (never a reply with words taken out)."""
    if getattr(session, "role", "lead") != "lead":
        return None
    t = getattr(session, "t", None)
    t = t if isinstance(t, dict) else {}
    sent_back = t.setdefault("reply_sent_back", [])
    owed = t.get("must_say") or {}
    if owed.get("spare") and not RR.says_number(message, int(owed["spare"])) and "budget" not in sent_back:
        sent_back.append("budget")
        return {"refused": "say the budget in words, with the builds past the first round: \"" + owed["words"]
                           + "\" (and what they are for). Nothing else needs to change."}
    found = RR.promises(message)
    if not found:
        return None
    now = building_now(str(getattr(session, "session_id", "") or ""))
    if now is not None and (now["left"] > 0 or not RR.need_a_build(found)):
        return None         # a round of yours is building: it wakes you, and the builds the promise needs are there
    if sent_back.count("promise") >= PROMISE_SEND_BACKS:
        logger.info("lead promises: the reply still promises a later action with no room after %d send-backs; it goes "
                    "as Opus wrote it: %s", PROMISE_SEND_BACKS, found)
        t.setdefault("unchecked_promises", []).append({"message": message, "promises": found})
        return None
    sent_back.append("promise")
    if now is None:
        why = ("nothing of this part is building, so nothing wakes you later: you act only when the user writes or a "
               "round you started ends")
    else:
        why = f"no builds are left in what the user approved for “{now['name']}”"
    return {"refused": f"you promise a later action you can't carry out ({'; '.join(found)}): {why}. Take the promise "
                       "out. Say plainly what stays as it is (where, how many), and what it would take, as a choice "
                       "for the user (\"one more build per level would fix them; say if you want it\")."}


__all__ = ["PROMISE_SEND_BACKS", "building_now", "must_say", "reply_check"]
