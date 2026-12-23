# Responsibility: LAD-cfd-30 - the hex core's wall from a file that has no CAD faces to mesh, or that Opus chose to wrap: the
# wrap stage run once at the size asked, whether the layers asked on that wall keep the mesh under its cell limit, and
# the record and words a delivery on such a wall carries (WRAP-6).
# Boundaries: runs inside the mesh image through the runner's own stage function (handed in); the wrap is
# cad/alpha_wrap's. The layers, the cubes and the fill on the wall are spot_fill.run's, as on any other wall. Nothing is
# tried a second way here: a wrap that fails, or layers past the limit, stop the build (wall_spot.no_wrap, spot_fill).
# Collaborates with: engines/bodyfit/runner.py (calls wrap / past_limit / delivered), engines/bodyfit/bodyfit_mesh.py
# (the wrap stage).
from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

RULE = "LAD-cfd-30"
#: WALL-tmp31, THE WALL IS PLANNED BY ONE FIXED NUMBER, NEVER BY THE CLOCK OR THE JOB'S MINUTES (the owner: the same
#: input gives the same mesh every run; no size may hang on a measured second). Under the progress watch everything the
#: wrap stage sizes by - the first wrap's faces allowed (a count from the soup's triangles), the finer gap wrap's plan,
#: the wall's aim (fit) and the check after the re-mesher's first pass - comes from this fixed plan: the standard
#: 30-minute job's 0.45 share, so the walls delivered today keep their sizes. Before, the plan read "the time left at the
#: attempt's start": a surface step a few seconds slower flipped it, and a shorter job planned a coarser wall (fill
#: helper, 5 Dec: the vehicle's first wrap 2.0767 vs 2.0754 mm, two walls)
RULE_WALL_PLAN = "WALL-tmp31"
WALL_PLAN_S = 810.0
#: WHEN THE CUBE FILL IS NOT BUILT the fill falls to route P's plain tetrahedra, graded from the layer top's own size
#: at the plan's growth (bodyfit_mesh.fill_sizes, 200dade48). Measured: glider 0.65 M wall 6,296,895 cells (9.7 per
#: wall triangle), 7.0 min a round (10.8 min/M); prop12 0.85 M 8,356,373 (9.8), 10.6 min (12.5 min/M) - priced at
#: the largest x 1.5. (Before the grading the glider's were 46,270,773 cells, 71 per triangle, 27.8 min.)
TETS_CELLS_PER_WALL_TRIANGLE = 15.0
#: the reasons a file is wrapped (bodyfit_spec.json "wrap": {"reason": ...})
REASON_STL = "stl"
#: WALL-tmp35: the layers asked on a wrapped wall are counted from the wall's triangles before anything is filled
RULE_LAYERS_COUNT = "WALL-tmp35"
#: WALL-tmp38, A WRAP STOPPED BY MEMORY KEEPS ITS PLAN (the owner: the same input gives the same wall on any machine;
#: as the fill's LAD-cfd-tmp72): the wall is planned on the memory of the machine the product gives this plan
#: (WALL-tmp33), so a wrap the memory guard stops ran on a box smaller than that - the run ends there as out of memory,
#: the plan kept, and the product runs the SAME plan one machine up. On the largest product machine the build stops at
#: the wrap, with the memory it used and the size it was made at.
RULE_OOM = "WALL-tmp38"


def _gib(x: float | str | None) -> str:
    return f"{float(x or 0.0):.1f}"


def past_limit(ws: Path, spec: dict, record: dict, log_lines: list) -> bool:
    """WALL-tmp35: whether the layers asked on the wrapped wall make more cells than this mesh's limit (the cells built
    without asking, or the count asked) - each layer is one prism a wall triangle, the band round them
    P_BAND_PER_TRIANGLE. Then the build stops here (record["spot"]), the wall kept, with the numbers."""
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    from meshpipeline.engines.bodyfit import spot_fill as SF
    tris, asked = int((record.get("wrap") or {}).get("wall_triangles") or 0), int(spec.get("layers") or 0)
    limit = int(BM.wall_ceiling(spec))

    def cells(n: int) -> int:
        return int(tris * (n + BM.P_BAND_PER_TRIANGLE))
    if asked <= 0 or tris <= 0 or cells(asked) <= limit:
        return False
    fit = next((n for n in range(asked - 1, 0, -1) if cells(n) <= limit), 0)
    why = (f"{asked} layer{'s' if asked != 1 else ''} on this wrapped wall of {tris:,} triangles make about "
           f"{cells(asked):,} cells, more than the {limit:,}-cell limit for this mesh"
           + (f"; {fit} layer{'s' if fit != 1 else ''} make about {cells(fit):,}" if fit else
              f"; one layer makes about {cells(1):,}"))
    record["wrap"]["past_limit"] = {"rule": RULE_LAYERS_COUNT, "layers_asked": asked, "wall_triangles": tris,
                                    "cells": cells(asked), "limit": limit, "layers_under_limit": fit}
    SF._stop(ws, spec, record, "memory", why, [], log_lines, layers_that_fit=fit, cells=cells(asked), limit=limit)
    return True


def wrap(ws: Path, spec: dict, record: dict, *, stage: Callable, threads: int, log_lines: list) -> None:
    """THE WRAP STAGE, once, at the size asked: the wall in bodyfit_surface.stl and record["wrap"], with "refused" and why
    when it made none. It runs while it gets somewhere (runner._stage's watch), never to a clock."""
    from meshpipeline.engines.bodyfit import plan as P
    info = dict(spec.get("wrap") or {})
    # WALL-tmp31: the wall's plan is one fixed number, never this job's minutes
    info.update(seconds=WALL_PLAN_S, plan_rule=RULE_WALL_PLAN)
    spec["wrap"] = info
    P.write_spec(ws, spec)
    (ws / "bodyfit_wrap.json").unlink(missing_ok=True)      # (a stage that dies writes none: never an earlier one's)
    oom: dict | None = None
    try:
        rc, rec = stage(ws, "wrap", threads=threads)
    except subprocess.TimeoutExpired as exc:
        # the memory guard or the stage's progress watch (INT-tmp48: a stall, never a clock)
        from meshpipeline.engines.watched_step import stop_words
        if getattr(exc, "out_of_memory", False) or getattr(exc, "used_gib", None) is not None:
            oom = {"rule": RULE_OOM, "used_gib": round(float(getattr(exc, "used_gib", 0.0) or 0.0), 2),
                   "limit_gib": round(float(getattr(exc, "limit_gib", 0.0) or 0.0), 2)}
            at = float(info.get("alpha_min_mm") or 0.0)
            why = (f"the wrap ran out of memory ({_gib(oom['used_gib'])} of {_gib(oom['limit_gib'])} GB in use"
                   + (f", at a wrap size of {at:.4g} mm" if at else "") + ")")
        elif getattr(exc, "record", None) is not None:
            why = stop_words(exc, then="so the wrap stage was stopped")
        else:
            quiet = max(1, round(float(getattr(exc, "silence_s", 0.0) or 0.0) / 60.0))
            why = f"the wrap stage made no progress for {quiet} minute{'' if quiet == 1 else 's'}"
        rc, rec = -1, {"why": why}
    w = dict(rec.get("wrap") or {})
    # ("ended": the step was ended or died with no word of its own, so where it stood is not known: wall_spot.no_wrap)
    record["wrap"] = {**w, "rule": RULE, "stage_seconds": rec.get("seconds"), **({} if w or rc == 0 else {"ended": True})}
    if oom is not None:
        from meshpipeline.engines.bodyfit.hexcore_block import bigger_machine
        up = bigger_machine(ws)
        record["wrap"]["out_of_memory"] = {**oom, "plan_kept": up, "largest_machine": not up}
        if up:
            record["wrap"]["words"] = (f"This machine ran out of memory building the wall ({_gib(oom['used_gib'])} GB in "
                                       "use). The plan is kept: the same mesh is built on a bigger machine.")
    if rc != 0:
        why = w.get("refused") or rec.get("why") or f"the wrap stage stopped (exit {rc})"
        record["wrap"]["refused"] = why
        log_lines.append(f"[bodyfit] wrap refused: {why}")
        return
    log_lines.append(f"[bodyfit] wrapped wall: {w.get('wall_triangles')} triangles, alpha {w.get('alpha_mm'):.4g} mm")
    spec["wrapped"] = True
    if int(spec.get("layers") or 0) >= 1:
        # LAD-cfd-tmp36: no one count for the whole wall - every spot keeps the asked count
        # (prism_layers.build(keep_count=True)); where none fits is told from the stack (first_cells' bare_spots)
        record["wrap"]["layers"] = {"asked": int(spec["layers"]), "per_spot": True, "rule": "LAD-cfd-tmp36"}
    P.write_spec(ws, spec)


def delivered(record: dict) -> dict:
    """The wrap's part of the quality record a delivered wrapped mesh carries (and the job record reads): the numbers
    and the sentence (WRAP-6), the first cells against the ask (CFDREQ-56)."""
    from meshpipeline.cad.alpha_wrap.words import delivered_words
    w = record.get("wrap") or {}
    d = w.get("distances") or {}
    out = {"rule": RULE, "wrapped": True, "reason": w.get("reason"), "alpha_mm": w.get("alpha_mm"),
           "sealed_gap_mm": w.get("sealed_gap_mm"), "wall_triangles": w.get("wall_triangles"),
           "behind_sealed_share": (w.get("wetted") or {}).get("behind_sealed_share"),
           "steps_s": w.get("steps_s"), "stage_seconds": w.get("stage_seconds"),
           **{k: d.get(k) for k in ("wall_to_file_p95_mm", "wall_to_file_max_mm", "file_to_wall_p95_mm",
                                    "file_to_wall_max_mm", "sharp_edges_p95_mm", "sharp_edges_max_mm", "spot_count")
              if d.get(k) is not None}}
    fc = w.get("first_cells")
    if isinstance(fc, dict):
        out["first_cells"] = fc
    if isinstance(w.get("layers"), dict):
        out["layers"] = w["layers"]
    words = delivered_words(w)
    di: dict = w["direct"] if isinstance(w.get("direct"), dict) else {}
    if di.get("used"):
        # LAD-cfd-tmp15: a clean closed triangle file was re-meshed from its own triangles - no wrap to tell of
        from meshpipeline.cad.alpha_wrap.direct import delivered_words as direct_words
        out.update(wrapped=False, direct=True, sealed_gap_mm=None)
        words = direct_words(w)
    elif di.get("fell_back"):
        # ...a clean one whose own re-mesh did not finish was wrapped: said, and why
        words = str(di.get("words") or "") + " " + delivered_words({**w, "reason": "stl_direct"})
    elif di.get("words"):
        # ...and a triangle file that was wrapped says what was found on it first
        words = str(di["words"]) + " " + words
    fc_words = str((w.get("floor_cut") or {}).get("words") or "")
    if fc_words:
        # LAD-cfd-tmp14: a body on the ground - where its wrapped wall meets the floor, said
        words += " " + fc_words
        out["floor_cut"] = {k: (w.get("floor_cut") or {}).get(k) for k in ("rule", "contact", "pockets")}
    out["words"] = words
    fw = first_cell_words(fc, w.get("layers"))
    if fw:
        out["first_cell_words"] = fw
    return out


def per_spot_words(fc) -> str:
    """LAD-cfd-tmp25: the layers built spot by spot (first_cells' by_count), in plain words ('' when not counted per
    spot): how much of the wall has every asked layer, and the most common fewer counts."""
    bc = fc.get("by_count") if isinstance(fc, dict) else None
    n = int(fc.get("layers_asked") or 0) if isinstance(fc, dict) else 0
    if not isinstance(bc, dict) or not bc or n < 2:
        return ""
    share = {int(k): 100.0 * float(v or 0.0) for k, v in bc.items()}
    full = share.get(n, 0.0)
    if full >= 99.5:
        return f"All {n} wall layers asked are built over the whole wall. "
    if fc.get("keep_count_rule"):
        # LAD-cfd-tmp36: every spot keeps the count; where none fits is said, with where the largest such spot is
        bs = fc.get("bare_spots") if isinstance(fc.get("bare_spots"), dict) else {}
        none = max(0.0, 100.0 - full)
        out = f"All {n} wall layers asked are built on {full:.0f}% of the wall"
        if none >= 0.5:
            spots = int(bs.get("count") or 0)
            big = (bs.get("largest") or [{}])[0].get("at_mm")
            out += (f"; {none:.0f}% of it has none, where no layer fits (narrow gaps, sharp inside corners, spots "
                    "where the layer cells came out misshapen)"
                    + (f", in {spots} spots" if spots > 1 else "")
                    + (f", the largest near ({big[0]:g}, {big[1]:g}, {big[2]:g}) mm" if big else ""))
        return out + ". "
    fewer = sorted(((v, k) for k, v in share.items() if 0 < k < n and v >= 1.0), reverse=True)[:2]
    said = ", ".join(f"{k} on {v:.0f}%" for v, k in sorted(fewer, key=lambda x: -x[1]))
    lead = f"all {n} are built on {full:.0f}% of the wall" if full >= 0.5 else f"none of the wall holds all {n}"
    return (f"{n} wall layers were asked: {lead}, fewer on the rest, where the wall cells are small"
            + (f" ({said})" if said else "") + ". ")


def first_cell_words(fc, layers=None) -> str:
    """CFDREQ-56: the first-cell height reached against the one asked (and the layers the wrapped wall held against the
    count asked), in plain words."""
    if not isinstance(fc, dict) or not fc.get("asked_mm"):
        return ""
    from meshpipeline.cad.alpha_wrap.words import _mm
    count = per_spot_words(fc)
    if not count and isinstance(layers, dict) and layers.get("asked") and layers.get("used") != layers.get("asked")             and not layers.get("per_spot"):
        count = (f"{layers['asked']} wall layers were asked; the wrapped wall's cells hold {layers['used']} at the "
                 "asked first height, so that many were built. ")
    at = 100.0 * float(fc.get("area_at_ask_share") or 0.0)
    half = 100.0 * float(fc.get("area_half_ask_share") or 0.0)
    if at >= 99.0:
        return count + f"The first wall cell is {_mm(fc['asked_mm'])} tall everywhere, as asked."
    med = fc.get("first_p50_mm")
    return count + (f"The first wall cell was asked at {_mm(fc['asked_mm'])}; on the wrapped wall it reaches that on {at:.0f}% "
            f"of the wall and at least half of it on {half:.0f}%" + (f" (median {_mm(med)})" if med else "")
            + ": the layers are made thinner where the wall's cells are small, so each cell keeps a sound shape.")


def refused_output(record: dict) -> str:
    from meshpipeline.cad.alpha_wrap.words import refused_words
    w = record.get("wrap") or {}
    said = str(w.get("words") or refused_words(str(w.get("refused") or "the wrap stage stopped")))
    di: dict = w["direct"] if isinstance(w.get("direct"), dict) else {}
    # LAD-cfd-tmp15: a triangle file says first what was found on it (or why its own re-mesh did not finish)
    return (str(di["words"]) + " " + said) if di.get("words") and not di.get("used") else said


__all__ = ["REASON_STL", "RULE", "delivered", "first_cell_words", "past_limit", "per_spot_words", "refused_output", "wrap"]
