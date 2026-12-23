# Responsibility: A CFD WALL THAT FAILED, AS OPUS READS IT AND AS OPUS FIXES IT (Areen, 22 Dec): the mesh machine's stop
#   (engines/bodyfit/wall_spot) told on the part's own faces and in millimetres, and the command fix_wall carried into
#   the next build: faces meshed again, Opus's own script for them, or the part wrapped because Opus chose it.
# Owns: spot.json of a CFD build (the same shape as an FEA build's), what a wrap would cost told before it is chosen, the
#   files the next build goes on from, and the script's run on the worker.
# Boundaries: it decides nothing: every fix is Opus's command. A wrap is never made unless `how: wrap` was set.
# Collaborates with: engineer/routes/hexcore.py and hexcore_internal.py (the builds), engines/bodyfit/wall_spot.py,
#   sandbox/picture_jail.py (a script runs locked down), engineer/session.py (the tool, what Opus is told).
from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engineer import script_fluid as SCRIPT_FLUID
from meshpipeline.engines.bodyfit import wall_spot as WS

OP = "fix_wall"
#: this step's own commands (triangles: Opus's script on the triangles the wall is made from)
#: (fluid: his script for the fluid itself, inside a part of which our steps made none, engineer/script_fluid)
HOWS = ("remesh", "script", "triangles", "fluid", "wrap", "repair", "again")
STAGE = "wall surface"
#: where a build stopped, beside it (engineer/spot.FILE: one file name on every route)
FILE = "spot.json"
#: commands that leave the wall's surface as it is: a kept surface serves a build that differs in these alone
OFF_THE_WALL = ("layers", "exports", "flow", "quality_limits", "domain", "optimise")


def of(controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in controls or [] if c.get("op") == OP]


def wrap_choice(controls: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((c for c in reversed(of(controls)) if c.get("how") == "wrap"), None)


class _Part:
    """The part's triangles, read once and then asked for the faces at a place. (Read anew for each place, a part whose CAD
    crosses itself at 1,983 places had spent 25 minutes here and Opus was still not asked: b001_012, 22 Dec.)"""

    def __init__(self, X: np.ndarray, T: np.ndarray, F: np.ndarray) -> None:
        from scipy.spatial import cKDTree
        self.tri, self.face = X[T], F
        self.longest = np.linalg.norm(self.tri - np.roll(self.tri, 1, axis=1), axis=2).max(axis=1)
        middle = self.tri.mean(axis=1)
        self.middles = cKDTree(middle) if len(T) else None
        #: no point of a triangle is farther from its middle than this; the triangles in groups of about one size, so that a
        #: few long ones do not make every place look at the whole part
        out = np.linalg.norm(self.tri - middle[:, None], axis=2).max(axis=1)
        group = np.frexp(out)[1]
        self.sizes = [(ids, cKDTree(middle[ids]), float(out[ids].max()))
                      for g in np.unique(group) for ids in [np.flatnonzero(group == g)]]

    def faces_at(self, pts: Any) -> tuple[list[str], float]:
        """The part's faces under these points (mm), nearest first, and how far off the part the points lie at most. A point
        farther from the triangle nearest it than that triangle is long is not on the part there: it names no face."""
        P = np.asarray(pts, float).reshape(-1, 3)
        if not len(P) or self.middles is None:
            return [], 0.0
        away = 0.0
        out: list[str] = []
        for p, k in zip(P, self.middles.query(P)[1], strict=True):
            # no farther than the triangle whose middle is nearest: only those that can come that close are measured
            most = float(_to_triangles(p, self.tri[[k]])[0]) * (1.0 + 1e-6) + 1e-9
            cand = np.sort(np.concatenate([ids[tree.query_ball_point(p, most + far)] for ids, tree, far in self.sizes]))
            d = _to_triangles(p, self.tri[cand])
            away = max(away, float(d.min()))
            if d.min() > self.longest[cand[int(d.argmin())]]:
                continue
            for c in cand[d <= float(d.min()) * 1.0001 + 1e-9]:
                f = f"F{int(self.face[c])}"
                if f not in out:
                    out.append(f)
        return out, away

    def once(self, lie: list[Any]) -> list[Any]:
        """A key for each place: places of one point over the same few triangles of the part are read once (a wall that
        crosses itself all over has as many places as triangles)."""
        keys: list[Any] = list(range(len(lie)))
        one = [i for i, q in enumerate(lie) if len(q) == 1]
        if one and self.middles is not None:
            k = min(3, len(self.tri))
            got = self.middles.query(np.array([lie[i][0] for i in one], float), k=k)[1].reshape(len(one), k)
            for i, row in zip(one, got.tolist(), strict=True):
                keys[i] = tuple(sorted(row))
        return keys


def _to_triangles(p: np.ndarray, t: np.ndarray) -> np.ndarray:
    """The distance of a point to each triangle."""
    a, b, c = t[:, 0], t[:, 1], t[:, 2]
    n = np.cross(b - a, c - a)
    nn = np.einsum("ij,ij->i", n, n)
    nn = np.where(nn > 0, nn, 1.0)
    h = np.einsum("ij,ij->i", p - a, n) / nn
    q = p - h[:, None] * n
    ins = np.ones(len(t), bool)
    for u, v in ((a, b), (b, c), (c, a)):
        ins &= np.einsum("ij,ij->i", np.cross(v - u, q - u), n) >= 0
    out = np.where(ins, np.linalg.norm(p - q, axis=1), np.inf)
    for u, v in ((a, b), (b, c), (c, a)):
        e = v - u
        s = np.clip(np.einsum("ij,ij->i", p - u, e) / np.maximum(np.einsum("ij,ij->i", e, e), 1e-300), 0, 1)
        out = np.minimum(out, np.linalg.norm(p - (u + s[:, None] * e), axis=1))
    return out


def wrap_costs(diag_mm: float) -> dict[str, Any]:
    """What a wrap of this part takes away, from the sizes it starts at (alpha_wrap/wrap.sizes; it may start coarser)."""
    from meshpipeline.cad.alpha_wrap.wrap import sizes
    alpha, offset = sizes(diag_mm)
    return {"holes_and_gaps_sealed_under_about_mm": round(float(alpha), 3),
            "detail_rounded_under_about_mm": round(float(2.0 * offset), 3),
            "note": "at its finest; a big or open part may be wrapped coarser. The delivered mesh says what was measured"}


def tell(run_dir: Path, out: Path, stop: dict[str, Any]) -> dict[str, Any]:
    """spot.json: the stop on the part's own faces and parts, in mm, with the ways on."""
    scene = json.loads((run_dir / "scene" / "scene.json").read_text(encoding="utf-8"))
    a = np.load(run_dir / "scene" / "scene.npz")
    X, T, F = a["X"], a["T"], a["F"]
    diag = float(np.linalg.norm(np.ptp(X, axis=0))) or 1.0
    places = [dict(p) for p in stop.get("places") or []]
    not_read = ""
    if stop.get("suspects"):
        near, not_read = _suspect_places(out / "case", stop["suspects"])
        places += near
    faces: list[str] = []
    lie = [p.pop("on_mm", None) or [p["at_mm"]] for p in places]
    part = _Part(X, T, F)
    under = part.once(lie)
    seen: dict[Any, tuple[list[str], float]] = {}
    for p, on_mm, key in zip(places, lie, under, strict=True):
        if key not in seen:
            seen[key] = part.faces_at(on_mm)
        on, away = seen[key]
        p["faces"] = on
        if not on:
            p["off_the_part_mm"] = round(away, 4)
        faces += [f for f in on if f not in faces]
    parts = [str(p["id"]) for p in scene.get("parts") or [] if set(map(str, p.get("faces") or [])) & set(faces)]
    more = {k: v for k, v in stop.items() if k not in ("places", "kind", "why", "suspects", "surface_kept")}
    told = {"why": stop.get("why"), "stage": STAGE, "kind": stop.get("kind"), "faces": faces, "parts": parts,
            "count": len(places), "at_mm": [p["at_mm"] for p in places], "places": places, "all_mm": [p["at_mm"] for p in places],
            "wall_faces": [p["wall_face"] for p in places if p.get("wall_face")], **more,
            "surface_kept": bool(stop.get("surface_kept")),
            "if_wrapped": wrap_costs(diag)}
    if not_read:
        told["suspects_not_read"] = (f"the step died on {len(stop['suspects'])} face(s) it did not finish, and where they lie "
                                     f"could not be read: {not_read}")
    elif stop.get("suspects"):
        told["suspects_only"] = "the step died without saying where: this is the face it was on last"
    (out / FILE).write_text(json.dumps(told, default=float), encoding="utf-8")
    return told


def _suspect_places(case: Path, tags: list[int]) -> tuple[list[dict[str, Any]], str]:
    """(where the faces the step was on lie, by their numbers in the body it had joined; why that could not be read)."""
    if not (case / WS.JOINED).exists():
        return [], "the joined body was not kept"
    from meshpipeline.engineer.routes.base import run_child
    try:
        rc, _s, tail = run_child("meshpipeline.engineer.cfd_wall", ["faces", str(case), ",".join(map(str, tags))], stall_s=300.0,
                                 log=case / "suspects.log", watch=case)
        if not (case / "suspects.json").exists():
            return [], f"the step that reads them ended ({rc}): {tail.strip()[-300:]}"
        got = json.loads((case / "suspects.json").read_text())
        return got, "" if got else "none of them is on the joined body"
    except Exception as exc:  # noqa: BLE001 - the stop itself still reaches Opus, with this said
        return [], f"{type(exc).__name__}: {str(exc)[-300:]}"


def read(out: Path) -> dict[str, Any] | None:
    try:
        return json.loads((Path(out) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------- the next build
def _same_but_last(was: list[dict[str, Any]], now: list[dict[str, Any]], last: dict[str, Any]) -> bool:
    def plain(cs: list[dict[str, Any]]) -> list[str]:
        return [json.dumps({k: v for k, v in c.items() if k != "id"}, sort_keys=True) for c in cs
                if c.get("op") not in OFF_THE_WALL]
    return plain(was) == plain([c for c in now if c is not last])


def _whole_seconds(case: Path) -> float:
    """How long this part's whole wall took: the build's own, or the one it was itself a fix of."""
    def got(name: str, key: str) -> float:
        try:
            return float(json.loads((case / name).read_text(encoding="utf-8")).get(key) or 0.0)
        except (OSError, ValueError):
            return 0.0
    return max(got("bodyfit_surface.json", "seconds"), got("bodyfit_spec.json", WS.WHOLE_S))


def carry(job: dict[str, Any], plan: dict[str, Any], controls: list[dict[str, Any]], ws: Path, scene_npz: Path,
          applied: list[dict[str, Any]]) -> None:
    """fix_wall into this build's plan (its child, before the case goes to the mesh machine): a wrap when chosen; else
    the surface of the build it goes on from and the last fix, or - other commands changed since - every remesh, done
    on the wall made afresh."""
    fixes = of(controls)

    def row(c: dict[str, Any], note: str, ok: bool = True) -> None:
        applied.append({"id": c.get("id"), "op": OP, "done": ok, "note": note})
    w = wrap_choice(controls)
    if w is not None:
        base = read(Path(job["out"]).parent / str(w.get("base") or "-")) or {}
        plan["wrap"] = {**dict(plan.get("wrap") or {}), "allowed": True, "chosen": str(w.get("why") or w.get("note") or "chosen"),
                        "reason": WS.REASONS.get(str(base.get("kind")), "chosen")}
        if w.get("size_mm"):
            plan["wrap"]["alpha_min_mm"] = float(w["size_mm"])      # (Opus's own size: no finer wrap than this)
        row(w, "the part is wrapped in a new closed skin, as you chose: " + str(w.get("note") or ""))
        return
    face = [c for c in fixes if c.get("how") in ("remesh", "script")]
    if any(c.get("how") == "triangles" for c in fixes):
        for c in face:
            row(c, "not used: the wall is made from the triangles your script left, not from the CAD's faces", False)
        return
    if not face:
        return
    last = face[-1]
    folder = Path(job["out"]).parent / str(last.get("base") or "-")
    try:
        was = json.loads((folder / "job.json").read_text(encoding="utf-8")).get("controls") or []
    except (OSError, ValueError):
        was = []
    old = folder / "case"
    on = _same_but_last(was, controls, last) and (old / WS.JOINED).exists()
    kept = on and (old / WS.KEPT).exists()
    if on:
        for f in (WS.JOINED, WS.KEPT):
            if (old / f).exists():
                shutil.copy2(old / f, ws / f)
        plan[WS.RESUMED] = True
        plan[WS.WHOLE_S] = _whole_seconds(old)
    todo = [last] if kept else face
    if not on and any(str(f).startswith("W") for c in face for f in c.get("faces") or []):
        raise RuntimeError("W faces are numbers on the wall of the build that stopped, and other commands changed since: "
                           "build without that fix, then fix the spot of that one (or name the part's own F faces)")
    plan[WS.FIXES] = []
    for c in todo:
        if c.get("how") == "script":
            if not kept:
                raise RuntimeError("the script is for the surface of the build that stopped, and other commands changed "
                                   "since (or that build kept none): build without it, then script the spot of that one")
            row(c, _script(ws, c, scene_npz, cores=int(job.get("threads") or 2)))
            continue
        plan[WS.FIXES].append({"id": c.get("id"), "faces": c.get("faces"), "size_mm": c.get("size_mm"),
                               "mesher": c.get("mesher"), "pts_mm": _points(scene_npz, c.get("faces") or [])})
        row(c, f"{', '.join(map(str, c.get('faces') or []))} meshed again "
               + ("on the kept surface" if kept else "after the wall is made afresh"))


def carry_inside(job: dict[str, Any], plan: dict[str, Any], controls: list[dict[str, Any]], scene_npz: Path,
                 applied: list[dict[str, Any]]) -> None:
    """fix_wall for a wall inside a part: the wrap is made where the fluid is staged (fluid_way); faces
    are set to their own mesher or size before the wall is made (it is made in one go there, from the fluid's faces)."""
    plan[WS.FIXES] = []
    for c in of(controls):
        if c.get("how") in ("wrap", "again", "triangles", SCRIPT_FLUID.HOW):         # (made already, before this plan)
            continue
        if c.get("how") != "remesh":
            applied.append({"id": c.get("id"), "op": OP, "done": False, "note": "inside a part a script works on the "
                            "wall's triangles, not on named faces: give it with no faces"})
            continue
        plan[WS.FIXES].append({"id": c.get("id"), "faces": c.get("faces"), "size_mm": c.get("size_mm"),
                               "mesher": c.get("mesher"), "pts_mm": _points(scene_npz, c.get("faces") or [])})
        applied.append({"id": c.get("id"), "op": OP, "done": True,
                        "note": f"{', '.join(map(str, c.get('faces') or []))} meshed its own way inside the part"})


def _made(run_dir: Path, stop: dict[str, Any]) -> Path | None:
    """The wall the build a fix goes on from made (mm), as its file; None where it stopped before it had one."""
    at = run_dir / "builds" / str(stop.get("base") or "-") / "case" / (f"_spaces/s{stop['space']}" if stop.get("space") else ".")
    return next((at / f for f in ("bodyfit_isurface.msh", "bodyfit_surface.stl") if (at / f).is_file()), None)


def on_triangles(job: dict[str, Any], controls: list[dict[str, Any]], skin: Path, applied: list[dict[str, Any]]) -> bool:
    """OPUS'S SCRIPT AT ANY STOP OF THE WALL, whatever failed and whatever was kept: its python on the triangles the wall is
    made from (`skin`), before the case is planned; the wall is then made from what it leaves. Whether there was one."""
    from meshpipeline.engineer import surface_fix as SF
    todo = [{**c, "how": "script"} for c in of(controls) if c.get("how") == "triangles"]
    if todo:
        rows: list[dict[str, Any]] = []
        SF.scripts(Path(job["out"]).parents[1], skin, todo, rows, cores=int(job.get("threads") or 1),
                   cad=str(job.get("cad") or ""), to_mm=float(job.get("unit_to_mm") or 1.0),
                   wall=lambda stop: _made(Path(job["out"]).parents[1], stop))
        applied += [{**r, "op": OP, "note": f"{r['note']}; the wall is made from these triangles"} for r in rows]
    SF.leave(Path(job["out"]), skin, cad=str(job.get("cad") or ""), to_mm=float(job.get("unit_to_mm") or 1.0))
    return bool(todo)


def try_script(fix: dict[str, Any], folder: Path) -> Any:
    """What runs a script on the wall's triangles, or on some of its faces, at the stop kept in `folder` (None: the next build runs
    it, before anything else)."""
    from functools import partial

    from meshpipeline.engineer import script_faces as FACES
    from meshpipeline.engineer import surface_fix as SF
    from meshpipeline.engineer.routes.gmsh_fea import machine_cpus
    if fix.get("how") == "script" and all((Path(folder) / "case" / f).is_file() for f in (WS.JOINED, WS.KEPT)):
        return partial(FACES.tried, folder, fix, cores=machine_cpus(), wall=True)
    return SF.try_script({**fix, "how": "script"}, folder, lambda stop: _made(Path(folder).parents[1], stop)) \
        if fix.get("how") == "triangles" else None


# ------------------------------------------------------------------------------------------------- what Opus is offered here
WRAP = Way("this part covered in a new closed skin, and that skin meshed as the wall. Gaps and holes under a size are sealed "
           "and detail under a size is rounded (if_wrapped has both), everywhere on the part. size_mm: no finer than that",
           takes=("size_mm",))
#: the same where no fluid was found inside the part (engineer/fluid_way)
WRAP_INSIDE = replace(WRAP, says="the space inside the part covered in a new closed skin, grown in from its openings, and that skin "
                      "meshed as the wall. Gaps and holes under a size are sealed and detail under a size is rounded (if_wrapped "
                      "has both), everywhere in it. size_mm: no finer than that")
#: how else the fluid is found, by engines/workspace_facts.FLUID_WAYS
FLUID_BY = {"staged_wall": "the closed wall of triangles made from the CAD's faces",
            "part_triangles": "the part's own triangles, closed at the openings",
            "kernel_solid": "the CAD kernel's solid, though its volume is not the staged wall's"}
#: what each of gmsh's own 2D meshers does on a face
BY = ("meshadapt: edges split, swapped and joined until they fit; delaunay: points put in one by one; frontal: triangles laid "
      "row by row from the edges")


#: which triangles a script at the wall gets
WHOSE = ("NODES and TRIANGLES are the part's own surface, which the wall is then meshed from. The wall this build had made is "
         "WALL_NODES (mm) and WALL_TRIANGLES beside them, to measure (None where it made none): what is done to those two is not kept")


def step(raw: dict[str, Any]) -> str:
    return "the wall surface"


def _no_faces(raw: dict[str, Any]) -> str:
    """Why no face of the wall can be meshed again by itself at this stop, as a fact ("" when it can)."""
    kind = raw.get("kind")
    if kind == WS.NO_FLUID:
        return "no fluid could be made inside the part yet, so there is no wall to change"
    if kind == "triangles":
        return "the part is triangles, with no CAD face to mesh again"
    if raw.get(WS.IN_ONE_GO):
        return "on a ground the wall and the floor are made in one go, no face alone"
    if "wrap_tried_mm" in raw:
        return "the part is being wrapped, as you chose, so its CAD faces are not meshed: take that fix back first (remove_commands)"
    if kind in ("join", "touching", "not_closed"):
        return "the build stopped before any face was meshed, so what one face is given is not reached"
    return ""


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    """Everything that can be done to the wall, by contracts/fix_spot's names, at every stop; what cannot run at this one with
    the fact why. A script always can: at the faces, on the triangles the wall is made from, or, with no fluid, making it."""
    from meshpipeline.engineer.foam_spot import SCRIPT
    none, kept = _no_faces(raw), bool(raw.get("surface_kept"))
    named = bool(raw.get("wall_faces") or raw.get("faces"))
    said = ("faces: " + ("its places' wall_face (W23, exact) or the part's own; left out, all of the stop's. " if named else "the part's own (F12). ")
            + ("Every other face kept" if kept else "The rest of the wall is made again with it, as before"))
    if raw.get("kind") == WS.NO_FLUID:
        script = Way(SCRIPT_FLUID.SAYS, needs=("code",))
    else:
        script = Way(("with faces: gmsh is open with the wall's body (mm), those faces empty (FACES) and, with the CURVES only they "
                      "bound, alone visible, np is numpy; the nodes round them stay. Without faces: " if kept else "")
                     + f"{WHOSE}. {SCRIPT.says}", needs=("code",), takes=(*(("faces",) if kept else ()), *SCRIPT.takes))
    which = () if named else ("faces",)
    if raw.get("kind") == WS.NO_FLUID:
        by = tuple(k for k in FLUID_BY if k != "kernel_solid" or raw.get("stopped_by") == "volume_off")
        return {"size": Way(needs=("size_mm",), cannot=none),
                "again": Way("here by is what the fluid is made from, and its wall is meshed from that. "
                             + "; ".join(f"{k}: {FLUID_BY[k]}" for k in by), by=by, needs=("by",)),
                "script": script, "wrap": WRAP_INSIDE, "repair": Way()}
    return {"size": Way(said, needs=("size_mm", *which), takes=("faces",), cannot=none),
            "again": Way(f"{said}. {BY}", by=tuple(WS.MESHERS), needs=("by", *which), takes=("faces", "size_mm"),
                         cannot=none),
            "script": script,
            "wrap": WRAP,
            "repair": Way()}


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this step's own command."""
    how, faces = str(a["how"]), list(a.get("faces") or [])
    if how == "wrap":
        return {"op": OP, "how": "wrap", **({"size_mm": a["size_mm"]} if a.get("size_mm") else {})}
    if how == "again" and raw.get("kind") == WS.NO_FLUID:
        return {"op": OP, "how": "again", "by": a["by"]}
    if how == "script" and faces:
        return {"op": OP, "how": "script", "faces": faces, "code": a["code"]}
    if how == "script" and raw.get("kind") == WS.NO_FLUID:
        return {"op": OP, "how": SCRIPT_FLUID.HOW, "code": a["code"]}
    if how == "script":
        return {"op": OP, "how": "triangles", "code": a["code"], **{k: a[k] for k in ("at_mm", "reach_mm") if a.get(k) is not None}}
    faces = faces or list(raw.get("wall_faces") or []) or list(raw.get("faces") or [])
    if not faces:
        raise ValueError("faces: the stop names none, so say which")
    return {"op": OP, "how": "remesh", "faces": faces, **({"size_mm": a["size_mm"]} if a.get("size_mm") else {}),
            **({"mesher": a["by"]} if a.get("by") else {})}


def before(c: dict[str, Any], was: Path, scene_npz: Path) -> tuple[str, dict[str, Any]]:
    """("", how much of the wall a fix makes again), known before a build."""
    del scene_npz
    how, faces = c.get("how"), ", ".join(map(str, c.get("faces") or []))
    if how == SCRIPT_FLUID.HOW:
        return "", {"reaches": "the fluid itself: all of it is what your script leaves"}
    if how == "again":
        return "", {"reaches": "the fluid and all of its wall: both are made anew"}
    if how in ("wrap", "triangles"):
        return "", {"reaches": "the whole part, in one new skin" if how == "wrap" else
                    "the triangles the wall is made from, only round the places"}
    if (was / "case" / WS.KEPT).exists():
        return "", {"reaches": f"on {faces}; every other face kept triangle for triangle, but those across an edge that is cut again"}
    return "", {"reaches": f"on {faces}, and the build kept no wall: all of it is made afresh, so every face gets new triangles"}


def _points(scene_npz: Path, faces: list[str]) -> list[list[list[float]]]:
    """Points over each of these faces of the scene and the normal at each (mm)."""
    a = np.load(scene_npz)
    own = [int(str(f)[1:]) for f in faces if str(f).startswith("F")]
    return [p for p in (_over(a["X"][a["T"][a["F"] == f]]) for f in own) if p]


def _over(t: np.ndarray, most: int = 4000) -> list[list[float]]:
    """About `most` points over these triangles, with the normal at each."""
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    twice = np.linalg.norm(n, axis=1)
    t, n, twice = t[twice > 0], n[twice > 0], twice[twice > 0]
    if not len(t):
        return []
    # an even lattice on each triangle by its share of the area, its corners always
    each = np.maximum(1, np.ceil(np.sqrt(2.0 * most * twice / twice.sum()))).astype(int)
    out = []
    for k in np.unique(each):
        on = each == k
        w = np.array([(i / k, j / k, (k - i - j) / k) for i in range(k + 1) for j in range(k + 1 - i)])
        p = np.einsum("wc,tcx->twx", w, t[on]).reshape(-1, 3)
        out.append(np.hstack([p, np.repeat(n[on] / twice[on, None], len(w), axis=0)]))
    return np.round(np.vstack(out), 6).tolist()

def done(out: Path, controls: list[dict[str, Any]], applied: list[dict[str, Any]], native: dict[str, Any]) -> None:
    """What each fix_wall really did, from the wall stage's own record, on its row: the faces it found and what came out of
    them, the size the wrap was made at."""
    case = Path(out) / "case"
    surf = next((got for f in ("bodyfit_surface.json", "bodyfit_isurface.json") if (got := WS.read(case, f))), {})
    made = {r.get("id"): r for r in [*(surf.get("fixes_before") or []), *(surf.get("fixes") or [])]}
    wrap = native.get("wrap") or {}
    for c in of(controls):
        row, r = next((x for x in applied if x.get("id") == c.get("id")), None), made.get(c.get("id"))
        if row is None:
            continue
        if c.get("how") == "wrap" and (a := wrap.get("alpha_mm")):
            asked = c.get("size_mm")
            row["measured"] = {"wrap_size_mm": a, "asked_no_finer_than_mm": asked}
            row["note"] += f". Measured: the skin was made at {float(a):.4g} mm" + (
                f", you asked no finer than {float(asked):g}" if asked else "")
        elif r is not None:
            row["done"] = bool(r.get("done", r.get("found")))
            if r.get("note"):
                row["note"] = f"{', '.join(map(str, c.get('faces') or []))}: {r['note']}"
            elif not row["done"]:
                row["note"] = f"{', '.join(map(str, c.get('faces') or []))}: none of those faces was found on the wall, nothing changed"


def resumed(out: Path) -> bool:
    """Whether this build went on from a kept wall."""
    try:
        spec = json.loads((Path(out) / "case" / "bodyfit_spec.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(spec.get(WS.RESUMED) and spec.get(WS.FIXES))


def fix_stopped(out: Path, controls: list[dict[str, Any]], error: str, *, how: str = "script") -> None:
    """A fix that did not run to its end - a script that failed on the worker, a remesh the mesh machine was stuck on or
    died in: the place it was for still stands, on the build it went on from, with what stopped it; its command goes
    when the next one is given (session._t_fix_wall)."""
    same = ("script", "triangles", SCRIPT_FLUID.HOW) if how == "script" else (how,)      # (a script on faces, or on the wall's triangles)
    c = next((c for c in reversed(of(controls)) if c.get("how") in same), None)
    spot = read(out.parent / str(c.get("base") or "-")) if c else None
    if c is None or spot is None or read(out) is not None:
        return
    spot.update(go_on_from=spot.get("go_on_from") or c.get("base"), your_last_fix_stopped=str(error),
                drop=c.get("id"))
    (out / FILE).write_text(json.dumps(spot, default=float), encoding="utf-8")


def _script(ws: Path, c: dict[str, Any], scene_npz: Path, *, cores: int) -> str:
    """Opus's script on the kept surface, here on the worker (the mesh machine has no locked room for one): the faces it
    names come back as it meshed them, checked on the CAD, and the case carries the surface with them in it."""
    import gmsh

    from meshpipeline.engineer import spot as SPOT
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("General.NumThreads", max(1, cores))
        gmsh.model.occ.importShapes(str(ws / WS.JOINED))
        gmsh.model.occ.synchronize()
        if not WS.restore(gmsh, ws):
            raise RuntimeError("the kept surface does not fit the body it was made on")
        faces = WS.named(gmsh, {"faces": c.get("faces"), "pts_mm": _points(scene_npz, c.get("faces") or [])})
        if not faces:
            raise RuntimeError(f"{', '.join(map(str, c.get('faces') or []))}: not found on the joined body")
        said = SPOT.scripted(gmsh, faces, str(c.get("code") or ""), cores, read(ws.parent.parent / str(c.get("base") or "-")))
        with open(ws / WS.KEPT, "wb") as fh:
            np.savez(fh, **WS.arrays(gmsh))
        return said
    finally:
        gmsh.finalize()


def main(argv: list[str]) -> int:
    """faces <case> <tags>: where these faces of the joined body lie (suspects.json)."""
    import gmsh
    case, tags = Path(argv[1]), [int(x) for x in argv[2].split(",")]
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.importShapes(str(case / WS.JOINED))
        gmsh.model.occ.synchronize()
        have = {t for _d, t in gmsh.model.getEntities(2)}
        with tempfile.NamedTemporaryFile("w", dir=case, suffix=".part", delete=False) as fh:
            json.dump(WS.of_faces(gmsh, [t for t in tags if t in have]), fh)
        Path(fh.name).replace(case / "suspects.json")
    finally:
        gmsh.finalize()
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
