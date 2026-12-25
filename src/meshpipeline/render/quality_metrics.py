# Responsibility: THE COLOUR-BY MEASURES OF ONE BUILD (UI brief item 2, quality heatmaps): which per-element measures a
#   build's stored viewer payload can colour its mesh by, in one list (key, label, unit, which way is better, its limit,
#   its range), and one measure's per-face values in the heatmap's own layout (quality_fields.patches[p][key + "_b64"],
#   one float32 per drawn face) with its spread, its counts and its hot spots.
# Owns: the payload's `quality_fields.more_fields` block - the per-face arrays of measures the mesher's own pass already
#   had in hand but the viewer's `metrics` do not carry (packed by put_more on the worker) - and keeping it out of every
#   payload the browser loads whole (strip_more).
# Boundaries: payload to payload, numpy only (it runs in the API and on the worker). It measures nothing: every number
#   is one the worker stored. A measure the build has no per-face array of is not listed; nothing is guessed.
# Collaborates with: engines/fea_view_quality.py and render/face_quality.py (put_more), render/surface_extras.py
#   (for_workspace strips the block), engines/fea_view_quality.remap (carries it onto a thinned view),
#   api/v1/workspace/surface.py (serves listing and field), render/plot_spreads.py (the measures' words, the counts).
"""ONE LIST OF EVERY MEASURE A BUILD CAN BE COLOURED BY.

* WHERE THE VALUES ARE. Three places in a stored payload's `quality_fields`, all one float32 per drawn face per patch:
  `metrics` (the viewer's own measures with their limits: the element shape and its kin), `workspace_metrics` (the
  size-type measures, render/surface_extras) and `more_fields` (this module: further figures of the same elements -
  the largest angle between faces, the corner angles, the edge ratio, the growth between neighbours ...). The first two
  ship in the viewer's payload as before; `more_fields` is kept out of it (strip_more) and served one measure at a time,
  so the payload the viewer and the Compare grid load is byte for byte what it was.
* BETTER. `low: true` in a record means lower is worse (better "high"); a measure with a limit and no `low` is worse
  above it (better "low"); a size with no limit and no stated direction has none (None) - a size is not good or bad.
* RED. `past` says which side of `limit` fails ("below" | "above"): the viewer paints that side red for every measure,
  including those where higher is worse (it turns them over with `best`/`floor`, as it does today). A measure with no
  limit has `past` None: no element is red, nothing is invented. A flow mesh's skewness has a second bar on boundary
  faces (`boundary_limit`).
* THE RANGE. The lowest and highest finite value shipped per face, widened by the record's own whole-mesh extreme
  (`min`/`max`, interior elements included). An endless figure (an inverted element's aspect ratio, ENDLESS) is the
  worst there is but never sets the range.
"""
from __future__ import annotations

import base64
import math
from collections.abc import Mapping
from typing import Any

import numpy as np

#: the block beside `metrics` that holds the measures the viewer's payload does not carry
MORE = "more_fields"
#: the size-type measures' metadata (render/surface_extras.WS_METRICS)
_WS = "workspace_metrics"
#: a figure at or past this is an endless one (fea_view_quality.ENDLESS = 1e30): worst, but never a range's end
_ENDLESS_FROM = 1.0e29
#: the direction of a size-type measure that has one (fewer layers on a wall is worse; a face further from the CAD is)
_SIZE_BETTER = {"layers": "high", "cad_gap_mm": "low"}


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a, dtype="<f4").tobytes()).decode("ascii")


def _unb64(s: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(s), dtype="<f4")


# --------------------------------------------------------------------------------------------- on the worker ----

def put_more(fields: dict, key: str, meta: Mapping, per_patch: Mapping[str, np.ndarray]) -> bool:
    """Pack one further measure into `fields[MORE]`: `per_patch` {patch name: one value per drawn face (NaN where it
    does not apply)}, only where the length is the heatmap's own count for that patch (a misaligned array would colour
    every face with its neighbour's number) and something finite was measured. `meta`: its record (label, unit, low,
    limit, min, max, ...). False when nothing was packed. Never changes `metrics`, `workspace_metrics` or `patches`."""
    rows = fields.get("patches") or {}
    packed: dict[str, str] = {}
    for name, arr in per_patch.items():
        row = rows.get(name)
        a = np.asarray(arr)
        if not isinstance(row, Mapping) or row.get("count") != len(a) or not np.isfinite(a).any():
            continue
        packed[name] = _b64(a)
    if not packed:
        return False
    more = fields.setdefault(MORE, {"metrics": {}, "patches": {}})
    more["metrics"][key] = dict(meta)
    for name, b in packed.items():
        more["patches"].setdefault(name, {"count": int(rows[name]["count"])})[f"{key}_b64"] = b
    return True


def strip_more(quality_fields: Mapping | None) -> Any:
    """`quality_fields` without the MORE block (a copy when there was one; the same object otherwise)."""
    if not isinstance(quality_fields, Mapping) or MORE not in quality_fields:
        return quality_fields
    return {k: v for k, v in quality_fields.items() if k != MORE}


def surface_without_more(surface: Mapping) -> dict:
    """A surface payload as the browser loads it whole: its `quality_fields` without the MORE block."""
    out = dict(surface or {})
    if isinstance(out.get("quality_fields"), Mapping):
        out["quality_fields"] = strip_more(out["quality_fields"])
    return out


# ------------------------------------------------------------------------------------------------- in the API ----

def _map(v: Any) -> Mapping:
    return v if isinstance(v, Mapping) else {}


def _sources(qf: Mapping) -> list[tuple[str, Mapping, Mapping]]:
    """(key, record, the patches its arrays are in), in the order the list reads: the viewer's measures, the size-type
    ones, the further ones. A key is listed once (the first place that has it)."""
    out: list[tuple[str, Mapping, Mapping]] = []
    seen: set[str] = set()
    patches = _map(qf.get("patches"))
    more = _map(qf.get(MORE))
    for metrics, rows in ((qf.get("metrics"), patches), (qf.get(_WS), patches),
                          (more.get("metrics"), _map(more.get("patches")))):
        for key, md in (metrics or {}).items() if isinstance(metrics, Mapping) else ():
            if key in seen or not isinstance(md, Mapping):
                continue
            seen.add(key)
            out.append((str(key), md, rows))
    return out


def _arrays(rows: Mapping, key: str) -> dict[str, np.ndarray]:
    """{patch: its per-face values} for `key`, only rows whose array length is the row's count (when it says one)."""
    got: dict[str, np.ndarray] = {}
    for name, row in rows.items():
        if not isinstance(row, Mapping):
            continue
        b = row.get(f"{key}_b64")
        if not isinstance(b, str) or not b:
            continue
        try:
            a = _unb64(b)
        except (ValueError, TypeError):
            continue
        n = row.get("count")
        if isinstance(n, int) and not isinstance(n, bool) and n != len(a):
            continue
        got[str(name)] = a
    return got


def _better(key: str, md: Mapping) -> str | None:
    if md.get("low") is True:
        return "high"
    if _num(md.get("limit")) is not None:
        return "low"
    if md.get("family") == "size" or key in _SIZE_BETTER:
        return _SIZE_BETTER.get(key)
    return None


def _past(better: str | None, limit: float | None) -> str | None:
    """Which side of the limit an element fails on - the side the heatmap paints red (Areen, 21 Dec: red means past
    the limit, the bad side, whichever way the measure runs): "below" when higher is better (the element shape, an
    angle's floor), "above" when lower is better (aspect ratio, the largest angle). None without a limit: then nothing
    is red, as nothing failed."""
    if limit is None or better is None:
        return None
    return "below" if better == "high" else "above"


def _range(md: Mapping, arrays: Mapping[str, np.ndarray]) -> dict | None:
    lo, hi = math.inf, -math.inf
    for a in arrays.values():
        v = np.asarray(a, dtype=np.float64)
        v = v[np.isfinite(v) & (np.abs(v) < _ENDLESS_FROM)]
        if len(v):
            lo, hi = min(lo, float(v.min())), max(hi, float(v.max()))
    for k in ("min", "max"):
        x = _num(md.get(k))
        if x is not None and abs(x) < _ENDLESS_FROM:
            lo, hi = min(lo, x), max(hi, x)
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return None
    return {"min": lo, "max": hi}


def _label(key: str, md: Mapping, noun: str) -> str:
    """The measure's words: the plot view's own for the element shape and the measures it names, else the record's."""
    from meshpipeline.render.plot_spreads import MEASURES
    if key == "scaled_jacobian" and noun == "element":
        return MEASURES["scaled_jacobian"][0]                 # "Element shape", the panel's own heading
    raw = str(md.get("label") or "").strip()
    if raw:
        return raw[0].upper() + raw[1:]
    return MEASURES[key][0] if key in MEASURES else key.replace("_", " ").capitalize()


def _entry(key: str, md: Mapping, arrays: Mapping[str, np.ndarray], qf: Mapping) -> dict:
    noun = str(qf.get("noun") or "face")
    limit = _num(md.get("limit"))
    n_over = md.get("n_over")
    family = md.get("family") or ("size" if key in _map(qf.get(_WS)) else "shape")
    counts = _map(qf.get("spreads")).get(key)
    better = _better(key, {**md, "family": family})
    return {"key": key, "label": _label(key, md, noun), "unit": str(md.get("unit") or ""),
            "better": better, "limit": limit, "past": _past(better, limit),
            "best": _num(md.get("best")), "floor": _num(md.get("floor")),
            "boundary_limit": _num(md.get("boundary_limit")),
            "range": _range(md, arrays), "family": family, "noun": noun,
            "n_over": int(n_over) if isinstance(n_over, int) and not isinstance(n_over, bool) else None,
            "from": md.get("from") if isinstance(md.get("from"), str) else None,
            "histogram": isinstance(md.get("spread"), Mapping) or isinstance(counts, Mapping)
            or isinstance(md.get("counts"), Mapping)}


def available(surface: Mapping | None) -> list[dict]:
    """Every measure the build's stored payload can colour its mesh by (an entry per measure, in the list's order),
    [] when it has no heatmap. A measure is listed only when some patch carries its per-face array."""
    qf = (surface or {}).get("quality_fields") if isinstance(surface, Mapping) else None
    if not isinstance(qf, Mapping):
        return []
    out = []
    for key, md, rows in _sources(qf):
        arrays = _arrays(rows, key)
        if arrays:
            out.append(_entry(key, md, arrays, qf))
    return out


def field(surface: Mapping | None, key: str) -> dict | None:
    """One measure for the heatmap: its list entry plus `patches` ({patch: {"<key>_b64", "count"}}, the viewer's own
    layout, NaN where it does not apply), `hotspots` (its worst places inside the volume, as the viewer's payload carries
    them), `spread` (the viewer's histogram with its worst places, when the worker made one) and `counts` (the plot
    view's bars, when counted). None when the build has no per-face array of it."""
    qf = (surface or {}).get("quality_fields") if isinstance(surface, Mapping) else None
    if not isinstance(qf, Mapping):
        return None
    for k, md, rows in _sources(qf):
        if k != key:
            continue
        arrays = _arrays(rows, key)
        if not arrays:
            return None
        spreads = _map(qf.get("spreads"))
        counts = spreads.get(key) if isinstance(spreads.get(key), Mapping) else md.get("counts")
        return {**_entry(key, md, arrays, qf),
                "patches": {name: {f"{key}_b64": rows[name][f"{key}_b64"], "count": int(len(a))}
                            for name, a in arrays.items()},
                "hotspots": [h for h in (qf.get("hotspots") or ()) if isinstance(h, Mapping) and h.get("metric") == key],
                "spread": md.get("spread") if isinstance(md.get("spread"), Mapping) else None,
                "counts": counts if isinstance(counts, Mapping) else None}
    return None


__all__ = ["MORE", "available", "field", "put_more", "strip_more", "surface_without_more"]
