# Responsibility: The pure steps of reading the user's words into the model spec (NOTE-spec1, NOTE-spec6, NOTE-53): which
# words the said-kind reader is asked about, the brief reader's answer kept for one section and its one retry, the
# sections' rows made into the spec, and the reading finished from the model's spec or from the fixed word rules.
# Boundaries: pure; no model call, no store. The calls and their order stay in agents/intake/brief_reader.read and
# model_spec_reader.read / labelled, which call these.
# Collaborates with: agents/intake/brief_rows.py (the rows kept honest), agents/intake/spec_fills.py and spec_rules.py
# (the sizes, the treatments and the rules); rust/brief-spec-rs is checked against this module.
"""THE READING OF THE WORDS, ITS PURE STEPS: text moved unchanged out of brief_reader.read and model_spec_reader.read."""
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence

from meshpipeline.agents.intake.brief_rows import (
    RETRY,
    _clicked,
    _ids_of,
    bound_places,
    checked_rows,
    merged,
    placed,
    question_kept,
    without_questions,
)
from meshpipeline.agents.intake.spec_fills import _is_document, asks_only, with_meshable_sizes, with_missed_treatments
from meshpipeline.agents.intake.spec_rules import _places, rules_read
from meshpipeline.contracts import model_spec as MS

logger = logging.getLogger(__name__)


def unlabelled(words: Sequence[Mapping]) -> list[int]:
    """labelled's: the words still to be typed (ask, question or chat) - each one typed by nobody yet; a document is
    information, never typed."""
    return [i for i, w in enumerate(words) if not _is_document(w) and not w.get("kind")]


def answer_kept(sec: Sequence[Mapping], got: Mapping, facts: Mapping) -> dict:
    """brief_reader.read's keep: one section's answer, its rows kept only where honest, what was dropped, its question."""
    rows, counts = checked_rows(got.get("rows"), sec, facts)
    return {"rows": rows, "counts": counts, "question": str(got.get("question") or "").strip()}


def asked_again(msgs: Sequence[Mapping], text: str, err: str) -> list[dict]:
    """brief_reader.read's one retry: the section asked again with the answer that could not be read and why."""
    return [*msgs, {"role": "assistant", "content": text[:6000]}, {"role": "user", "content": RETRY.format(err=err)}]


def spec_from(done: Sequence[Mapping], items: Sequence[Mapping], facts: Mapping, sections: Sequence[Sequence[Mapping]],
              whys: Sequence[str]) -> dict:
    """brief_reader.read's spec from the sections answered (`done`, at least one): the rows merged and placed, the typed
    fields folded from them, the one question, what was said, why a section was not read and the counts."""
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


def model_reading(spec: dict, words: Sequence[Mapping], facts: Mapping) -> dict:
    """model_spec_reader.read's reading from the model's spec: the treatments the words name that it missed, the sizes
    no mesh can be made at, the hole groups the spec points at."""
    spec = with_meshable_sizes(with_missed_treatments(spec, words, facts), facts)
    places = _places(facts, spec)
    if places:
        spec["places"] = places
    return spec


def rules_reading(words: Sequence[Mapping], facts: Mapping, why: str) -> dict:
    """model_spec_reader.read's last resort: the fixed word rules over the asks (documents aside), said on the card as
    the simple reading, with why the model gave none."""
    draft = with_meshable_sizes(rules_read(asks_only([w for w in words
                                                      if not str(w.get("source") or "").startswith("document")]
                                                     or words), facts), facts)
    draft["by"] = "rules"
    if why:
        draft["by_why"] = why
    return draft


__all__ = ["answer_kept", "asked_again", "model_reading", "rules_reading", "spec_from", "unlabelled"]
