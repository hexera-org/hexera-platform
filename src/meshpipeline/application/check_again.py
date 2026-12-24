# Responsibility: THE PART CHECK THAT DID NOT FINISH, as the chat says it and reads the answer to it: the check-failed
#   line and its two buttons, whether the user's words ask to run the check again (asks_check_again), and whether they
#   went on without it (carried_on).
# Boundaries: pure. Text moved unchanged out of application/geometry_hold.py, which imports these names back (every
#   caller keeps its address); the hold's reads and writes stay there. rust/check-again-rs ports asks_check_again and
#   carried_on for the Rust app (agents/intake/message._settle_geometry_hold's failed check on the routes with no Opus
#   path).
from __future__ import annotations

#: WHAT THE CHAT SAYS WHEN THE PART CHECK DID NOT FINISH (after its one automatic rerun, if its worker went
#: away), with two buttons (purpose_map.choices_for): run it again, or go on without it.
CHECK_FAILED_LINE = "The part check did not finish. Check it again, or carry on without it."
CHECK_AGAIN, CARRY_ON = "Check again", "Carry on without the part check"
CHECK_FAILED_CHOICES = ((CHECK_AGAIN, CHECK_AGAIN), ("Carry on without it", CARRY_ON))


def _fold(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in str(text or "").lower()).split())


def asks_check_again(text: str) -> bool:
    """The user's words ask to run the part check again ("Check again", "try the check again", "retry"). Only on the
    routes with no Opus path (agents/intake/message._settle_geometry_hold): on Opus's part Opus reads the words and runs
    the check again with its reopen_part_check (message.reopen_part_check)."""
    said = _fold(text)
    return said in ("check again", "retry", "try again", "rerun", "re run", "run it again", "check it again") or (
        "again" in said.split() and any(w in said.split() for w in ("check", "checking", "retry", "run", "try")))


def carried_on(messages: list[dict] | None) -> bool:
    """Whether the user went on without the failed check: after the check-failed line, they answered anything
    but "check again" (the button, or their own words - a second message never meets the same line)."""
    said = list(messages or [])
    last = max((i for i, m in enumerate(said) if m.get("role") == "assistant"
                and str(m.get("content") or "").strip() == CHECK_FAILED_LINE), default=None)
    if last is None:
        return False
    return any(m.get("role") == "user" and str(m.get("content") or "").strip()
               and not asks_check_again(str(m.get("content"))) for m in said[last + 1:])


__all__ = ["asks_check_again", "carried_on"]
