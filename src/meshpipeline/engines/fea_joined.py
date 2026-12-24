# Responsibility: How the parts of an assembly are joined IN THE FINISHED MESH, measured on it: for every pair of parts that shares nodes, is tied, is in contact, or meets without being joined - the way, the place, the faces, the shared nodes and area, and who set it (the user, Opus, or nobody: the default). Said short for Opus, and as plain sentences for the user's list with the delivery.
# Boundaries: it reads the nodes, the joints as written and the engineer's commands; it meshes nothing, joins nothing and advises nothing. The mesh is the truth: two parts share nodes where their elements do, whatever a command asked for.
# Collaborates with: engines/fea_engineer_joints.py (the pairs that meet, the parted mesh, the joints), engines/fea_engineer.py (the delivery's files and the user's list), engineer/session.py (the build's facts and the delivery's), engineer/asked_built.py (a joints command against the mesh).
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np

#: how two parts are joined in the mesh
GLUED, TIED, CONTACT, APART = "glued", "tied", "contact", "not joined"
#: what each is, in the words Opus and the report read
WAYS = {GLUED: "they share their nodes: one glued piece there", TIED: "tied: held together as if glued, each with its own nodes",
        CONTACT: "a contact pair: each has its own nodes, they can slide and separate", APART: "nothing joins them"}
#: who set it
USER, OPUS, NOBODY = "the user", "Opus", "nobody (the default)"
#: what a set_joints command asks for, as the mesh shows it (a bonded pair is one piece, or tied where a gap lies between)
_MEETS = {"bonded": (GLUED, TIED), "tie": (TIED,), "contact": (CONTACT,)}
_ASKED = {"bonded": "bonded", "tie": "a tie", "contact": "contact"}
#: this many pairs are each told whole to Opus; the rest are named by how they are joined and who set it
WHOLE = 12
#: the user's list says up to this many pairs of one sort in a sentence each, more in one sentence that names them
EACH = 3
#: how many pairs that one sentence names (the report's table has every pair)
NAMED = 20
#: the key the rows are kept under in the build's joints and in quality.json's assembly
ROWS = "joined"


# ------------------------------------------------------------------------------------------------------- the measure
def shared_nodes(elements: Any, part: Any) -> dict[tuple[int, int], np.ndarray]:
    """{(p, q): the node numbers elements of both parts hold}, p < q. `elements` may be padded with 0."""
    el, part = np.asarray(elements, np.int64), np.asarray(part, np.int64)
    if not len(el):
        return {}
    big = int(el.max()) + 1
    hi, lo = np.zeros(big, np.int64), np.full(big, np.iinfo(np.int64).max)
    for k in range(el.shape[1]):
        np.maximum.at(hi, el[:, k], part)
        np.minimum.at(lo, el[:, k], part)
    both = hi > lo
    both[0] = False
    row, col = np.nonzero(both[el])
    if not len(row):
        return {}
    wide = int(part.max()) + 1
    key = np.unique(el[row, col] * wide + part[row])
    node, own = key // wide, key % wide
    _n, at, count = np.unique(node, return_index=True, return_counts=True)
    pairs: list[tuple[np.ndarray, np.ndarray]] = []
    for c in np.unique(count).tolist():
        first = at[count == c]
        for i in range(c):
            for j in range(i + 1, c):
                pairs.append((own[first + i] * wide + own[first + j], node[first]))
    which, nodes = np.concatenate([p for p, _n in pairs]), np.concatenate([n for _p, n in pairs])
    order = np.lexsort((nodes, which))
    which, nodes = which[order], nodes[order]
    keys, start = np.unique(which, return_index=True)
    return {(int(k) // wide, int(k) % wide): n for k, n in zip(keys, np.split(nodes, start[1:]), strict=True)}


def _corners(rows: Any) -> np.ndarray:
    """A face's triangles, three corners each; a quadrilateral is two."""
    r = np.asarray(rows, np.int64)
    if not len(r):
        return np.zeros((0, 3), np.int64)
    if r.shape[1] != 4:
        return r[:, :3]
    four = r[r[:, 3] > 0]
    return np.concatenate([r[:, :3], four[:, [0, 2, 3]]])


def _spot(points: np.ndarray, weight: np.ndarray | None = None) -> np.ndarray:
    """One of the points, the nearest to their middle: a place on the joint, never in a hole's empty middle."""
    middle = np.average(points, axis=0, weights=weight if weight is not None and weight.sum() > 0 else None)
    return points[int(np.argmin(np.linalg.norm(points - middle, axis=1)))]


def _who(c: Mapping[str, Any] | None) -> str:
    from meshpipeline.engineer.controls import FROM_CARD
    if c is None:
        return NOBODY
    src = (c.get("sources") or {}).get("how") or {}
    return USER if src.get("from") in ("user", FROM_CARD) else OPUS


def measured(mesh: Any, plan: Any, prep: Any = None, checked: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every pair of parts that meets, as the finished mesh joins it (the module's head). `prep`: the mesh as the files hold
    it, its contact and tied sides with their own nodes, and the joints written (fea_assembly_deck.Prepared); None for a mesh
    that is written as one, nothing parted. `checked`: the open-joint check's answer on it."""
    from meshpipeline.engines.fea_engineer_joints import OFF, kind_of, part_no

    whole = prep is None
    el, part = (mesh.elements, mesh.element_volume) if whole else (prep.elements, prep.element_part)
    ids, xyz = (mesh.node_ids, mesh.xyz) if whole else (prep.node_ids, prep.xyz)
    glue = shared_nodes(el, part)
    ids, xyz = np.asarray(ids, np.int64), np.asarray(xyz, float)
    row = np.zeros(int(ids.max()) + 1, np.int64)
    row[ids] = np.arange(len(ids))
    X0 = np.asarray(mesh.xyz, float)
    row0 = np.zeros(int(np.asarray(mesh.node_ids).max()) + 1, np.int64)
    row0[np.asarray(mesh.node_ids, np.int64)] = np.arange(len(X0))
    opened = {frozenset(int(str(p).rsplit("_", 1)[-1]) for p in o.get("parts") or [])
              for o in (checked or {}).get("open") or []}
    written: dict[tuple[int, int], list[Any]] = {}
    for j in [] if whole else prep.joints:
        if j.kind in ("tie", "contact"):
            p, q = sorted(int(x) for x in j.parts)
            written.setdefault((p, q), []).append(j)
    met = {(pr.p, pr.q): pr for pr in plan.pairs}
    # (a pair a command names is told also where the two parts meet nowhere: nothing joins them)
    there = set(plan.vols)
    named = {(min(a, b), max(a, b)) for c in plan.cmds for pr in c.get("pairs") or [] if len(pr) == 2
             for a, b in [(part_no(pr[0]), part_no(pr[1]))]
             if a is not None and b is not None and a != b and {a, b} <= there}
    out = []
    for p, q in sorted({*glue, *written, *met, *named}):
        nodes, joints, pr = glue.get((p, q)), written.get((p, q)) or [], met.get((p, q))
        how, c = kind_of(plan.cmds, p, q, bool(pr is not None and pr.shared) or nodes is not None)
        ways = [*([GLUED] if nodes is not None else []), *([TIED] if any(j.kind == "tie" for j in joints) else []),
                *([CONTACT] if any(j.kind == "contact" for j in joints) else [])] or [APART]
        r: dict[str, Any] = {"parts": [f"P{p}", f"P{q}"], "joined": ways[0], **({"also": ways[1:]} if ways[1:] else {}),
                             "set_by": _who(c), **({"command": str(c.get("id") or "set_joints"), "asked": how} if c else {})}
        if nodes is not None:
            r["shared_nodes"] = int(len(nodes))
            r["at_mm"] = _spot(xyz[row[nodes]])
            # (its faces and their area where the whole joint is one piece; parted sides that still share a line have none)
            if pr is not None and pr.shared and (whole or how == "bonded"):
                tri = np.concatenate([_corners(mesh.faces[t]) for t in pr.shared])
                a, b, d = (X0[row0[tri[:, k]]] for k in range(3))
                area = 0.5 * np.linalg.norm(np.cross(b - a, d - a), axis=1)
                r.update(faces=[f"F{t}" for t in pr.shared], area_mm2=round(float(area.sum()) * plan.mm ** 2, 4),
                         at_mm=_spot((a + b + d) / 3.0, area))
        elif joints:
            on = np.concatenate([np.asarray(j.sides[0].nodes, np.int64) for j in joints])
            if len(on):
                r["at_mm"] = _spot(xyz[row[on]])
        elif pr is not None and pr.near.get(p):
            r["at_mm"] = _spot(X0[row0[np.concatenate([_corners(mesh.faces[t]) for t in pr.near[p]]).ravel()]])
        if "at_mm" in r:
            r["at_mm"] = [round(float(v) * plan.mm, 4) for v in r["at_mm"]]
        if pr is not None and pr.gap and "faces" not in r:
            r["gap_mm"] = round(float(pr.gap[1]) * plan.mm, 4)
        if pr is not None and "faces" not in r:
            fs = sorted({*pr.shared, *(t for v in pr.near.values() for t in v)})
            if fs:
                r["faces"] = [f"F{t}" for t in fs]
        if TIED in ways and frozenset((p, q)) in opened:
            r["tie_holds_nothing"] = True
        if c is not None and how != OFF and (GLUED in ways and how != "bonded" or not set(ways) & set(_MEETS[how])):
            r["not_as_asked"] = True
        out.append(r)
    return sorted(out, key=_first)


def _first(r: Mapping[str, Any]) -> tuple:
    """Glued though something else was set, then glued without anyone asking, then where nothing holds two parts that touch or
    were to be joined; the rest after."""
    way, by = r["joined"], r["set_by"]
    rank = (0 if way == GLUED and r.get("not_as_asked") else 1 if way == GLUED and by == NOBODY else
            2 if r.get("not_as_asked") or r.get("tie_holds_nothing") or (way == APART and r.get("gap_mm") == 0) else
            3 + (GLUED, TIED, CONTACT, APART).index(way))
    return rank, by == USER, [int(str(p)[1:]) for p in r["parts"]]


# --------------------------------------------------------------------------------------------------------- the names
def names_of(parts: Iterable[Mapping[str, Any]] | None) -> dict[str, str]:
    """{P3: the part's own name in the CAD}: the last of its path; none where the file gives none."""
    got = {str(p["id"]): re.sub(r"\s+", " ", str(p.get("name") or "").rstrip("/").rsplit("/", 1)[-1]).strip()
           for p in parts or [] if p.get("id")}
    # (one name on every part names none of them)
    return {k: v for k, v in got.items() if v and (len(got) < 2 or set(got.values()) != {v})}


def with_names(rows: Sequence[Mapping[str, Any]], names: Mapping[str, str]) -> list[dict[str, Any]]:
    return [{"parts": r["parts"], **({"names": [names.get(p, "") for p in r["parts"]]} if any(p in names for p in r["parts"])
                                     else {}), **{k: v for k, v in r.items() if k not in ("parts", "names")}} for r in rows]


def _said_as(rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """{P3: how a sentence calls it}: "the washer"; with its number where the file names it as another one, or not at all."""
    name = {p: n for r in rows for p, n in zip(r["parts"], r.get("names") or ("", ""), strict=True)}
    often = list(name.values())
    return {p: f"part {p[1:]}" if not n else f"the {n}" if often.count(n) == 1 else f"the {n} (part {p[1:]})" for p, n in name.items()}


# ------------------------------------------------------------------------------------------- parts that go through each other
def through_said(rows: Sequence[Mapping[str, Any]] | None, names: Mapping[str, str]) -> list[str]:
    """The user's list: the parts whose meshes go through each other in the mesh they get (engineer/parts_through.measured), and
    what the CAD has there."""
    named = with_names(rows or [], names)
    call = _said_as(named)
    out = []
    for r in named:
        who, cad = " and ".join(call[p] for p in r["parts"]), r.get("in_the_cad_mm")
        does = f"{who[0].upper()}{who[1:]} go through each other in the mesh, {_n(r['depth_mm'])} mm at the deepest,{_where(r)}."
        out.append(does + (" Whether they do in the CAD could not be measured." if cad is None else " In the CAD they only touch." if cad == r.get("apart_in_the_cad_mm") == 0 else
                           " In the CAD they do not." if not cad else
                           f" In the CAD they overlap too, by {_n(cad)} mm." if not r.get("mesh_only") else
                           f" In the CAD they overlap by {_n(cad)} mm only.") + (" It was left as it is." if r.get("left_as_is") else ""))
    return out if len(out) <= NAMED else [*out[:NAMED], f"{len(out) - NAMED} more pairs of parts go through each other."]


# ----------------------------------------------------------------------------------------------------------- for Opus
def brief(rows: Sequence[Mapping[str, Any]] | None, names: Mapping[str, str] | None = None) -> dict[str, Any]:
    """The rows as Opus reads them with a finished mesh: the counts, the first ones whole, every other pair named under how it
    is joined and who set it. {} with no pair."""
    if not rows:
        return {}
    rows = with_names(rows, names or {})
    count = {w: sum(1 for r in rows if r["joined"] == w) for w in WAYS}
    unasked = sum(1 for r in rows if r["joined"] == GLUED and r["set_by"] == NOBODY)
    out: dict[str, Any] = {"measured_on": "this finished mesh", "pairs": len(rows), **{k: n for k, n in count.items() if n},
                           **({"glued_and_nobody_asked": unasked} if unasked else {}),
                           "means": {w: WAYS[w] for w, n in count.items() if n}, "rows": list(rows[:WHOLE])}
    if rows[WHOLE:]:
        groups: dict[tuple[str, str], list[str]] = {}
        for r in rows[WHOLE:]:
            groups.setdefault((r["joined"], r["set_by"]), []).append("+".join(r["parts"]))
        out["the_other_pairs"] = [{"joined": w, "set_by": by, "pairs": got} for (w, by), got in groups.items()]
        out["every_pair_whole"] = "the build's mesh_facts.json, joints.joined"
    return out


# ------------------------------------------------------------------------------------------------------- for the user
def _n(v: Any) -> str:
    v = float(v) + 0.0
    return f"{v:.0f}" if abs(v) >= 1000 else f"{v:.3g}"


def _where(r: Mapping[str, Any]) -> str:
    at = r.get("at_mm")
    return "" if not at else " around x {}, y {}, z {} mm".format(*(_n(v) for v in at))


def _by(r: Mapping[str, Any]) -> str:
    """Who set it, as a sentence of its own."""
    if r.get("not_as_asked"):
        return f" {'You asked for' if r['set_by'] == USER else 'Opus had set'} {_ASKED.get(str(r.get('asked')), 'something else')} here."
    if r["set_by"] == NOBODY:
        return "" if r["joined"] == APART else " Nobody asked for this: it is what parts that touch get when nothing is set."
    return " You asked for this." if r["set_by"] == USER else " Opus set this."


def _way(r: Mapping[str, Any]) -> str:
    """What the mesh does there, as the end of a sentence about both parts."""
    if r["joined"] == GLUED:
        some = "" if r.get("area_mm2") else f" {r['shared_nodes']:,} of"
        area = f" ({_n(r['area_mm2'])} mm² of shared face)" if r.get("area_mm2") else ""
        rest = "".join(f" The rest of where they meet is {'tied' if w == TIED else 'in contact'}." for w in r.get("also") or [])
        return f"share{some} their nodes{_where(r)}{area}: they act as one glued piece there.{rest}"
    if r.get("tie_holds_nothing"):
        return f"have a tie{_where(r)} that holds no node: nothing joins them there."
    gap = f" across a gap of {_n(r['gap_mm'])} mm" if r.get("gap_mm") else ""
    if r["joined"] == TIED:
        return f"are tied{_where(r)}{gap}: the tie holds them together as if glued."
    if r["joined"] == CONTACT:
        return f"are in contact{_where(r)}{gap}: they can slide and separate there."
    return f"are {_n(r['gap_mm'])} mm apart{_where(r)} and are not joined." if r.get("gap_mm") else \
        f"touch{_where(r)} and are not joined: nothing holds them together there." if r.get("at_mm") else "are not joined."


#: more pairs of one sort than EACH, in one sentence: "<n> pairs of parts <this>"
_MANY = {GLUED: "share their nodes where they meet: each pair acts as one glued piece there", TIED: "are tied: the tie holds "
         "them together as if glued", CONTACT: "are in contact: they can slide and separate", APART: "are not joined"}


def said(rows: Sequence[Mapping[str, Any]] | None) -> list[str]:
    """The user's list: how the parts are joined in the mesh they get, whatever Opus writes - a sentence for a pair, or for
    several of the same sort at once; the ones glued without anyone asking first."""
    call = _said_as(rows or [])
    groups: dict[tuple, list[Mapping[str, Any]]] = {}
    for r in rows or []:
        groups.setdefault((r["joined"], r["set_by"], r.get("asked") if r.get("not_as_asked") else None,
                           bool(r.get("tie_holds_nothing"))), []).append(r)
    out = []
    for (way, *_k, empty), got in groups.items():
        pairs = [" and ".join(call[p] for p in r["parts"]) for r in got]
        if len(got) <= EACH:
            out += [f"{who[0].upper()}{who[1:]} {_way(r)}{_by(r)}" for who, r in zip(pairs, got, strict=True)]
            continue
        more = f"; and {len(got) - NAMED} more pairs (the Mesh report lists every one)" if len(got) > NAMED else ""
        does = "have a tie that holds no node: nothing joins them there" if empty else _MANY[way]
        out.append(f"{len(got)} pairs of parts {does}.{_by(got[0])} They are: {'; '.join(pairs[:NAMED])}{more}.")
    return out


__all__ = ["APART", "CONTACT", "GLUED", "NOBODY", "OPUS", "ROWS", "TIED", "USER", "WAYS", "brief", "measured", "names_of",
           "said", "shared_nodes", "through_said", "with_names"]
