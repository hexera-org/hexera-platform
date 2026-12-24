# Responsibility: WHAT OPUS IS TOLD AT A RUN'S END ON ITS PART (text moved out of application/engineer_followup.py,
#   which imports it back): the kind and the words of the turn nobody typed that hands the run's leftover messages to
#   Opus, and the line the user reads when Opus could not be asked.
# Owns: RUN_ENDED_KIND, RUN_ENDED_TEXT, ENDED_HOW, ENDED_OTHER, OPUS_NOT_ASKED, ended_text.
# Boundaries: pure - values in, values out; no store, no session (engineer_followup._ask_opus asks Opus with these words
#   through engineer_chat.ask and keeps OPUS_NOT_ASKED in the chat).
# Collaborates with: application/engineer_followup.py, rust/run-ended-rs (its Rust port).
from __future__ import annotations

#: THE TURN NOBODY TYPED at a run's end, on Opus's part: its kind (chat_extras.mark_unasked) and its words. The messages
#: themselves follow in the turn (engineer.session._midrun_taken_up), with their answers and pictures.
RUN_ENDED_KIND = "run ended"
RUN_ENDED_TEXT = ("[Nobody typed this. The run has ended: {how}. The user sent the messages below while it was building, "
                  "and that run did not build them. Read them now. Where they ask for a change, plan it on {base}, set "
                  "it and state the plan: your plan is the part's card, and only its Proceed builds it - never say it "
                  "has started. Answer anything still open. One or two short sentences; repeat nothing they were told.]")
#: how the run ended, as Opus is told it (by the job's status)
ENDED_HOW = {"succeeded": "it delivered its mesh", "cancelled": "the user stopped it, so it delivered no new mesh"}
ENDED_OTHER = "it delivered no mesh"
#: when Opus could not be asked, even twice: said to the user, plainly (the messages stay in the record)
OPUS_NOT_ASKED = ("Opus isn't answering right now, so it has not read what you sent while the run was building. Your "
                  "message is kept: Opus reads it with your next message.")


def ended_text(status: str) -> str:
    """The words of the turn nobody typed that hands a run's leftover messages to Opus, for the job's status."""
    from meshpipeline.persistence.models import JobStatus
    how = ENDED_HOW.get(str(status), ENDED_OTHER)
    base = ("the mesh just delivered" if status == JobStatus.succeeded.value
            else "the last mesh delivered, or from scratch when none was")
    return RUN_ENDED_TEXT.format(how=how, base=base)


__all__ = ["ended_text"]
