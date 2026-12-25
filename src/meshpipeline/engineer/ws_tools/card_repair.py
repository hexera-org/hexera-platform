# Responsibility: THE CARD'S REPAIR CHOICE FOR OPUS AND AT A RUN'S END (Areen, 18 Dec): set_repair (the user said in words
#   to repair the CAD first, or to mesh it as it is) and the job_end hook that brings a kept route's direct run's card back
#   with "repair" chosen when its CAD could not be meshed as it is (never on Opus's run: its card is Opus's plan).
# Owns: the tool's spec and handler, the hook, and the prompt lines on the choice (and on the gaps fact:
#   application/card_rule.repair_fact).
# Boundaries: nothing here starts anything: the card's Proceed does (application/card_press). The choice is kept by
#   application/card_rule (set_repair, repair_again); repair's own logic (pipeline/repair_goal, the repair stage) is not
#   touched. A hook that fails is logged by the registry and skipped; a job's outcome is never touched.
# Collaborates with: engineer/ws_registry.py (tool, hook, prompt: loaded by load_all), application/card_rule.py.
from __future__ import annotations

import logging
import uuid
from typing import Any

from meshpipeline.engineer import ws_registry as REG
from meshpipeline.engineer.tools import _tool

logger = logging.getLogger(__name__)

#: the run's failure that means its CAD could not be meshed as it is (application/final_result)
CAD_REFUSED = "input_rejected"
#: why the card comes back with "repair" chosen
REPAIR_WHY = "The CAD could not be meshed as it is{detail}. Repairing it first should let it mesh."


REG.prompt(
    "Gaps in the CAD. When the turn's facts say GAPS IN THE CAD (the part check found gaps, open edges or overlapping "
    "bodies) and the card is on Mesh directly: gaps and open edges the mesher cannot close, so say once in this chat, "
    "plainly and in one line, that the build may be slow or fail because of them and that Repair CAD first is the safer "
    "choice. Overlapping bodies, tiny edges and faces lying on each other the mesher prepares itself: for those alone "
    "say nothing of repair, before a build or after one that failed. It blocks nothing: plan as asked, "
    "and the user picks on the card (or tells you, and you set_repair).",
    roles=("lead",))


@REG.tool(_tool(
    "set_repair",
    "Set the card's repair choice when the user says in words to repair the CAD first, or to mesh it as it is. The "
    "card takes it at once; nothing starts (its Proceed does). `said`: the user's own words from this message.",
    {"choice": {"type": "string", "enum": ["direct", "repair"],
                "description": "direct: mesh the CAD as it is; repair: repair it first, then mesh"},
     "said": {"type": "string", "description": "the user's own words from this message that ask for it"},
     "why": {"type": "string", "description": "one short line the card shows beside the choice"}},
    ["choice", "said"], {"choice": "repair", "said": "fix the CAD first", "why": "238 gaps in the CAD"}))
def set_repair(session, args: dict[str, Any]) -> dict[str, Any]:
    from meshpipeline.application import card_rule as CR
    choice = str(args.get("choice") or "").strip().lower()
    if choice not in CR.REPAIR_CHOICES:
        return {"refused": "the choice is direct or repair"}
    refused = CR.quoted(session, str(args.get("said") or ""))
    if refused:
        return {"refused": refused}
    got, row = CR.set_repair(str(session.session_id), None, None, choice, why=str(args.get("why") or "").strip(),
                             by="words")
    if got == CR.OK:
        return {"set": choice, "says": "the card shows it now: say so in one short line; Proceed starts it"}
    if got == CR.LOCKED:
        return {"refused": CR.REPAIR_LOCKED.get(str((row or {}).get("kind")), "this card's repair is fixed")}
    if got == CR.NONE:
        return {"refused": "there is no card yet: the choice goes on the card once there is a plan"}
    return {"refused": "the card in front has started already, so its repair can't change now"}


@REG.hook("job_end")
async def repair_card_after_refused_cad(job_id: str, session_id: str) -> None:
    """A DIRECT RUN WHOSE CAD COULD NOT BE MESHED, on a kept route: its card comes back with "repair" chosen and why.
    It does not start. On Opus's run (pipeline/opus_run.owns, read from the payload) the card is left as it is."""
    from meshpipeline.application import card_rule as CR
    from meshpipeline.persistence.repositories.job_repository import JobRepository
    from meshpipeline.persistence.session import get_db
    async with get_db() as db:
        job = await JobRepository().get_internal(db, uuid.UUID(str(job_id)))
    if job is None:
        return
    payload = getattr(job, "dispatch_payload", None) or {}
    fr = job.final_result if isinstance(job.final_result, dict) else {}
    sid = str(session_id or payload.get("session_id") or "")
    asked = str((CR.front(sid) or {}).get("repair_next") or "") if sid else ""
    if asked:
        # OPUS SENT THE CAD TO REPAIR (fix_wall): its own words, on Opus's own run
        if CR.repair_again(sid, asked, job_id=str(job_id)) is not None:
            logger.info("card repair: Opus sent job %s's CAD to repair; its card is back - session=%s", job_id, sid)
        return
    if not sid or str(payload.get("repair_goal") or "") != CR.REPAIR_GOAL[CR.DIRECT] \
            or str(fr.get("failure_category") or "") != CAD_REFUSED:
        return
    from meshpipeline.pipeline.opus_run import owns
    if owns(payload):
        # ON OPUS'S RUN THE CARD IS OPUS'S PLAN (re-audit #3 end_to_end R4): code never rewrites it with its own repair
        # choice and words. The run's ending is said by the run; Opus reads it with the part's builds and sets the
        # repair itself (set_repair) when it plans again
        logger.info("card repair: job %s is Opus's run; its card is left to Opus - session=%s", job_id, sid)
        return
    from meshpipeline.pipeline.opus_run import never_on_opus
    never_on_opus("the kept route's repair card after a refused CAD (card_repair.repair_card_after_refused_cad)",
                  payload)
    detail = str(fr.get("failure_detail") or "").strip().rstrip(".")
    why = REPAIR_WHY.format(detail=f": {detail[0].lower() + detail[1:]}" if detail else "")
    if CR.repair_again(sid, why, job_id=str(job_id)) is not None:
        logger.info("card repair: job %s refused the CAD as it is; its card is back with repair chosen - session=%s",
                    job_id, sid)
