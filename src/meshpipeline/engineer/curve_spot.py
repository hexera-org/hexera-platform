# Responsibility: CURVING ONTO THE CAD, THE LAST STEP OF A QUADRATIC FEA MESH, AND THE STOP IN IT: the middle nodes go onto the
#   CAD; the elements that fold there keep straight edges, which is part of making them; those further off the part than
#   counts for a gap to the CAD (cad_gap.GAP_SHARE) are told, with place and mm. A curving that fails stops the
#   build: a crash, a mesh that is not all quadratic, an element folded although its edges are straight. So does the first
#   fold when Opus's order command says "stop".
# Owns: the step (run), its stop (Folded) and what is kept of it, the ways on from it and how each is carried out, the check
#   every way is held to: no element folded, the same as curving itself.
# Boundaries: runs inside a gmsh child after the shape passes. It runs no pass of gmsh's of its own accord. A build that goes on from its stop takes the filled mesh of straight elements as it was kept: no face and no volume is
#   meshed again (engineer/filled).
# Collaborates with: engineer/curved.py (the elements, measured and moved), engineer/second_order.py (makes them),
#   engineer/spot.py (the steps before this one), engineer/routes/gmsh_fea.py (the build), contracts/fix_spot.py (the one tool).
from __future__ import annotations

import collections
import dataclasses
import io
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engineer import cad_gap as GAP
from meshpipeline.engineer import curved as CURVED
from meshpipeline.engineer import filled as FILLED
from meshpipeline.engineer import fix_args as FA
from meshpipeline.engineer import second_order as SECOND
from meshpipeline.engineer import spot as SPOT

#: the stop's own mark, the command its answers become, and the step's name to Opus
STAGE, OP, NAME = "curving", "fix_curving", "curving onto the part's faces"
#: a mesh Opus's own script made is curved like any other: a fix here leaves that script in force
AFTER_SCRIPT = True
HOWS, BY = ("straight", "optimise", "script"), ("these", "area", "all")
#: gmsh's own passes for curved elements
PASSES = {"high_order": "HighOrder", "elastic": "HighOrderElastic", "fast_curving": "HighOrderFastCurving"}
#: the kinds of stop that left no curved mesh at all: what goes on from one starts with straight edges
FAILED = ("crash", "quiet", "failed", "empty")
#: a place is told to a tenth of this many mm (curved.Curved._row)
SAME_PLACE_MM = 1e-3
#: where an answer says it is for
PLACE = ("faces", "parts", *FA.PLACE)
FILE, read = SPOT.FILE, SPOT.read


class Folded(SPOT.Stopped):
    """Curving stopped, with every folded element (curved.Curved.places)."""

    def __init__(self, why: str, found: list[dict[str, Any]] | None = None, *, kind: str = "folded", **more: Any):
        found = found or []
        faces = collections.Counter(int(f[1:]) for r in found for f in r["faces"])
        parts = collections.Counter(int(r["part"][1:]) for r in found)
        super().__init__(why, [f for f, _n in faces.most_common()], [p for p, _n in parts.most_common()],
                         [r["at_mm"] for r in found], kind=kind, count=len(found), places=found, more={
                             "stage": STAGE, "they_touch_in_the_cad": None,
                             "folded_on_each_face": {f"F{f}": n for f, n in faces.most_common()}, **more})


# ----------------------------------------------------------------------------------------------------------------- the step
def of(controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in controls or [] if c.get("op") == OP]


def base_of(run_dir: Path, controls: list[dict[str, Any]]) -> Path | None:
    """The build whose curving stopped, when this one only answers it: its filled mesh is the one to go on from."""
    return FILLED.base_of(run_dir, controls, OP)


def refilled(gmsh, job: dict[str, Any], controls: list[dict[str, Any]], result: dict[str, Any]) -> bool:
    """The filled mesh of the build whose curving stopped put back, with everything done to it before it was curved."""
    base = job.get("curve_base")
    if not base or not FILLED.restore(gmsh, Path(base)):
        job.pop("curve_base", None)
        return False
    result["applied"] += FILLED.rows(Path(base), [c for c in controls if c.get("op") in (SPOT.OP, "fix_split", "optimise", "script")])
    result["notes"].append(f"the filled mesh of {Path(base).name} was kept: only its curving was done again")
    return True


def run(gmsh, job: dict[str, Any], controls: list[dict[str, Any]], merges: dict[str, Any] | None, result: dict[str, Any]) -> float | None:
    """The middle nodes put onto the CAD, the few elements that fold there kept straight and told (curved.finish; Opus can ask
    for the stop instead), then Opus's own fixes in its order. Raises Folded when the curving fails: it gives no mesh of all
    the elements, or some are folded after that. Else gives the worst shape. `job`: as the build has it (curve_base: the
    filled mesh was put back from that stop)."""
    out, fixes, base = Path(job["out"]), of(controls), job.get("curve_base")
    if base:
        for f in (SPOT.SURFACE, FILLED.FILE):
            shutil.copyfile(Path(base) / f, out / f)
    else:                           # (before any of it is touched: a program that dies in here leaves it too)
        _keep(gmsh, out)
    kept: dict[str, Any] = {"stages_kept": ["the filled mesh of straight elements"]} if FILLED.kept(out) else {}
    before = str((read(Path(base)) or {}).get("kind")) if base else ""
    if base and before in FAILED:
        result["notes"].append(f"the curving itself failed in {Path(base).name}, so every element here started with straight edges")
    off = _curved(gmsh, None if before in FAILED else merges or {}, kept)
    straight: list[dict[str, Any]] = []
    worst, stop = CURVED.worst(gmsh), folded_is(controls) == "stop"
    if not stop and (off or worst is not None and worst <= 0):
        now = CURVED.Curved(gmsh, off)
        got = now.finish()
        off, straight = now.off, got["places"]
        if far := [r for r in straight if r["off_the_cad_mm"] > GAP.GAP_SHARE * r["size_mm"]]:
            result["notes"].append(_words(got, far, _volumes(gmsh, now.grown(got["was"]))))
    for c in fixes:
        try:
            (said, off), done = fix(gmsh, c, off, cores=int(job.get("machine_cpus") or 1)), True
        except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: said, and the check below holds
            looked = getattr(exc, "looked", False)          # (a script that only read the mesh is no fix that failed)
            said, done = str(exc) if looked else f"it did not run: {exc}", False
            if base and c is fixes[-1]:
                raise Folded(said if looked else f"this fix did not work ({exc}); the filled mesh is as it was before it", kind="fix") from exc
        result["applied"].append({"id": c.get("id"), "op": OP, "done": done, "note": said})
    worst = CURVED.worst(gmsh)
    if not off and (worst is None or worst > 0):
        FILLED.forget(out)
        result["kept_straight"] = straight
        return worst
    now = CURVED.Curved(gmsh, off)
    found, in_all, folded = now.places(), len(now), now.folded()
    why = [f"{folded:,} of {in_all:,} quadratic elements are folded " + ("with their middle nodes on the part's faces" if stop else
           "although the edges of every element that folded on the part's faces are straight") + f": the worst shape (minSICN) is {worst:.3g}, "
           "where 1 is perfect, 0 is flat and below 0 is turned inside out"] if folded else []
    if flat := sum(1 for r in found if r.get("folded_with_straight_edges")):
        why.append(f"{flat:,} of them have no volume with straight edges either" + (
            "" if fixes else ": the filled mesh holds them so, and curving it did not make that"))
    if off:
        ents = [e for e, _n in collections.Counter(r[0] for r in off.values()).most_common()]
        why.append(f"{len(off):,} middle nodes have no place on the part, in {sum(1 for r in found if 'no_place_on' in r):,} of {in_all:,} elements: "
                   f"the curve or face their element is on is further away than half the edge, so they stand on the straight edge "
                   f"({PLACES.words(ents)})")
    raise Folded(("after your fix, " if base else "") + "; ".join(why), found, kind="folded" if folded else "no_place", elements_in_all=in_all, **kept)


def folded_is(controls: list[dict[str, Any]]) -> str:
    """What Opus's order command says of an element that folds on the CAD: "straight" (nothing said) or "stop"."""
    return next((str(c["folded"]) for c in reversed(controls) if c.get("op") == "elements" and c.get("folded")), "straight")


def _curved(gmsh, merges: dict[str, Any] | None, kept: dict[str, Any]) -> dict[int, Any]:
    """The mesh made quadratic (`merges` None: with straight edges, asking the CAD nothing), and whether all of it is."""
    from meshpipeline.engines.gmsh import fea_tiny as TINY
    mesh = gmsh.model.mesh
    n = sum(len(t) for t in mesh.getElements(3)[1])
    try:
        off: dict[int, tuple[str, float, float]] = {}
        if merges is None:
            SECOND.straight(gmsh)
        else:
            off = SECOND.curve(gmsh)
        if merges:
            TINY.curve_midsides(gmsh, merges)
    except Exception as exc:  # noqa: BLE001 - gmsh's own errors are of no other kind: the step failed, and says why
        raise Folded(f"the middle nodes could not be made: {exc}", kind="failed", **kept) from exc
    got = sum(len(mesh.getElementsByType(k)[0]) for k in CURVED.MIDSIDES)
    if got != n:
        raise Folded(f"{got:,} of the {n:,} elements came out quadratic", kind="empty", **kept)
    return off


def _on(rows: list[dict[str, Any]]) -> tuple[collections.Counter, collections.Counter]:
    return collections.Counter(f for r in rows for f in r["faces"]), collections.Counter(r["part"] for r in rows)


def _words(got: dict[str, Any], far: list[dict[str, Any]], volumes: str) -> str:
    """What is told of the elements with straight edges, where some stand further off the part than counts (`far`)."""
    faces, parts = _on(far)
    return (f"{got['elements']:,} of {got['of']:,} quadratic elements would be folded with their middle nodes on the part's faces, so their edges "
            f"are straight; {len(far):,} of them stand further off the CAD than {GAP.GAP_SHARE:g} of their size, up to "
            f"{far[0]['off_the_cad_mm']:.3g} mm at {far[0]['at_mm']} mm: "
            f"on {PLACES.words([f'{f} ({n:,})' for f, n in faces.most_common()]) or 'no face'}; "
            f"in {PLACES.words([f'{p} ({n:,})' for p, n in parts.most_common()])}{volumes}")


def measured(rows: list[dict[str, Any]], facts: dict[str, Any], arrays: dict[str, Any]) -> None:
    """The elements that kept straight edges, on the finished mesh's facts (`kept_straight`) and arrays (every one of them:
    KA where it stands furthest off the part's surface, KG by how many mm, KM its own middle, KH its size, KF and KP the first
    face and the part it is on, KQ its shape)."""
    if not rows:
        return
    faces, parts = _on(rows)
    facts["kept_straight"] = {"elements": len(rows), "off_the_cad_mm": rows[0]["off_the_cad_mm"], "on_each_face": dict(faces.most_common()),
                              "in_each_part": dict(parts.most_common()),
                              "places": [{k: v for k, v in r.items() if k != "middle_mm"} for r in rows[:PLACES.few(len(rows))]]}
    arrays.update(KA=np.array([r["at_mm"] for r in rows]), KG=np.array([r["off_the_cad_mm"] for r in rows]),
                  KM=np.array([r["middle_mm"] for r in rows]),
                  KH=np.array([r["size_mm"] for r in rows]), KF=np.array([int(r["faces"][0][1:]) if r["faces"] else 0 for r in rows]),
                  KP=np.array([int(r["part"][1:]) for r in rows]), KQ=np.array([r["shape"] for r in rows]))


def still_there(base: Path, middles: np.ndarray, facts: dict[str, Any], arrays: dict[str, Any]) -> None:
    """After a rework of the finished mesh `base`: those of its straight elements that stand where they stood. `middles`: the
    middle of every element now (n, 3), mm."""
    from scipy.spatial import cKDTree
    with np.load(base / "mesh_facts.npz") as f:
        z = {k: f[k] for k in ("KA", "KM", "KG", "KH", "KF", "KP", "KQ") if k in f.files}
    if len(z) < 7 or not len(middles):
        return
    far, _i = cKDTree(middles).query(z["KM"])
    rows = [{"at_mm": z["KA"][i].tolist(), "middle_mm": z["KM"][i].tolist(), "part": f"P{z['KP'][i]}", "faces": [f"F{z['KF'][i]}"] if z["KF"][i] else [],
             "shape": float(z["KQ"][i]), "off_the_cad_mm": float(z["KG"][i]), "size_mm": float(z["KH"][i])}
            for i in np.flatnonzero(far <= SAME_PLACE_MM)]
    measured(rows, facts, arrays)


def _keep(gmsh, out: Path) -> None:
    SPOT.keep(gmsh, out)
    FILLED.keep(gmsh, out, STAGE)


def died(why: str) -> Folded:
    """The mesher's program ended or hung in a fix here: the filled mesh stands in the build before."""
    return Folded(f"this fix did not work ({why}); the filled mesh is as it was before it", kind="fix")


# ----------------------------------------------------------------------------------------------------------------- the fixes
def fix(gmsh, c: dict[str, Any], off: dict[int, Any], *, cores: int) -> tuple[str, dict[int, Any]]:
    """One of Opus's fixes: (what it did, the middle nodes still with no place). Raises when it cannot be done as asked."""
    now = CURVED.Curved(gmsh, off)
    was, before = now.X.copy(), now.folded()
    if c["how"] == "optimise":
        number = gmsh.option.getNumber("Mesh.Renumber")
        gmsh.option.setNumber("Mesh.Renumber", 0)           # (its nodes are compared with where they were, number by number)
        try:
            gmsh.model.mesh.optimize(PASSES[c["by"]])
        finally:
            gmsh.option.setNumber("Mesh.Renumber", number)
        now = CURVED.Curved(gmsh, off)
        moved = np.linalg.norm(now.X - was, axis=1)
        far = moved > 1e-9 * float(np.abs(was).max())
        said = (f"gmsh's {c['by']} pass moved {int((far & now.middle).sum()):,} middle nodes and {int((far & ~now.middle).sum()):,} "
                f"corners, up to {moved.max():.3g} mm")
    elif c["how"] == "script":
        said = _scripted(gmsh, now, str(c["code"]), cores)
    else:
        got = now.lay_straight(_picked(now, c), beside=c["by"] == "these")
        said = (f"{got['elements']:,} elements laid straight" + (f", and {got['beside']:,} beside them that folded because of it"
                                                                 if got["beside"] else "")
                + f": {got['nodes']:,} of the {got['of']:,} middle nodes off their straight edges, moved by up to {got['furthest_mm']:.3g} mm")
    return (f"{said}. Folded elements: {before:,} before, {now.folded():,} after"
            + (f"; middle nodes with no place on the part: {len(off):,} before, {len(now.off):,} after" if off else "")
            + _volumes(gmsh, now.grown(was)), now.off)


def _picked(now: CURVED.Curved, c: dict[str, Any]) -> list[np.ndarray]:
    if c["by"] == "all":
        return [np.ones(len(k.tags), dtype=bool) for k in now.kinds]
    wrong = now.wrong()
    if not any(FX.given(c.get(k)) for k in PLACE):
        return wrong
    there = now.within(FA.area({k: v for k, v in c.items() if k in PLACE and k != "parts"}), [int(p[1:]) for p in c.get("parts") or []])
    pick = there if c["by"] == "area" else [a & b for a, b in zip(there, wrong, strict=True)]
    if not any(p.any() for p in pick):
        raise ValueError("no " + ("element" if c["by"] == "area" else "element of the stop") + " is in the place given")
    return pick


def _volumes(gmsh, grown: dict[int, float]) -> str:
    """What the fix changed the parts' volumes by, in words."""
    said = []
    for v, by in sorted(grown.items(), key=lambda r: -abs(r[1])):
        try:
            whole = float(gmsh.model.occ.getMass(3, v))
        except Exception:  # noqa: BLE001 - a part read from triangles: no CAD volume to hold it to
            whole = 0.0
        if abs(by) > 1e-9 * abs(whole):
            said.append(f"P{v} by {by:+.4g} mm3" + (f" ({100 * by / whole:+.3g}%)" if whole else ""))
    return "" if not said else "; volume changed: " + PLACES.words(said)


_BEFORE = '''import json as _j, os as _o, numpy as np
_d = _o.path.join(_o.path.dirname(_o.getcwd()), "data")
_z = np.load(_o.path.join(_d, "curved.npz")); PART = _o.path.join(_d, "part.brep")
PART = PART if _o.path.exists(PART) else None
import hexera_part as _h
globals().update(_h.of_room({"PART": PART, "_SKIN": _z["SKIN"] if len(_z["SKIN"]) else None}))
NODES, FACE, MIDDLE = _z["NODES"], _z["FACE"], _z["MIDDLE"]
ELEMENTS, EDGES, FOLDED = ({k[2:]: _z[k] for k in _z.files if k[:2] == p} for p in ("E_", "M_", "F_"))
'''
_AFTER = '''
print("\\nROWS" + _j.dumps([[int(r[0]), *(float(v) for v in r[1:4])] for r in globals().get("MIDDLES", [])]))
'''


def _scripted(gmsh, now: CURVED.Curved, code: str, cores: int) -> str:
    """Opus's own places for middle nodes: its script runs locked down on the curved mesh and leaves MIDDLES."""
    from meshpipeline.engineer.gmsh_prep import from_triangles
    from meshpipeline.sandbox import picture_jail as JAIL
    face, told = np.zeros(len(now.X), dtype=np.int32), io.BytesIO()
    for _d, f in gmsh.model.getEntities(2):
        face[np.asarray(gmsh.model.mesh.getNodes(2, f)[0], dtype=np.int64)] = f
    # (a part read from triangles has no file: inside() and wall() then measure on the mesh's own surface)
    drawn = from_triangles(gmsh)
    skin = [np.asarray(gmsh.model.mesh.getElementsByType(k)[1], dtype=np.int64).reshape(-1, n)[:, :3] for k, n in ((9, 6), (2, 3))] if drawn else []
    np.savez(told, NODES=now.X, FACE=face, MIDDLE=now.middle, SKIN=now.X[np.concatenate(skin)] if drawn else np.zeros((0, 3, 3)),
             **{f"E_{k.name}": k.nodes for k in now.kinds}, **{f"F_{k.name}": k.shape <= 0 for k in now.kinds},
             **{f"M_{k.name}": np.column_stack([k.edges, np.arange(len(k.edges)) + k.corners]) for k in now.kinds})
    data = {"curved.npz": told.getvalue()}
    with tempfile.TemporaryDirectory(prefix="gmsh_curve_") as d:
        if not drawn:
            gmsh.write(str(Path(d) / "part.brep"))
            data["part.brep"] = (Path(d) / "part.brep").read_bytes()
        run = JAIL.run(_BEFORE + code + _AFTER, data,
                       limits=dataclasses.replace(JAIL._mesh_limits(cores), printed_chars=2 ** 31), cores=cores)
    # (the jail is the picture jail and says a script that saved no picture failed: ROWS is this script's last line)
    if "ROWS" not in run.printed:
        raise run.refused()
    printed, rows = run.printed.rsplit("ROWS", 1)
    R = np.array(json.loads(rows), dtype=float).reshape(-1, 4)
    if not len(R):
        raise JAIL.looked(dataclasses.replace(run, printed=printed), "it left no MIDDLES")
    nodes = R[:, 0].astype(np.int64)
    if not np.isfinite(R).all() or (nodes < 0).any() or (nodes >= len(now.X)).any() or not now.middle[nodes].all():
        raise RuntimeError("MIDDLES: rows of [node, x, y, z] in mm, each node one that MIDDLE marks")
    nodes, last = np.unique(nodes[::-1], return_index=True)
    to = R[::-1][last, 1:]
    far = float(np.linalg.norm(to - now.X[nodes], axis=1).max())
    now.put(nodes, to)
    now.off = {n: r for n, r in now.off.items() if n not in set(nodes.tolist())}
    return (f"your script put {len(nodes):,} middle nodes, up to {far:.3g} mm from where curving had them"
            + (f"; {said}" if (said := dataclasses.replace(run, printed=printed).print_out()) else ""))


# ------------------------------------------------------------------------------------------------- what Opus is offered here
def step(raw: dict[str, Any]) -> str:
    return NAME


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    return {
        "straight": Way(("the curving gave no mesh here, so every way starts with every edge straight. " if raw.get("kind") in FAILED else "") +
            "middle nodes put on the middle of their straight edges; one shared with an element beside it is straight for both. by "
            "these: the elements this stop counts, only those in the place you name if you name one, and any beside them that fold because "
            "of it; area: every element on the faces, in the parts or in the place you name; all: every element of the mesh. A place "
            "with no reach_mm is the element there. The mesh leaves the CAD's curve there by off_straight_mm at most",
            by=BY, needs=("by",), takes=PLACE),
        "optimise": Way(
            "one of gmsh's own passes for curved elements, over the whole mesh; none runs unasked. high_order: middle nodes and corners "
            "moved until no element is under its floor, corners on a face along that face. elastic: the inside, corners too, moved as an elastic "
            "solid. fast_curving: the middle nodes beside a curved face moved with it", by=tuple(PASSES), needs=("by",)),
        "script": Way(
            "it places the middle nodes. NODES: x, y, z in mm by node number, ELEMENTS, FOLDED and EDGES by kind (tetrahedra, hexahedra, "
            "prisms, pyramids): the node numbers of each element, corners first; which are folded; and for each edge the columns of "
            "its two corners and of its middle node. MIDDLE marks the middle nodes, FACE is the CAD face a node stands on (0 for none), "
            "PART the part's file (BREP, mm) for gmsh, None for a part read from triangles, np is numpy. Leave MIDDLES, rows of [node, x, y, z], for the ones you move", needs=("code",)),
        "repair": Way()}


def earlier(raw: dict[str, Any]) -> dict[str, tuple[Any, dict[str, Any]]]:
    """The steps before this one (contracts/fix_spot.steps_before): the fill and the surface under it, both of which stood."""
    before = {k: v for k, v in raw.items() if k not in ("stage", "places", "stages_kept", "folded_on_each_face", "elements_in_all")}
    before["kind"] = "volume"
    return {SPOT.step(before): (SPOT, before)}


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this step's own command."""
    how, place = str(a["how"]), {k: a[k] for k in PLACE if FX.given(a.get(k))}
    if how == "script":
        return {"op": OP, "how": how, "code": a["code"]}
    if how == "straight" and a["by"] == "area" and not place:
        raise ValueError("by area needs the area: faces, parts, at_mm with reach_mm, or where")
    if how == "straight" and a["by"] == "all" and place:
        raise ValueError("by all is every element of the mesh, so no place goes with it: leave the place out, or say by area")
    if set(place) == {"reach_mm"}:          # (round the stop's own places: written out, the build knows no stop)
        place["at_mm"] = list(raw.get("at_mm") or [])
    FA.area({k: v for k, v in place.items() if k != "parts"})       # (refused here when it cannot be read)
    return {"op": OP, "how": how, "by": a["by"], **place}


def problems(c: dict[str, Any]) -> list[str]:
    """What is wrong with the command, for its check (engineer/controls)."""
    how, by = c.get("how"), {"straight": BY, "optimise": tuple(PASSES)}.get(str(c.get("how")))
    if how not in HOWS:
        return ["how: one of " + ", ".join(HOWS)]
    if by and c.get("by") not in by:
        return ["by: one of " + ", ".join(by)]
    return ["code: the python to run"] if how == "script" and not str(c.get("code") or "").strip() else []


__all__ = ["FILE", "HOWS", "OP", "STAGE", "Folded", "base_of", "died", "earlier", "fix", "of", "own", "problems", "read",
           "refilled", "run", "step", "ways"]
