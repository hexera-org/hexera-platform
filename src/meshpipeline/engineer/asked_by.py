# Responsibility: Where each thing a delivered mesh is told short of comes from, and so whether the USER asked for it: their own words and what they set on the card, and nothing else.
# Boundaries: provenance only, read by code from the record (the words, the commands' sources), and how a miss is said by it; no judging and no measuring. A source it does not know is an error, never an ask.
# Collaborates with: engineer/session.py (_not_met counts by it), engineer/ready_mesh.py (a ready mesh's misses), engineer/acceptance.py (own_target reads the source kept on a line), engineer/controls.py (a number's own source).
"""WHO ASKED (22 Dec 2026, three runs of one day: a target of Opus's own, a line it had written wrongly and a finding of its review each
ended as "1 of the N things you asked for was not met"). A kind Opus writes on a line, or a flag the review sets, is no proof of who
asked, so none is read for it:

    words      the line's number is one the user gave (a command quotes them for it, or it stands in their message), or its `quote` is theirs
    card       the line's number is one the user set on the card
    plan       the plan's own: a number Opus chose for the card, or a thing it calls asked that no words of theirs hold. Told as plainly
               as the first two when the mesh has it otherwise, never counted with them
    engineer   Opus's own working target: its own note
    review     what the review found
    product    the product's own checks

Only the first two are ever "you asked for"."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

WORDS, CARD, PLAN, ENGINEER, REVIEW, PRODUCT = "words", "card", "plan", "engineer", "review", "product"
#: what the user asked for; nothing else is ever counted as asked
ASKED = (WORDS, CARD)
#: a checklist line's kind when Opus set it as its own working target
OWN_KINDS = ("needed", "quality")
SOURCES = (*ASKED, PLAN, ENGINEER, REVIEW, PRODUCT)

_SIZES = ("size", "graded_size", "expression_size", "domain", "auto_refinement", "structured")
#: the commands that set what a checklist line measures; a measure that is not here is asked for only in the user's own words
SET_BY = {"element_size": _SIZES, "size_at": _SIZES, "size_ratio": _SIZES, "spread": _SIZES, "element_count": ("count_target",),
          "layer_count": ("layers",), "first_layer": ("layers",), "layer_stack": ("layers",), "layer_growth": ("layers",),
          "kind_share": ("elements",), "element_order": ("elements",), "growth": ("growth", "quality_limits"),
          "min_quality": ("quality_limits",), "max_non_ortho": ("quality_limits",), "max_skewness": ("quality_limits",),
          "max_aspect": ("quality_limits",), "engine": ("engine",)}
_BARS = ("target", "at_most", "at_least", "equals")
_NO_VALUE = ("id", "op", "sources", "where", "from", "within", "faces", "parts", "pairs", "note", "warnings")


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return False
    if isinstance(a, int | float) and isinstance(b, int | float):
        return abs(a - b) <= 1e-3 * max(abs(a), abs(b))
    return isinstance(a, str) and isinstance(b, str) and a.strip().casefold() == b.strip().casefold()


def _in_words(value: Any, said: list[str]) -> bool:
    from meshpipeline.engineer.numbers import numbers_in
    if isinstance(value, str):
        return bool(value.strip()) and any(value.strip().casefold() in str(s or "").casefold() for s in said)
    return any(_same(value, v) for s in said for _raw, v, _tol in numbers_in(str(s or "")))


def source_of(line: Mapping[str, Any], *, said: Iterable[str], plan: Iterable[Any]) -> str:
    """Whose a checklist line is (SOURCES), read from the record: `said`, the user's own messages; `plan`, the commands of the card and
    of the run, each number with its own source."""
    from meshpipeline.engineer.controls import FROM_CARD, quote_found
    if line.get("product_floor"):
        return PRODUCT
    if line.get("kind") in OWN_KINDS:
        return ENGINEER
    words = [str(s or "") for s in said]
    if quote_found(str(line.get("quote") or ""), words):
        return WORDS
    measure = line.get("measure") or {}
    what = str(measure.get("what") or "")
    values = [line[k] for k in _BARS if line.get(k) is not None] + [measure[k] for k in ("kind",) if measure.get(k)]
    planned = False
    for c in plan:
        if not isinstance(c, Mapping) or c.get("op") not in SET_BY.get(what, ()):
            continue
        for field, v in c.items():
            if field in _NO_VALUE or not any(_same(v, x) for x in values):
                continue
            by = str(((c.get("sources") or {}).get(field) or {}).get("from") or "")
            if by in ("user", FROM_CARD):
                return WORDS if by == "user" else CARD
            planned = True
    if planned:
        return PLAN
    return WORDS if any(_in_words(v, words) for v in values) else PLAN


def row(source: str, **fields: Any) -> dict[str, Any]:
    """One thing a mesh is told short of, with where it comes from. An unknown source is refused: nothing new is counted by accident."""
    if source not in SOURCES:
        raise ValueError(f"{source!r} is no source of what a mesh is held to: {', '.join(SOURCES)}")
    return {**fields, "source": source, "was_asked": source in ASKED}


def miss_words(r: Mapping[str, Any]) -> str:
    """ONE THING NOT MET (a `row`) AS THE USER READS IT, at the run's end and in the list of its ready meshes: what was asked, then what the
    mesh has: "holes about 2 mm (measured 2.4 mm)". Where its own words leave the number out, that is said too: "mostly quads (measured
    72, asked for at least 80)". Only what the user asked for is said to be asked; a number Opus chose for the card is planned."""
    from meshpipeline.engineer.numbers import numbers_in
    what, asked, built = (str(r.get(k) or "").strip() for k in ("what", "asked", "built"))
    planned = r.get("source") == PLAN
    told = [f"{'it came out at' if planned else 'measured'} {built}"] if built and built != "not measured" else []
    values: list[Any] = [n for _raw, n, _tol in numbers_in(asked)] or [asked]
    if told and asked and (planned or r.get("source") in ASKED) and not all(_in_words(v, [what]) for v in values):
        told.append(f"{'planned' if planned else 'asked for'} {asked}")
    return what + (f" ({', '.join(told)})" if told else "")


__all__ = ["ASKED", "CARD", "ENGINEER", "OWN_KINDS", "PLAN", "PRODUCT", "REVIEW", "SET_BY", "SOURCES", "WORDS", "miss_words", "row", "source_of"]
