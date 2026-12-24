# Responsibility: WHAT STANDS IN THE ROOM OF OPUS'S OWN MESHING SCRIPT beside its data, the same on every route (the_pipeline step 7):
#   bodies(), join() and fill(), the CAD kernel's joins and cuts saying what they did to each body, and check(), the product's own
#   check asked from inside the script.
# Owns: those, the script's error in its own lines, and what it had meshed when it stopped.
# Boundaries: copied into each run's lib folder and imported only by the jailed child: numpy and gmsh, nothing of the app. The
#   check itself is the caller's own code outside the box: what goes out is one file of numbers, what comes in one line of
#   words over the child's standard input.
# Collaborates with: sandbox/picture_child.py (the rooms), sandbox/picture_jail.py (answers check()).
from __future__ import annotations

import json
import os
import re
import sys
import threading
import traceback

import numpy as np

#: a body whose volume moved by more than this share was changed by a join, not rounded
CHANGED = 1e-4
#: the kernel's own calls that make bodies out of bodies
JOINS = ("fuse", "cut", "intersect", "fragment", "healShapes")


class Named(dict):
    """A row told by name: a name it does not have is answered with the ones it has."""

    def __missing__(self, name):
        raise KeyError(f"{name!r}: it has {', '.join(map(str, self)) or 'nothing in it'}")


#: what every stop has, whatever stopped (contracts/fix_spot): empty where it had nothing to say
ALWAYS = {"why": "", "kind": "", "count": 0, "faces": [], "parts": [], "at_mm": []}


def stop(folder: str) -> dict:
    """SPOT: the stop the script is for, every place of it, with the same names at every stop (no stop.json: an empty one)."""
    try:
        with open(os.path.join(folder, "stop.json"), encoding="utf-8") as fh:
            return Named({**ALWAYS, **json.load(fh, object_hook=Named)})
    except OSError:
        return Named(ALWAYS)


def _n(v) -> str:
    return f"{round(float(v), 6) + 0.0:.4g}"


def _of(gmsh, tag: int) -> dict:
    """One body: its volume and box as the CAD kernel has it now (as gmsh has it, for one that is not the kernel's)."""
    occ = gmsh.model.occ
    if (3, int(tag)) in occ.getEntities(3):
        box, volume, middle = occ.getBoundingBox(3, tag), occ.getMass(3, tag), occ.getCenterOfMass(3, tag)
    else:               # (triangles, or a body gmsh built itself: asked for it, the kernel says "Error: Unknown entity")
        box, volume, middle = gmsh.model.getBoundingBox(3, tag), None, None
    return {"body": int(tag), "volume_mm3": None if volume is None else float(volume), "box_mm": [round(float(v), 4) for v in box],
            "middle_mm": None if middle is None else [round(float(v), 4) for v in middle]}


class Bodies:
    """THE BODIES BY NAME, BEFORE AND AFTER EVERY JOIN (22 Dec: the CAD kernel's fuse gave back a small box and dropped the bracket
    it was joined to, without a word). A body of the part keeps its own name (P8) through the joins; one the script made is "body
    9". The kernel's own calls stay as they are and print, at the script's own line, every body they threw away, changed or cut in
    pieces; join() does the same and stops there."""

    def __init__(self, gmsh, tags=None):
        self.gmsh, self.tags, self.names, self.lost = gmsh, tags, None, ""
        occ = gmsh.model.occ
        for name in JOINS:
            if (real := getattr(occ, name, None)) is not None:
                setattr(occ, name, self._watched(name, real))

    def called(self) -> dict[int, str]:
        if self.names is None:
            if self.tags is not None:
                self.tags.known()
            self.names = {t: n for n, t in (self.tags or {}).items() if str(n).startswith("P")}
        return self.names

    def words(self, row: dict) -> str:
        return (f"{self.called().get(row['body'], 'body ' + str(row['body']))} ("
                + ("" if row["volume_mm3"] is None else f"{_n(row['volume_mm3'])} mm3, ")
                + "box " + ", ".join(_n(v) for v in row["box_mm"]) + ")")

    def __call__(self) -> list[dict]:
        """Every body as it stands now: rows of name, body (its number), volume_mm3, box_mm, middle_mm."""
        out = []
        for t in sorted({t for _d, t in self.gmsh.model.occ.getEntities(3)} | {t for _d, t in self.gmsh.model.getEntities(3)}):
            try:
                out.append(Named({"name": self.called().get(t, ""), **_of(self.gmsh, t)}))
            except Exception:  # noqa: BLE001, S112 - removed since it was listed
                continue
        return out

    def join(self, bodies, how: str = "fuse") -> dict:
        """These bodies (P names or numbers) joined into one (how "fuse"), or cut at each other so that they share their faces (how
        "fragment"): {each: the numbers it is now}. Raises, saying which and where, when the kernel dropped or changed one."""
        if how not in ("fuse", "fragment"):
            raise ValueError("join: how is fuse or fragment")
        names = {n: t for t, n in self.called().items()}
        into = [(3, int(names.get(b, b)) if isinstance(b, str) else int(b)) for b in bodies]
        _got, made = getattr(self.gmsh.model.occ, how)(into[:1], into[1:])
        self.gmsh.model.occ.synchronize()
        if self.lost:
            raise RuntimeError(self.lost)
        return Named({b: [int(t) for d, t in rows if d == 3] for b, rows in zip(bodies, made, strict=False)})

    def _watched(self, name: str, real):
        def call(*a, **k):
            into = [e for x in (*a[:2], *k.values()) if isinstance(x, list | tuple) for e in x
                    if isinstance(e, list | tuple) and len(e) == 2 and int(e[0]) == 3]
            if name == "healShapes" and not into:
                into = self.gmsh.model.occ.getEntities(3)
            order, was, self.lost = list(dict.fromkeys((int(d), int(t)) for d, t in into)), {}, ""
            for _d, t in order:
                try:
                    was[t] = _of(self.gmsh, t)
                    self.called()
                except Exception:  # noqa: BLE001, S112 - the call itself says what is wrong with it
                    continue
            got = real(*a, **k)
            try:
                if was:
                    self._compare(name, was, order, got)
            except Exception:  # noqa: BLE001 - a courtesy: the join itself stands
                pass
            return got
        return call

    def _compare(self, name: str, was: dict[int, dict], order: list, got) -> None:
        solids = [int(t) for d, t in (got[0] if isinstance(got, tuple) else got) if int(d) == 3]
        now = {t: _of(self.gmsh, t) for t in dict.fromkeys(solids)}
        made = ({t: [int(k) for d, k in rows if int(d) == 3 and int(k) in now] for (_d, t), rows in zip(order, got[1], strict=False)}
                if isinstance(got, tuple) else {t: solids for _d, t in order})
        told = {t: self.words(r) for t, r in was.items()}
        old = self.called()
        after = {k: " with ".join(dict.fromkeys(old.get(t, f"body {t}") for t in was if made.get(t) == [k])) for k in now}
        if name in ("cut", "intersect"):             # (its tools are meant to go)
            first = order[0][1]
            was = {t: r for t, r in was.items() if t == first or made.get(t)}
        out, lost = [], False
        for t, r in was.items():
            v, on = r["volume_mm3"] or 0.0, [now[k] for k in made.get(t) or []]
            if name == "fuse":
                on = [x for x in now.values() if _holds(x, r)]
            elif name == "healShapes":               # (it names no body it came from: the one most like it)
                apart = [max(abs(p - q) for p, q in zip(x["box_mm"], r["box_mm"], strict=True)) for x in now.values()]
                on = [list(now.values())[apart.index(min(apart))]] if apart else []
            held = sum(x["volume_mm3"] or 0.0 for x in on)
            wrong = not on or held < v * (1 - CHANGED) or (name in ("fragment", "healShapes") and held > v * (1 + CHANGED))
            lost = lost or wrong
            if not on:
                out.append(f"{told[t]} IS GONE" + (": what came out is " + ", ".join(self.words(x) for x in now.values()) if now else ", and nothing came out"))
            elif wrong or (name == "fragment" and len(on) > 1):
                out.append(f"{told[t]} became " + ", ".join(self.words(x) for x in on[:6]) + (f" and {len(on) - 6} more" if len(on) > 6 else ""))
        for k in [*was, *now]:
            old.pop(k, None)
        old.update({k: n for k, n in after.items() if n.startswith("P")})
        if out:
            line = next((f.lineno for f in reversed(traceback.extract_stack()) if f.filename == "<opus>"), None)
            said = f"{name}" + (f" (line {line})" if line else "") + ": " + "; ".join(out)
            self.lost = said if lost else ""
            print(said, flush=True)


def _holds(big: dict, r: dict) -> bool:
    """Whether one body's box holds another's."""
    slack = 1e-3 * max(1e-9, max(r["box_mm"][i + 3] - r["box_mm"][i] for i in range(3)))
    return all(a <= b + slack for a, b in zip(big["box_mm"][:3], r["box_mm"][:3], strict=True)) \
        and all(a >= b - slack for a, b in zip(big["box_mm"][3:], r["box_mm"][3:], strict=True))


def true_edges(gmsh) -> None:
    """getClosestPoint on an edge gives the parameter of the place it found. gmsh's own gives 0 on every kind of edge (4.15.2), and
    faces beside an edge whose nodes say so are never ended (22 Dec: two scripts of Opus's that put a hole's nodes back on it)."""
    real = gmsh.model.getClosestPoint

    def closest(dim, tag, coord):
        places, at = real(dim, tag, coord)
        return places, gmsh.model.getParametrization(1, tag, places) if dim == 1 else at
    gmsh.model.getClosestPoint = staticmethod(closest)


def not_met(T) -> str:
    """Whether these triangles close, in words: how many of their edges are not met by exactly two of them."""
    e = np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    n = int((np.unique(e, axis=0, return_counts=True)[1] != 2).sum())
    return f"{n} edge(s) of the triangles are not met by two of them" if n else "every edge is met by two triangles"


def fill(gmsh):
    def tetrahedra(nodes, triangles, size_mm=None):
        """(nodes to put after `nodes`, tetrahedra by their rows) that fill the space closed by these triangles (rows of `nodes`, any
        way round), by gmsh; the triangles stay as they are. size_mm: the longest inside; left out, graded from the triangles."""
        X, T = np.asarray(nodes, dtype=float).reshape(-1, 3), np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
        used, was, model = np.unique(T), gmsh.model.getCurrent(), gmsh.model
        name = "fill of the script"
        model.add(name)
        try:
            model.addDiscreteEntity(2, 1)
            model.mesh.addNodes(2, 1, (used + 1).tolist(), X[used].ravel().tolist())
            model.mesh.addElementsByType(1, 2, [], (T + 1).ravel().tolist())
            model.geo.addVolume([model.geo.addSurfaceLoop([1])], 1)
            model.geo.synchronize()
            # (graded from the triangles, whatever sizes the script set for its part)
            mine = {"Mesh.Renumber": 0, "Mesh.MeshSizeExtendFromBoundary": 1, "Mesh.MeshSizeFactor": 1}
            held = {k: gmsh.option.getNumber(k) for k in (*mine, "Mesh.MeshSizeMax")}
            for k, v in mine.items():
                gmsh.option.setNumber(k, v)
            if size_mm:
                gmsh.option.setNumber("Mesh.MeshSizeMax", float(size_mm))
            try:
                model.mesh.generate(3)
            finally:
                for k, v in held.items():
                    gmsh.option.setNumber(k, v)
            tags, xyz, _p = model.mesh.getNodes(3, 1)
            tets = np.asarray(model.mesh.getElementsByType(4)[1], dtype=np.int64).reshape(-1, 4) - 1
        finally:
            model.setCurrent(name)
            model.remove()
            if was:
                model.setCurrent(was)
        if not len(tets):
            raise RuntimeError(f"fill: gmsh made no cell in there and told no error; {not_met(T)}")
        new = np.asarray(tags, dtype=np.int64) - 1
        to = np.arange(int(max(tets.max(), used.max())) + 1)
        to[new] = len(X) + np.arange(len(new))
        return np.asarray(xyz, dtype=float).reshape(-1, 3), to[tets]
    return tetrahedra


class Asked:
    """check() of a room: what the script would leave now is written as at its end, and the product's own check outside the box
    answers in words: "" when it would be taken, else why not, with the places."""

    def __init__(self, work: str, finish, missing: type[Exception]):
        self.work, self.finish, self.missing, self.n = work, finish, missing, 0

    def __call__(self) -> str:
        part, f = (os.path.join(self.work, f"ask_{self.n + 1}{x}.npz") for x in (".part", ""))
        try:
            self.finish(part)
        except self.missing as exc:             # (nothing to hand out yet: that is the answer)
            return f"nothing to check yet: {exc}"
        self.n += 1
        os.replace(part, f)
        sys.stdout.flush()
        line = sys.stdin.readline()
        if not line:
            raise RuntimeError("check: nobody answered")
        return str(json.loads(line)["why"])


def leave_marks(work: str, every_s: float = 2.0) -> None:
    """A mark in the work folder each time the script comes to a line of its own it had not been on: a long step of its own python
    is told from one that is stuck (engines/signs_of_life, for a script)."""
    who, seen = threading.get_ident(), set()
    pause = threading.Event()

    def look() -> None:
        while not pause.wait(every_s):
            frame, new = sys._current_frames().get(who), False
            while frame is not None:
                if frame.f_code.co_filename == "<opus>" and (at := frame.f_lineno) not in seen:
                    seen.add(at)
                    new = True
                frame = frame.f_back
            if new:
                try:
                    with open(os.path.join(work, "signs_of_life.log"), "a", encoding="utf-8") as fh:
                        fh.write(f"line {max(seen, default=0)}\n")
                except OSError:
                    continue
    threading.Thread(target=look, daemon=True, name="signs-of-life").start()


# ------------------------------------------------------------------------------------------------- the part by its own numbers
def renamed(ours: str, name) -> str:
    """Our own words about edges, faces and parts (E3, F12, P2), each with the number `name(dimension, number)` gives it."""
    return re.sub(r"\b([EFP])(\d+)\b", lambda m: f"{m[1]}{name('_EFP'.index(m[1]), int(m[2]))}", ours)


def numbers(gmsh) -> tuple[np.ndarray, np.ndarray]:
    """(every entity (dimension, number), its middle and the mean middle of what stands beside it): two faces that lie on each other
    have one middle, and not the same neighbours."""
    model, ents, mid = gmsh.model, gmsh.model.getEntities(), {}
    for d, t in ents:
        mid[(d, t)] = np.array(model.getValue(0, t, []) if d == 0 else model.occ.getCenterOfMass(d, t), dtype=float)
    out = []
    for d, t in ents:
        if d == 0:                  # (the corner of two parts that touch: its own edges)
            by = [(1, int(c)) for c in model.getAdjacencies(0, t)[0]]
        elif d == 1:
            by = [(2, int(f)) for f in model.getAdjacencies(1, t)[0]]
        elif d == 2:
            by = [(2, int(f)) for c in model.getAdjacencies(2, t)[1] for f in model.getAdjacencies(1, int(c))[0] if int(f) != t]
        else:
            by = []
        rows = [mid[e] for e in dict.fromkeys(by) if e in mid]
        out.append([*mid[(d, t)], *(np.mean(rows, axis=0) if rows else mid[(d, t)])])
    return np.array(ents, dtype=np.int64).reshape(-1, 2), np.array(out, dtype=float).reshape(-1, 6)


class Tags(dict):
    """TAG["F12"], TAG["P3"], TAG["E7"]: the number this copy of the part gives what the stop calls F12, P3, E7 (as it was read: a
    join gives new numbers). Worked out at the first question."""

    def __init__(self, gmsh, ents: np.ndarray, place: np.ndarray):
        super().__init__()
        self.said: tuple[np.ndarray, np.ndarray] | None = (ents, place)
        self.here = numbers(gmsh)

    def __missing__(self, name: str) -> int:
        self.known()
        if name in self:
            return self[name]
        raise KeyError(f"{name}: the part has " + ", ".join(f"{sum(str(k).startswith(x) for k in self)} {w}" for x, w in
                                                            (("P", "parts"), ("F", "faces"), ("E", "edges"))) + ", by the names the stop gives")

    def known(self) -> None:
        """Every name worked out, once."""
        if self.said is not None:
            (ents, place), self.said = self.said, None
            (now, at), across = self.here, float(np.linalg.norm(np.ptp(place[:, :3], axis=0))) or 1.0
            for d, letter in ((0, "V"), (1, "E"), (2, "F"), (3, "P")):
                ours, theirs = np.flatnonzero(ents[:, 0] == d), np.flatnonzero(now[:, 0] == d)
                free = np.ones(len(theirs), bool)
                for i in ours.tolist():
                    far = np.linalg.norm(at[theirs, :3] - place[i, :3], axis=1)
                    if not len(far):
                        continue
                    # (two faces of the part that lie on each other can be one in this copy: both names are that one then)
                    if (far[free] <= max(far.min(), 1e-6 * across)).any():
                        far[~free] = np.inf
                    elif far.min() > 1e-6 * across:
                        continue
                    close = np.flatnonzero(far <= far.min() + 1e-6 * across)
                    k = int(close[np.linalg.norm(at[theirs[close], 3:] - place[i, 3:], axis=1).argmin()])
                    free[k] = False
                    self[f"{letter}{int(ents[i, 1])}"] = int(now[theirs[k], 1])
