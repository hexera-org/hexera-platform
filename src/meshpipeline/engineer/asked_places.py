# Responsibility: The element size at a place, measured where that size was asked: by volume in a body, by area on a face or a wall, by length on an edge, leaving out the places inside it where a finer size was asked or needed and the way back from them. And which places those are, from a build's own commands and rules.
# Boundaries: reads a built mesh's arrays (engineer/mesh_facts); it meshes nothing and judges nothing: Opus does, with what was left out said beside the number.
# Collaborates with: engineer/mesh_facts.py (the arrays), engineer/acceptance.py (an asked line), engineer/size_rows.py (a command's row), the routes (each writes `finer` on its facts), engines/bodyfit/size_rules.py (the hex core wall's own rules).
from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np

from meshpipeline.engineer import fix_args as FA
from meshpipeline.engines import cell_ways
from meshpipeline.engines.cell_size import middle
from meshpipeline.engines.region_size import outside

#: a size asked within this share of another is the same size (the tolerance the rows call "landed": size_rows.LAND_TOL)
SAME = 0.05
#: a place's two sides on a flow mesh, as they are said
SIDES = {"wall": "the wall there", "fluid": "the cells there"}
#: how each pool of elements is weighed
BY = {"volume": "volume", "surface": "area", "line": "length"}


def _named(ref: Any) -> str:
    kind = next((k for k in ("box", "sphere", "cylinder", "cone", "point") if isinstance(ref, dict) and k in ref), None)
    return f"a {kind}" if kind else str(ref)


def places_changed(c: dict[str, Any]) -> tuple[list[Any], float | None, float | None]:
    """The places one spot fix, wall fix or rework changes, with the size it asks there (mm), or how many times the size it
    had (`factor`)."""
    if c.get("op") != "rework":
        return (list(c.get("where") or []) if c.get("op") == "size" else FA.refs(c)), c.get("size_mm"), None
    at, args = c.get("where") or {}, c.get("args") or {}
    return [*(at.get("faces") or []), *(at.get("places") or []), *([at] if "box" in at or "point" in at else [])], \
        args.get("size_mm"), args.get("factor")


def finer(controls: Sequence[dict[str, Any]], scene: dict[str, Any], slope: float, *, needed: Sequence[dict[str, Any]] = (),
          scale: float = 1.0, wall: bool = False) -> list[dict[str, Any]]:
    """The places a build's commands (`controls`) and its own rules (`needed`: [{faces, size_mm, why}]) give a size of
    their own, as a mesh's facts keep them: {id, said, near, slope, reach, start, then, refs, within, not_on, only | expression}
    (`then`: how a grading's far size grows on past its reach; `not_on`: places sized by name, which it leaves alone; `only`: the
    one kind of elements it is a finer place for). Sizes grow
    away from a place by `slope` mm a mm (a growth of 1.3 is 0.3); `scale`: every size's, for a count asked. `wall`: a flow
    mesh, where a size on the whole body is the wall's own and no place in it."""
    shared = {str(p["id"]): [f["id"] for f in scene.get("faces") or [] if len(f.get("parts") or []) > 1
                             and p["id"] in f["parts"]] for p in scene.get("parts") or []}
    every = [f["id"] for f in scene.get("faces") or []]
    rows: list[dict[str, Any]] = []

    def add(cid: Any, said: str, near: float, refs: list[Any], *, rate: float = slope, reach: float | None = None,
            **more: Any) -> None:
        if refs:
            rows.append({"id": cid, "said": said, "near": near * scale, "slope": rate * scale, "refs": refs,
                         **({"reach": reach} if reach is not None else {}), **more})

    for c in controls:
        op, cid = c.get("op"), c.get("id")
        try:
            if op in ("size", "fix_spot", "fix_wall", "rework"):
                refs, size, factor = places_changed(c)
                if wall and size is not None and "all" in map(str, refs):
                    # (the wall's own size, and no place in it: in the fluid it is the finer place the cells grow away from)
                    add(cid, f"{float(size):g} mm on the wall", float(size), ["wall"], only="volume")
                refs = [r for r in refs if str(r) != "all"]
                if size is None and factor is not None and float(factor) < 1.0:
                    # (finer than it was there, by what is not known here: the place itself, without a way back from it)
                    add(cid, f"{float(factor):g} times the size it had at {', '.join(map(_named, refs[:4]))}", 0.0, refs, reach=0.0)
                if size is None:
                    continue
                size = float(size)
                beside: dict[str, Any] = {"beside": [f for r in refs for f in shared.get(str(r), [])]}
                add(cid, f"{size:g} mm at {', '.join(map(_named, refs[:4]))}{' …' if len(refs) > 4 else ''}", size, refs,
                    **(beside if beside["beside"] else {}))
            elif op == "graded_size":
                near, far, over = float(c["near_mm"]), float(c["far_mm"]), float(c["over_mm"])
                refs = [x for r in c.get("from") or [] for x in (([] if wall else every) if str(r) == "all" else [r])]
                within = [str(r) for r in c.get("within") or []]
                over = over if within else max(over, abs(far - near) / max(slope, 1e-6))
                add(cid, f"{near:g} mm at {', '.join(map(_named, refs[:4]))}{' …' if len(refs) > 4 else ''} going to {far:g} mm",
                    near, refs, rate=(far - near) / max(over, 1e-9), reach=over, start=float(c.get("start_mm") or 0.0),
                    **({"within": within} if within else {} if wall or far < near else {"then": slope * scale}))
            elif op == "expression_size":
                rows.append({"id": cid, "said": "its formula's finer sizes", "expression": str(c["expression"]), "scale": scale,
                             "within": [str(r) for r in c.get("within") or []]})
        except (KeyError, TypeError, ValueError):
            continue
    # (one row a size, in steps of SAME: a part of a thousand small faces asks a few sizes, not a thousand)
    steps: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for n in needed:
        steps.setdefault((str(n.get("why")), math.floor(math.log(max(float(n["size_mm"]), 1e-9)) / SAME)), []).append(n)
    for (why, _k), ns in steps.items():
        kept = sorted({str(e) for n in ns for e in n.get("not_on") or []})
        add(None, why, min(float(n["size_mm"]) for n in ns), [f for n in ns for f in n["faces"]], **({"not_on": kept} if kept else {}))
    return rows


class Pool:
    """Some elements of one kind (volume, surface or line) of a built mesh: centres, sizes, how much of the mesh each is,
    and the part, face or edge each is of."""

    def __init__(self, kind: str, C, H, W, O):
        self.kind, self.C, self.H, self.W, self.O = kind, np.asarray(C, float), np.asarray(H, float), np.asarray(W, float), np.asarray(O)
        #: a mesh of plane elements: (points, every element's corners), and which of those each of these is
        self.plane: tuple[np.ndarray, np.ndarray] | None = None
        self.E: np.ndarray | None = None

    def of(self, on: np.ndarray) -> Pool:
        got = Pool(self.kind, self.C[on], self.H[on], self.W[on], self.O[on])
        if self.plane is not None and self.E is not None:
            got.plane, got.E = self.plane, self.E[on]
        return got

    def ways(self) -> dict[str, Any] | None:
        """The size in the two directions of its quadrangles (engines/cell_ways), where one number is not true of both."""
        if self.plane is None or self.E is None:
            return None
        X, corners = self.plane
        its = corners[np.unique(self.E[self.E >= 0])]
        return cell_ways.of(X, its[its[:, 3] >= 0], its[its[:, 3] < 0][:, :3])

    def middle(self, share: float = 0.5) -> float:
        """The size half of it (by volume, area or length) is finer than."""
        return middle(self.H, self.W, share)


def _asked_here(row: dict[str, Any], pool: Pool, mesh, under: float, region: bool = False) -> np.ndarray:
    """Which of a pool's elements this row asks a size under `under` for. `region`: the place measured is one in space, and the whole
    wall's own size is another ask on the wall in it."""
    out = np.zeros(len(pool.H), bool)
    if row.get("only") and pool.kind != row["only"]:
        return ~out if region and float(row["near"]) < under else out
    within = {str(p) for p in row.get("within") or []}
    on = mesh.in_parts(pool, within) if within else ~out
    if not on.any():
        return out
    if row.get("expression"):
        from meshpipeline.engineer.formula import FormulaError, evaluate
        try:
            v = evaluate(row["expression"], pool.C[on]) * float(row.get("scale") or 1.0)
        except (FormulaError, ArithmeticError, TypeError, ValueError):
            return out
        out[on] = np.isfinite(v) & (v < under)
        return out
    near, slope, start = float(row["near"]), float(row["slope"]), float(row.get("start") or 0.0)
    reach = float(row["reach"]) if row.get("reach") is not None else math.inf
    rises = slope > 0
    if near >= under and rises:
        return out
    # the way back from the place counts with it, up to where the size asked is this one again
    far = start + min(reach, (under - near) / slope if rises else math.inf)
    ends = near + slope * reach if math.isfinite(reach) else math.inf
    if row.get("then") and ends < under:
        far, rises = start + reach + (under - ends) / float(row["then"]), True
    d = np.full(int(on.sum()), math.inf)
    P = pool.C[on]
    for r in row["refs"]:
        if isinstance(r, dict):
            d = np.minimum(d, outside(r, P))
    named = {str(r) for r in row["refs"] if not isinstance(r, dict)}
    if named:
        d[mesh.is_of(pool, named)[on]] = 0.0
        at = mesh.points_of(named | set(map(str, row.get("beside") or [])), pool)
        if len(at):
            from scipy.spatial import cKDTree
            left = d > 0
            d[left] = np.minimum(d[left], cKDTree(at).query(P[left], distance_upper_bound=far if math.isfinite(far) else np.inf)[0])
    out[on] = (d < far) | (d <= 0) if rises else (near + slope * np.clip(d - start, 0.0, reach) < under) & np.isfinite(d)
    return out & ~mesh.is_of(pool, set(row["not_on"])) if row.get("not_on") else out


def measured(mesh, refs: Sequence[Any], asked: float | None = None, *, but: Sequence[str] = ()) -> dict[str, Any] | None:
    """The one size at `refs` where it was asked (`sides`). Places of different kinds in one ask are told by the kind with the most
    elements; on a flow mesh a place holds its cells and the wall in it, one size was asked of both, and the one further off it is told,
    with both numbers beside (`sides`)."""
    got = sides(mesh, refs, asked, but=but)
    if len(got) < 2:
        return got[0] if got else None
    if not getattr(mesh, "wall", False):
        return max(got, key=lambda g: g["count"])
    main = max(got, key=lambda g: (abs(math.log(g["mm"] / asked)) if asked and g["mm"] > 0 else 0.0, g["count"]))
    return {**main, "sides": {g["of"]: g["mm"] for g in got}}


def sides(mesh, refs: Sequence[Any], asked: float | None = None, *, but: Sequence[str] = ()) -> list[dict[str, Any]]:
    """The size at `refs` where it was asked, for each kind of element there: [{of, mm, by, count, one_by_one (the middle of its elements counted),
    two_ways (its quadrangles' two sizes, where `mm` is true of neither: engines/cell_ways), left_out_pct, left_out: [{id, said, pct}], mm_everywhere}], empty where nothing was built. `asked` (mm): what any finer place is told from; None: the size most of the place has; 0:
    everything counts.
    `but`: parts with a size of their own, no part of the rest. When all of it is finer than asked, all of it is measured,
    and `all_finer` says so; and when the mesher's own rules, which nobody asked for, made more of it finer than is left at
    its size, all of it is measured too (`mostly_finer`: the size on what is left). The size asked on
    an eighth of a wall is no wall of that size over the rest its edge rule made four times finer."""
    pools: dict[str, tuple[Pool, np.ndarray]] = {}
    for r in refs:
        for pool, on in mesh.pools(r, but if str(r) == "all" else ()):
            was = pools.get(pool.kind)
            pools[pool.kind] = (pool, on if was is None else on | was[1])
    got: list[dict[str, Any]] = []
    slope = float(mesh.facts.get("grows") or 0.0)
    region = bool(refs) and all(isinstance(r, dict) for r in refs)
    for pool, on in pools.values():
        its = pool.of(on)
        if not len(its.H) or not its.W.sum() > 0:
            continue
        whole = its.middle()
        want = whole if asked is None else float(asked)
        left, by = np.zeros(len(its.H), bool), []
        for row in (mesh.facts.get("finer") or []) if want > 0 else []:
            new = np.flatnonzero(~left)
            if not len(new):
                break
            hit = new[_asked_here(row, its.of(new), mesh, want * (1.0 - SAME), region)]
            if len(hit):
                left[hit] = True
                by.append({"id": row.get("id"), "said": row.get("said"), "pct": 100.0 * float(its.W[hit].sum() / its.W.sum())})
        # (a face or edge given a coarser size of its own is no place of this ask either)
        for row in (mesh.facts.get("finer") or []) if want > 0 and asked is not None else []:
            own = {str(r) for r in row.get("refs") or [] if str(r)[:1] in "FE"} if row.get("id") and float(row.get("near") or 0.0) > want * (1.0 + SAME) else set()
            hit = np.flatnonzero(mesh.is_of(its, own) & ~left) if own and not own & {str(r) for r in refs} else []
            if len(hit):
                left[hit] = True
                by.append({"id": row["id"], "said": row.get("said"), "pct": 100.0 * float(its.W[hit].sum() / its.W.sum()), "coarser": True})
        for why, on_rule in mesh.ruled(its, want * (1.0 - SAME), slope):
            hit = np.flatnonzero(on_rule & ~left)
            if len(hit):
                left[hit] = True
                by.append({"id": None, "said": why, "pct": 100.0 * float(its.W[hit].sum() / its.W.sum())})
        rest = its if left.all() else its.of(~left)
        kept = 100.0 * float(its.W[~left].sum() / its.W.sum())
        mostly = {} if left.all() or sum(b["pct"] for b in by if not b["id"]) <= kept else {"mostly_finer": rest.middle()}
        rest = its if mostly else rest
        merged: dict[tuple[Any, Any], float] = {}
        for b in by:
            merged[(b["id"], b["said"])] = merged.get((b["id"], b["said"]), 0.0) + b["pct"]
        got.append({"of": {"surface": "wall", "volume": "fluid"}.get(its.kind, its.kind) if getattr(mesh, "wall", False) else its.kind, "mm": rest.middle(), "p10": rest.middle(0.1), "p90": rest.middle(0.9), "mean": float(np.average(rest.H, weights=rest.W)),
                    "by": BY[its.kind], "count": int(len(rest.H)), "one_by_one": float(np.median(rest.H)), "mm_everywhere": whole,
                    "left_out_pct": round(100.0 * float(its.W[left].sum() / its.W.sum()), 1),
                    "left_out": [{"id": i, "said": s, "pct": round(p, 1)} for (i, s), p in sorted(merged.items(), key=lambda kv: -kv[1])],
                    **({"two_ways": two} if (two := rest.ways()) else {}),
                    **({"all_finer": True} if left.all() else {}), **({"coarser_too": True} if any(b.get("coarser") for b in by) else {}), **mostly})
    # (a wall with a finer size of its own all over the region is that ask's, and the region's is its cells')
    kept = [g for g in got if not (region and g["of"] == "wall" and g.get("all_finer"))]
    return kept or got


def both(got: dict[str, Any] | None) -> str:
    """The two sizes of a place whose quadrangles are longer one way ("1.31 mm round it, 2.86 mm along it"), "" where one is true."""
    return cell_ways.words(got["two_ways"]) if got and got.get("two_ways") else ""


def words(got: dict[str, Any] | None) -> str:
    """The two sizes where there are two, with the rows counted round the place; what was left out of the number and why, and the
    other side of a place on a flow mesh, for whoever reads it; "" when there is nothing to add."""
    if two := both(got):
        return "; ".join(w for w in (two, cell_ways.rows_said(got["two_ways"]), words({**got, "two_ways": None})) if w)
    if got and got.get("sides"):
        each = ", ".join(f"{SIDES.get(k, k)} {v:.3g} mm" for k, v in got["sides"].items())
        more = words({**got, "sides": None})
        return each + (f"; the {got['of']} {more}" if more else "")
    if not got or not got["left_out"] or got["left_out_pct"] < 0.5:
        return ""
    why = "; ".join(f"{b['pct']:.0f}% for {b['said']}" + (f" ({b['id']})" if b.get("id") else "") for b in got["left_out"][:4] if b["pct"] >= 0.5)
    other = "other" if got.get("coarser_too") else "finer"
    if got.get("all_finer"):
        return f"{'another' if got.get('coarser_too') else 'a finer'} size was asked or needed on all of it: {why}"
    if got.get("mostly_finer"):
        return (f"measured on all of its {got['by']}: the mesher's own rules, which nobody asked for, made most of it finer ({why}); "
                f"{got['mostly_finer']:.3g} mm on the {100.0 - got['left_out_pct']:.0f}% without a finer size")
    return (f"measured on the {100.0 - got['left_out_pct']:.0f}% of its {got['by']} where no {other} size was asked or needed ({why}); "
            f"{got['mm_everywhere']:.3g} mm with those")
