# Responsibility: A build's check list worked out from what it carries (application/build_checks): Hexera's default
#   limits, the route of a build, each check spec judged on the build's facts, Opus's list made into specs, and the
#   build's own study-limit checks judged again.
# Boundaries: pure (the cell ceiling is the setting's, read at each call). The ledger reads and writes stay in
#   application/build_checks (specs_for, check_build, recheck_part), which imports these names back.
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

OPS = ("<=", ">=", "<", ">", "==")
#: a value this close to its limit (relative) is AT the limit: inside it, as every Hexera limit reads it
AT_LIMIT = 1e-9

#: the facts a check can read, in the words a user reads: key -> (name, unit, viewer measure that shows it or None).
#: Facts another package adds (A1's) are accepted too when a build carries them; these are the ones with words.
FIELDS: dict[str, tuple[str, str, str | None]] = {
    "cells": ("Cells", "", None),
    "nodes": ("Nodes", "", None),
    "worst_shape": ("Worst shape", "", None),
    "under_floor": ("Cells under the shape floor", "", None),
    "base_size_mm": ("Base size", "mm", "size"),
    "growth": ("Growth", "", None),
    "layers": ("Layers", "", "layers"),
    "first_layer_mm": ("First layer", "mm", "first_layer_mm"),
    "size_min_mm": ("Smallest cell", "mm", "size"),
    "size_median_mm": ("Median cell", "mm", "size"),
    "size_max_mm": ("Largest cell", "mm", "size"),
    "layer_cover_pct": ("Layer cover on walls", "%", "layers"),
    "y_plus_est_max": ("Highest y+ estimate", "", "y_plus_est"),
    "cad_gap_max_mm": ("Distance to CAD", "mm", "cad_gap_mm"),
    "cells_across_min": ("Cells across the narrowest passage", "", None),
    "seconds": ("Build time", "s", None),
}

def default_limits() -> tuple[tuple[str, str, float, str, str], ...]:
    """HEXERA'S OWN LIMITS, given to Opus as facts (it decides which apply) and used as a build's list only while the
    part has none: (field, op, limit, which routes, where the number comes from). The cell ceiling is the setting's
    (settings/policy.CELL_BUILD_WITHOUT_ASKING, read each time), never a copy of it."""
    import meshpipeline.settings.policy as polcfg
    most = int(polcfg.CELL_BUILD_WITHOUT_ASKING)
    return (("cells", "<=", most, "cfd",
             f"a flow mesh is built up to {most:,} cells without asking the user (CELL_BUILD_WITHOUT_ASKING)"),)


#: the engines whose builds are FEA or shell meshes, by name prefix (the rest are flow meshes) - unless the build
#: itself is a flow build (route_of `flow`: a typed gmsh CFD run records engine "gmsh")
FEA_ENGINES = ("gmsh", "fea", "shell", "netgen_fea", "tetwild")


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def route_of(engine: str | None, *, flow: bool = False) -> str:
    """The build's route: "cfd" for a flow build (`flow`: the build's own record says it is one, whatever its engine -
    a typed gmsh CFD build records engine "gmsh"), else by the engine's name ("" with no engine)."""
    e = str(engine or "").lower()
    if not e:
        return ""
    if flow:
        return "cfd"
    return "fea" if any(e.startswith(f) for f in FEA_ENGINES) else "cfd"


def is_flow_build(build: Any) -> bool:
    """The build is a flow mesh by its own record: the ledger lists the "Boundary layers" step on a flow build only
    (build_ledger_record.steps_of, whose `flow` is the run's purpose - build_ledger_db), built or not."""
    from meshpipeline.application.build_ledger_record import STEP_NAMES
    layers = dict(STEP_NAMES)["layers"]
    return any(str(_get(st, "name") or "") == layers for st in _get(build, "steps") or ())


def defaults_for(engine: str | None, *, flow: bool = False) -> list[dict]:
    """Hexera's own limits that apply to a build of this engine (a flow build: `flow`), as check specs."""
    r = route_of(engine, flow=flow)
    return [{"name": FIELDS.get(f, (f,))[0], "field": f, "op": op, "limit": lim,
             "measure": FIELDS.get(f, (None, None, None))[2]}
            for f, op, lim, routes, _why in default_limits() if r and r in routes.split(",")]


def default_facts() -> list[dict]:
    """Hexera's own limits in words, for Opus (it decides which apply)."""
    return [{"field": f, "op": op, "limit": lim, "routes": routes, "why": why}
            for f, op, lim, routes, why in default_limits()]


def _passes(value: float, op: str, limit: float) -> bool:
    at = abs(value - limit) <= AT_LIMIT * max(1.0, abs(limit))
    if op == "<=":
        return value <= limit or at
    if op == ">=":
        return value >= limit or at
    if op == "<":
        return value < limit and not at
    if op == ">":
        return value > limit and not at
    return at


def evaluate(specs: Iterable[Mapping], facts: Mapping | None) -> list[dict]:
    """Each check spec ({name, field, op, limit, measure?}) against the build's facts: {name, field, op, limit, value,
    result, measure}. A fact the build does not carry as a number gives value None and `not_measured`."""
    facts = facts or {}
    out = []
    for s in specs:
        field = str(s.get("field") or "")
        op = str(s.get("op") or "")
        limit = _num(s.get("limit"))
        if not field or op not in OPS or limit is None:
            continue
        value = _num(facts.get(field))
        result = "not_measured" if value is None else ("passed" if _passes(value, op, limit) else "failed")
        lim = int(limit) if float(limit).is_integer() and abs(limit) < 2**53 else limit
        val = None if value is None else (int(value) if float(value).is_integer() and abs(value) < 2**53 else value)
        out.append({"name": str(s.get("name") or FIELDS.get(field, (field,))[0]), "field": field, "op": op,
                    "limit": lim, "value": val, "result": result,
                    "measure": s.get("measure") if s.get("measure") is not None else FIELDS.get(field, (0, 0, None))[2]})
    return out


def clean_specs(raw: Any, known: Iterable[str] = ()) -> tuple[list[dict], list[str]]:
    """Opus's check list made into specs: (the specs kept, a plain sentence for each one refused). A field must be
    one a build can carry (FIELDS, or `known`: the facts the part's builds have)."""
    ok_fields = set(FIELDS) | {str(k) for k in known}
    kept, said = [], []
    for i, c in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(c, Mapping):
            said.append(f"check {i + 1} is not a check")
            continue
        field, op, limit = str(c.get("field") or ""), str(c.get("op") or ""), _num(c.get("limit"))
        if field not in ok_fields:
            said.append(f"no build carries '{field}': use one of {', '.join(sorted(ok_fields))}")
            continue
        if op not in OPS:
            said.append(f"'{op}' is not a comparison: use one of {' '.join(OPS)}")
            continue
        if limit is None:
            said.append(f"the check on {field} has no number for its limit")
            continue
        name = str(c.get("name") or "").strip() or FIELDS.get(field, (field,))[0]
        spec = {"name": name[:80], "field": field, "op": op, "limit": limit}
        meas = c.get("measure") if isinstance(c.get("measure"), str) and c.get("measure") else FIELDS.get(
            field, (0, 0, None))[2]
        spec["measure"] = meas
        kept.append(spec)
    return kept, said


def _as_checks(rows: list[dict]) -> list:
    """The contract's Check models when the contract is there, else the dicts (same fields)."""
    try:
        from meshpipeline.contracts.workspace import Check
        return [Check(**r) for r in rows]
    except Exception:  # noqa: BLE001 - before A1's contract lands the dicts are the same shape
        return rows


#: the name a study's own limit carries as a check (application/study_workers.check_study_build, package 04)
STUDY_LIMIT = " (study limit)"


def _study_specs(build: Any, rows: list[dict]) -> list[dict]:
    """The build's study-limit checks as specs, so a re-check judges them again on the build's facts instead of
    dropping them (the part's list does not hold them). One the part's list now checks the same way is not repeated."""
    have = {(r.get("field"), r.get("op"), float(r["limit"])) for r in rows
            if isinstance(r.get("limit"), (int, float)) and not isinstance(r.get("limit"), bool)}
    out: list[dict] = []
    for c in _get(build, "checks") or []:
        name, field, op, limit = (_get(c, k) for k in ("name", "field", "op", "limit"))
        if not (str(name or "").endswith(STUDY_LIMIT) and field and op in OPS
                and isinstance(limit, (int, float)) and not isinstance(limit, bool)):
            continue
        if (field, op, float(limit)) in have:
            continue
        have.add((field, op, float(limit)))
        out.append({"name": str(name), "field": str(field), "op": str(op), "limit": limit,
                    "measure": _get(c, "measure")})
    return out


def check_rows(build: Any, own: list) -> list[dict]:
    """NEW TEXT (a thin pure wrapper, not moved): exactly what check_build computes for `build` once specs_for has read
    the part's own list `own` - the engine and the flow read first, as check_build's call reads them, then the part's
    list or Hexera's defaults for the route, judged on the build's facts, then the build's study-limit checks."""
    engine, flow = _get(build, "engine"), is_flow_build(build)
    specs = own if own else defaults_for(engine, flow=flow)
    facts = _get(build, "facts") or {}
    rows = evaluate(specs, facts)
    rows += evaluate(_study_specs(build, rows), facts)
    return rows


def stored_checks(rows: list[dict]) -> list[dict]:
    """NEW TEXT (a thin pure wrapper, not moved): what the ledger stores for `set_checks(sid, n, _as_checks(rows))`
    (build_ledger_db.aset_checks): each Check model dumped as JSON, or each row as a dict when any row is no Check."""
    return [c.model_dump(mode="json") if hasattr(c, "model_dump") else dict(c) for c in _as_checks(rows)]


__all__ = ["FIELDS", "OPS", "STUDY_LIMIT", "check_rows", "clean_specs", "default_facts", "default_limits",
           "defaults_for", "evaluate", "is_flow_build", "route_of", "stored_checks"]
