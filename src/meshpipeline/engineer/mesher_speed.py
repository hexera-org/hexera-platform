# Responsibility: THE DEFAULT VOLUME MESHER'S RULE (Areen, 20 Dec: "just use whatever is fastest to get the result"):
#   HXT (gmsh's parallel Delaunay, on every vCPU) wherever the benchmark (engineer/mesher_speed.json, written by
#   devtools/mesher_speed_bench.py) measured its quality as good as Delaunay's on that class of part.
# Boundaries: pure over the seed it reads; it says no time and no count. Each build's speed sample (mesher, threads,
#   mesh seconds) is logged to the build ledger by engineer/routes/gmsh_fea and application/build_ledger_record.
# Collaborates with: engineer/routes/gmsh_fea.py (default_mesher).
from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

#: the measured seed (devtools/mesher_speed_bench.py --table ... --write)
DATA = Path(__file__).with_suffix(".json")
#: HXT KEEPS THE QUALITY on a class of part when, on every benchmarked part of that class, it made at most this many more
#: elements outside the FEA limits (engines/fea_quality.LIMITS) than Delaunay per million elements, and its 1st-percentile
#: minSICN is at most this much lower (Areen, 20 Dec: "where HXT is worse, use the faster of the meshers that keep the
#: quality").
HXT_OFF_LIMITS_PER_MILLION = 20.0
HXT_SICN_P1_DROP = 0.02
#: the part classes the benchmark covers (devtools/mesher_speed_bench.CLASSES)
CLASSES = ("one_solid", "assembly", "sewn_faces")


def seed(path: str | Path | None = None) -> dict[str, Any]:
    """The measured seed, or {} when it cannot be read."""
    try:
        got = json.loads(Path(path or DATA).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _num(v: Any) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x > 0 else None


def part_class(scene_facts: Mapping[str, Any] | None) -> str:
    """The benchmark's class of this part: a solid sewn from loose faces (an IGES of trimmed surfaces), an assembly of
    two or more bodies, or one solid."""
    f = scene_facts if isinstance(scene_facts, Mapping) else {}
    got = f.get("loaded")
    loaded: Mapping[str, Any] = got if isinstance(got, Mapping) else {}
    if loaded.get("solid_from_faces"):
        return "sewn_faces"
    vols = loaded.get("volumes")
    if (isinstance(vols, int) and vols >= 2) or len(f.get("parts") or []) >= 2:
        return "assembly"
    return "one_solid"


def hxt_keeps_quality(seed_doc: Mapping[str, Any] | None, cls: str) -> tuple[bool, str]:
    """(whether HXT keeps Delaunay's quality on this class of part, why) from the benchmark's quality rows. A class the
    benchmark has no part of is judged on every part it has. No quality measured at all: HXT is not offered."""
    rows = [r for r in ((seed_doc or {}).get("quality") or {}).values() if isinstance(r, Mapping)]
    mine = [r for r in rows if r.get("class") == cls] or rows
    if not mine:
        return False, "no measured quality of HXT against Delaunay"
    for r in mine:
        d, h = r.get("delaunay") or {}, r.get("hxt") or {}
        if not d.get("elements"):
            continue
        if not h.get("elements"):
            return False, f"HXT failed where Delaunay meshed ({r.get('part') or 'a benchmark part'})"
        per_m = lambda q: 1e6 * float(q.get("elements_off_limits") or 0) / float(q["elements"])  # noqa: E731
        if per_m(h) - per_m(d) > HXT_OFF_LIMITS_PER_MILLION:
            return False, (f"HXT left {per_m(h):.0f} elements per million outside the FEA limits against Delaunay's "
                           f"{per_m(d):.0f} ({r.get('part') or 'a benchmark part'})")
        if _num(d.get("sicn_p1")) and float(h.get("sicn_p1") or 0) < float(d["sicn_p1"]) - HXT_SICN_P1_DROP:
            return False, (f"HXT's 1st-percentile shape {float(h.get('sicn_p1') or 0):.3f} against Delaunay's "
                           f"{float(d['sicn_p1']):.3f} ({r.get('part') or 'a benchmark part'})")
    return True, f"HXT measured as good as Delaunay on {len(mine)} benchmarked part(s) of this kind"


__all__ = ["CLASSES", "DATA", "HXT_OFF_LIMITS_PER_MILLION", "HXT_SICN_P1_DROP", "hxt_keeps_quality", "part_class", "seed"]
