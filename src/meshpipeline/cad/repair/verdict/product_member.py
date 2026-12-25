# Responsibility: The `product_fea` panel member - does this STEP mesh with HEXERA, i.e. in the product's own FEA
#                 mesh pass? - and the translation of that pass's record into a MemberResult.
# Owns: `ProductFEA`, the `mesh_product_fea` kernel function and `member_result`.
# Boundaries: the pass itself is `engines/product_mesh_check` (stage, plan, gmsh FEA adapter, quality.json), run in a
#             worker; the panel contract (PanelMember, MemberResult, the infrastructure marker) is verdict/panel.py.
#             Which member DECIDES clean is assemble.py (`final_members`, `clean_of`), not this.
"""The member that answers the customer's question - "will Hexera mesh my repaired part?" - by running Hexera's own
FEA pass on it (owner decision 2026-12-05: CRS judges a repair against our product mesher, not a four-mesher panel).

COST. One pass is a full product plan and mesh: seconds for a small part, up to tens of minutes for a large assembly.
So this member is NEVER in the search's inner loop: the search ranks candidates with `gmsh_prod` as a cheap proxy, and
this member judges only the input (is it already fine?) and the delivered output (`assemble.final_verdict`).

NO RETRY, AND A FIXED BUDGET. The gmsh and Netgen members re-run a timeout once at twice the budget; for this member
that retry could cost an hour. It gets `limits.PRODUCT_TIMEOUT_S` x the part's budget scale (less, when the file's
wall has less left), on `limits.PRODUCT_MESH_THREADS` mesher threads.

A TIMEOUT IS AN ANSWER. Whatever clock stops the pass - its own, the pool's, a phase cut or a wall-clipped budget - the
answer to the customer's question is the same: the part did not mesh with Hexera in the time CRS had, "didn't mesh
with Hexera yet". It is a conclusive `timeout` (`TIMEOUT_KIND`), never infrastructure: on the standing eval
202612061804-3d9f, reading a clipped output pass as "unmeasured" excluded 5 of 19 files as inconclusive. Only the
worker dying under the pass (a pool crash) is infrastructure.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from meshpipeline.cad.repair.kernel_calls import register
from meshpipeline.cad.repair.limits import (
    PRODUCT_DELIVER_TIMEOUT_S,
    PRODUCT_MESH_THREADS,
    PRODUCT_TIMEOUT_S,
)
from meshpipeline.cad.repair.verdict.panel import (
    INFRASTRUCTURE_KIND,
    TIMEOUT_KIND,
    Located,
    MemberResult,
    inner_timeout_s,
    signal_verdict,
)
from meshpipeline.cad.repair.verdict.valid import CheckerUnavailable
from meshpipeline.cad.repair.verdict.wall import delivering, member_scale
from meshpipeline.cad.repair.worker_pool import CallResult, WorkerPool
from meshpipeline.engines import product_mesh_check as PMC

#: the member's name: the one result `assemble` reads as the TARGET (`assemble.TARGET_MEMBER`)
NAME = "product_fea"
#: `error_kind` of a pass that ran and that the product would not accept (fatal, invalid, the adapter failing)
MESH_FAILED_KIND = "product_mesh_failed"
#: `error_kind` of a part the product could not stage or plan
PLAN_FAILED_KIND = "product_plan_failed"


@register("mesh_product_fea")
def _mesh_product_fea(payload: dict) -> dict:
    """payload: step, timeout_s (the pass's own clock), optional to_metres and threads. The pass's record
    (`product_mesh_check.run`); it never raises for anything the part does."""
    threads = payload.get("threads")
    return PMC.run(Path(str(payload["step"])), to_metres=float(payload.get("to_metres") or PMC.DEFAULT_TO_METRES),
                   timeout_s=float(payload["timeout_s"]), threads=int(threads) if threads else None)


def _message(rec: dict) -> str:
    q = rec.get("quality") or {}
    bits = []
    if q.get("fatal"):
        bits.append(f"fatal: {str(q.get('fatal'))[:300]}")
    if q.get("valid") is False:
        bits.append("the mesh was reported invalid")
    if rec.get("rc") not in (None, 0):
        bits.append(f"the FEA adapter exited {rec.get('rc')}")
    if rec.get("error"):
        bits.append(str(rec["error"])[-300:])
    if not q and rec.get("status") == "fail":
        bits.append("no quality record was written")
    if rec.get("stderr_tail") and rec.get("status") != "pass":
        bits.append(str(rec["stderr_tail"])[-200:])
    return "; ".join(bits)


def _int(x: Any) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return 0


def _float(x: Any) -> float | None:
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


#: max cusp/problem points pulled from quality.json's `fea_set_aside.places_mm` into `Located`
MAX_LOCATED_POINTS = 12


def _extract_failure_details(rec: dict) -> tuple[str, list[Located]]:
    """Classify a `product_fea` failure and extract 3D failure coordinates (in mm) for CRS site localization.

    Pulls gmsh error text from `quality.fatal`, `stderr_tail`, and `stdout_tail` through `mesh_probe.classify`, and
    reads `quality.fea_set_aside.places_mm` (already in mm). Falls back to `MESH_FAILED_KIND` when the failure is not
    a recognised geometric kind."""
    from meshpipeline.cad.repair.mesh_probe import OTHER, classify

    q = rec.get("quality") or {}
    fatal = q.get("fatal")
    if isinstance(fatal, list):
        fatal_text = "\n".join(str(x) for x in fatal if x)
    elif fatal:
        fatal_text = str(fatal)
    else:
        fatal_text = ""
    parts = [p for p in (fatal_text, str(rec.get("stderr_tail") or ""), str(rec.get("stdout_tail") or "")) if p]
    combined = "\n".join(parts)
    failure = classify(combined, combined.splitlines()) if combined else None

    if failure is not None and failure.kind != OTHER:
        kind = failure.kind
    elif q.get("fea_inverted") or "inverted" in fatal_text.lower():
        kind = "inverted_elements"
    else:
        kind = MESH_FAILED_KIND

    located: list[Located] = []
    seen: set[tuple[float, float, float]] = set()
    if failure is not None and failure.point is not None:
        scale = 1.0 if q.get("fea_mesh_scale") == "mm" else PMC.DEFAULT_TO_METRES
        pt = (
            round(float(failure.point[0]) / scale, 4),
            round(float(failure.point[1]) / scale, 4),
            round(float(failure.point[2]) / scale, 4),
        )
        seen.add(pt)
        located.append(Located(entity=None, xyz=pt, mesher_tag="product_fea_point"))

    set_aside = q.get("fea_set_aside")
    if isinstance(set_aside, dict):
        for raw in (set_aside.get("places_mm") or ()):
            if len(located) >= MAX_LOCATED_POINTS:
                break
            if isinstance(raw, (list, tuple)) and len(raw) == 3:
                try:
                    pt = (round(float(raw[0]), 4), round(float(raw[1]), 4), round(float(raw[2]), 4))
                except (TypeError, ValueError):
                    continue
                if pt not in seen:
                    seen.add(pt)
                    located.append(Located(entity=None, xyz=pt, mesher_tag="product_fea_cusp"))
    return kind, located


def member_result(name: str, call: CallResult) -> MemberResult:
    """The pool's answer for one product pass as the member's result (see the module docstring for whose fault each
    outcome is). A kernel call that failed for any other reason raises `CheckerUnavailable`, like every member."""
    if call.status == "timeout":
        # the pool's clock or a phase cut stopped the pass: still "did not mesh with Hexera in the time CRS had"
        return MemberResult(name, "timeout", TIMEOUT_KIND,
                            f"the product mesh pass did not finish in its time ({call.error or 'stopped'})",
                            [], None, 0, call.seconds, "pool_timeout")
    if call.status == "crashed":
        return MemberResult(name, "crashed", INFRASTRUCTURE_KIND, call.error or "", [], None, 0, call.seconds,
                            "pool_worker")
    if not call.ok or call.value is None:
        raise CheckerUnavailable(f"{name}: mesh_product_fea: {call.status}: {call.error}")
    rec = call.value
    status = str(rec.get("status") or "")
    q = rec.get("quality") or {}
    sicn, elements = _float(q.get("min_sicn")), _int(q.get("elements") or q.get("cells"))
    if status == "pass":
        bodies = rec.get("bodies", 1)
        note = (f"{elements} elements, " if elements else "") + (
            f"{bodies} bod{'y' if bodies == 1 else 'ies'} meshed by Hexera in {rec.get('seconds', call.seconds)} s")
        return MemberResult(name, "pass", None, note, [], sicn, elements, call.seconds)
    if status == "timeout":
        return MemberResult(name, "timeout", TIMEOUT_KIND,
                            f"the product mesh pass did not finish in its time ({rec.get('stage', 'mesh')})",
                            [], None, 0, call.seconds, "product_timeout")
    if status == "crashed":
        kind, cause = signal_verdict(_int(rec.get("signal")))
        return MemberResult(name, "crashed", kind, _message(rec), [], None, 0, call.seconds, cause)
    if status == "plan_failed":
        return MemberResult(name, "fail", PLAN_FAILED_KIND, _message(rec), [], None, 0, call.seconds)
    if status == "fail":
        kind, located = _extract_failure_details(rec)
        return MemberResult(name, "fail", kind, _message(rec), located, sicn, elements, call.seconds)
    raise CheckerUnavailable(f"{name}: mesh_product_fea returned an unknown status {status!r}")


class ProductFEA:
    """Hexera's own FEA mesh pass, as a panel member. Never part of a cheap or search tier (see the module docstring)."""

    name = NAME
    fn_name = "mesh_product_fea"   # the kernel function; tests substitute a fake

    @property
    def config(self) -> dict:
        """Everything that decides this member's answer, for the verdict cache key: the pass's version, the unit it
        stages at and its fixed choices (no model, assemblies bonded, no retry)."""
        return {"profile": NAME, "check_version": PMC.CHECK_VERSION, "to_metres": PMC.DEFAULT_TO_METRES,
                "ai": None, "assembly_connection": "bonded", "retries": 0, "threads": PRODUCT_MESH_THREADS,
                # the budget THIS call runs under, unscaled: a `timeout` recorded under the input's short budget is
                # not an answer to the handoff's longer question, so the two must not share a cache key
                "budget_s": PRODUCT_DELIVER_TIMEOUT_S if delivering() else PRODUCT_TIMEOUT_S,
                "pass_rule": "exit 0, quality.json written, no fatal, valid is not False"}

    def run(self, pool: WorkerPool, step_path: str, *, timeout_s: float) -> MemberResult:
        """One pass within the SMALLER of the panel's (possibly wall-clipped) `timeout_s` and the product's own
        budget (`product_timeout_s`)."""
        timeout_s = min(float(timeout_s), product_timeout_s())
        payload = {"step": str(step_path), "timeout_s": inner_timeout_s(timeout_s), "to_metres": PMC.DEFAULT_TO_METRES,
                   "threads": PRODUCT_MESH_THREADS}
        return member_result(self.name, pool.call(self.fn_name, payload, timeout_s=timeout_s))


def product_timeout_s() -> float:
    """The product pass's budget for the current file, x its budget scale: `limits.PRODUCT_TIMEOUT_S` on the input and
    `limits.PRODUCT_DELIVER_TIMEOUT_S` on the delivered output (`verdict.wall.delivering`).

    THE TWO ARE DIFFERENT QUESTIONS. On the input the budget bounds what a BROKEN part may spend before the search has
    started, and 600 s is what that measured. At the handoff the pass runs once, nothing follows it, and its answer is
    the customer's answer - so the budget there is sized by what Hexera's own pass actually needs (the product allows
    one pass 13,800 s; `limits.PRODUCT_DELIVER_TIMEOUT_S` carries the measurement). The file wall still clips it
    (`run` takes the smaller of the panel's budget and this one), so this is a ceiling, never a promise."""
    return (PRODUCT_DELIVER_TIMEOUT_S if delivering() else PRODUCT_TIMEOUT_S) * member_scale()


__all__ = ["MESH_FAILED_KIND", "NAME", "PLAN_FAILED_KIND", "ProductFEA", "member_result", "product_timeout_s"]
