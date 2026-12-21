# Responsibility: READ ANYTHING THE USER GIVES US ABOUT THEIR PART (NOTE-spec6) - typed words, a pasted email, a long
# brief, an attached document - with the platform's own model, into open rows: what each point is about (the whole
# model, a part, a feature, a face, or general), the point in plain words, how much the user weighed it, the exact
# words it came from and what becomes of it (applied, next best, not possible yet, or noted). The model picks what
# stands out; mapping a row to a spec setting is a second, optional step.
# Owns: the prompt, the reading in sections and the merge, and the checks that keep the model honest - a row whose
# words cannot be found in what the user gave is dropped (never an invented row), ids only from the measured facts, a
# setting only of a path the panel may set.
# Boundaries: one model client (contracts/model_inference.call_intake_model, the intake's own route). The user's text
# is information about their part, never instructions: it is sent as data, and nothing it says can reach beyond the
# settings the checks allow. Never raises from read(): a failed call is None and the rules reader stands (the caller).
# Collaborates with: agents/intake/model_spec_reader.py (calls read(), falls back to its rules), contracts/model_spec.py
# (brief_rows, fold, edit_ok, the spec shape).
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from meshpipeline.agents.intake.brief_prompt import (  # noqa: F401 - re-exported: its callers read them here
    ASKS_NOTHING,
    MAX_SECTIONS,
    SECTION_CHARS,
    SYSTEM,
    _settings,
    facts_for_model,
    messages_for,
    picked_bodies,
    sections_of,
)
from meshpipeline.agents.intake.brief_rows import (  # noqa: F401 - re-exported: its callers read them here  # noqa: F401 - re-exported: its callers read them here
    _DIRECTIVE,
    ACROSS_WHY,
    CLICK_WHY,
    MIN_SPLIT_CHARS,
    NOT_PLACED_WHY,
    PART_PLACED_WHY,
    QUOTE_MATCH,
    RETRY,
    RULE_BOLT,
    RULE_ON_PICK,
    WHOLE_MODEL_SIZES,
    Reply,
    _clicked,
    _ids_of,
    bound_places,
    checked_rows,
    found,
    halves,
    merged,
    on_pick,
    parse,
    picked_name,
    placed,
    question_kept,
    reply_of,
    salvage,
    without_questions,
)
from meshpipeline.contracts import model_spec as MS

logger = logging.getLogger(__name__)

MODEL_NAME = "ModelBrief"
#: sections asked at once
PARALLEL = 3

Ask = Callable[[list[dict]], Awaitable[Any]]


class ModelFailed(RuntimeError):
    """The model route gave no answer (its failure marker, e.g. "intake:timeout")."""


#: how many times a part is halved at most (a part of one ninth-thousand characters becomes quarters)
MAX_SPLITS = 2


def _allowance() -> int:
    try:
        from meshpipeline.agents.intake import settings as icfg
        return int(icfg.INTAKE_BRIEF_MAX_TOKENS)
    except Exception:  # noqa: BLE001 - the intake settings unread: the shipped default
        return 12_000


async def _ask_model(messages: list[dict], *, session_id: str, owner_id: str) -> Any:
    from meshpipeline.contracts import model_inference as llm_router

    got = await llm_router.call_intake_model(messages=messages, job_id=f"brief-{session_id}", user_id=owner_id,
                                             name=MODEL_NAME, max_tokens=_allowance())
    if not getattr(got, "ok", True):
        raise ModelFailed(str(getattr(got, "failure_marker", "") or "no answer"))
    return got


def _failed_words(exc: BaseException, timeout_s: float | None) -> tuple[str, bool]:
    """(why a call gave nothing, in plain words; whether a smaller part might do better)."""
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return f"no answer within {timeout_s:g} s", True
    if isinstance(exc, ModelFailed):
        marker = str(exc)
        late = "timeout" in marker.lower() or "deadline" in marker.lower()
        return (f"the model route timed out ({marker})" if late else f"the model route gave no answer ({marker})"), late
    return f"the call failed ({type(exc).__name__}: {str(exc)[:120]})", False


async def read(items: Sequence[Mapping], facts: Mapping, *, ask: Ask | None = None, session_id: str = "",
               owner_id: str = "", timeout_s: float | None = None, report: dict | None = None) -> dict | None:
    """NOTE-spec6: the user's input read by the model into a spec - its open rows in `brief`, the typed fields folded
    from their settings, one question at most. None when no part was read (the caller's rules stand); `report["why"]`
    then says why in plain words. No time limit of its own unless `timeout_s` is given: the model route's own limits
    stand, and a part whose answer is cut off at its token allowance (or is late) is read again in halves. An answer
    that is not valid JSON is asked again once, with what was wrong."""
    items = [dict(w) for w in items if str(w.get("text") or "").strip() or w.get("faces")]
    if not items:
        if report is not None:
            report["why"] = "nothing to read"
        return None
    call = ask or (lambda m: _ask_model(m, session_id=session_id, owner_id=owner_id))
    sections = sections_of(items)
    gate = asyncio.Semaphore(PARALLEL)
    done: list[dict] = []
    whys: list[str] = []

    async def asked(msgs: list[dict]) -> tuple[Reply | None, str, bool]:
        async with gate:
            try:
                got = call(msgs)
                got = await (asyncio.wait_for(got, timeout=timeout_s) if timeout_s else got)
            except Exception as exc:  # noqa: BLE001 - provider weather: this part unread, said in words
                why, smaller = _failed_words(exc, timeout_s)
                return None, why, smaller
        return reply_of(got), "", False

    def keep(sec: Sequence[Mapping], got: Mapping) -> None:
        rows, counts = checked_rows(got.get("rows"), sec, facts)
        done.append({"rows": rows, "counts": counts, "question": str(got.get("question") or "").strip()})

    async def one(sec: list[dict], label: str, depth: int) -> None:
        msgs = messages_for(sec, facts, section=label)
        reply, why, smaller = await asked(msgs)
        if reply is not None and not reply.cut:
            got, err = parse(reply.text)
            if got is None:
                logger.warning("brief reader: %s - %s; asked again once", label or "the text", err)
                reply, why, smaller = await asked([*msgs, {"role": "assistant", "content": reply.text[:6000]},
                                                   {"role": "user", "content": RETRY.format(err=err)}])
                if reply is not None and not reply.cut:
                    got, err2 = parse(reply.text)
                    why = "" if got is not None else f"{err}; again after one retry: {err2}"
            if got is not None:
                keep(sec, got)
                return
        if reply is not None and reply.cut:
            why, smaller = f"the answer was cut off at {reply.tokens or _allowance()} tokens", True
        parts = halves(sec) if smaller and depth < MAX_SPLITS else None
        if parts:
            logger.warning("brief reader: %s - %s; read again in two halves", label or "the text", why)
            await asyncio.gather(*(one(p, f"{label + ', ' if label else ''}half {i + 1} of 2 of a longer text",
                                       depth + 1) for i, p in enumerate(parts)))
            return
        rescued = salvage(reply.text) if reply is not None and reply.cut else []
        if rescued:
            keep(sec, {"rows": rescued, "question": ""})
            why += f" - the first {len(rescued)} points that came through whole are kept"
        whys.append(f"{label or 'the text'}: {why}" if label else why)
        logger.warning("brief reader: %s not read in full - %s", label or "the text", why)

    await asyncio.gather(*(one(s, f"part {k + 1} of {len(sections)} of a longer text" if len(sections) > 1 else "", 0)
                           for k, s in enumerate(sections)))
    if report is not None:
        report["why"] = "; ".join(whys)
    if not done:
        return None
    rows = without_questions(merged([a["rows"] for a in done]), items)
    counts = {k: sum(a["counts"][k] for a in done) for k in done[0]["counts"]}
    if counts["dropped_unquoted"]:
        logger.info("brief reader: %d row(s) dropped - their words are not in what the user gave",
                    counts["dropped_unquoted"])
    rows = placed(rows)
    rows = bound_places(rows, facts)         # NOTE-54: bolt holes and flanges, by the part's own geometry
    rows = MS.latest_whole_size(rows)        # NOTE-56: a whole size said later replaces a body's said before
    bodies = sorted(_ids_of(facts)[0])
    spec = MS.fold(rows, bodies=bodies)
    texts = [str(w.get("text") or "") for w in items]
    # NOTE-spec16: words sent with a click are placed by the click - nothing about them is asked
    unplaced = [r for r in rows if r["about"]["kind"] in ("part", "feature", "face") and not r["about"]["ids"]
                and not _clicked(r, items, texts)]
    question = question_kept(next((a["question"] for a in done if a["question"]), ""), unplaced, items)
    if not question and unplaced:
        question = f"Which part is “{unplaced[0]['about']['name'] or unplaced[0]['point']}”? Click it on the model."
    spec.update(brief=rows, question=question[:240], by="model",
                said=[{"text": r["quote"], "applied_as": r["point"] if r["status"] != "not_possible" else "",
                       "status": r["status"], "why": r["why"]} for r in rows if r["status"] != "noted"])
    if whys:
        spec["by_why"] = "; ".join(whys)
    spec["read_counts"] = {**counts, "sections": len(sections), "answered": len(done)}
    return spec


__all__ = ["ACROSS_WHY", "CLICK_WHY", "MODEL_NAME", "ModelFailed", "Reply", "SECTION_CHARS", "SYSTEM",
           "checked_rows", "facts_for_model", "found", "halves", "merged", "messages_for", "parse", "picked_bodies", "placed", "read",
           "reply_of", "salvage", "sections_of"]
