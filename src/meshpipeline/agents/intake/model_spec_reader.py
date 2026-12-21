# Responsibility: READ WHAT THE USER GAVE INTO THE MODEL SPEC (NOTE-spec1, NOTE-spec2, NOTE-spec6). The model reads it
# first (agents/intake/brief_reader.py: open rows, each quoting the user's words, mapped to settings where one fits);
# the fixed word rules here are the FALLBACK when the model gives no answer: "shell everything except the bottom
# plate", "every bolt as a CBUSH", "SPC at the interface ring through an RBE2", "modal and 1g in each axis" - tied
# to the model's real bodies and holes by their measured facts, with ONE short question where a body is not found.
# Boundaries: reads words, stores nothing. Never a failed turn: no model answer leaves the rules' reading.
# Collaborates with: agents/intake/brief_reader.py (the model's reading), contracts/model_spec.py (the shape and its
# checks), application/model_spec.py (gathers the words, documents and facts, stores the reading).
"""THE MODEL SPEC FROM WORDS.

facts = {"bodies": [{"id": "Part_1", "name": "", "size_mm": [600, 600, 12], "box_mm": [[x0, y0, z0], [x1, y1, z1]],
                     "thin_axis": "z", "thickness_mm": 12, "holes": [{"id": "Feature_3", "name": "12 holes, 6.6 mm
                     across", "count": 12, "diameter_mm": 6.6, "ring": True, "ring_diameter_mm": 300}]}],
         "neighbours": [["Part_1", "Part_2"], ...], "up": "z"}

words = [{"text": "...", "faces": [{"id": "Part_2_Face_7", "label": "Face 7"}]}, ...]   (the user's, in order)
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping, Sequence

from meshpipeline.agents.intake.spec_fills import (  # noqa: F401 - re-exported: its callers read them here
    BEYOND,
    MISSED_POINT,
    RULE_MISSED,
    RULE_MISSED_OPTION,
    RULE_NOT_MESHABLE,
    TETS_PER_CUBE,
    _is_document,
    asks_only,
    not_meshable,
    with_meshable_sizes,
    with_missed_treatments,
)
from meshpipeline.agents.intake.spec_rules import (  # noqa: F401 - re-exported: its callers read them here
    _HEX,
    _SOLID,
    KEPT_THICK_WORDS,
    PICKED_REGION_WHY,
    Bodies,
    _places,
    asks_of,
    rules_read,
    up_axis,
)

logger = logging.getLogger(__name__)

#: no time limit of the reader's own (None): the model route's own limits stand, and a part whose answer is late or
#: cut off is read again in halves (brief_reader.read)
MODEL_TIMEOUT_S: float | None = None


_REST = re.compile(r"\b(the rest|all (?:the )?others?|everything else|the other (?:plates|parts|bodies))\b", re.I)


async def labelled(words: Sequence[Mapping], *, session_id: str = "", owner_id: str = "",
                   use_model: bool = True) -> list[dict]:
    """NOTE-53: the words, each typed one with `kind` (contracts/said_kind: ask, question or chat - the model's reading,
    the code's when it gives none). A document is information: always an ask. Never raises."""
    from meshpipeline.contracts import said_kind as SK
    out = [dict(w) for w in words]
    typed = [i for i, w in enumerate(out) if not _is_document(w) and not w.get("kind")]
    if typed:
        try:
            kinds = await SK.read([out[i] for i in typed], session_id=session_id, user_id=owner_id,
                                  use_model=use_model)
        except Exception:  # noqa: BLE001 - the code reads them
            kinds = [SK.by_code(out[i].get("text")) for i in typed]
        for i, k in zip(typed, kinds, strict=True):
            out[i]["kind"] = k
    return out


# #
# the reading: the model first, the rules when it gives none
# #

async def read(words: Sequence[Mapping], facts: Mapping, *, session_id: str = "", owner_id: str = "",
               use_model: bool = True, timeout_s: float | None = MODEL_TIMEOUT_S, ask_fn=None) -> dict:
    """NOTE-spec1, NOTE-spec6: the spec from what the user gave (their words in order with the faces each picked, and
    the documents they attached) and the model's facts - the model reads it first, into open rows (brief_reader); the
    fixed rules read it only when the model gives no answer. Never raises."""
    why = ""
    words = await labelled(words, session_id=session_id, owner_id=owner_id, use_model=use_model and ask_fn is None)
    if use_model and any(str(w.get("text") or "").strip() for w in words):
        from meshpipeline.agents.intake import brief_reader as BR
        report: dict = {}
        try:
            spec = await BR.read(words, facts, ask=ask_fn, session_id=session_id, owner_id=owner_id,
                                 timeout_s=timeout_s, report=report)
        except Exception as exc:  # noqa: BLE001 - never a failed turn over this: the rules read it instead
            report["why"] = f"the reader failed ({type(exc).__name__}: {str(exc)[:120]})"
            spec = None
        if spec is not None:
            spec = with_meshable_sizes(with_missed_treatments(spec, words, facts), facts)
            places = _places(facts, spec)
            if places:
                spec["places"] = places
            return spec
        why = str(report.get("why") or "the model gave no reading")
        logger.warning("model spec: the model gave no reading (%s) - the simple word rules read the words", why)
    # the last resort: fixed word rules, said on the card as the simple reading - of the asks only (NOTE-53)
    draft = with_meshable_sizes(rules_read(asks_only([w for w in words
                                                      if not str(w.get("source") or "").startswith("document")]
                                                     or words), facts), facts)
    draft["by"] = "rules"
    if why:
        draft["by_why"] = why
    return draft


def read_sync(words: Sequence[Mapping], facts: Mapping, **kw) -> dict:
    """read() from a thread with no event loop."""
    try:
        return asyncio.run(read(words, facts, **kw))
    except Exception as exc:  # noqa: BLE001 - never a failed turn over this
        logger.warning("model spec: not read (%s)", type(exc).__name__)
        return rules_read(words, facts)


__all__ = ["KEPT_THICK_WORDS", "MODEL_TIMEOUT_S", "Bodies", "asks_of", "read", "read_sync", "rules_read", "up_axis"]
