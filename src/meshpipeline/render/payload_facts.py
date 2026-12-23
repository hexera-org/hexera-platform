# Responsibility: The pure readings of a stored viewer payload that a build's end needs (text moved unchanged out of
#   render/surface_extras.py and render/grid_payload.py, which import it back): the build facts its summary gives and
#   the faces a patch draws.
# Owns: SUMMARY_KEYS, summary_facts, _drawn_count (and _num, the measured-number test they share).
# Boundaries: values in, values out; no store, no numpy. A key not measured is left out.
# Collaborates with: render/surface_extras.py, render/grid_payload.py, engineer/ws_tools/checks_compare.py (the build-end
#   hook), rust/payload-facts-rs (its Rust port).
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

#: the summary keys (build facts) this module can measure - each absent when not measured
SUMMARY_KEYS = ("size_min_mm", "size_median_mm", "size_max_mm", "first_layer_mm", "y_plus_est_max",
                "layer_cover_pct", "cad_gap_max_mm", "cells_across_min")


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def summary_facts(surface: Mapping | None) -> dict:
    """The build facts a stored viewer payload's measures give (SUMMARY_KEYS): only what was measured."""
    s = (((surface or {}).get("quality_fields") or {}).get("summary")) or {}
    return {k: s[k] for k in SUMMARY_KEYS if _num(s.get(k)) is not None}


def _drawn_count(p: Mapping) -> int:
    for k in ("face_count", "tri_count"):
        v = p.get(k)
        if isinstance(v, int) and not isinstance(v, bool):
            return v
    return 0


__all__ = ["SUMMARY_KEYS", "_drawn_count", "_num", "summary_facts"]
