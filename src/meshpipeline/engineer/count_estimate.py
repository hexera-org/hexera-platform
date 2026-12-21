# Responsibility: THE MEASURED ELEMENT ESTIMATE, OR NO NUMBER (Areen's run on shared dev, 20 Dec, job e20d1a11: Opus
#   said 200k-350k from a closed-form guess - 6 tetrahedra per size^3 and a fixed band - and the build made 844,947).
#   The count is worked out from a REAL surface mesh of the part at the planned sizes (the route's count probe:
#   engineer/routes/gmsh_fea.probe) and the part's volume: N = k (SURFACE_TETS T + VOLUME_TETS V (T / A)^1.5) - the
#   tetrahedra standing on the T real surface triangles, and those filling the part's volume V at the size those
#   triangles came out at over its A mm^2 of surface.
#   k is measured: the median real/predicted ratio of the builds logged here (every good tetrahedral build logs its
#   own, against its own surface), else 1 (the lab fit below). The range said round the number is the measured spread
#   of those ratios. No probe, no number.
# Owns: the arithmetic (raw, model, expected, aimed, factor_for, far_off), the ratio log (engineer_estimates/ratios.json
#   in the object store) and the words a count is said in.
# Boundaries: never meshes (the route's probe does) and never raises; every reader treats None as "no number".
# Collaborates with: engineer/session (the plan's count, the card, the log after each build), engineer/routes/gmsh_fea
#   (the probe child, and a count target's sizes from the same arithmetic).
from __future__ import annotations

import json
import logging
import math
import tempfile
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: THE LAB FIT (dev box lab, 21 Dec, gmsh 4.15, Delaunay, this route): LAB_BUILDS linear tetrahedral builds of
#: LAB_PARTS real parts (two ABC models, a fillet bracket, fea0254, a NEMA 17 motor, an S-duct, an elbow, a pipe
#: reduction, a chamfer block, a footed block, an L-plate) at up to six size sets each (default; diag/15, /30, /50;
#: diag/20 with a 10x finer hole; diag/20 without automatic refinement), each probed and built. A dirty 597 kB IGES
#: and two assemblies were probed too, but gmsh made no volume mesh of them, so they are not in the fit. The
#: tetrahedra per real surface triangle and per V (T / A)^1.5 that fit the real counts best (least spread of log
#: real / predicted: 0.36), and the 10th / 90th percentile of real / predicted (0.67 / 1.65) as the range said until
#: this deployment has logged LOG_MIN builds of its own. Single-term fits spread wider (V (T / A)^1.5 alone 0.42-0.57,
#: T alone 0.51-0.55), and so did the closed form this replaced (0.59); a part's own k still moves with its sizes
#: (PART_SPREAD), which is why a count target may need its one retry.
SURFACE_TETS = 1.37
VOLUME_TETS = 0.85
SEED_SPREAD = (0.67, 1.65)
LAB_BUILDS, LAB_PARTS = 61, 11
#: the logged builds that make a calibration of this deployment's own (fewer: the lab fit), and how many are kept
LOG_MIN = 5
LOG_KEPT = 400
#: the same part, its k measured by one of its own builds: the spread k moved by within one part across the lab's
#: size sets (10th / 90th percentile of k / that part's median)
PART_SPREAD = (0.8, 1.3)
#: where the ratios are logged (numbers only, nothing of the part)
LOG_KEY = "engineer_estimates/ratios.json"
#: the element kinds the estimate is made for (tetrahedra; hexahedra by splitting are 4 per tetrahedron - not fitted,
#: so no number; block-structured volumes take their counts from their edges)
KINDS = ("tetrahedra",)


def _f(v: Any) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    return x if math.isfinite(x) and x > 0 else 0.0


def volume_of(facts: Mapping[str, Any] | None) -> float:
    """The part's measured volume, mm^3 (the scene's parts), 0 when it has none."""
    return sum(_f(p.get("volume_mm3")) for p in (facts or {}).get("parts") or [] if isinstance(p, Mapping))


def raw(triangles: Any, area_mm2: Any, volume_mm3: Any, quads: Any = 0) -> float:
    """SURFACE_TETS T + VOLUME_TETS V (T / A)^1.5: the cells the lab fit predicts from a real surface mesh of T
    triangles (a quadrilateral counted as two) over A mm^2, on a part of V mm^3. 0 when any is missing."""
    t = _f(triangles) + 2.0 * _f(quads)
    a, v = _f(area_mm2), _f(volume_mm3)
    return SURFACE_TETS * t + VOLUME_TETS * v * (t / a) ** 1.5 if t and a and v else 0.0


def raw_of(probe: Mapping[str, Any] | None, volume_mm3: float) -> float:
    """raw() from the probe's surface mesh at factor 1 (its first point when none is at 1)."""
    pts = [p for p in (probe or {}).get("points") or [] if isinstance(p, Mapping)]
    pt = next((p for p in pts if abs(_f(p.get("factor")) - 1.0) < 1e-9), pts[0] if pts else None)
    if pt is None:
        return 0.0
    return raw(pt.get("triangles"), pt.get("area_mm2"), volume_mm3, pt.get("quads") or 0)


def _quantile(v: list[float], q: float) -> float:
    s = sorted(v)
    if not s:
        return 0.0
    i = (len(s) - 1) * q
    lo, hi = int(math.floor(i)), int(math.ceil(i))
    return s[lo] + (s[hi] - s[lo]) * (i - lo)


def model(logged: Iterable[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """k and its spread: from this deployment's logged builds (their real / raw ratios) once there are LOG_MIN of
    them - the median, and the 10th / 90th percentiles as the range - else the lab fit (k 1)."""
    ks = [_f(r.get("k")) for r in logged or () if isinstance(r, Mapping) and str(r.get("kind") or KINDS[0]) in KINDS]
    ks = [k for k in ks if k]
    if len(ks) >= LOG_MIN:
        mid = _quantile(ks, 0.5)
        return {"k": mid, "low": min(1.0, _quantile(ks, 0.1) / mid), "high": max(1.0, _quantile(ks, 0.9) / mid),
                "basis": "logged", "builds": len(ks)}
    return {"k": 1.0, "low": SEED_SPREAD[0], "high": SEED_SPREAD[1], "basis": "lab", "builds": LAB_BUILDS}


def expected(probe: Mapping[str, Any] | None, volume_mm3: float, calibration: Mapping[str, Any] | None = None,
             part_k: float | None = None) -> dict[str, Any] | None:
    """THE COUNT TO EXPECT: {"elements", "low", "high", "basis", "triangles", "raw", "k", "words"} from the probe's
    real surface mesh and the part's volume, or None when there is no probe, no volume, or an element kind it is not
    made for. `part_k`: this part's own k, measured by one of its builds (then its own spread, PART_SPREAD)."""
    try:
        if not probe or str(probe.get("kind") or KINDS[0]) not in KINDS or not _f(volume_mm3):
            return None
        r = raw_of(probe, volume_mm3)
        if r <= 0:
            return None
        cal = dict(calibration or model())
        if _f(part_k):
            k, lo, hi, basis = _f(part_k), PART_SPREAD[0], PART_SPREAD[1], "this part's own build"
        else:
            k, lo, hi = _f(cal.get("k")) or 1.0, _f(cal.get("low")) or 1.0, _f(cal.get("high")) or 1.0
            basis = (f"{int(cal.get('builds') or 0)} builds logged here" if cal.get("basis") == "logged"
                     else "the lab's builds")
        mid = k * r
        pt = ((probe.get("points") or [{}])[0]) or {}
        out = {"elements": _round(mid), "low": _round(mid * lo), "high": _round(mid * hi), "k": round(k, 4),
               "raw": round(r, 2), "triangles": int(_f(pt.get("triangles")) + 2 * _f(pt.get("quads"))),
               "basis": basis}
        out["words"] = said(out)
        return out
    except Exception:  # noqa: BLE001 - no number
        logger.info("count estimate: not worked out", exc_info=True)
        return None


def aimed(target: Any, calibration: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """THE COUNT TO EXPECT WITH A COUNT TARGET SET: the target itself (the build sets its sizes from surface meshes so
    it lands there), with the estimate's measured range round it. None without a target."""
    t = _f(target)
    if not t:
        return None
    cal = dict(calibration or model())
    lo, hi = _f(cal.get("low")) or SEED_SPREAD[0], _f(cal.get("high")) or SEED_SPREAD[1]
    basis = (f"{int(cal.get('builds') or 0)} builds logged here" if cal.get("basis") == "logged"
             else "the lab's builds")
    out = {"elements": _round(t), "low": _round(t * lo), "high": _round(t * hi), "k": None, "raw": None,
           "triangles": None, "basis": basis, "aimed": True}
    out["words"] = (f"about {out['elements']:,}, the count target (likely {out['low']:,} to {out['high']:,}: the "
                    f"spread of {basis}; the sizes are set from a surface mesh so one build lands near it)")
    return out


def said(e: Mapping[str, Any]) -> str:
    """One number with its measured range, as a person says it."""
    return (f"about {int(e['elements']):,} (likely {int(e['low']):,} to {int(e['high']):,}: from a surface mesh of "
            f"{int(e.get('triangles') or 0):,} triangles at these sizes and the spread of {e.get('basis')})")


def as_range(e: Mapping[str, Any] | None) -> list[int] | None:
    """[low, high] of an estimate (what the record and the number check keep), None without one."""
    return [int(e["low"]), int(e["high"])] if e else None


def factor_for(points: Iterable[Mapping[str, Any]], volume_mm3: float, k: float, target: float) -> float | None:
    """THE SIZE FACTOR THAT LANDS A COUNT TARGET in one build: from surface meshes at one or more factors, the factor
    whose predicted count (k raw) is the target - log-log through the two nearest when there are two, else as
    factor^-3. None when the points cannot say."""
    pts = [(_f(p.get("factor")), k * raw(p.get("triangles"), p.get("area_mm2"), volume_mm3, p.get("quads") or 0))
           for p in points or () if isinstance(p, Mapping)]
    pts = sorted([(f, n) for f, n in pts if f > 0 and n > 0], key=lambda x: abs(math.log(x[1] / target)))
    if not pts or not _f(target):
        return None
    if len(pts) >= 2 and abs(math.log(pts[0][0] / pts[1][0])) > 1e-6 and abs(math.log(pts[0][1] / pts[1][1])) > 1e-6:
        (f1, n1), (f2, n2) = pts[0], pts[1]
        slope = math.log(n2 / n1) / math.log(f2 / f1)       # (about -3; a surface's own features make it less)
        if -4.0 <= slope <= -1.0:
            return f1 * (target / n1) ** (1.0 / slope)
    f1, n1 = pts[0]
    return f1 * (n1 / target) ** (1.0 / 3.0)


def far_off(real: float, target: float, calibration: Mapping[str, Any] | None = None) -> bool:
    """Whether a build aimed at `target` landed outside the estimate's own measured range round it - the one case a
    count target builds again."""
    cal = dict(calibration or model())
    lo, hi = _f(cal.get("low")) or SEED_SPREAD[0], _f(cal.get("high")) or SEED_SPREAD[1]
    return _f(real) > 0 and not (target * lo <= real <= target * hi)


# ------------------------------------------------------------------------------------------------------ the ratio log
def logged() -> list[dict[str, Any]]:
    """The builds logged in this deployment (oldest first), [] when none or the store cannot be read."""
    try:
        from meshpipeline.contracts.object_storage import get_object_store
        store = get_object_store()
        if not store.exists(object_key=LOG_KEY):
            return []
        got = json.loads(store.get_bytes(object_key=LOG_KEY))
        return [r for r in (got or {}).get("builds") or [] if isinstance(r, dict)]
    except Exception:  # noqa: BLE001 - the lab seed stands
        logger.info("count estimate: the logged ratios were not read", exc_info=True)
        return []


def log_build(real: float, raw_now: float, estimate: Mapping[str, Any] | None = None,
              kind: str = KINDS[0]) -> dict[str, Any] | None:
    """A BUILD'S REAL COUNT, logged for the next estimates: the k it measured (real / raw of its own surface mesh) and,
    when the plan had an estimate of it, the ratio real / estimate. Returns the row, None when there is nothing to log.
    Never raises."""
    try:
        if not _f(real) or not _f(raw_now):
            return None
        row: dict[str, Any] = {"k": round(_f(real) / _f(raw_now), 4), "real": int(real), "kind": str(kind or KINDS[0]),
                               "at": round(time.time(), 1)}
        if estimate and _f(estimate.get("elements")):
            row.update(estimate=int(estimate["elements"]), ratio=round(_f(real) / _f(estimate["elements"]), 4))
        from meshpipeline.contracts.object_storage import get_object_store
        store = get_object_store()
        rows = [*logged(), row][-LOG_KEPT:]
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ratios.json"
            p.write_text(json.dumps({"builds": rows}), encoding="utf-8")
            store.upload_file(local_path=p, object_key=LOG_KEY, content_type="application/json")
        logger.info("count estimate: build of %s elements logged (k %.3f, estimate-to-real %s)", row["real"],
                    row["k"], row.get("ratio"))
        return row
    except Exception:  # noqa: BLE001 - a courtesy to the next estimate
        logger.info("count estimate: the build's count was not logged", exc_info=True)
        return None


def _round(n: float) -> int:
    """A count as a person says it: two figures (32,138 -> 32,000), at least 1."""
    if n < 100:
        return max(1, int(round(n)))
    step = 10 ** (int(math.log10(n)) - 1)
    return int(round(n / step) * step)


__all__ = ["KINDS", "LOG_KEY", "LOG_MIN", "PART_SPREAD", "SEED_SPREAD", "SURFACE_TETS", "VOLUME_TETS", "aimed", "as_range",
           "expected", "factor_for", "far_off", "log_build", "logged", "model", "raw", "raw_of", "said", "volume_of"]
