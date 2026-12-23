# Responsibility: WHERE AND HOW WIDE THE FLUID INSIDE A PART GETS OUT, as facts for the stop: the hole a staging stop
# names, its width, the passage beside it and the wall cell the plan would put there.
# Owns: which leak a staging stop names (the surface staging's, INT-tmp12, or the inside wrap's), the local wall cell it is
# told beside, the stop's words.
# Boundaries: it closes nothing and chooses nothing: Opus closes the hole, marks it as an opening or takes another way.
# Collaborates with: engines/bodyfit/internal.stage_fluid (the stop), cad/internal_surface (the leak a staging stop
# carries), cad/alpha_wrap/inside_stage (the wrap's report), engines/bodyfit/internal_plan (the wall cell's law).
"""INT-tmp13, IN ONE PARAGRAPH.

When the inside staging stops on a leak (the fluid flooded from inside gets out by a hole nobody marked), the hole's place
and width are read off the stop. The wall cell the plan would put there is CFDREQ-61's law on the passage beside the hole:
twice its radius over the cells across a passage, held between the smallest opening / 40 and the largest / 8 (the plan has
not run yet: it is made from the staged wall, which this stop is about). Both are told: a hole narrower than that cell
carries no flow on the mesh, a wider one could.
"""
from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

RULE = "INT-tmp13"


# ------------------------------------------------------------------------------------------------ reading ----
def leak_of(ws: Path, exc: BaseException) -> dict | None:
    """The hole a staging stop names: {at_mm, width_mm, passage_mm, from} - the surface staging's (INT-tmp12, on the
    exception) or the inside wrap's leak refusal (its report, when these are its words); None for any other stop, and
    for a way out past an opening's own lid (that opening's mark is the user's to move, never a hole to close)."""
    got = getattr(exc, "leak", None)
    if isinstance(got, dict) and got.get("at_mm") and got.get("width_mm"):
        return {"at_mm": [float(v) for v in got["at_mm"]], "width_mm": float(got["width_mm"]),
                "passage_mm": got.get("passage_mm"), "from": "staging"}
    from meshpipeline.cad.alpha_wrap.inside_stage import read_report
    rep = read_report(ws) or {}
    said = " ".join(str(rep.get("words") or "").split())
    if rep.get("refused") != "leak" or not said or said[:80] not in " ".join(str(exc).split()):
        return None
    record = rep.get("record") or {}
    rf = record.get("refusal") or {}
    if rf.get("lid"):
        return None
    if rf.get("at") and rf.get("width_mm"):
        got = _wrap_leak(ws)
        return {"at_mm": [float(v) for v in rf["at"]], "width_mm": float(rf["width_mm"]),
                "passage_mm": None if got is None else got["passage_mm"], "from": "wrap"}
    # INT-tmp32: the wrap could not place its way out (its coarser wraps and its grid gave none): the flood leak test
    # (INT-tmp12, which always gives a leak a place and a width) places it on the wrap's own soup
    got = _wrap_leak(ws)
    if got is None or got["width_mm"] is None or past_a_lid(got["at_mm"], record):
        return None
    return {**got, "from": "wrap", "placed_by": RULE_PLACED}


#: INT-tmp32: A WAY OUT THE INSIDE WRAP COULD NOT PLACE is placed by the flood leak test on the wrap's own soup
RULE_PLACED = "INT-tmp32"


def _wrap_leak(ws: Path) -> dict | None:
    """The wrap's way out by the leak test (INT-tmp12) on its own soup (the part and its lids, mm), flooded from each
    opening's seed in turn until one gets out: {at_mm, width_mm, passage_mm} (width or passage None when not read);
    None when every seed stays in, or the soup or seeds are not there."""
    try:
        import numpy as np

        from meshpipeline.cad.alpha_wrap.inside_stage import WORK_DIR
        from meshpipeline.cad.alpha_wrap.mesh_ops import read_stl
        from meshpipeline.cad.inside_space import LEAK_CELLS, leak_test
        wd = Path(ws) / WORK_DIR
        T = np.asarray(read_stl(wd / "inside_soup.stl"), float).reshape(-1, 3, 3)
        seeds = np.atleast_2d(np.loadtxt(wd / "inside_seeds.xyz"))
        V, inv = np.unique(T.reshape(-1, 3), axis=0, return_inverse=True)
        F = inv.reshape(-1, 3)
        lids = None
        try:      # the soup is the part's triangles, then the lids' (the wrap's own record says how many are the part's)
            n_part = int(json.loads((wd / "inside_wrap_record.json").read_text(encoding="utf-8"))["part_triangles"])
            if 0 < n_part < len(F):
                lids = np.arange(len(F)) >= n_part
        except (OSError, ValueError, KeyError, TypeError):
            lids = None
        for s in seeds:
            leak, _f = leak_test(V, F, s, cells=LEAK_CELLS, lids=lids)
            if leak is None:
                continue
            return {"at_mm": [round(float(v), 3) for v in leak.point],
                    "width_mm": round(float(leak.width), 4) if math.isfinite(leak.width) and leak.width > 0 else None,
                    "passage_mm": round(float(leak.passage), 4) if math.isfinite(leak.passage) else None}
        return None
    except Exception:  # noqa: BLE001 - not measured: the stop stands as it came
        logger.debug("bodyfit internal (%s): the wrap's way out was not read", RULE_PLACED, exc_info=True)
        return None


def past_a_lid(at_mm, record: dict) -> bool:
    """A way out at an opening's own lid (within 1.25 lid radii of its centre in the lid's plane, and about the plane:
    the wrap's own test, inside._leak_refusal) is past that opening's mark - the user's to move, never a hole to
    close."""
    import numpy as np
    at = np.asarray(at_mm, float)
    offset = 0.1 * float(record.get("alpha_mm") or 0.0)
    for o in (record.get("openings") or {}).values():
        try:
            c, n = np.asarray(o["centre_mm"], float), np.asarray(o["normal"], float)
            half, lid = float(o["half_mm"]), float(o["lid_radius_mm"])
        except (KeyError, TypeError, ValueError):
            continue
        if not np.linalg.norm(n) > 0:
            continue
        n = n / np.linalg.norm(n)
        rel = at - c
        ax = float(rel @ n)
        if float(np.linalg.norm(rel - ax * n)) <= 1.25 * lid and abs(ax) <= max(0.5 * half, 4.0 * offset):
            return True
    return False


def _opening_sizes(patches: list) -> list[float]:
    out = []
    for p in patches or []:
        if not isinstance(p, dict) or str(p.get("type") or "") not in ("inlet", "outlet"):
            continue
        d, w, h, a = (p.get(k) for k in ("diameter_mm", "width_mm", "height_mm", "area_mm2"))
        try:
            if d:
                out.append(float(d))
            elif w and h:
                out.append(2.0 * math.sqrt(float(w) * float(h) / math.pi))
            elif a:
                out.append(2.0 * math.sqrt(float(a) / math.pi))
        except (TypeError, ValueError):
            continue
    return [x for x in out if x > 0]


def wall_cell_mm(passage_mm: float | None, patches: list) -> tuple[float | None, str]:
    """The wall cell the plan gives the place (CFDREQ-61's law, internal_plan.make_sizes before any budget hold):
    2 x the passage's radius / CELLS_ACROSS, held between the smallest opening / FLOOR_DIVISIONS and the largest /
    CEILING_DIVISIONS; the floor when the passage was not measured. (None, why) with no opening sizes."""
    from meshpipeline.engines.bodyfit import internal_plan as IP
    d = _opening_sizes(patches)
    if not d:
        return None, "no opening has a size"
    floor, ceiling = min(d) / IP.FLOOR_DIVISIONS, max(d) / IP.CEILING_DIVISIONS
    floor = min(floor, ceiling)
    if passage_mm is None or not math.isfinite(float(passage_mm)) or float(passage_mm) <= 0:
        return floor, "the plan's smallest wall cell (the passage there was not measured)"
    h = min(max(2.0 * float(passage_mm) / IP.CELLS_ACROSS, floor), ceiling)
    return h, f"the plan's wall cell beside it ({IP.CELLS_ACROSS:g} cells across its {2 * float(passage_mm):.3g} mm passage)"


# ------------------------------------------------------------------------------------------------ the stop ----
def facts_of(ws: Path, exc: BaseException, patches: list) -> tuple[str, dict[str, Any]] | None:
    """(what the stop found in plain words, its facts in mm) when `exc` is a leak; None for any other stop."""
    leak = leak_of(ws, exc)
    if leak is None:
        return None
    cell, why = wall_cell_mm(leak.get("passage_mm"), patches)
    at, wide = [round(float(v), 2) for v in leak["at_mm"]], float(leak["width_mm"])
    words = (f"The fluid gets out through a hole about {wide:.3g} mm wide at ({', '.join(f'{v:.1f}' for v in at)}) mm that is "
             "not marked as an opening" + (f"; the wall cells there are about {cell:.3g} mm" if cell else "") + ".")
    return words, {"at_mm": [at], "width_mm": round(wide, 3), "rule": RULE, "found_by": leak["from"],
                   **({"wall_cell_mm": round(cell, 3), "wall_cell_from": why} if cell else {}),
                   **({"passage_mm": leak["passage_mm"]} if leak.get("passage_mm") else {})}


__all__ = ["RULE", "RULE_PLACED", "facts_of", "leak_of", "past_a_lid", "wall_cell_mm"]
