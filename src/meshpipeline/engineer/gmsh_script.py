# Responsibility: OPUS'S OWN GMSH SCRIPT FOR A WHOLE PART (Areen, 21 Dec: "yes build both"; 22 Dec: the main way past a failed
#   step): when a build failed and no setting reaches the failure, Opus writes the meshing steps for this one part; they run
#   locked down and the mesh they make comes back onto the part, where it meets every check a build of ours meets.
# Owns: what the script is given (the part in millimetres as the build prepared it, its own names and numbers, the surface mesh the
#   stopped build kept, the stop), trying it at the stop before any build (tried), and putting its mesh on the build's own model:
#   each of its volumes, faces and edges matched to ours by place and size, or by the names it was given.
# Boundaries: the script never runs in this process, only in the jail (sandbox/picture_jail.run_mesh: no network, no
#   secrets, one folder to write); what it hands back is numbers, read as numbers. A mesh that lost a part, or whose
#   volume is not the part's, is refused with why. ONE CHECK (judged), pure numbers: the script asks it itself by check(), the try
#   at the stop asks it, and the build asks it.
# Collaborates with: engineer/routes/gmsh_fea.py (the build), sandbox/picture_jail.py, sandbox/picture_child.py, engineer/session.py
#   (the try), engineer/script_part.py (a part with no CAD solid).
from __future__ import annotations

import hashlib
import io
import json
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.sandbox.picture_jail import Refused

OP = "script"
OTHER = "this script was written for another kind of mesh, so it was not run"
#: what a script is written for (its `for`): the solid parts, or the stage of the stop in another step (sheet_spot, plane_spot)
SOLID = "solid parts"
#: a volume, face or edge is the same one when its middle is this close (of the part's size) and its size this alike
PLACE, SIZE = 1e-4, 2e-3
#: the mesh's volume against the CAD's, part by part: straight elements on a curved wall lose a little
VOLUME_SHARE = 0.03
#: gmsh's linear element types and their nodes
NODES = {15: 1, 1: 2, 2: 3, 3: 4, 4: 4, 5: 8, 6: 6, 7: 5}
#: what a stopped build leaves for a script: the part, and its numbers; and a script's mesh that passed the check at the stop
PART, WHOLE, KEPT = "script_part.brep", "script_part.npz", "script_{}.npz"


def of(controls: list[dict[str, Any]], stage: str = SOLID) -> dict[str, Any] | None:
    """The script in force for this kind of mesh, by the stop it was written at: one written for another is not
    run (OTHER)."""
    return next((c for c in reversed(controls or []) if c.get("op") == OP and c.get("for", stage) == stage), None)


# ------------------------------------------------------------------------------------------------- what the script is given
def given(gmsh) -> dict[str, np.ndarray]:
    """The part as numbers: every entity (dimension, number) with its place, size and box, the faces round each part, and the
    surface mesh that stands on it. A part with no CAD solid: its faces as triangles, and its solids."""
    from meshpipeline.engineer import script_part as PARTS
    from meshpipeline.engineer.gmsh_prep import from_triangles
    if PARTS.needed(gmsh):
        faces, solids = PARTS.drawn(gmsh)
        return {**PARTS.given(faces, solids), "held": np.array([(v, h) for v, (h, _on) in solids.items()], dtype=float).reshape(-1, 2),
                "triangles": np.array([bool(from_triangles(gmsh))])}
    from meshpipeline.engineer import spot as SPOT
    from meshpipeline.engineer.gmsh_sizes import background_now
    from meshpipeline.engineer.routes.gmsh_fea import _landing
    from meshpipeline.sandbox.picture_lib.part_sizes import written
    from meshpipeline.sandbox.picture_lib.script_room import numbers
    model = gmsh.model
    ents, place = numbers(gmsh)
    out = {"entities": ents, "place": place,
           "size": np.array([0.0 if d == 0 else model.occ.getMass(d, t) for d, t in ents.tolist()], dtype=float),
           "box": np.array([model.occ.getBoundingBox(d, t) if d == 3 else [0.0] * 6 for d, t in ents.tolist()], dtype=float).reshape(-1, 6),
           "round": np.array([(t, abs(int(f))) for d, t in ents.tolist() if d == 3
                              for _d, f in model.getBoundary([(3, t)], combined=False, oriented=False)], dtype=np.int64).reshape(-1, 2),
           "rim": np.array([(d, t, abs(int(e))) for d, t in ents.tolist() if d in (1, 2)
                            for _d, e in model.getBoundary([(d, t)], combined=False, oriented=False)], dtype=np.int64).reshape(-1, 3),
           "P": np.zeros((0, 3)), "T": np.zeros((0, 3), dtype=np.int64), "F": np.zeros(0, dtype=np.int64),
           "sizes": np.array(json.dumps(written(gmsh, background_now(), _landing(gmsh)[1])))}
    if len(model.mesh.getElements(2)[0]):
        a = SPOT.arrays(gmsh)
        order = np.argsort(a["node_tags"])
        rows = [(int(a["entities"][i][1]), order[np.searchsorted(a["node_tags"], a["conn"][s:e].reshape(-1, 3), sorter=order)])
                for i, kind, s, e in a["blocks"].tolist() if kind == 2]
        if rows:
            X, T = a["xyz"].reshape(-1, 3), np.concatenate([t for _f, t in rows])
            used, T = np.unique(T, return_inverse=True)
            out.update(P=X[used], T=np.asarray(T).reshape(-1, 3), F=np.concatenate([np.full(len(t), f) for f, t in rows]))
    return out


def _save(f: Path, z: dict[str, np.ndarray]) -> None:
    with open(f"{f}.part", "wb") as fh:
        np.savez(fh, **z)
    Path(f"{f}.part").replace(f)


def _load(f: Path) -> dict[str, np.ndarray]:
    with np.load(f, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def _part(gmsh, ours: dict[str, np.ndarray], folder: Path) -> bytes:
    """The part's own CAD for a script, kept in `folder`; b"" where the model is triangles alone (a file of them, or a surface
    made anew): the script is given those, and gmsh has no CAD to write (22 Dec: it raised there, and a right script was lost)."""
    f = Path(folder) / PART
    if bool(ours.get("triangles", [False])[0]):
        f.unlink(missing_ok=True)
        return b""
    gmsh.write(str(f))
    return f.read_bytes()


def leave(gmsh, folder: Path) -> None:
    """What a script needs, beside the build that stopped, so that one can be tried there with no build. Never fails the build."""
    try:
        z = given(gmsh)
        _part(gmsh, z, folder)
        _save(Path(folder) / WHOLE, z)
    except Exception as exc:  # noqa: BLE001 - then a script is seen in the build itself
        print(f"script: nothing kept to try one at this stop ({type(exc).__name__}: {exc})")


def _with_output(line: str, run: Any) -> str:
    """The line, then what the script printed and what gmsh said while it ran."""
    return "\n".join(x for x in (line, run.print_out()) if x)


def _run(code: str, part: bytes, ours: dict[str, np.ndarray], cores: int, stop: dict[str, Any] | None) -> tuple[dict[str, np.ndarray], Any]:
    """(the script's mesh, which passed the check; the run). Raises Refused with why, all it said, and what it had made."""
    from meshpipeline.sandbox import picture_jail as JAIL

    def packed(*names: str) -> bytes:
        b = io.BytesIO()
        np.savez(b, **{k: ours[k] for k in names if k in ours})
        return b.getvalue()

    def check(f: Path) -> str:
        judged(_load(f), ours)
        return ""
    room: dict[str, Any] = ({"triangles": packed("P", "T", "F", "solids")} if "triangles" in ours and bool(ours["triangles"][0])
                            else {"whole": packed("entities", "place", "round", "P", "T", "F", "sizes")} if "entities" in ours else {})
    with tempfile.TemporaryDirectory(prefix="gmsh_script_") as d:
        got = Path(d) / "mesh.npz"
        run = JAIL.run_mesh(code, None if "triangles" in room else part, got, cores=cores, spot=stop, check=check, **room)
        if run.printed:
            print(run.printed)
        if not run.ok:
            raise run.refused(surface_of(run.left))
        z = _load(got)
    try:
        judged(z, ours)
    except Refused as exc:
        raise Refused(_with_output(f"your script ran through, and its mesh does not hold the part yet: {exc}", run),
                      exc.at, surface_of(z)) from exc
    except Exception as exc:  # noqa: BLE001 - a fault of ours, told as ours
        raise Refused(_with_output(f"{JAIL.RAN_THROUGH}; {JAIL.NOT_JUDGED}{type(exc).__name__}: {exc}", run),
                      surface=surface_of(z), ours=True) from exc
    return z, run


def surface_of(z: dict[str, np.ndarray] | None) -> tuple[np.ndarray, np.ndarray] | None:
    """The triangles of a script's mesh, to be drawn."""
    try:
        if not z or "blocks" not in z:
            return (z["P"], z["T"]) if z and len(z.get("T", ())) else None
        P, rows = _rows(z)
        T = [np.vstack([c[:, [0, i, i + 1]] for i in range(1, c.shape[1] - 1)]) for i, _k, c in rows if int(z["entities"][i][0]) == 2 and len(c)]
        return (P, np.concatenate(T)) if T else None
    except Exception:  # noqa: BLE001 - a picture is a courtesy
        return None


def tried(folder: Path, code: str, *, cores: int, stop: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """THE SCRIPT RUN AT THE STOP, BEFORE ANY BUILD: its mesh through the very check the build makes, and kept for the build. {said,
    surface}; None when the stopped build left nothing to try it on (the build then runs it); raises Refused, or Looked for one that
    ran to its end and left no mesh: no try, and what it printed is the answer."""
    folder = Path(folder)
    if not (folder / WHOLE).is_file():
        return None
    ours = _load(folder / WHOLE)
    part = folder / PART
    z, run = _run(code, part.read_bytes() if part.is_file() else b"", ours, cores, stop)
    _save(folder / KEPT.format(_key(code)), z)
    return {"said": _with_output(judged(z, ours)[1], run), "surface": surface_of(z), "at": []}


def _key(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()[:16]


def mesh(gmsh, code: str, *, cores: int, base: Path | None = None, stop: dict[str, Any] | None = None) -> str:
    """The script's mesh put on the model as it stands (on a part with no CAD solid the mesh is the part, engineer/script_part):
    the one kept when it was tried at the stop (`base`), else the script is run here. What it came to and all it said; raises
    with why, and says so when it was our own code round the script that failed."""
    from meshpipeline.sandbox import picture_jail as JAIL
    try:
        return _mesh(gmsh, code, cores, base, stop)
    except Refused:
        raise
    except Exception as exc:  # noqa: BLE001 - our own code round the script
        raise Refused(f"{JAIL.NOT_JUDGED}{type(exc).__name__}: {exc}", ours=True) from exc


def _mesh(gmsh, code: str, cores: int, base: Path | None, stop: dict[str, Any] | None) -> str:
    from meshpipeline.engineer import script_part as PARTS
    ours, z, said = given(gmsh), None, ""
    kept = Path(base) / KEPT.format(_key(code)) if base is not None else None
    if kept is not None and kept.is_file():
        try:
            z = _load(kept)
            judged(z, ours)
            said = "as it was tried at the stop"
        except (Refused, OSError, ValueError):
            z = None                            # (the part is not as it was at the stop: the script is run on it as it is now)
    if z is None:
        with tempfile.TemporaryDirectory(prefix="gmsh_script_") as d:
            z, run = _run(code, _part(gmsh, ours, Path(d)), ours, cores, stop)
        said = run.print_out()
    try:
        words = put(gmsh, z, ours) if "entities" in ours else PARTS.put(gmsh, z, *PARTS.back(ours))
    except Refused:
        raise
    except Exception as exc:  # noqa: BLE001 - a fault of ours, told as ours
        from meshpipeline.sandbox import picture_jail as JAIL
        raise Refused(f"{JAIL.RAN_THROUGH}; {JAIL.NOT_JUDGED}{type(exc).__name__}: {exc}", surface=surface_of(z), ours=True) from exc
    return "; ".join(x for x in ("meshed by the script", words, said) if x)


# ------------------------------------------------------------------------------------------------- the one check
def _rows(z: dict[str, np.ndarray]) -> tuple[np.ndarray, list[tuple[int, int, np.ndarray]]]:
    """(points, [(the entity's row, gmsh's element type, the elements by their rows of the points)])."""
    P, tags = z["xyz"].reshape(-1, 3), z["node_tags"].astype(np.int64)
    if not np.isfinite(P).all():
        raise Refused("it holds points that are not numbers")
    order, out = np.argsort(tags), []
    for i, kind, a, b in z["blocks"].reshape(-1, 4).tolist():
        if kind not in NODES:
            raise Refused(f"it has elements of gmsh type {kind}: only linear ones are taken (gmsh.model.mesh.setOrder(1) makes them so)")
        c = z["conn"][a:b].astype(np.int64)
        rows = order[np.minimum(np.searchsorted(tags, c, sorter=order), len(tags) - 1)] if len(tags) else np.zeros(len(c), dtype=np.int64)
        if len(c) and (not len(tags) or (tags[rows] != c).any()):
            raise Refused("its elements name nodes that are not in it")
        out.append((i, kind, rows.reshape(-1, NODES[kind])))
    return P, out


def _volume(P: np.ndarray, c: np.ndarray) -> float:
    from meshpipeline.engineer.gmsh_facts import _AS_TETS
    return sum(abs(float(np.einsum("ij,ij->i", P[c[:, b]] - P[c[:, a]], np.cross(P[c[:, d]] - P[c[:, a]], P[c[:, e]] - P[c[:, a]])).sum())) / 6.0
               for a, b, d, e in _AS_TETS[c.shape[1]])


def chords(P: np.ndarray, cells: list[np.ndarray], faces: list[np.ndarray]) -> float:
    """What the flat facets of a body cut off its round faces (+) or add to its hollow ones (-), mm3, by the mesh alone: over each
    facet the face stands as high as its bend makes it, the bend being how the facets of one face (`faces`: the facets on each) turn
    from corner to corner. (22 Dec: a pin at the build's own twelve elements round loses 4.5% of its volume to them.)"""
    from meshpipeline.engineer.pictures import _CELL_FACES
    from meshpipeline.engineer.script_part import _tris

    def keys(x: np.ndarray) -> np.ndarray:
        out = np.column_stack([x, x[:, -1]]) if x.shape[1] == 3 else x
        out = np.sort(np.where((np.arange(4) == 3) & (out[:, 2] == out[:, 3])[:, None], -1, out), axis=1)
        return out
    if not faces:
        return 0.0
    q = np.vstack([c[:, [*f, f[-1]][:4]] for c in cells for f in _CELL_FACES[c.shape[1]]])
    inside = np.vstack([P[c].mean(axis=1) for c in cells for _f in _CELL_FACES[c.shape[1]]])
    _u, first, n = np.unique(keys(q), axis=0, return_index=True, return_counts=True)
    q, inside = q[first[n == 1]], inside[first[n == 1]]
    named = np.concatenate([np.full(len(f), i) for i, f in enumerate(faces)])
    _u, back = np.unique(np.concatenate([keys(q), *(keys(f) for f in faces)]), axis=0, return_inverse=True)
    back = np.asarray(back).ravel()
    of = np.full(back.max() + 1, -1)
    of[back[len(q):]] = named
    T, at = _tris(q)
    face, inside = of[back[:len(q)]][at], inside[at]
    T, face, inside = T[face >= 0], face[face >= 0], inside[face >= 0]
    X = P[T]
    N = np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0])
    area = 0.5 * np.linalg.norm(N, axis=1)
    N *= (np.sign(np.einsum("ij,ij->i", N, X[:, 0] - inside)) / np.maximum(2.0 * area, 1e-300))[:, None]        # (outward, of length one)
    # (each corner of a face: the mean way out and the mean middle of its facets there. At the rim of a face both lie to one side,
    # so the bend between two corners is the turn over the way between those middles)
    _u, corner = np.unique(np.column_stack([np.repeat(face, 3), T.ravel()]), axis=0, return_inverse=True)
    corner, weight = np.asarray(corner).reshape(-1, 3), np.repeat(area, 3)
    total = np.maximum(np.bincount(corner.ravel(), weight), 1e-300)
    way, mid = (np.column_stack([np.bincount(corner.ravel(), weight * np.repeat(v[:, k], 3)) for k in range(3)]) / total[:, None]
                for v in (N, X.mean(axis=1)))
    way /= np.maximum(np.linalg.norm(way, axis=1), 1e-300)[:, None]
    high = np.zeros(len(T))
    for i, j in ((0, 1), (1, 2), (2, 0)):
        e = X[:, j] - X[:, i]
        turn, apart = (np.einsum("ij,ij->i", v[corner[:, j]] - v[corner[:, i]], e) for v in (way, mid))
        long = np.einsum("ij,ij->i", e, e)
        high += np.where(apart > 0.2 * long, turn / np.where(apart > 0, apart, 1.0) * long, 0.0) / 8.0
    return float((area * high).sum() / 3.0)


def match(ours: list[tuple[int, float, np.ndarray]], place: np.ndarray, size: float, diag: float,
          taken: set[int]) -> int | None:
    """Our entity that stands where this one stands, or None."""
    best, best_d = None, PLACE * diag
    for t, s, c in ours:
        if t in taken or abs(s - size) > SIZE * max(abs(s), abs(size)) + 1e-12:
            continue
        far = float(np.linalg.norm(c - place))
        if far <= best_d:
            best, best_d = t, far
    return best


def _body(name: str, volume: float, box: np.ndarray) -> str:
    return f"{name} ({volume:.5g} mm3, box " + ", ".join(f"{round(float(v), 6) + 0.0:.4g}" for v in box) + ")"


def _bodies(z: dict[str, np.ndarray], rows: dict[int, list], P: np.ndarray, held: dict[int, float], mine: dict[int, tuple[float, np.ndarray]],
            to: dict[int, int], diag: float) -> dict[int, float]:
    """Every volume of the script's given one of our parts (`to`, the exact ones in it already): the part whose box and volume are
    most like its own, several to one when it was cut. Refused when a part has none, or its mesh does not hold the part's volume
    beside what flat facets cut off its round faces (chords), which is returned for the parts it was measured on."""
    boxes = {}
    for i in held:
        x = P[np.unique(np.concatenate([c.ravel() for _k, c in rows[i]]))]
        boxes[i] = np.concatenate([x.min(axis=0), x.max(axis=0)])
    for i in [i for i in held if i not in to]:
        def off(t: int, i: int = i) -> float:
            volume, box = mine[t]
            out = np.concatenate([box[:3] - boxes[i][:3], boxes[i][3:] - box[3:]]).clip(0.0)     # (how far it stands out of it)
            return float(out.max()) / diag * 1e3 + float(np.abs(box - boxes[i]).max()) / diag + abs(volume - held[i]) / max(volume, held[i], 1e-300)
        to[i] = min(mine, key=off)
    where = {t: [i for i in held if to[i] == t] for t in mine}
    made = {t: sum(held[i] for i in on) for t, on in where.items()}
    bad = [t for t, (v, _b) in mine.items() if abs(made[t] - v) > VOLUME_SHARE * abs(v)]
    faces = [c for i in rows if int(z["entities"][i][0]) == 2 for c in [np.vstack([np.column_stack([c, c[:, -1]])[:, :4] for _k, c in rows[i]])]]
    cut = {t: chords(P, [c for i in where[t] for _k, c in rows[i]], faces) for t in bad if where[t]}
    bad = [t for t in bad if abs(made[t] + cut.get(t, 0.0) - mine[t][0]) > VOLUME_SHARE * abs(mine[t][0])]
    if not bad:
        return cut

    def named(i: int) -> str:
        return _body("P" + str(to[i]) if "named" in z else f"body {int(z['entities'][i][1])}", held[i], boxes[i])
    told = [_body(f"P{t}", *mine[t]) + (" is not in it" if not where[t] else " stands in it as " + " and ".join(map(named, where[t][:4]))
                                        + (f" and {len(where[t]) - 4} more" if len(where[t]) > 4 else "")) for t in bad]
    raise Refused("; ".join(told[:12]) + (f"; and {len(told) - 12} more parts" if len(told) > 12 else "")
                  + f". Each part must hold its own volume to {100 * VOLUME_SHARE:g}%, beside what flat triangles cut off its round faces"
                  + "".join(f" (P{t}: {cut[t]:.4g} mm3)" for t in bad if abs(cut.get(t, 0.0)) > 1e-3 * abs(mine[t][0]))
                  + f"; the other {len(mine) - len(bad)} do",
                  [[round(float(v), 4) for v in (mine[t][1][:3] + mine[t][1][3:]) / 2] for t in bad])


def judged(z: dict[str, np.ndarray], ours: dict[str, np.ndarray]) -> tuple[Any, str]:
    """THE ONE CHECK of a script's mesh of a whole part: ({its entity's row: (dimension, our number)}, what it holds in words).
    Raises Refused with the facts and the places."""
    if "entities" not in ours:
        from meshpipeline.engineer import script_part as PARTS
        got = PARTS.judged(z, *PARTS.back(ours))
        return got, got["said"]
    P, all_rows = _rows(z)
    ents = z["entities"].reshape(-1, 2).astype(int)
    rows: dict[int, list] = {}
    for i, kind, c in all_rows:
        rows.setdefault(i, []).append((kind, c))
    solid = [i for i, (d, _t) in enumerate(ents) if d == 3 and i in rows]
    held = {i: sum(_volume(P, c) for _k, c in rows[i]) for i in solid}
    at = {(int(d), int(t)): k for k, (d, t) in enumerate(ours["entities"].tolist())}
    mine = {t: (float(ours["size"][k]), ours["box"][k]) for (d, t), k in at.items() if d == 3}
    diag = float(np.linalg.norm(np.ptp(ours["place"][:, :3], axis=0))) or 1.0
    to: dict[int, tuple[int, int]] = {}
    if "named" in z:
        if strange := [f"{'F' if d == 2 else 'P'}{t}" for d, t in ents.tolist() if (d, t) not in at]:
            raise Refused("the part has no " + ", ".join(strange[:12]))
        to = {i: (int(d), int(t)) for i, (d, t) in enumerate(ents)}
        body = {i: int(ents[i][1]) for i in solid}
        cut = _bodies(z, rows, P, held, mine, body, diag)
    else:
        by = {d: [(t, float(ours["size"][k]), ours["place"][k, :3]) for (dd, t), k in at.items() if dd == d] for d in range(4)}
        taken: dict[int, set[int]] = {d: set() for d in range(4)}
        for i, (d, _t) in enumerate(ents.tolist()):
            t = match(by[d], z["place"][i], float(z["size"][i]), diag, taken[d]) if d < 3 or i in held else None
            if t is not None:
                to[i] = (d, t)
                taken[d].add(t)
        body = {i: to[i][1] for i in solid if i in to}
        cut = _bodies(z, rows, P, held, mine, body, diag)
        to.update({i: (3, t) for i, t in body.items()})
        _others(z, ents, to, by, taken, ours)
    _outside(P, rows, ents, body)
    n = sum(len(c) for i in solid for _k, c in rows[i])
    off = {t: 100 * (sum(held[i] for i in solid if body[i] == t) / (mine[t][0] or 1.0) - 1) for t in mine}
    return to, f"{n:,} elements in {len(mine)} part(s); its volume against the CAD's: " + ", ".join(
        f"P{t} {off[t]:+.2g}%" + (f" ({100 * cut[t] / mine[t][0]:.2g}% cut off its round faces by flat triangles)" if t in cut else "")
        for t in sorted(mine, key=lambda t: -abs(off[t]))[:6]) + (" (the six furthest off)" if len(mine) > 6 else "")


def _others(z: dict[str, np.ndarray], ents: np.ndarray, to: dict[int, tuple[int, int]], by: dict[int, list],
            taken: dict[int, set[int]], ours: dict[str, np.ndarray]) -> None:
    """The script's faces, edges and points that stand on none of ours as they are, by what lies beside them in its mesh: a face on
    the skin of a part is of the part's face it lies on; one between two pieces of a part (a cut through it) is of the part. An edge
    or a point is of our edge or point that the faces or edges beside it share, and of one of those when they share none (a cut the
    script made in a face, or a rim where two bodies were joined)."""
    beside: dict[int, list[int]] = {}
    row = {(int(d), int(t)): i for i, (d, t) in enumerate(ents)}
    for i, t in z["sides"].reshape(-1, 2).tolist():
        if (k := row.get((int(ents[i][0]) + 1, int(t)))) is not None:
            beside.setdefault(i, []).append(k)
    rim: dict[tuple[int, int], set[int]] = {}
    for d, t, e in np.asarray(ours.get("rim", ())).reshape(-1, 3).tolist():
        rim.setdefault((d, t), set()).add(e)
    for v, s in np.asarray(ours.get("round", ())).reshape(-1, 2).tolist():
        rim.setdefault((3, v), set()).add(s)
    skin = _skin(ours)
    at = z["node_start"]

    def nearest(d: int, i: int, among: set[int]) -> tuple[int, int]:
        # (from the script's place to the end of ours, so a long edge that was cut is as near to each piece as it is)
        rows = [r for r in by[d] if r[0] in among] or [r for r in by[d] if r[0] not in taken[d]] or by[d]
        if not rows:
            raise Refused(f"it has {('a point', 'an edge', 'a face')[d]} and the part has none")
        return d, min(rows, key=lambda r: (max(0.0, float(np.linalg.norm(r[2] - z["place"][i])) - (r[1] / 2 if d == 1 else 0.0)),
                                           float(np.linalg.norm(r[2] - z["place"][i]))))[0]
    for d in (2, 1, 0):
        for i in [i for i in range(len(ents)) if int(ents[i][0]) == d and i not in to]:
            up = [to[k] for k in beside.get(i, []) if k in to]
            if d == 2:
                if len(up) > 1 and len(set(up)) == 1:
                    to[i] = up[0]
                    continue
                among = set().union(*(rim.get(u, set()) for u in up))
                got = skin(z["xyz"].reshape(-1, 3)[int(at[i]):int(at[i + 1])], among) if skin else None
                to[i] = (2, got) if got is not None else nearest(2, i, among)
                continue
            low = min((u[0] for u in up), default=None)               # (a cut face inside a part says less than the faces it ends on)
            on = list(dict.fromkeys(u for u in up if u[0] == low))
            shared = set.intersection(*(rim.get(u, set()) for u in on)) if low == d + 1 and (len(on) > 1 or len(up) == 1) else set()
            to[i] = nearest(d, i, shared) if shared or not on else on[0]


def _skin(ours: dict[str, np.ndarray]) -> Callable[[np.ndarray, set[int]], int | None] | None:
    """Which face of ours points lie on, from the surface mesh that stands on the part (None: none stands on it)."""
    if not len(ours.get("T", ())):
        return None
    from scipy.spatial import cKDTree
    F, mid = np.asarray(ours["F"]), ours["P"][ours["T"]].mean(axis=1)

    def on(points: np.ndarray, among: set[int]) -> int | None:
        keep = np.flatnonzero(np.isin(F, list(among))) if among else np.arange(len(F))
        if not len(points) or not len(keep):
            return None
        which = F[keep[cKDTree(mid[keep]).query(points)[1]]]
        faces, many = np.unique(which, return_counts=True)
        return int(faces[int(np.argmax(many))])
    return on


def _outside(P: np.ndarray, rows: dict[int, list], ents: np.ndarray, body: dict[int, int]) -> None:
    """Refused when a facet on the outside of the volumes, or between two parts, is on no face."""
    from meshpipeline.engineer.script_part import _skin
    try:
        q, _vol, _behind = _skin([(body[i], kind, c) for i in body for kind, c in rows[i]])
    except RuntimeError as exc:
        raise Refused(str(exc)) from exc

    def keys(x: np.ndarray) -> np.ndarray:      # (a triangle as four, its last corner none)
        four = np.column_stack([x, np.full(len(x), -1)]) if x.shape[1] == 3 else x.copy()
        if x.shape[1] == 4:
            four[x[:, 2] == x[:, 3], 3] = -1
        return np.sort(four, axis=1)
    on = np.concatenate([np.zeros((0, 4), dtype=np.int64), *(keys(c) for i in rows if int(ents[i][0]) == 2 for _k, c in rows[i])])
    both, back = np.unique(np.concatenate([keys(q), on]), axis=0, return_inverse=True)
    back = np.asarray(back).ravel()
    faced = np.zeros(len(both), bool)
    faced[back[len(q):]] = True
    bare = np.flatnonzero(~faced)
    if len(bare):
        at = np.array([P[both[k][both[k] >= 0]].mean(axis=0) for k in bare[:6]])
        raise Refused(f"{len(bare):,} of the {len(q):,} facets on the outside of its volumes, or between two parts, are on none of its "
                      "faces, the first near ({:.4g}, {:.4g}, {:.4g}) mm".format(*at[0]), at.round(4).tolist())


def put(gmsh, z: dict[str, np.ndarray], ours: dict[str, np.ndarray] | None = None) -> str:
    """The script's mesh onto this model, checked first (judged): nodes and elements by what of ours they lie on. What it holds in
    words."""
    to, said = judged(z, ours if ours is not None else given(gmsh))
    ents = z["entities"].reshape(-1, 2)
    gmsh.model.mesh.clear()
    n_at, tags, xyz = z["node_start"], z["node_tags"].astype(np.uint64), z["xyz"].reshape(-1, 3)
    for i in range(len(ents)):
        a, b = int(n_at[i]), int(n_at[i + 1])
        if b > a and i in to:
            gmsh.model.mesh.addNodes(*to[i], tags[a:b], xyz[a:b].ravel())
    next_tag = 1
    for i, kind, a, b in z["blocks"].reshape(-1, 4).tolist():
        if to.get(i, (None,))[0] != int(ents[i][0]):      # (a cut inside a part, an edge inside a face: its nodes alone stay)
            continue
        conn = z["conn"][a:b].astype(np.uint64)
        n = len(conn) // NODES[kind]
        gmsh.model.mesh.addElements(*to[i], [kind], [np.arange(next_tag, next_tag + n, dtype=np.uint64)], [conn])
        next_tag += n
    return said
