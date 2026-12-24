# Responsibility: WHAT AN ENGINEER NEEDS ABOUT ONE MESH SELECTED IN COMPARE (UI brief item 1, V2: Compare selects a mesh
#   and a panel on the right says what it is): its elements and nodes, each measure's worst value, limit, share past the
#   limit and small histogram, its size range, its time, its mesher, the settings that differ from the other builds being
#   compared, the verdict, and its files - in one record, from real data only.
# Boundaries: a pure function of what the caller read (the build's ledger row, the other compared rows, its spreads,
#   its colour-by measures, its downloads and the job's final result). It measures nothing and guesses nothing: a value
#   that is not in what it was handed is left out of the record, never null, zero or a stand-in. No chat text is read.
# Collaborates with: api/v1/workspace/builds.py (GET /parts/{sid}/builds/{n}/details reads and serves it),
#   application/build_ledger_data.FIELDS (the settings and their words), render/plot_spreads (the spreads' records),
#   render/quality_metrics.available (each measure's range and which way is better), application/final_result (the
#   review's own notes and open points as the job stored them).
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from meshpipeline.application.build_ledger_record import engine_words

#: the most bars of one measure's histogram in the panel (the spreads keep up to 40; a panel's histogram is small)
MAX_BARS = 24


def _num(v: Any) -> float | int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v if math.isfinite(v) else None


def _put(out: dict, key: str, v: Any) -> None:
    """Put `v` under `key` unless it is absent (None, "", an empty list or dict)."""
    if v is None or v == "" or v == [] or v == {}:
        return
    out[key] = v


def _bars(bins: Sequence[Mapping], most: int = MAX_BARS) -> list[dict]:
    """The spread's bars, merged pairwise until there are at most `most` (counts add; nothing is re-measured)."""
    bars = [{"from": float(b["from"]), "to": float(b["to"]), "count": int(b.get("count") or 0),
             "past": int(b.get("past") or 0)} for b in bins
            if isinstance(b, Mapping) and _num(b.get("from")) is not None and _num(b.get("to")) is not None]
    while len(bars) > most:
        merged = []
        for i in range(0, len(bars), 2):
            pair = bars[i:i + 2]
            merged.append({"from": pair[0]["from"], "to": pair[-1]["to"], "count": sum(b["count"] for b in pair),
                           "past": sum(b["past"] for b in pair)})
        bars = merged
    return bars


def _worst(metric: Mapping | None) -> float | int | None:
    """The worst value over the mesh from a colour-by measure's own range: its lowest when higher is better, its highest
    when lower is better; none for a measure that is not good or bad (a size)."""
    if not metric:
        return None
    rng = metric.get("range")
    if not isinstance(rng, Mapping):
        return None
    if metric.get("better") == "high":
        return _num(rng.get("min"))
    if metric.get("better") == "low":
        return _num(rng.get("max"))
    return None


def measures_of(spreads: Mapping | None, metrics: Iterable[Mapping] | None) -> list[dict]:
    """Each measure the mesh was counted on: {key, label, unit, n, worst?, limit?, past_side?, past?, past_share?,
    bins?}. Only a measure with a limit says how many elements are past it and their share."""
    by_key = {str(m.get("key")): m for m in (metrics or []) if isinstance(m, Mapping) and m.get("key")}
    out = []
    for r in (spreads or {}).get("measures") or []:
        if not isinstance(r, Mapping) or not r.get("measure"):
            continue
        key, n = str(r["measure"]), int(r.get("n") or 0)
        if n <= 0:
            continue
        m = by_key.get(key)
        rec: dict[str, Any] = {"key": key, "label": str(r.get("label") or (m or {}).get("label") or key),
                               "unit": str(r.get("unit") or (m or {}).get("unit") or ""), "n": n}
        _put(rec, "worst", _worst(m))
        limit = _num(r.get("limit"))
        if limit is None and m:
            limit = _num(m.get("limit"))
        if limit is not None:
            past = int(r.get("past") or 0)
            rec.update({"limit": limit, "past": past, "past_share": past / n})
            _put(rec, "past_side", (m or {}).get("past"))
        _put(rec, "bins", _bars(r.get("bins") or []))
        out.append(rec)
    return out


def settings_differ(build: Mapping, others: Sequence[Mapping]) -> list[dict]:
    """The settings `build` recorded (FIELDS kind "setting", from each build's own stored facts) whose value differs
    from at least one other compared build that recorded it: [{key, label, unit, value, others: {number: value}}]. A
    setting a build does not record is unknown, never said to differ."""
    from meshpipeline.application.build_ledger_data import FIELDS, field_info
    facts = build.get("facts") or {}
    out = []
    for k, spec in FIELDS.items():
        if spec[2] != "setting" or facts.get(k) is None:
            continue
        mine = facts[k]
        theirs = {int(o["number"]): (o.get("facts") or {}).get(k) for o in others
                  if (o.get("facts") or {}).get(k) is not None}
        if not theirs or all(v == mine for v in theirs.values()):
            continue
        info = field_info(k)
        out.append({"key": k, "label": info["label"], "unit": info["unit"], "value": mine,
                    "others": {str(n): v for n, v in sorted(theirs.items())}})
    return out


def verdict_of(build: Mapping, final_result: Mapping | None) -> dict:
    """The build's status in the ledger's words, the ledger's one-line summary (written by code from the record, never
    Opus's prose), and the review's own notes and open points as the job stored them (final_result), each only when
    there is one."""
    out: dict[str, Any] = {}
    _put(out, "status", str(build.get("status") or ""))
    _put(out, "words", str(build.get("status_words") or ""))
    _put(out, "summary", str(build.get("summary") or ""))
    if isinstance(final_result, Mapping):
        from meshpipeline.application.final_result import review_concerns_of, review_notes_of
        _put(out, "notes", [s for s in review_notes_of(final_result) if s])
        _put(out, "concerns", [s for s in review_concerns_of(final_result) if s])
    return out


def details_of(build: Mapping, *, others: Sequence[Mapping] = (), spreads: Mapping | None = None,
               metrics: Iterable[Mapping] | None = None, outputs: Sequence[Mapping] | None = None,
               final_result: Mapping | None = None) -> dict:
    """The panel's record of one build. Every section is left out when the data for it is not there."""
    facts = build.get("facts") or {}
    out: dict[str, Any] = {"build": int(build["number"])}
    _put(out, "status", str(build.get("status") or ""))

    el: dict[str, Any] = {}
    _put(el, "kind", facts.get("element_kind"))
    _put(el, "order", facts.get("element_order"))
    _put(el, "count", _num(facts.get("cells")))
    _put(el, "nodes", _num(facts.get("nodes")))
    _put(out, "elements", el)

    _put(out, "measures", measures_of(spreads, metrics))

    size: dict[str, Any] = {}
    for k, name in (("size_min_mm", "min_mm"), ("size_median_mm", "median_mm"), ("size_max_mm", "max_mm")):
        _put(size, name, _num(facts.get(k)))
    _put(out, "size", size)

    time: dict[str, Any] = {}
    _put(time, "seconds", _num(build.get("seconds")))
    _put(time, "steps", [{"name": str(s["name"]), "seconds": _num(s.get("seconds"))}
                         for s in build.get("steps") or [] if isinstance(s, Mapping) and s.get("name")
                         and _num(s.get("seconds")) is not None])
    _put(out, "time", time)

    # (the mesher's version is not in the ledger: the build graph records it per step, ui/g2-build-graph)
    mesher: dict[str, Any] = {}
    _put(mesher, "engine", engine_words(build.get("engine")))        # (the user's words for it, as on the build's head)
    _put(mesher, "volume_mesher", facts.get("volume_mesher"))
    _put(out, "mesher", mesher)

    if others:
        _put(out, "differs", settings_differ(build, others))
    _put(out, "verdict", verdict_of(build, final_result))
    _put(out, "files", [{k: o[k] for k in ("kind", "label", "bytes", "url") if o.get(k) is not None}
                        for o in outputs or [] if isinstance(o, Mapping) and o.get("url")])
    return out


__all__ = ["MAX_BARS", "details_of", "measures_of", "settings_differ", "verdict_of"]
