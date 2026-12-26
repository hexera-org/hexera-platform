# Responsibility: THE NUMBERS THE PRODUCT ALREADY HOLDS ABOUT A MESH BEFORE IT RUNS, as the plan step says them, over
#   what was read: the check's own sizing (planned_sizes_of: application/fea_check.planned_sizes past its reads - the
#   check's facts through its time box, application/size_reads.boxed_facts; the bodies' treatments, plan_cost.mix_of;
#   the plans the check's sizing kept).
# Boundaries: pure; nothing here reads the store, the database or the clock, and nothing is written. A read may be
#   handed in as a zero-argument function, called only where the original read it.
# Collaborates with: application/fea_check.py (planned_sizes, which imports it back); rust/sizes-said-rs (the port, for
#   the Rust app's plan step and plan card).
"""The plan step's held numbers (moved out of fea_check.py, text unchanged)."""
from __future__ import annotations

from typing import Any


def _called(v: Any) -> Any:
    """A value given as itself, or as a zero-argument function to call when it is needed."""
    return v() if callable(v) else v


def planned_sizes_of(facts: dict | None, mix: Any, plans: Any) -> dict:
    """application/fea_check.planned_sizes over what it read: `facts` the check's facts (as size_reads.boxed_facts
    reads them through the check's time box, or the caller's own), `mix` plan_cost.mix_of's answer and `plans` the plans
    the check's sizing kept (fea_check._kept_plans). Never raises."""
    from meshpipeline.application.fea_check import (
        _ZONE_WORDS,
        PLAN_FACT_KEY,
        PLAN_FULL,
        SIZES_AT_RUN,
        SIZES_BEING_PLANNED,
        SIZES_FOR_THE_MIX,
        _elements_words,
        _g,
        _time_words,
    )
    from meshpipeline.engines.fea_part_sizes import SCALES
    out: dict = {"known": False, "step": {"finer": SCALES["refine"], "coarser": SCALES["coarsen"]},
                 "why": SIZES_AT_RUN}
    try:
        got = (facts or {}).get(PLAN_FACT_KEY)
        if not isinstance(got, dict) or not got.get("sized"):
            if isinstance(got, dict) and got.get("sizing"):
                out["why"] = SIZES_BEING_PLANNED
            return out
        if _called(mix) is not None:
            # NOTE-57: the stage sized every body as a solid (panels.step: "at least 8.3 million elements, about 65
            # minutes, down to about 1 mm at the thin walls") - never said for a model of shells and a solid; its
            # count is the reading's cost (application/plan_cost.mix_side)
            out["why"] = SIZES_FOR_THE_MIX
            return out
        full = got.get(PLAN_FULL)
        row: dict = full if isinstance(full, dict) else {}
        plan = _called(plans).get(PLAN_FULL)
        plan = plan if isinstance(plan, dict) else {}
        n = int(row.get("elements") or 0)
        if n:
            out["elements"] = _elements_words(n, bool(row.get("at_least")))
            out["planned"] = n                 # NOTE-xx: the number itself, for the plan card (intake_brief.mesh_plan_of)
        order = (plan.get("element") or {}).get("order") if isinstance(plan.get("element"), dict) else None
        if order:
            out["element_order"] = int(order)
        t = _time_words(row.get("minutes"), row.get("usual_minutes"))
        if t:
            out["time"] = t
        if plan.get("base_size_m"):
            out["coarsest_mm"] = _g(float(plan["base_size_m"]) * 1e3)
        zones = [z for z in plan.get("zones") or [] if isinstance(z, dict) and z.get("size_m")]
        parts = sorted(_g(float(z["size_m"]) * 1e3) for z in zones if z.get("kind") == "part")
        if len(parts) > 1:
            out["parts_mm"] = [parts[0], parts[-1]]
        fine = min((z for z in zones if z.get("kind") != "part"), key=lambda z: float(z["size_m"]), default=None)
        if fine is not None:
            out["finest_mm"] = _g(float(fine["size_m"]) * 1e3)
            out["finest_where"] = _ZONE_WORDS.get(str(fine.get("kind") or ""), f"the {fine.get('kind')}s")
        if any(k in out for k in ("elements", "coarsest_mm")):
            out.update(known=True, before_requirements=True)
            out.pop("why", None)
    except Exception:  # noqa: BLE001 - not known: said as not known yet, never a made-up number
        return {"known": False, "step": out["step"], "why": SIZES_AT_RUN}
    return out


__all__ = ["planned_sizes_of"]
