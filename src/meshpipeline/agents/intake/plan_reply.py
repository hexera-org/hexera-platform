# Responsibility: The plan step's answer to a requirement, written like a person (NOTE-19): the intake's model writes
#       one or two short sentences from the FACTS the checklist really produced for the message, a guard in code checks
#       them against those facts, and the plain sentence (agents/intake/plan_talk.reply_for) stands in when it fails.
# Owns: the call to the model, the fallback, and when a reply, an answer or a count line is owed and kept.
# Boundaries: the model is the intake's own (contracts/model_inference.call_intake_model: its client, model and
#       settings); nothing here changes the plan or the notes. The reply's source is logged, never shown.
# Collaborates with: agents/intake/plan_reply_facts.py (the facts and the prompts), agents/intake/plan_reply_check.py
#       (the guard).
"""MODEL-WRITTEN REPLIES UNDER A GUARD (NOTE-19).

A requirement typed at the plan step is answered the way a friendly colleague answers the person in chat, in the
first person: "Sure, I've set 0.5 mm elements on Face 23." The words are the model's; what they may say is not:

- the model is given the user's message (its words, that a picture or file came with it, the faces picked) and the
  FACTS: what will be applied (size, finer/coarser, limit), where (face labels, feature names), whether the place was
  the user's click or the system's guess, what was not used (a number only in a picture) and what could not be
  placed; and the plain sentence that says exactly that (plan_talk.reply_for);
- the GUARD (`check`) refuses a reply that holds a number the facts do not, that names no place when something was
  applied (a face id, the picked faces by their count or as "those faces", a feature's noun or size, "the whole
  mesh" all count), that gives a guessed place as certain, that claims something was applied when nothing was (a
  condition - "the result will say if it was applied" - is no claim), that does not say none was found and ask for
  a click when the part has none of the kind asked for (NOTE-23), that cites a rule id, that runs past `MAX_CHARS`, or that exclaims; which check refused it is logged;
- refused, failed, or slower than `TIMEOUT_S`: the plain sentence is said instead.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from meshpipeline.agents.intake import plan_talk as PT
from meshpipeline.agents.intake.plan_reply_check import MAX_ANSWER_CHARS, check, check_answer
from meshpipeline.agents.intake.plan_reply_facts import (
    MAX_LISTED,
    PLAN_ANSWER_PROMPT_BLOCKS,
    PLAN_REPLY_PROMPT_BLOCKS,
    answer_messages,
    answer_plain,
    asked_not_set,
    compose_answer_system,
    compose_system,
    facts,
    last_reply_of,
    messages_for,
    question_facts,
)
from meshpipeline.agents.intake.reply_rules import (
    MAX_CHARS,
    SOURCE_FALLBACK,
    SOURCE_FIXED,
    SOURCE_MODEL,
    TIMEOUT_S,
)
from meshpipeline.contracts import user_notes as UN

logger = logging.getLogger(__name__)

RULE = "NOTE-19"

# #
# the reply
# #

async def _ask(messages: list[dict], *, job_id: str, user_id: str) -> str:
    from meshpipeline.contracts import model_inference as llm_router
    got = await llm_router.call_intake_model(messages=messages, job_id=job_id, user_id=user_id, name="PlanReply")
    if not getattr(got, "ok", True):
        raise RuntimeError(str(getattr(got, "failure_marker", "") or "no answer"))
    return str(getattr(got, "assistant_text", "") or "").strip()


async def write(note: Mapping, view: Mapping | None, *, note_id: str = "", last_reply: str = "",
                session_id: str = "", user_id: str = "", timeout_s: float = TIMEOUT_S) -> tuple[str, str]:
    """(the reply, its source). The model writes it from the facts; the guard checks it; refused, failed or slow,
    the plain sentence is said. Never raises."""
    got = await written(note, view, note_id=note_id, last_reply=last_reply, session_id=session_id, user_id=user_id,
                        timeout_s=timeout_s)
    return got["text"], got["source"]


async def written(note: Mapping, view: Mapping | None, *, note_id: str = "", last_reply: str = "",
                  session_id: str = "", user_id: str = "", timeout_s: float = TIMEOUT_S) -> dict[str, str]:
    """`write`, with what happened on the way: {"text": what is said, "source", "raw": the model's reply as given,
    "why": the guard's refusal or the failure ("" when said as written)}. Never raises."""
    plain = PT.reply_for(note, view, note_id=note_id)
    if PT.fixed_reply(note, view):
        return {"text": plain, "source": SOURCE_FIXED, "raw": "", "why": ""}
    f = facts(note, view, note_id=note_id)
    try:
        said = await asyncio.wait_for(
            _ask(messages_for(note, view, note_id=note_id, last_reply=last_reply),
                 job_id=f"plan-reply-{session_id}", user_id=user_id), timeout=timeout_s)
    except Exception as exc:  # noqa: BLE001 - a slow or failed model: the plain sentence (NOTE-19)
        logger.info("plan reply: the plain sentence (%s, %s) - session=%s", RULE, type(exc).__name__, session_id)
        return {"text": plain, "source": SOURCE_FALLBACK, "raw": "", "why": f"no answer ({type(exc).__name__})"}
    said = " ".join(said.strip().strip('"“”').split())
    why = check(said, f, last_reply=last_reply)
    if why:
        logger.info("plan reply: the model's reply refused by the check '%s' (%s) - session=%s", why, RULE,
                    session_id)
        return {"text": plain, "source": SOURCE_FALLBACK, "raw": said, "why": why}
    logger.info("plan reply: written by the model (%s) - session=%s", RULE, session_id)
    return {"text": said, "source": SOURCE_MODEL, "raw": said, "why": ""}


#: one answer at a time per conversation (the send and the card's poll can both find a reply owed)
_LOCKS: dict[str, asyncio.Lock] = {}


# #
# CHAT-llm1: the plan step's replies through the one conversational reply writer
# #

def _route_words(messages: Sequence[Any]) -> str:
    try:
        from meshpipeline.agents.intake import flow
        return {"fea": "FEA (structural)", "cfd": "CFD (flow)"}.get(flow.route_of(list(messages or ())), "")
    except Exception:  # noqa: BLE001 - the reply goes without the route
        return ""


def _lookup_for(session: Any, card: Mapping | None) -> Callable:
    """CHAT-llm13: look_up_mesh at the plan step - the plan for the next run at the place asked (the card's rows for
    the user's requirements there, the bodies by the names the user sees); after a run, the delivered mesh there."""
    sid = str(getattr(session, "id", "") or "")

    async def lookup(args: Mapping) -> dict:
        from meshpipeline.agents.intake import reply_writer as RW
        from meshpipeline.application import mesh_lookup
        planned = await mesh_lookup.plan_step_look(sid, args, rows=RW.rows_of_card(card or {}),
                                                   names=await asyncio.to_thread(RW.part_names, sid), session=session)
        job = str(getattr(session, "job_id", "") or "")
        if sid:
            # (the part's newest mesh, a family's or study's build too: application/build_mesh, 19 Dec)
            from meshpipeline.application import build_mesh as BM
            job = await BM.adelivered_ref(sid, job)
        if not job:
            return planned
        return {"planned_for_the_next_run": planned,
                "in_the_mesh_delivered_last": mesh_lookup.look(await mesh_lookup.delivered_index(job), args)}
    return lookup


async def say(session: Any, *, words: str, did: Sequence[Mapping], plain: str, owner_id: str, where: str,
              faces: Sequence[Any] = (), pictures: int = 0, plan: Mapping | None = None,
              facts: Mapping | None = None, stage: str = "plan, before the mesh is made",
              next_step: str = "", ask_fn=None, view: Mapping | None = None,
              card: Mapping | None = None) -> dict[str, str]:
    """CHAT-llm1: the reply to the plan step's latest message, written by the reply writer from the conversation, the
    part's facts, the plan's numbers and `did` (what the system did with the message), with `plain` as the fallback.
    Never raises: {"text", "source", "why"}."""
    from meshpipeline.agents.intake import reply_writer as RW
    sid = str(getattr(session, "id", "") or "")
    messages = list(getattr(session, "messages", None) or [])
    try:
        # CHAT-llm12: the card as it stands with this message (each part's treatment, what was set): waited for while
        # it still reads the newest words - said before it, the solid was named as the case's first body
        if card is None:
            card = await RW.card_now(session) if sid else {"status": "none"}
        from meshpipeline.application import mesh_lookup
        # CHAT-N5: THE PLAN AS THE NEXT RUN WILL MESH IT - with the user's notes as they stand: a question waits for it
        # while it is worked out; a requirement's reply never waits (its cost comes after it, NOTE-26)
        next_plan = await mesh_lookup.next_run_plan(sid, session=session,
                                                    wait_s=0.0 if where == "plan_requirement" else None) if sid else {}
        part = await asyncio.to_thread(RW.part_facts, sid) if sid else {}
        if sid:
            # CHAT-N11: the plan card as it is on screen and the part check's true state, from their own sources - the
            # engine said is the card's, and why from the ranking's reasons, never another mesher
            shown = await asyncio.to_thread(RW.plan_card_said, session)
            facts = {**dict(facts or {}), "the_plan_card_on_screen": shown,
                     **({"the_part_check": st} if (st := await asyncio.to_thread(
                         RW.check_state, sid, messages, planned=bool(getattr(session, "request_txt", None))))
                        else {})}
            part = RW.with_card_engine(part, shown)
        if next_plan.get("pending") and part.get("thinnest_wall"):
            part = {**part, "thinnest_wall": mesh_lookup.wall_while_pending(part["thinnest_wall"])}
        if card.get("status") == RW.CARD_STALE:
            part = {**part, "each_part_pending": RW.CARD_READING}
        if faces and sid:
            # CHAT-llm13: the picked place's numbers - what is planned there, and what the last delivered mesh is there
            here = await mesh_lookup.at_plan_step(sid, faces, RW.rows_of_card(card),
                                                  job_id=str(getattr(session, "job_id", "") or ""), plan=next_plan)
            if here:
                facts = {**dict(facts or {}), "at_the_faces_they_picked": here}
        if plan is None and sid:
            from meshpipeline.application import fea_check
            plan = await asyncio.to_thread(fea_check.planned_sizes, sid)
        # CHAT-llm11: the plan as it stands now (with the requirements so far: what the card is drawn from), never
        # the check's first plan once a requirement moved it; CHAT-llm12: said as the plan only when it is the cost of
        # the notes as they stand, and the did-list made to agree with it before the model speaks
        planned = RW.plan_now(view, plan, set_now=any(i.get("status") in RW.SETS for i in did),
                              cost=await asyncio.to_thread(cost_state, session, view))
        # CHAT-llm13: the plan as the card names it when the user's model makes bricks (or shells and solids) - its
        # engine and elements, never the tetrahedral costing said as the plan; CHAT-F5: made BEFORE the did-list is
        # held to the plan, so a "hex mesh" the notes' reading matched to no setting is not said as not possible
        planned = RW.with_model_engine(planned, await asyncio.to_thread(RW.model_plan, session, view))
        if next_plan.get("pending") and where != "plan_requirement":
            # CHAT-N8: a question while the plan with their notes is still worked out (waited for above, bounded):
            # no size of a plan made without their notes is in the facts - the model says the sizes are being
            # worked out with what they typed, and gives no figure it cannot stand behind
            planned = {**{k: planned[k] for k in ("engine", "element") if isinstance(planned, Mapping)
                          and planned.get(k)}, "sizes_with_their_notes": mesh_lookup.PLAN_PENDING}
        did = RW.agree_with_plan(did, planned)
        b = RW.brief(words=words, stage=stage, did=did, faces=faces, pictures=pictures, route=_route_words(messages),
                     part=part, plan=planned, facts=facts, next_step=next_step or RW.PLAN_NEXT, plain=plain,
                     open_question=await asyncio.to_thread(RW.reader_question, sid) if sid else "")
        return await RW.write(b, conversation=messages, fallback=plain, where=where, session_id=sid,
                              user_id=owner_id, ask_fn=ask_fn, lookup=_lookup_for(session, card) if sid else None)
    except Exception as exc:  # noqa: BLE001 - the plain sentence stands
        logger.warning("plan reply: the reply writer failed (%s: %s) - session=%s", type(exc).__name__,
                       str(exc)[:200], sid)
        return {"text": plain, "source": SOURCE_FALLBACK, "why": f"writer failed ({type(exc).__name__})"}


async def requirement_said(session: Any, note: Mapping, view: Mapping | None, *, note_id: str,
                           owner_id: str) -> tuple[str, str]:
    """CHAT-llm1 / CHAT-llm4: a requirement's reply - the did-list from the checklist's facts for this message, any
    item the "Your model" card holds as not found yet or not possible never said as set - written by the reply
    writer. (reply, source)."""
    from meshpipeline.agents.intake import reply_writer as RW
    plain = PT.reply_for(note, view, note_id=note_id)
    said = UN.said(note)
    fixed = PT.fixed_reply(note, view)
    if fixed:
        did = [RW.item(said, RW.KEPT, why=fixed)]
    else:
        did = RW.did_from_plan_facts(facts(note, view, note_id=note_id))
        turn = await asyncio.to_thread(RW.turn_did, note, str(getattr(session, "id", "") or ""))
        if turn:
            # CHAT-llm4: the card's own account of this message (engines/promises.turn_outcome) is what was set; the
            # checklist's facts add only what sets nothing (kept for the run, not by meshing, small talk)
            did = turn + [i for i in did if i.get("status") in (RW.KEPT, RW.NOT_POSSIBLE, RW.NOTHING)]
        # CHAT-llm12: ONE STORY - what this message set is the "Your model" card's rows as they stand with it (waited
        # for while the card still reads it), never another reading's ("Set: 0.001 mm" beside "not possible yet")
        card = await RW.card_now(session)
        by_card = RW.did_by_card(did, card, said)
        if by_card != did:
            did = by_card
            plain = RW.plain_of(did) or plain
        if turn and any(i.get("status") not in RW.SETS for i in did):
            # the plain sentence says each ask as the did-list holds it (never "I've set" beside one not set)
            plain = RW.plain_of(did) or plain
        if any(i.get("status") not in RW.SETS for i in did) and not any(i.get("status") in RW.SETS for i in did) \
                and "I've set" in plain:
            # the card holds it as not placed: the plain sentence may not say it was set either
            plain = ("That isn't placed on the part yet, so nothing is set for it. Click the faces on the model and "
                     "send it again.")
    count_line, count_key = await asyncio.to_thread(_count_now, session, view, note, note_id)
    if count_line and not any(i.get("status") in RW.SETS for i in did):
        # CHAT-llm12: nothing of this message is set by the card's account: no count is said as its doing
        count_line = ""
    if count_line and await asyncio.to_thread(costing_not_the_plan, session, view):
        # CHAT-N1: the costing is tetrahedral and the user's model makes hexahedra (or shells): never its count
        count_line = ""
    if count_line:
        # CHAT-llm1: the count this message moved, when it has already landed, is said in the one reply - never as a
        # second message after it
        plain = f"{plain} {count_line}"
    got = await say(session, words=said, did=did, plain=plain, owner_id=owner_id, where="plan_requirement", view=view,
                    card=card if not fixed else None,
                    faces=list(note.get("faces") or ()), pictures=len(PT.pictures_of(note)),
                    facts={**({"element_count_now": count_line} if count_line else {}), "already_set_before":[{"what": PT.row_what(r), "where": PT.row_place(r)[0]}
                                                  for r in (RW.their_asks(view) or {}).get("rows") or ()
                                                  if isinstance(r, Mapping)
                                                  and str(r.get("note") or "") != note_id][:MAX_LISTED]})
    if count_key:
        from meshpipeline.application import part_matches as PM
        await asyncio.to_thread(PM.count_said, str(getattr(session, "id", "") or ""), count_key)
    return got["text"], got["source"]


#: CHAT-llm12: the plan cost on the view, matched against the notes as they stand
COST_CURRENT, COST_PENDING, COST_NONE = "current", "being worked out", "could not be worked out"


def cost_state(session: Any, view: Mapping | None) -> str:
    """CHAT-llm12: whether the plan cost on `view` is the cost of the notes AS THEY STAND (this message included):
    COST_CURRENT when the reading under the notes' current key was costed and the view holds that cost;
    COST_NONE when that reading is done and no cost could be worked out for it; else COST_PENDING (still being read
    or costed - the cost on the view is then an older reading's and is never said as the plan with this message:
    0.001 mm was said set while the card still held the 1 mm plan). Never raises."""
    try:
        from meshpipeline.application import part_matches as PM
        from meshpipeline.application.geometry_check import read_check
        sid = str(getattr(session, "id", "") or "")
        notes = PM.notes_of(getattr(session, "user_notes", None), getattr(session, "request_txt", None))
        if not sid or not notes.strip():
            return COST_CURRENT                     # no words to read: the stage's own plan is the plan
        seen = PM.parts_seen(read_check(sid)) or PM.NOTES_ONLY
        stored = PM._read(sid, PM.MATCHES)
        if not stored or stored.get("status") != "done" or stored.get("key") != PM.key_of(notes, seen["table"]):
            return COST_PENDING
        if not stored.get("cost"):
            # CHAT-N8: a reading made while the part was still sized is costed again when the sizing lands
            return COST_PENDING if stored.get("cost_pending") or PM.waits_for_sizing(stored, sid) else COST_NONE
        cost = (view or {}).get("cost")
        if isinstance(cost, Mapping) and dict(stored["cost"]) != dict(cost):
            return COST_PENDING
        return COST_CURRENT
    except Exception as exc:  # noqa: BLE001 - unknown: said as still being worked out
        logger.info("plan reply: the plan's cost not matched to the notes (%s)", type(exc).__name__)
        return COST_PENDING


def _count_now(session: Any, view: Mapping | None, note: Mapping, note_id: str) -> tuple[str, str]:
    """The count line for this requirement when its cost has already landed (the same line count_owed would keep as
    its own message) and its key, else ("", ""). Never raises."""
    try:
        from meshpipeline.application import part_matches as PM
        got = PM.count_owed(session)
        if not got or not view or view.get("cost") != got.get("cost"):
            return "", ""
        rows = PT.mine(note, view, note_id=note_id)[0]
        cost = PT.cost_mine(view, rows)
        if not cost:
            return "", ""
        typed = next((str((r.get("count") or {}).get("typed") or "") for r in rows if r.get("count")), "")
        return PT.cost_line(cost, asked_typed=typed), str(got.get("key") or "")
    except Exception as exc:  # noqa: BLE001 - the count comes with the card's poll, as before
        logger.info("plan reply: no count for the reply (%s)", type(exc).__name__)
        return "", ""


def _own_turns(messages: Sequence[Any]) -> int:
    from meshpipeline.contracts.user_notes import system_written
    return sum(1 for m in messages or () if isinstance(m, Mapping) and m.get("role") == "user"
               and not m.get("_synthetic") and not system_written(m.get("content")))


def owed_note(session: Any) -> dict | None:
    """The requirement a reply is still owed to: the conversation ends on the user's message, the plan still stands,
    and that message was kept as the user's chat note (agents/intake/message._keep_requirement). None otherwise."""
    from meshpipeline.agents.intake import approval as ap
    from meshpipeline.contracts.user_notes import SOURCE_CHAT
    if getattr(session, "job_id", None) is not None:
        return None
    if not ap.is_live((getattr(session, "intake_gate", None) or {}).get("approval")):
        return None
    messages = list(getattr(session, "messages", None) or [])
    if not messages or not isinstance(messages[-1], Mapping) or messages[-1].get("role") != "user":
        return None
    turn = _own_turns(messages)
    return next((dict(n) for n in reversed(list(getattr(session, "user_notes", None) or []))
                 if isinstance(n, Mapping) and n.get("source") == SOURCE_CHAT and n.get("turn") == turn), None)


async def answer_owed(session: Any, view: Mapping | None, *, owner_id: str, session_repo, db_factory,
                      organization_id: str = "", write_fn=None) -> str:
    """The reply owed to the conversation's last requirement, written now from `view` and kept in the conversation
    (once: the conversation is read again before it is kept). "" when none is owed. Never raises."""
    from meshpipeline.application import part_matches as PM
    sid = str(getattr(session, "id", "") or "")
    note = owed_note(session)
    if note is None or not sid:
        return ""
    lock = _LOCKS.setdefault(sid, asyncio.Lock())
    async with lock:
        try:
            nid = PM.note_id(getattr(session, "user_notes", None), note)
            if asked_not_set(note, view, note_id=nid):
                # NOTE-20: the checklist took nothing and the words ask a question: answered as the question it is,
                # from the numbers the product holds before the run - never "I couldn't find a mesh setting"
                from meshpipeline.application import fea_check
                plan = await asyncio.to_thread(fea_check.planned_sizes, sid)
                if write_fn is None:
                    got = await _question_said(session, str(note.get("text") or ""), view, plan,
                                               faces=list(note.get("faces") or ()),
                                               pictures=len(PT.pictures_of(note)), owner_id=owner_id)
                else:
                    got = await answered(str(note.get("text") or ""), view, plan,
                                         faces=list(note.get("faces") or ()), pictures=len(PT.pictures_of(note)),
                                         last_reply=last_reply_of(getattr(session, "messages", None) or ()),
                                         session_id=sid, user_id=owner_id)
                reply, source = got["text"], got["source"]
            elif write_fn is None:
                # CHAT-llm1: the reply writer, from the conversation, the part and what this message really set
                reply, source = await requirement_said(session, note, view, note_id=nid, owner_id=owner_id)
            else:
                reply, source = await (write_fn or write)(
                    note, view, note_id=nid, last_reply=last_reply_of(getattr(session, "messages", None) or ()),
                    session_id=sid, user_id=owner_id)
            async with db_factory() as db:
                fresh = await session_repo.get_for_owner(db, session.id, owner_id,
                                                         organization_id=organization_id)
                if fresh is None or owed_note(fresh) != note:
                    return ""          # answered meanwhile, or the conversation moved on
                waiting = PT.waiting_ask(note, view, note_id=nid)
                if waiting:
                    # NOTE-22: the one-place ask waits with the plan-step state (it survives a reload): a click sent
                    # alone next applies it to exactly the faces clicked (agents/intake/message._settle)
                    from meshpipeline.agents.intake import message as M
                    await M.keep_one_place_ask(db, fresh, waiting, session_repo=session_repo)
                    logger.info("plan reply: a one-place ask waits for a click (%s) - session=%s", PT.CLICK_RULE, sid)
                await session_repo.append_message(db, session.id, "assistant", reply)
                await db.commit()
            logger.info("plan reply: said (%s, source=%s) - session=%s", RULE, source, sid)
            return reply
        except Exception as exc:  # noqa: BLE001 - the card still shows the list; the next poll tries again
            logger.warning("plan reply: not said (%s: %s) - session=%s", type(exc).__name__, str(exc)[:200], sid)
            return ""


#: CHAT-N1 (dev, 12 Dec, chblock4 "hex mesh, 4 mm": right after Proceed the chat said "That takes it from about 60,000
#: to about 12,000 elements. That is 10-node (quadratic) tetrahedra..." - the plan was hexahedra, 1,944 delivered; and
#: in another session the same line came after a QUESTION, "how many elements through the thinnest wall?"): THE COUNT
#: LINE IS SAID ONLY RIGHT AFTER THE USER'S OWN MESSAGE THAT SET IT - the newest thing the user said is that
#: requirement, Proceed was not pressed - and never when the costing is not the plan (the user's model makes
#: hexahedra or shells: the costing is tetrahedral, its count and element are not this plan's).
RULE_COUNT_DUE = "CHAT-N1"


def costing_not_the_plan(session: Any, view: Mapping | None) -> bool:
    """CHAT-N1: whether the plan's costing (tetrahedral) is not the plan the card shows - the user's model makes
    hexahedra or shells, or its engine is still being read (reply_writer.model_plan). Never raises."""
    try:
        from meshpipeline.agents.intake import reply_writer as RW
        model = RW.model_plan(session, view)
        return bool(model.get("kinds") or model.get("reading"))
    except Exception as exc:  # noqa: BLE001 - not known: no count said
        logger.info("plan reply: the model's plan not read for the count line (%s)", type(exc).__name__)
        return True


def count_due(session: Any, note: Mapping | None, view: Mapping | None) -> bool:
    """CHAT-N1: whether the count line may be said now for `note`: the user's newest message is that requirement (not
    a question, not Proceed or anything after it), the plan has not been approved, and the costing is the plan.
    Never raises."""
    try:
        from meshpipeline.agents.intake import approval as ap
        if note is None or getattr(session, "job_id", None) is not None:
            return False
        approval = (getattr(session, "intake_gate", None) or {}).get("approval")
        if not isinstance(approval, Mapping) or approval.get("status") != ap.AWAITING:
            return False                                   # Proceed pressed (or the plan is gone): nothing to cost
        if int(note.get("turn") or -1) != _own_turns(list(getattr(session, "messages", None) or [])):
            return False                                   # the user has said something since: a question, a go
        return not costing_not_the_plan(session, view)
    except Exception as exc:  # noqa: BLE001 - not known: no count said
        logger.info("plan reply: the count line's turn not read (%s)", type(exc).__name__)
        return False


def _last_chat_note(session: Any) -> dict | None:
    from meshpipeline.contracts.user_notes import SOURCE_CHAT
    notes: list[dict] = [dict(n) for n in getattr(session, "user_notes", None) or [] if isinstance(n, Mapping)
                         and n.get("source") == SOURCE_CHAT]
    return max(notes, key=lambda n: int(n.get("turn") or 0)) if notes else None


async def count_owed(session: Any, *, owner_id: str, session_repo, db_factory, organization_id: str = "") -> str:
    """NOTE-26: THE COUNT LINE, ITS OWN MESSAGE AFTER THE REPLY. The reply to a requirement never waits for its cost
    (the C5 knuckle, 26 Nov: replies of 47, 31 and 24 s while it was planned); once the cost of the notes AS THEY
    STAND lands (application/part_matches.count_owed - a cost of notes since changed is never kept), its plain line
    ("That takes it from about 0.9 million to about 0.4 million elements.") is kept in the conversation and handed
    back, once - when the reply to the newest requirement is said, the run has not started, and the move is worth
    saying (plan_talk.cost_mine). "" otherwise. Never raises."""
    from meshpipeline.application import part_matches as PM
    sid = str(getattr(session, "id", "") or "")
    if not sid:
        return ""
    lock = _LOCKS.setdefault(sid, asyncio.Lock())
    async with lock:
        try:
            async with db_factory() as db:
                fresh = await session_repo.get_for_owner(db, session.id, owner_id, organization_id=organization_id)
            if fresh is None or getattr(fresh, "job_id", None) is not None or owed_note(fresh) is not None:
                return ""                     # the run started, or the reply to the newest requirement comes first
            got = await asyncio.to_thread(PM.count_owed, fresh)
            if not got:
                return ""
            note = _last_chat_note(fresh)
            if note is not None:
                from meshpipeline.agents.intake import reply_writer as RW
                nothing = await asyncio.to_thread(RW.card_sets_nothing, fresh, UN.said(note))
                if nothing is None:
                    return ""                 # the card still reads it: the next poll says it, or not
                if nothing:
                    # CHAT-llm12: the card holds this message as setting nothing: no count is said as its doing
                    await asyncio.to_thread(PM.count_said, sid, got["key"])
                    return ""
            view = await asyncio.to_thread(lambda: PM.view(fresh, owner_id=owner_id))
            if not await asyncio.to_thread(count_due, fresh, note, view):
                # CHAT-N1: not right after the message that set it, or not this plan's count: never said
                await asyncio.to_thread(PM.count_said, sid, got["key"])
                return ""
            nid = PM.note_id(getattr(fresh, "user_notes", None), note) if note else ""
            rows = PT.mine(note, view, note_id=nid)[0] if note and view else []
            cost = PT.cost_mine(view, rows) if view and view.get("cost") == got["cost"] else None
            if not cost:
                await asyncio.to_thread(PM.count_said, sid, got["key"])      # nothing worth saying: never asked again
                return ""
            # NOTE-xx: a typed count is answered against the number as they typed it ("not the 300k you asked for")
            typed = next((str((r.get("count") or {}).get("typed") or "") for r in rows if r.get("count")), "")
            line = PT.cost_line(cost, asked_typed=typed)
            async with db_factory() as db:
                again = await session_repo.get_for_owner(db, session.id, owner_id, organization_id=organization_id)
                if again is None or owed_note(again) is not None or getattr(again, "job_id", None) is not None:
                    return ""
                await session_repo.append_message(db, session.id, "assistant", line)
                await db.commit()
            await asyncio.to_thread(PM.count_said, sid, got["key"])
            logger.info("plan reply: the count line said (%s) - session=%s", PT.COST_RULE, sid)
            return line
        except Exception as exc:  # noqa: BLE001 - the next poll tries again
            logger.warning("plan reply: count line not said (%s: %s) - session=%s", type(exc).__name__,
                           str(exc)[:200], sid)
            return ""


# #
# NOTE-20: a question about the mesh, answered from the numbers the product holds before the run
# #

QUESTION_RULE = PT.QUESTION_RULE
async def answered(text: str, view: Mapping | None, plan: Mapping | None, *, faces: Sequence[Any] = (),
                   pictures: int = 0, last_reply: str = "", session_id: str = "", user_id: str = "",
                   timeout_s: float = TIMEOUT_S, ask_fn=None) -> dict[str, str]:
    """NOTE-20: the answer to a question about the mesh: {"text", "source", "raw", "why"}, written by the intake's
    model from `question_facts` and checked by `check_answer`; refused, failed or slow, the plain answer. Never
    raises."""
    f = question_facts(text, view, plan, faces=faces, pictures=pictures)
    plain = str(f["plain_version_that_is_exactly_right"])
    try:
        said = await asyncio.wait_for((ask_fn or _ask)(answer_messages(f, last_reply=last_reply),
                                                       job_id=f"plan-answer-{session_id}", user_id=user_id),
                                      timeout=timeout_s)
    except Exception as exc:  # noqa: BLE001 - a slow or failed model: the plain answer (NOTE-20)
        logger.info("plan answer: the plain answer (%s, %s) - session=%s", QUESTION_RULE, type(exc).__name__,
                    session_id)
        return {"text": plain, "source": SOURCE_FALLBACK, "raw": "", "why": f"no answer ({type(exc).__name__})"}
    said = " ".join(str(said or "").strip().strip('"“”').split())
    why = check_answer(said, f)
    if why:
        logger.info("plan answer: the model's answer refused by the check '%s' (%s) - session=%s", why,
                    QUESTION_RULE, session_id)
        return {"text": plain, "source": SOURCE_FALLBACK, "raw": said, "why": why}
    return {"text": said, "source": SOURCE_MODEL, "raw": said, "why": ""}


async def _question_said(session: Any, text: str, view: Mapping | None, plan: Mapping | None, *,
                         faces: Sequence[Any] = (), pictures: int = 0, owner_id: str = "",
                         chat: bool = False) -> dict[str, str]:
    """CHAT-llm1 / CHAT-llm2: a question (about this mesh, about meshing, about the plan) or small talk at the plan
    step, answered by the reply writer: nothing was set by it, and the facts are the plan's numbers, the requirements
    so far and what waits for a click. Small talk falls back to one plain line and the next step; a question to the
    plain answer from the plan's numbers."""
    from meshpipeline.agents.intake import reply_writer as RW
    f = question_facts(text, RW.their_asks(view), plan, faces=faces, pictures=pictures)
    did = [RW.item(text, RW.NOTHING, why=("small talk or off topic: nothing set, nothing kept" if chat
                                          else "a question: nothing set by it, nothing kept"))]
    facts_ = {k: f[k] for k in ("your_requirements", "waiting_for_a_click", "still_being_read", "not_known_yet")
              if f.get(k)}
    return await say(session, words=text, did=did, plain=RW.CHAT_FALLBACK if chat else answer_plain(f),
                     owner_id=owner_id, where="plan_chat" if chat else "plan_question", faces=faces,
                     pictures=pictures, plan=plan, facts={"requirements_so_far": facts_} if facts_ else None,
                     view=view)


async def answer_question(session: Any, view: Mapping | None, plan: Mapping | None, *, owner_id: str, session_repo,
                          db_factory, organization_id: str = "", text: str = "", faces: Sequence[Any] = (),
                          pictures: int = 0, ask_fn=None, chat: bool = False) -> str:
    """NOTE-20: the answer to the conversation's last message - a question about the mesh - written now and kept in
    the conversation, once (the conversation is read again first: an answer already given, or a conversation that
    moved on, keeps nothing). Never raises; "" when nothing was kept."""
    sid = str(getattr(session, "id", "") or "")
    messages = list(getattr(session, "messages", None) or [])
    if not sid or not messages or not isinstance(messages[-1], Mapping) or messages[-1].get("role") != "user":
        return ""
    asked = messages[-1]
    text = text or str(asked.get("content") or "")
    lock = _LOCKS.setdefault(sid, asyncio.Lock())
    async with lock:
        try:
            if ask_fn is None:
                # CHAT-llm1: the one reply writer (the old answerer stays for its own callers and tests)
                got = await _question_said(session, text, view, plan, faces=faces or list(asked.get("faces") or ()),
                                           pictures=pictures, owner_id=owner_id, chat=chat)
            else:
                got = await answered(text, view, plan, faces=faces or list(asked.get("faces") or ()),
                                     pictures=pictures, last_reply=last_reply_of(messages), session_id=sid,
                                     user_id=owner_id, ask_fn=ask_fn)
            async with db_factory() as db:
                fresh = await session_repo.get_for_owner(db, session.id, owner_id, organization_id=organization_id)
                last = list(getattr(fresh, "messages", None) or [])[-1:] if fresh is not None else []
                if not last or not isinstance(last[0], Mapping) or last[0].get("role") != "user":
                    return ""          # answered meanwhile, or the conversation moved on
                await session_repo.append_message(db, session.id, "assistant", got["text"])
                await db.commit()
            logger.info("plan answer: said (%s, source=%s) - session=%s", QUESTION_RULE, got["source"], sid)
            return got["text"]
        except Exception as exc:  # noqa: BLE001 - the question stays; the user can ask again
            logger.warning("plan answer: not said (%s: %s) - session=%s", type(exc).__name__, str(exc)[:200], sid)
            return ""


__all__ = ["count_owed", "MAX_ANSWER_CHARS", "MAX_CHARS", "PLAN_ANSWER_PROMPT_BLOCKS", "PLAN_REPLY_PROMPT_BLOCKS", "QUESTION_RULE",
           "RULE", "SOURCE_FALLBACK", "SOURCE_FIXED", "SOURCE_MODEL", "TIMEOUT_S", "answer_messages", "answer_plain",
           "answer_question", "answered", "asked_not_set", "check", "check_answer", "compose_answer_system",
           "compose_system", "facts", "last_reply_of", "messages_for", "question_facts", "write"]
