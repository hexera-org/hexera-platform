# Responsibility: A BUILD THAT FAILS AT ONE SPOT IS FIXED THERE (Areen, 22 Dec: "when it fails on the spot, Opus goes in and
#   fixes the spot"): the build stops where it failed and keeps the surface it had made; Opus is told the place and says
#   what to do there; the next build starts from that surface, changes the spot alone, and carries on.
# Owns: what is kept of a stopped build (SURFACE, FILE), the fixes (HOWS), and which failures stop a build.
# Boundaries: inside a gmsh child. It decides no fix: the command fix_spot is Opus's. Everything outside the spot stays
#   node for node, by construction: only the spot's own faces, and curves none but they bound, take a script's mesh.
# Collaborates with: engineer/routes/gmsh_fea.py (the build), engineer/surface_cross.py (crossings, faces meshed again),
#   engineer/session.py (fix_spot, what Opus is told), sandbox/picture_jail.py (a script runs locked down).
from __future__ import annotations

import hashlib
import json
import tempfile
from collections.abc import Set
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engineer import fix_args as FA
from meshpipeline.engines.bodyfit import wall_spot as WS
from meshpipeline.engines.gmsh import gmsh_log

OP = "fix_spot"
HOWS = ("fill_apart", "fill_with", "finer", "cut_out", "remesh", "script", "resurface")
#: how a resurface makes the part's surface without gmsh's own faces: its triangles (the CAD kernel's, or the file's own)
#: meshed again to the sizes asked; those triangles as they are; wrapped from outside; the last one made this way opened
#: and closed again where the volume mesher stopped on it
SURFACES = ("remeshed", "as_drawn", "wrapped", "mended")
FILE, SURFACE = "spot.json", "spot_surface.npz"
#: gmsh's own 2D algorithms a face can be meshed with
MESHERS = {"meshadapt": 1, "delaunay": 5, "frontal": 6}
#: the volume meshers the kept surface can be filled with (gmsh's Mesh.Algorithm3D)
FILLERS = {"delaunay": 1, "frontal": 4, "hxt": 10}
#: an entity stands where it stood when its middle is this close, of the part's size
SAME = 1e-6
#: the places told of one part's open surface
PLACES = 4
#: a script's nodes lie on the CAD face this closely (of the part's size)
ON_CAD = 1e-4


class Stopped(RuntimeError):
    """The build stops at a spot: `faces`, `parts` (tags) and `at` (mm) say where, `kind` what stopped (crossing,
    surface, volume, curving, crash, quiet, fix), `count` how much of it there is, `size` the triangles there now (mm)."""

    def __init__(self, why: str, faces: list[int], parts: list[int], at: list[list[float]], touch: bool = False,
                 kind: str = "crossing", count: int = 0, size: float | None = None,
                 pairs: list[dict[str, Any]] | None = None):
        super().__init__(why)
        self.faces, self.parts, self.at, self.touch = faces, parts, at, touch
        self.pairs = pairs or []
        self.kind, self.count, self.size = kind, int(count), size


def problems(c: dict[str, Any]) -> list[str]:
    """What is wrong with a fix, in words (engineer/controls, which also looks up its parts and faces)."""
    how, out = c.get("how"), []

    def named(key: str, letter: str) -> bool:
        refs = c.get(key)
        return isinstance(refs, list) and bool(refs) and all(str(r).startswith(letter) for r in refs)
    if how not in HOWS:
        return ["how: one of " + ", ".join(HOWS)]
    if how == "fill_apart" and not named("parts", "P"):
        out.append("parts: P1... - the parts to fill on their own")
    if how == "fill_with" and (len(by := {str(c[k]) for k in ("volume_mesher", "fill") if c.get(k)}) != 1
                               or not by <= set(FILLERS)):
        out.append(("volume_mesher and fill are the same thing here and you gave two: " if len(by) > 1 else "")
                   + "volume_mesher: one of " + ", ".join(FILLERS))
    if (how == "script" or how == "remesh" and not placed(c)) and not named("faces", "F"):
        out.append("faces: F12... - the spot's own faces")
    if placed(c):
        try:
            place_of(c)
        except ValueError as exc:
            out.append(str(exc))
        if how == "remesh" and not c.get("size_mm"):
            out.append("size_mm: what the place is meshed at")
    if how == "remesh":
        from meshpipeline.engineer.controls import size_or_mesher
        out += size_or_mesher(c, MESHERS, needed=not placed(c))
    if how == "resurface":
        if c.get("surface") not in SURFACES:
            out.append("surface: one of " + ", ".join(SURFACES))
        out += [f"{k}: {w}" for k, top, w in (("distance_mm", float("inf"), "above 0"), ("fold_deg", 180.0, "between 0 and 180"))
                if c.get(k) is not None and not (isinstance(c[k], (int, float)) and 0 < c[k] < top)]
    if how == "script" and not str(c.get("code") or "").strip():
        out.append("code: the python to run")
    return out


def filler_of(c: dict[str, Any]) -> str:
    """The filler a fix names (fill is the same word)."""
    return str(c.get("volume_mesher") or c.get("fill") or "")


def before(c: dict[str, Any], was: Path, scene_npz: Path) -> tuple[str, dict[str, Any]]:
    """Why a fix would change nothing, known before anything is built ("" when it would), and what it reaches."""
    if placed(c):
        return _place_before(c, was, scene_npz)
    if c.get("how") == "finer":
        pairs = (read(was) or {}).get("pairs") or []
        on = [p for p in pairs if not c.get("faces") or set(p["faces"]) & set(c["faces"])]
        if pairs and not on:
            return (f"the surface does not cross itself on {', '.join(c['faces'])}, so nothing would change; it does at "
                    + _crossings(pairs)), {}
        if said := _touch_only(on):         # (told, not refused: Opus judges)
            return "", {"measured_there": said}
        return "", {"crossings": f"those of {len(on)} of the {len(pairs)} pairs of faces that cross; the others stay as they are"} \
            if c.get("faces") else {}
    now = str((read(was) or {}).get("filled_with") or "")
    if c.get("how") == "fill_with" and now and filler_of(c) == now:
        return f"{now} is the filler that stopped: it would do the same again on the same surface", {}
    return "", {"filled_when_it_stopped": now} if c.get("how") == "fill_with" and now else {}


def _crossings(pairs: list[dict[str, Any]]) -> str:
    return "; ".join(" and ".join(p["faces"]) for p in pairs[:FX.TOLD])


def _touch_only(pairs: list[dict[str, Any]]) -> str:
    """Why a finer size does nothing for these crossings: every one is of two faces that touch or lie on each other in the CAD
    ("" when not)."""
    if not pairs or not all(p.get("touch_in_the_cad") for p in pairs):
        return ""
    parts = sorted({q for p in pairs for q in p.get("parts") or []}, key=lambda q: int(q[1:]))
    if len(parts) < 2:
        return f"{_crossings(pairs)} lie on each other in the CAD itself, on one part: they cross at every size, so finer changes nothing there"
    return (f"{_crossings(pairs)} only touch in the CAD: they cross at every size, so finer changes nothing there. "
            f"Fill their parts apart ({', '.join(parts)}), or mesh the faces another way")


def finer_words(got: dict[str, Any]) -> str:
    """What finer triangles did to the crossings asked for (surface_cross.mend), measured."""
    if not got["left"]:
        return f"measured: {got['first']} triangles crossed there, none does now, after {got['rounds']} round(s)"
    if back := got.get("put_back_at"):
        return (f"measured: {got['first']} triangles crossed there and {back} when they were finer, so the surface was put back as it "
                "was: these faces cross or lie on each other in the CAD, and no size frees them")
    return (f"measured: {got['first']} triangles crossed there, {got['left']} still do after {got['rounds']} round(s)"
            + ("" if got["left"] < got["first"] else ": finer does not free them"))


def placed(c: dict[str, Any]) -> bool:
    """Whether a fix names a place (one or more points with a reach, or boxes)."""
    return any(FA.given(c.get(k)) for k in FA.PLACE)


def place_of(c: dict[str, Any], stop: dict[str, Any] | None = None) -> FA.Area:
    """The place a fix names; a reach alone goes round the stop's own places."""
    a = FA.area({k: c[k] for k in FA.PLACE if FA.given(c.get(k))})
    if a.radius:
        if not (stop or {}).get("at_mm"):
            raise ValueError("reach_mm: there is no place of the stop to go round, so give the places too (at_mm)")
        a.balls, a.radius = [[*map(float, p[:3]), a.radius] for p in (stop or {})["at_mm"]], None
    if a.at:
        raise ValueError("at_mm: say how far round it too, reach_mm")
    if a.faces:
        raise ValueError("where: boxes and points here; the faces go in faces")
    return a


def _place_before(c: dict[str, Any], was: Path, scene_npz: Path) -> tuple[str, dict[str, Any]]:
    """What a fix in a place reaches: the faces that reach into it, and their triangles there on the surface that was kept."""
    from meshpipeline.cad.nearest_triangle import into
    try:
        a = place_of(c)
    except ValueError as exc:
        return str(exc), {}
    if off := FA.off_the_wall(a, scene_npz):
        return off, {}
    own = named(c)
    with np.load(scene_npz) as z:
        there = {int(f) for f in np.unique(z["F"][into(z["X"][z["T"]], a.balls, a.boxes)])}
    on = own & there if own else there
    if not on:
        return f"{_names(sorted(own))}: nothing of it is {FA.words(a)}; there: {_names(sorted(there))}", {}
    said: dict[str, Any] = {"reaches": FA.words(a), "faces": [f"F{f}" for f in sorted(on)]}
    if c.get("how") != "remesh":
        near = [p for p in (read(was) or {}).get("pairs") or [] if {int(f[1:]) for f in p["faces"]} <= there
                and (not own or own & {int(f[1:]) for f in p["faces"]})]
        return _touch_only(near), said
    edge = _edges_there(was, on, a)
    said["triangles_there_now_mm"] = float(f"{edge:.4g}") if edge else "unknown"
    if edge and float(c["size_mm"]) >= edge:
        return (f"size_mm {float(c['size_mm']):g}: the triangles there are {edge:.4g} mm already, and a size in a place only makes "
                "finer. For coarser, name the faces and no place"), said
    return "", said


def _edges_there(was: Path, faces: Set[int], a: FA.Area) -> float | None:
    """The middle edge (mm) of these faces' triangles in a place, on the surface a build kept."""
    from meshpipeline.cad.nearest_triangle import into
    try:
        with np.load(Path(was) / SURFACE, allow_pickle=False) as f:
            z = {k: f[k] for k in f.files}
    except (OSError, ValueError):
        return None
    at = np.zeros(int(z["node_tags"].max(initial=0)) + 1, np.int64)
    at[z["node_tags"]] = np.arange(len(z["node_tags"]))
    X, L = z["xyz"].reshape(-1, 3), [np.zeros(0)]
    for i, kind, s, e in z["blocks"]:
        d, t = z["entities"][int(i)]
        if d == 2 and int(t) in faces and int(kind) == 2:
            P = X[at[z["conn"][int(s):int(e)]]].reshape(-1, 3, 3)
            P = P[into(P, a.balls, a.boxes)]
            L.append(np.linalg.norm(P - np.roll(P, 1, axis=1), axis=2).ravel())
    edges = np.concatenate(L)
    return float(np.median(edges)) if len(edges) else None


def of(controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in controls or [] if c.get("op") == OP]


def resurfaced(run_dir: Path, controls: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The surface Opus asked for in place of gmsh's own faces, None when it asked for none: the last such fix, and for
    "mended" the folder of the surface it opens again and where. A mended surface is of the sizes it was made with: when
    anything else changed since, the surface it came from is made again instead."""
    from meshpipeline.engines.mesher_log import stopped_at

    mine = [c for c in of(controls) if c.get("how") == "resurface"]
    if not mine:
        return None
    last = mine[-1]
    if last.get("surface") == "mended":
        folder = run_dir / "builds" / str(last.get("base") or "")
        try:
            was = json.loads((folder / "job.json").read_text(encoding="utf-8")).get("controls") or []
        except (OSError, ValueError):
            was = []
        at = stopped_at(folder / "build.log") or next(iter((read(folder) or {}).get("at_mm") or []), None)
        if at and _plain(was) == _plain([c for c in controls if c is not last]):
            return {"surface": "mended", "folder": str(folder), "places": [[float(x) for x in at]]}
        last = next((c for c in reversed(mine[:-1]) if c.get("surface") != "mended"), {**last, "surface": "remeshed"})
    return {"surface": last["surface"], **{k: float(last[k]) for k in ("distance_mm", "fold_deg") if last.get(k)}}


def _plain(controls: list[dict[str, Any]]) -> list[str]:
    return [json.dumps({k: v for k, v in c.items() if k != "id"}, sort_keys=True) for c in controls]


def base_of(run_dir: Path, controls: list[dict[str, Any]]) -> Path | None:
    """The stopped build whose surface this one starts from: the last fix's base, when nothing but that fix was added
    since (other sizes make another surface: it is meshed afresh and every fix made on it)."""
    fixes = of(controls)
    if not fixes:
        return None
    folder = run_dir / "builds" / str(fixes[-1].get("base") or "")
    try:
        was = json.loads((folder / "job.json").read_text(encoding="utf-8")).get("controls") or []
    except (OSError, ValueError):
        return None
    same = _plain(was) == _plain([c for c in controls if c is not fixes[-1]])
    return folder if same and (folder / SURFACE).exists() else None


# ------------------------------------------------------------------------------------------------- the surface kept
def _place(gmsh, dim: int, tag: int) -> list[float]:
    """The entity by where it is, to know it again when the part is read again."""
    if dim == 0:
        return list(gmsh.model.getValue(0, tag, []))
    if not gmsh.model.getType(dim, tag).startswith("Discrete"):
        return list(gmsh.model.occ.getCenterOfMass(dim, tag))
    # (read from triangles: no CAD kernel to ask, so its curves' middles, which no mesh moves)
    curves = [tag] if dim == 1 else [abs(c) for _d, c in gmsh.model.getBoundary([(2, tag)], False, False)]
    mid = [gmsh.model.getValue(1, c, [sum(float(v[0]) for v in gmsh.model.getParametrizationBounds(1, c)) / 2])
           for c in curves]
    return np.mean(mid, axis=0).tolist() if mid else [0.0, 0.0, 0.0]


def arrays(gmsh) -> dict[str, np.ndarray]:
    """The mesh of the model's points, curves and faces as plain arrays, by the entity each node and element lies on."""
    ents = [(d, t) for d, t in gmsh.model.getEntities() if d < 3]
    place, start, tags, xyz, uv, ustart, blocks, conn, at = [], [0], [], [], [], [0], [], [], 0
    for i, (d, t) in enumerate(ents):
        place.append(_place(gmsh, d, t))
        nt, nx, nu = gmsh.model.mesh.getNodes(d, t, False, d > 0)
        tags.append(np.asarray(nt, dtype=np.int64))
        xyz.append(np.asarray(nx, dtype=float))
        uv.append(np.asarray(nu, dtype=float))
        start.append(start[-1] + len(nt))
        ustart.append(ustart[-1] + len(uv[-1]))
        for kind, _el, nodes in zip(*gmsh.model.mesh.getElements(d, t), strict=True):
            blocks.append((i, int(kind), at, at + len(nodes)))
            conn.append(np.asarray(nodes, dtype=np.int64))
            at += len(nodes)
    return {"entities": np.array(ents, dtype=np.int64), "place": np.array(place, dtype=float),
            "node_start": np.array(start, dtype=np.int64), "node_tags": np.concatenate(tags or [np.zeros(0, np.int64)]),
            "xyz": np.concatenate(xyz or [np.zeros(0)]), "uv": np.concatenate(uv or [np.zeros(0)]),
            "uv_start": np.array(ustart, dtype=np.int64), "blocks": np.array(blocks, dtype=np.int64).reshape(-1, 4),
            "conn": np.concatenate(conn or [np.zeros(0, np.int64)])}


def keep(gmsh, folder: Path) -> None:
    """The surface as it stands, beside the build. Never fails the build."""
    try:
        tmp = Path(folder) / f"{SURFACE}.part"
        with open(tmp, "wb") as fh:
            np.savez(fh, **arrays(gmsh))
        tmp.replace(Path(folder) / SURFACE)
    except Exception as exc:  # noqa: BLE001 - then a fix starts from the part instead
        print(f"spot: the surface was not kept ({type(exc).__name__}: {exc})")


def say(folder: Path, stop: Stopped, scene: dict[str, Any] | None = None, **more: Any) -> None:
    """The spot written beside the build. A face or part gmsh gave no place for is placed by its own middle."""
    at = [[round(float(x), 4) for x in p] for p in stop.at]
    faces, parts = [f"F{f}" for f in stop.faces], [f"P{p}" for p in stop.parts]
    rows = {str(r.get("id")): r for k in ("faces", "parts") for r in (scene or {}).get(k) or []}
    if not parts:
        parts = sorted({str(p) for f in faces for p in (rows.get(f) or {}).get("parts") or []})
    if not at:
        at = [rows[i]["centre_mm"] for i in (faces or parts) if (rows.get(i) or {}).get("centre_mm")]
    try:
        made = json.loads((Path(folder) / "job.json").read_text(encoding="utf-8")).get("resurface") or {}
    except (OSError, ValueError):
        made = {}
    (Path(folder) / FILE).write_text(json.dumps({
        "why": str(stop), "kind": stop.kind, "count": stop.count, "faces": faces, "parts": parts, "at_mm": at,
        "they_touch_in_the_cad": stop.touch, "surface_kept": (Path(folder) / SURFACE).exists(),
        **({"parts_in_all": n} if (n := len((scene or {}).get("parts") or [])) else {}),
        **({"pairs": stop.pairs} if stop.pairs else {}), **({"surface_made": made["surface"]} if made else {}),
        **({"triangles_there_mm": float(f"{stop.size:.4g}")} if stop.size else {}), **more}),
        encoding="utf-8")


def from_log(folder: Path, why: str, *, threads: int, quiet: list[int] | None = None) -> Stopped:
    """A build whose mesher died or hung and could say nothing: the faces (or parts) it was on when its log ends - as
    many as it meshes at once, so they are suspects, not the culprit. `quiet`: the faces the surface watch named."""
    try:
        text = (Path(folder) / "build.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    kind = "quiet" if quiet else "crash"
    word = "went quiet" if quiet else "stopped"
    filling = gmsh_log.fillings(text)
    if filling and not quiet:
        return Stopped(f"the mesher {word} while filling {filling[-1].strip()}: {why}", [], tags_of(filling[-1].split()), [],
                       kind=kind)
    rows = gmsh_log.meshings(text)
    if not rows and not quiet:
        return Stopped(f"the mesher {word} before it meshed any face: {why}", [], [], [], kind=kind)
    last = rows[-1][0] if rows else "surface"
    names = quiet or list(dict.fromkeys(n for what, n in reversed(rows) if what == last))[:max(1, threads)]
    if last == "curve":
        return Stopped(f"the mesher {word} on the edges it was on last, {', '.join(f'E{n}' for n in names)}: {why}", [],
                       [], [], kind=kind)
    return Stopped(f"the mesher {word} while meshing {', '.join(f'F{n}' for n in names)} (the faces it was on last"
                   f"{'' if len(names) == 1 else ': one of them, not all'}): {why}", sorted(names), [], [], kind=kind)


#: the fixes that leave the surface as it is (every other one changes it)
FILLS = ("fill_apart", "fill_with")


def _asks(c: dict[str, Any]) -> str:
    """What a fix asks for: how, where and with what (never its id, its base or its reason)."""
    return json.dumps({k: sorted(map(str, v)) if isinstance(v, list) else float(v) if k == "size_mm" else v
                       for k, v in c.items() if k not in ("id", "op", "base", "note", "asked") and v}, sort_keys=True)


def _surface_id(folder: Path) -> str:
    """The surface a build stopped with, by its own nodes; "" when it kept none."""
    try:
        with np.load(Path(folder) / SURFACE, allow_pickle=False) as z:
            x = z["xyz"].reshape(-1, 3)
    except (OSError, ValueError, KeyError):
        return ""
    unit = SAME * (float(np.linalg.norm(np.ptp(x, axis=0))) or 1.0) if len(x) else 1.0
    n = np.round(x / unit).astype(np.int64)
    return hashlib.sha256(n[np.lexsort(n.T)].tobytes()).hexdigest()


def _tries(run_dir: Path, controls: list[dict[str, Any]], surface: str | None = None) -> tuple[Any, ...]:
    """What a build with these commands does at the spot: the surface it starts from, what its last fix does to that
    surface, and how the volume is filled. `surface`: what it ended with instead, once built."""
    fixes = of(controls)
    rest = tuple(_plain([c for c in controls if c.get("op") != OP]))
    on = [c for c in fixes if c.get("how") not in FILLS]
    last = fixes[-1] if fixes else {}
    start, does = surface, ""
    if surface is None:
        base = base_of(run_dir, controls)
        start = _surface_id(base) if base else ""
        if not start:                       # (made afresh, with every fix on it)
            does = "|".join(map(_asks, on))
        elif last in on:
            does = _asks(last)
    apart = tuple(sorted({str(p) for c in fixes if c.get("how") == "fill_apart" for p in c.get("parts") or []}))
    filler = next((str(c.get("volume_mesher")) for c in reversed(fixes) if c.get("how") == "fill_with"), "")
    return rest, start, does, apart, filler, last.get("how") == "fill_with"


def tried(run_dir: Path, builds: list[str], controls: list[dict[str, Any]]) -> str | None:
    """The build that already did exactly this - the same fix, on the same surface, with everything else the same - or
    None. It is all a fix is refused for: a way not tried yet never is, however many came before it."""
    want = _tries(run_dir, controls)
    for b in builds:
        folder = Path(run_dir) / "builds" / str(b)
        stop = read(folder)
        try:
            was = json.loads((folder / "job.json").read_text(encoding="utf-8")).get("controls") or []
        except (OSError, ValueError):
            continue
        if stop is None:
            continue
        if of(was) and _tries(run_dir, was) == want:
            return str(b)
        if stop.get("kind") != "fix" and (now := _surface_id(folder)) and _tries(run_dir, was, now) == want:
            return str(b)
    return None


def read(folder: Path) -> dict[str, Any] | None:
    try:
        return json.loads((Path(folder) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _put(gmsh, z: dict[str, np.ndarray], ents: list[tuple[int, int]], dims: tuple[int, ...]) -> None:
    """The kept nodes and elements of these dimensions on their own entities."""
    mesh, xyz = gmsh.model.mesh, z["xyz"].reshape(-1, 3)
    for i, (d, t) in enumerate(ents):
        a, e = int(z["node_start"][i]), int(z["node_start"][i + 1])
        if d in dims and e > a:
            mesh.addNodes(d, t, z["node_tags"][a:e], xyz[a:e].ravel(),
                          z["uv"][int(z["uv_start"][i]):int(z["uv_start"][i + 1])])
    for i, kind, a, e in z["blocks"]:
        d, t = ents[int(i)]
        if d in dims:
            mesh.addElementsByType(t, int(kind), [], z["conn"][int(a):int(e)])


def holder(gmsh) -> Any:
    """The surface as it stands now, held; calling what is returned puts it back."""
    z = arrays(gmsh)

    def put_back() -> None:
        gmsh.model.mesh.clear()
        _put(gmsh, z, [(int(d), int(t)) for d, t in z["entities"]], (0, 1, 2))
    return put_back


def restore(gmsh, folder: Path) -> bool:
    """The kept surface put back on the part read again, node for node; False (nothing changed) when an entity stands
    elsewhere now. (gmsh_prep.generate_volumes fills it as it is: gmsh itself would mesh it again.)"""
    with np.load(Path(folder) / SURFACE, allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    now = [(d, t) for d, t in gmsh.model.getEntities() if d < 3]
    if [tuple(map(int, e)) for e in z["entities"]] != now:
        return False
    diag = float(np.linalg.norm(np.ptp(z["xyz"].reshape(-1, 3), axis=0))) or 1.0
    if np.abs(np.array([_place(gmsh, d, t) for d, t in now]) - z["place"]).max(initial=0.0) > SAME * diag:
        return False
    gmsh.model.mesh.clear()
    _put(gmsh, z, now, (0, 1, 2))
    from meshpipeline.engineer.gmsh_prep import MADE
    gmsh.model.setAttribute(MADE, ["1"])
    return True


# ------------------------------------------------------------------------------------------------- where it failed
def owners(gmsh, face: int) -> set[int]:
    return {int(v) for v in gmsh.model.getAdjacencies(2, face)[0]}


def lies_on(gmsh, a: int, b: int, near: float) -> bool:
    """Whether the smaller of two faces lies on the other in the CAD itself over most of it (one part drawn with no gap
    where two of its faces meet): by the middles of its own triangles, `near` the distance that is none."""
    a, b = sorted((a, b), key=lambda f: gmsh.model.occ.getMass(2, f))
    mids = [gmsh.model.mesh.getBarycenters(int(k), a, False, True).reshape(-1, 3) for k in gmsh.model.mesh.getElementTypes(2, a)]
    x = np.concatenate(mids) if mids else np.zeros((0, 3))
    if not len(x):
        return False
    on = np.asarray(gmsh.model.getClosestPoint(2, b, x.ravel().tolist())[0]).reshape(-1, 3)
    return bool(np.median(np.linalg.norm(on - x, axis=1)) <= near)


def touching(gmsh, pairs) -> dict[tuple[int, int], bool | None]:
    """Each of these pairs of faces: whether the two touch in the CAD itself - on two parts and with no edge shared, or
    one lying on the other on one part. Their triangles cross at any size, so no finer size frees them. None: gmsh could
    not measure it."""
    x = gmsh.model.getBoundingBox(-1, -1)
    near = SAME * (float(np.linalg.norm(np.subtract(x[3:], x[:3]))) or 1.0)
    box = {f: np.reshape(gmsh.model.getBoundingBox(2, f), (2, 3)) for f in {int(f) for k in pairs for f in k}}
    out: dict[tuple[int, int], bool | None] = {}
    for a, b in pairs:
        # (boxes that stand apart hold faces that do: the distance itself is slow on a curved face)
        if a == b or (np.maximum(box[a][0], box[b][0]) - np.minimum(box[a][1], box[b][1])).max() > near:
            out[(a, b)] = False
            continue
        try:
            if owners(gmsh, a) & owners(gmsh, b):
                out[(a, b)] = lies_on(gmsh, a, b, near)
                continue
            out[(a, b)] = bool(gmsh.model.occ.getDistance(2, int(a), 2, int(b))[0] <= near)
        except Exception:  # noqa: BLE001 - said as not measured; the finer sizes are open to it
            out[(a, b)] = None
    return out


def _how_they_touch(gmsh, pairs) -> str:
    one = [bool(owners(gmsh, a) & owners(gmsh, b)) for a, b in pairs]
    two, same = "only touch in the CAD, on two parts", "lie on each other in the CAD itself, on one part"
    return same if all(one) else two if not any(one) else f"{two}, or {same}"


def check(gmsh) -> None:
    """Raise Stopped when the surface still crosses itself where parts are filled together."""
    from meshpipeline.engineer import surface_cross as CROSS
    got = CROSS.find(gmsh)
    pairs = got["pairs"]
    if not pairs:
        return
    faces = sorted({int(f) for k in pairs for f in k})
    touch = touching(gmsh, pairs)

    def named(keys: list[tuple[int, int]]) -> str:
        return "; ".join(f"F{a} and F{b}" if a != b else f"F{a} with itself" for a, b in keys[:6]) \
            + (f"; and {len(keys) - 6} more" if len(keys) > 6 else "")
    on = [k for k in pairs if touch[k]]
    said = f"the surface mesh crosses itself at {named(list(pairs))}"
    if len(on) == len(pairs):
        said += f": the two faces of each {_how_they_touch(gmsh, on)}, so no finer size frees them"
    elif on:
        said += f". Of these, {named(on)} {_how_they_touch(gmsh, on)}: no finer size frees those"
    rows = [{"faces": [f"F{f}" for f in dict.fromkeys(k)], "crossings": int(n), "touch_in_the_cad": touch[k],
             "parts": [f"P{p}" for p in sorted(owners(gmsh, k[0]) | owners(gmsh, k[1]))],
             "at_mm": [round(float(v), 3) for v in at]} for k, (n, at) in pairs.items()]
    raise Stopped(said, faces, sorted({p for f in faces for p in owners(gmsh, f)}), [list(v[1]) for v in pairs.values()],
                  len(on) == len(pairs), count=int(got["count"]), size=float(np.median(got["edge"])), pairs=rows)


def others(got: dict[str, Any], c: dict[str, Any] | None) -> frozenset[tuple[int, int]]:
    """The pairs of faces that cross (surface_cross.find's) which a fix that names faces or a place is not for."""
    own = named(c or {})
    if not c or not (own or placed(c)):
        return frozenset()
    on, mid, half = np.ones(len(got["mid"]), bool), got["mid"], got["long"] / 2
    if own:
        on &= np.isin(got["rows"], sorted(own)).any(axis=1)
    if placed(c):                       # (a crossing is as wide as its triangles)
        a = place_of(c)
        on &= np.any([np.linalg.norm(mid - b[:3], axis=1) <= b[3] + half for b in np.asarray(a.balls, float).reshape(-1, 4)]
                     + [((mid >= b[:3] - half[:, None]) & (mid <= b[3:] + half[:, None])).all(axis=1)
                        for b in np.asarray(a.boxes, float).reshape(-1, 6)], axis=0)
    keep = {(int(x), int(y)) for x, y in got["rows"][on]}
    if not keep:
        raise RuntimeError("the surface does not cross itself there; it does at " + "; ".join(
            f"F{x} and F{y} near ({', '.join(f'{v:.4g}' for v in at)}) mm" for (x, y), (_n, at) in list(got["pairs"].items())[:FX.TOLD]))
    return frozenset(k for k in got["pairs"] if k not in keep)


def filled(gmsh) -> None:
    """Raise Stopped when a part came out of the volume step empty (gmsh does not always call that an error)."""
    none = [t for _d, t in gmsh.model.getEntities(3) if not any(len(e) for e in gmsh.model.mesh.getElements(3, t)[1])]
    if none:
        raise left_open(gmsh, none) or Stopped(f"the volume of {', '.join(f'P{t}' for t in none[:8])} was left empty", [],
                                               none, [], kind="volume", count=len(none))


def _skin(gmsh, v: int) -> list[int]:
    return [abs(t) for _d, t in gmsh.model.getBoundary([(3, v)], combined=False, oriented=False)]


def _one_sided(gmsh, faces) -> np.ndarray:
    """(n, 2) the edges of these faces' mesh with a triangle on one side only: together they are not closed there."""
    edge, times = np.unique(_edges(gmsh, faces), axis=0, return_counts=True)
    return edge[times % 2 == 1]


def _beside(gmsh, faces, edge: np.ndarray) -> tuple[set[int], list[list[float]]]:
    """Of these faces, those the edges belong to, and where the first of the edges are (mm)."""
    on = {f: np.unique(np.concatenate([gmsh.model.mesh.getNodes(1, c, True)[0] for c in curves_of(gmsh, [f])]
                                      + [_edges(gmsh, [f]).ravel()])) for f in faces}
    return ({f for f, n in on.items() if np.isin(edge, n).all(axis=1).any()},
            [np.mean([gmsh.model.mesh.getNode(int(k))[0] for k in e], axis=0).tolist() for e in edge[:PLACES]])


def _off_curve(model, c: int, x: np.ndarray, lines: dict[int, tuple[np.ndarray, float]]) -> np.ndarray:
    """How far points are from a curve. One with no curve of its own in space (an IGES may draw it on its face alone) cannot
    be projected on (22 Dec: two aircraft): the points are held to a line through many of its own, kept in `lines` with
    how far the line cuts its corners."""
    if c not in lines:
        try:
            return np.linalg.norm(np.reshape(model.getClosestPoint(1, c, x.ravel())[0], (-1, 3)) - x, axis=1)
        except Exception:  # noqa: BLE001 - gmsh: "curve is null in projection"
            a, b = (float(v[0]) for v in model.getParametrizationBounds(1, c))
            p = np.reshape(model.getValue(1, c, np.linspace(a, b, 401)), (-1, 3))
            lines[c] = p, float(np.linalg.norm(p[1:-1] - 0.5 * (p[:-2] + p[2:]), axis=1).max())
    p, cuts = lines[c]
    a, along = p[:-1], np.diff(p, axis=0)
    t = np.einsum("nkj,kj->nk", x[:, None] - a, along) / np.maximum(np.einsum("kj,kj->k", along, along), 1e-300)
    on = a + np.clip(t, 0.0, 1.0)[..., None] * along
    return np.maximum(np.linalg.norm(on - x[:, None], axis=2).min(axis=1) - cuts, 0.0)


def _met(model, lone: dict[int, np.ndarray]) -> set[int]:
    """Those of these curves (points along each) that other ones run along, within the tolerance faces are joined at."""
    from meshpipeline.cad.validity_brep import SEW_TOLERANCE
    tags = list(lone)
    if len(tags) < 2:
        return set()
    b = np.array([model.getBoundingBox(1, c) for c in tags])
    near = float(SEW_TOLERANCE) * float(np.linalg.norm(b[:, 3:].max(axis=0) - b[:, :3].min(axis=0)))
    met: set[int] = set()
    lines: dict[int, tuple[np.ndarray, float]] = {}
    for k, c in enumerate(tags):
        free = np.ones(len(lone[c]), dtype=bool)
        for o in np.flatnonzero((b[:, :3] <= b[k, 3:] + near).all(axis=1) & (b[:, 3:] >= b[k, :3] - near).all(axis=1)):
            if o != k and free.any():
                free[free] = _off_curve(model, tags[o], lone[c][free], lines) > near
        if not free.any():
            met.add(c)
    return met


def solid(gmsh) -> None:
    """Raise Stopped when the file gave no solid to fill, only faces, with where they are open (22 Dec, a dome of 77
    faces joined to nothing: two of them were mended before "gmsh made no volume elements"). Asked before any meshing."""
    model = gmsh.model
    if model.getEntities(3):
        return
    by: dict[int, list[int]] = {}
    for _d, f in model.getEntities(2):
        for _k, c in model.getBoundary([(2, f)], combined=False, oriented=False):
            by.setdefault(abs(c), []).append(f)
    at, faces, lone = [], set(), {}
    for c, of in by.items():
        a, b = (float(v[0]) for v in model.getParametrizationBounds(1, c))
        x = np.reshape(model.getValue(1, c, np.linspace(a, b, 5)), (-1, 3))
        if len(of) == 1 and np.ptp(x, axis=0).max() > 0:       # (not a seam, nor a pole)
            lone[c] = x[1:4]
    # (an IGES writes every face with edges of its own: 22 Dec, 739 of 753 said to be open where 54 were)
    for c in set(lone) - _met(model, lone):
        at.append(lone[c][1].tolist())
        faces.add(by[c][0])
    raise Stopped(f"the file holds {len(model.getEntities(2))} faces but no solid, so there is nothing to fill: " + (
        f"{len(at)} of their {len(by)} edges belong to one face only, so the faces do not close" if at else
        "the faces do close, but the file does not say what is inside them"), sorted(faces), [], at, kind="no_solid", count=len(at))


def left_open(gmsh, parts: list[int]) -> Stopped | None:
    """The place where the surface of one of these parts is open, when it is: what a volume mesher then says names no
    face ("HXT 3D mesh failed"), and it is the surface that has to be mended (22 Dec, a hinge)."""
    faces: set[int] = set()
    at: list[list[float]] = []
    n = 0
    for v in parts:
        skin = set(_skin(gmsh, v))
        if skin & empty(gmsh) or not len(edge := _one_sided(gmsh, sorted(skin))):
            continue
        n += len(edge)
        by, places = _beside(gmsh, skin, edge)
        faces |= by
        at += places
    if not n:
        return None
    return Stopped(f"the surface mesh is open at {n} edge(s) of {_names(sorted(faces)[:8])}: a triangle on one side only, so "
                   "nothing can fill the part", sorted(faces), sorted({p for f in faces for p in owners(gmsh, f)} & set(parts)
                                                                      or set(parts)), at, kind="open", count=n)


def failed(gmsh, exc: Exception) -> Stopped:
    """Where a mesh step failed: the faces, parts and nodes gmsh itself names, else the faces left with no mesh or the
    parts being filled together (gmsh_prep.generate_volumes hangs them on the error)."""
    why, group = str(exc), [int(t) for t in getattr(exc, "parts", None) or []]
    try:
        ents = [(int(d), int(t)) for d, t in gmsh.model.mesh.getLastEntityError()]
        nodes = [int(n) for n in gmsh.model.mesh.getLastNodeError()][:6]
    except Exception:  # noqa: BLE001 - a gmsh that does not say
        ents, nodes = [], []
    at = []
    for n in nodes:
        try:
            at.append([float(x) for x in gmsh.model.mesh.getNode(n)[0]])
        except Exception:  # noqa: BLE001, S112 - a node that is gone
            continue
    faces = {t for d, t in ents if d == 2}
    faces |= {int(f) for d, t in ents if d == 1 for f in gmsh.model.getAdjacencies(1, t)[0]}
    parts = {t for d, t in ents if d == 3}
    # (what its words name: "Impossible to mesh periodic surface 1", "... on curve 12")
    for what, n in gmsh_log.named(why):
        dim, tag = {"curve": 1, "surface": 2, "volume": 3}[what], int(n)
        if (dim, tag) in gmsh.model.getEntities(dim):
            faces |= {tag} if dim == 2 else {int(f) for f in gmsh.model.getAdjacencies(1, tag)[0]} if dim == 1 else set()
            parts |= {tag} if dim == 3 else set()
    kind = "volume" if group or parts else "surface"
    try:
        if kind == "surface" and not faces and any(len(e) for e in gmsh.model.mesh.getElements(1)[1]):
            faces = empty(gmsh)
            if not faces:       # (every face has its mesh: what failed came after the surface)
                kind, parts = "volume", {int(t) for _d, t in gmsh.model.getEntities(3)}
        parts |= {p for f in faces for p in owners(gmsh, f)}
        if kind == "volume" and (stop := left_open(gmsh, sorted(parts or group))) is not None:
            stop.args = (f"{stop} ({why})",)
            return stop
    except Exception:  # noqa: BLE001, S110 - no model left to ask: what is known is said
        pass
    return Stopped(why, sorted(faces), sorted(parts or group), at, kind=kind, count=len(faces) or len(parts or group))


# ------------------------------------------------------------------------------------------------- the fixes
def tags_of(refs: Any) -> list[int]:
    return [int(str(r)[1:]) for r in refs or []]


def named(c: dict[str, Any]) -> frozenset[int]:
    return frozenset(tags_of(c.get("faces")))


def curves_of(gmsh, faces) -> set[int]:
    return {abs(int(c)) for f in faces for _d, c in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False)}


def fix(gmsh, c: dict[str, Any], *, cores: int) -> str:
    """One fix_spot on the surface in the model; what it did, in words. Raises with why."""
    how, faces, parts = str(c.get("how")), tags_of(c.get("faces")), tags_of(c.get("parts"))
    have = {d: {t for _d, t in gmsh.model.getEntities(d)} for d in (2, 3)}
    gone = [f"F{f}" for f in faces if f not in have[2]] + [f"P{p}" for p in parts if p not in have[3]]
    if gone:
        raise RuntimeError(f"{', '.join(gone)} is not on this part")
    if how == "fill_apart":
        from meshpipeline.engineer.gmsh_prep import APART_ATTRIBUTE
        try:
            already = {int(v) for v in gmsh.model.getAttribute(APART_ATTRIBUTE)}
        except Exception:  # noqa: BLE001 - none was left apart
            already = set()
        gmsh.model.setAttribute(APART_ATTRIBUTE, [str(p) for p in sorted(already | set(parts))])
        return (f"{', '.join(f'P{p}' for p in parts)} filled on its own, the rest together: faces the parts share stay "
                "shared, and where they only touch the joints tie them")
    if how == "fill_with":
        gmsh.option.setNumber("Mesh.Algorithm3D", FILLERS[filler_of(c)])
        return f"the volume filled by {filler_of(c)}"
    if how == "finer":          # (surface_cross.mend, run by gmsh_fea._volume: its rounds are said in the notes)
        only = [*([FA.words(place_of(c))] if placed(c) else []), *([f"on {_names(faces)}"] if faces else [])]
        return "the places where the surface crosses itself meshed finer, round after round" \
            + (f", only {' and '.join(only)}: the other crossings stay as they are" if only else "")
    if how == "cut_out":
        from meshpipeline.engineer import surface_cross as CROSS
        did = CROSS.refill(gmsh)
        if not did:
            raise RuntimeError("no crossing one part has with itself could be cut out and closed again there")
        return (f"{did['spots']} small spot(s) where a part's surface crossed itself cut out and closed again between the "
                f"same points, at most {100 * did['share']:.2g}% of a part's surface" + _rest(gmsh))
    if how == "remesh":
        return _remesh(gmsh, faces, c)
    if how == "resurface":      # (made before the volume: gmsh_fea._prepared, whose notes say what it did)
        return "the surface made from the part's triangles, not by gmsh's own faces"
    said = scripted(gmsh, faces, str(c.get("code") or ""), cores)
    if rest := _rest(gmsh):
        covers(gmsh, faces)         # (the edges they share with the faces only meshed now)
    return said + rest


def _rest(gmsh) -> str:
    """The faces still empty, meshed: gmsh stops at the first face it cannot mesh, so the ones after it are made once
    that one is fixed. Another face it cannot mesh is the next spot, with this fix kept."""
    from meshpipeline.engineer import surface_cross as CROSS
    rest = sorted(empty(gmsh))
    if not rest:
        return ""
    try:
        CROSS.again(gmsh, [(2, f) for f in rest])
    except Exception as exc:
        raise failed(gmsh, exc) from exc
    return f"; the {len(rest)} face(s) the mesher had not reached were meshed after it"


def _asked(gmsh, faces: list[int], c: dict[str, Any]) -> str:
    """The size and the 2D mesher a remesh asks for, set on its faces and their curves; what was asked, in words."""
    from meshpipeline.engineer.gmsh_sizes import background_now
    from meshpipeline.engineer.surface_cross import growth_rate
    size, said = c.get("size_mm"), []
    if size:
        # (gmsh multiplies every size by its factor: the triangles come out at the size asked)
        said.append(f" at {float(size):g} mm")
        size = float(size) / (float(gmsh.option.getNumber("Mesh.MeshSizeFactor")) or 1.0)
        a = place_of(c) if placed(c) else None
        said += [f" {FA.words(a)}"] if a else []
        WS.size_on(gmsh, faces, size, growth_rate(gmsh), background_now(), {"balls": a.balls, "boxes": a.boxes} if a else None)
    if c.get("mesher"):
        for f in faces:
            gmsh.model.mesh.setAlgorithm(2, f, MESHERS[str(c["mesher"])])
        said.append(f" by {c['mesher']}")
    return "".join(said)


def _remesh(gmsh, faces: list[int], c: dict[str, Any]) -> str:
    from meshpipeline.engineer import surface_cross as CROSS
    said, curves = _asked(gmsh, faces, c), sorted(curves_of(gmsh, faces)) if c.get("size_mm") else []
    place = None
    if placed(c):
        a = place_of(c)
        place = {"balls": a.balls, "boxes": a.boxes}
        faces, curves = WS.in_place(gmsh, place, faces)
        if not faces:
            raise RuntimeError(f"no face of the part is {FA.words(a)}")
    # (a curve meshed again takes the faces on both its sides with it; another mesher alone needs no curve again)
    redo = {int(f) for e in curves for f in gmsh.model.getAdjacencies(1, e)[0]} | set(faces)
    was, state = WS.face_mesh(gmsh, faces, place), WS.face_states(gmsh)
    CROSS.again(gmsh, [(2, f) for f in sorted(redo)] + [(1, e) for e in curves])
    return f"{_names(faces)} meshed again{said}. " + WS.remeshed_words(gmsh, faces, c.get("size_mm"), was, state, "F", place) + _rest(gmsh)


def _names(faces: list[int]) -> str:
    return ", ".join(f"F{f}" for f in faces)


def afresh(gmsh, fixes: list[dict[str, Any]], surface: Any) -> list[str]:
    """The surface made from nothing with the fixes on it: sizes and meshers are set before the faces are meshed, and a
    face a script meshes is never given to gmsh (it may be the very face that hangs it). `surface()` makes the rest."""
    said, own = {}, set()
    for i, c in enumerate(fixes):
        if c.get("how") == "remesh":
            said[i] = f"{', '.join(c.get('faces') or []) or 'the part'} meshed{_asked(gmsh, tags_of(c.get('faces')), c)}"
        elif c.get("how") == "script":
            own |= named(c)
        else:
            said[i] = fix(gmsh, c, cores=1)
    only = gmsh.option.getNumber("Mesh.MeshOnlyVisible")
    try:
        if own:
            gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
            gmsh.model.setVisibility([(2, f) for f in sorted(own)], 0)
        surface()
    finally:
        gmsh.model.setVisibility(gmsh.model.getEntities(), 1)
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", only)
    return [said.get(i, "") for i in range(len(fixes))]


def empty(gmsh) -> set[int]:
    """The faces with no mesh (the ones a surface step stopped at)."""
    return {t for _d, t in gmsh.model.getEntities(2) if not any(len(e) for e in gmsh.model.mesh.getElements(2, t)[1])}


def _edges(gmsh, faces: list[int]) -> np.ndarray:
    """(n, 2) the two corner nodes of every edge of every element on these faces, one row for each element's use."""
    rows = [np.asarray(gmsh.model.mesh.getElementEdgeNodes(int(kind), f, True), dtype=np.int64).reshape(-1, 2)
            for f in faces for kind in gmsh.model.mesh.getElements(2, f)[0]]
    return np.sort(np.concatenate(rows), axis=1) if rows else np.zeros((0, 2), dtype=np.int64)


def covers(gmsh, faces: list[int]) -> str:
    """Raise unless the mesh on these faces leaves every part they bound closed (each edge with a triangle on both its
    sides) with no triangle there twice: that is all a mesh must do, whatever its size (22 Dec: a share of the CAD's area
    refused a hole four elements round). Edges beside a face not meshed yet are not judged. How far it stands off the CAD
    is said, for Opus to judge."""
    model, mesh = gmsh.model, gmsh.model.mesh
    tags, xyz, _ = mesh.getNodes()
    X = np.zeros((int(max(tags, default=0)) + 1, 3))
    X[np.asarray(tags, dtype=np.int64)] = np.asarray(xyz, dtype=float).reshape(-1, 3)
    names = _names(faces)

    def place(p: np.ndarray) -> str:
        return f"({p[0]:.4g}, {p[1]:.4g}, {p[2]:.4g}) mm"

    def on_curves(of: Any) -> np.ndarray:
        got = [np.asarray(mesh.getNodes(1, c, True)[0], dtype=np.int64) for c in sorted(curves_of(gmsh, of))]
        return np.unique(np.concatenate(got)) if got else np.zeros(0, dtype=np.int64)

    off, turned = 0.0, 0
    away: list[np.ndarray] = []
    for f in faces:
        kinds, _els, nodes = mesh.getElements(2, f)
        if not len(kinds):
            raise RuntimeError(f"the script left F{f} with no mesh")
        for kind, on in zip(kinds, nodes, strict=True):
            n = np.asarray(on, dtype=np.int64).reshape(-1, mesh.getElementProperties(int(kind))[3])
            _u, k, times = np.unique(np.sort(n, axis=1), axis=0, return_index=True, return_counts=True)
            if (times > 1).any():
                raise RuntimeError(f"the script made {int((times > 1).sum())} triangle(s) of F{f} more than once, the "
                                   f"first near {place(X[n[k[times > 1][0]]].mean(axis=0))}")
            P = X[n]
            middle = P.mean(axis=1)
            close = np.reshape(model.getClosestPoint(2, f, middle.ravel())[0], (-1, 3))
            off = max(off, float(np.linalg.norm(close - middle, axis=1).max()))
            flat = sum(np.cross(P[:, i] - P[:, 0], P[:, i + 1] - P[:, 0]) for i in range(1, P.shape[1] - 1))
            out = np.nan_to_num(np.reshape(model.getNormal(f, model.getParametrization(2, f, P.ravel())), P.shape))
            side = np.einsum("ijk,ik->ij", out, flat)
            wrong = (side * np.sign(side.sum())).max(axis=1) <= 0
            turned += int(wrong.sum())
            away += list(middle[wrong][:1])
    parts = {int(v) for f in faces for v in model.getAdjacencies(2, f)[0]}
    mine = np.union1d(np.unique(_edges(gmsh, faces)), on_curves(faces))
    for v in sorted(parts):
        bare, edge = set(_skin(gmsh, v)) & empty(gmsh), _one_sided(gmsh, _skin(gmsh, v))
        edge = edge[np.isin(edge, mine).all(axis=1) & ~np.isin(edge, on_curves(bare)).all(axis=1)]
        if len(edge):
            raise RuntimeError(f"the script's mesh of {names} leaves P{v} open: {len(edge)} edge(s) with a triangle on one "
                               f"side only, the first near {place(X[edge[0]].mean(axis=0))}. It must use every node of the "
                               "edges round it")
    bend = 0.0
    for c in sorted(curves_of(gmsh, faces)):
        for kind, on in zip(*[mesh.getElements(1, c)[i] for i in (0, 2)], strict=True):
            mid = X[np.asarray(on, dtype=np.int64).reshape(-1, mesh.getElementProperties(int(kind))[3])[:, :2]].mean(axis=1)
            close = np.reshape(model.getClosestPoint(1, c, mid.ravel())[0], (-1, 3))
            bend = max(bend, float(np.linalg.norm(close - mid, axis=1).max()))
    return (f"between its nodes the mesh stands up to {off:.3g} mm off the CAD, the edges round it up to {bend:.3g} mm"
            + (f"; {turned} triangle(s) of it stand square to the CAD or face away from it, the first near {place(away[0])}"
               if turned else ""))


def scripted(gmsh, faces: list[int], code: str, cores: int) -> str:
    """Opus's own script for these faces: it runs locked down on the part with the surface mesh on it, the faces (and
    the curves only they bound) empty, and what it makes on those alone comes back."""
    from scipy.spatial import cKDTree

    from meshpipeline.engineer.gmsh_prep import from_triangles
    from meshpipeline.sandbox import picture_jail as JAIL
    if from_triangles(gmsh):
        raise RuntimeError("this part was read from triangles, so there is no CAD face for a script to mesh on: finer, "
                           "remesh and fill_with work here")
    mesh = gmsh.model.mesh
    free = [e for e in sorted(curves_of(gmsh, faces))
            if {int(f) for f in gmsh.model.getAdjacencies(1, e)[0]} <= set(faces)]
    mine = [(1, e) for e in free] + [(2, f) for f in faces]
    before = arrays(gmsh)
    with tempfile.TemporaryDirectory(prefix="gmsh_spot_") as d:
        part, surf, got = Path(d) / "part.brep", Path(d) / "surface.npz", Path(d) / "mesh.npz"
        gmsh.write(str(part))
        np.savez(surf, **before, spot=np.array(mine, dtype=np.int64))
        run = JAIL.run_mesh(code, part.read_bytes(), got, cores=cores, surface=surf.read_bytes())
        if run.printed:
            print(run.printed)
        if not run.ok:
            raise RuntimeError(f"the script stopped: {run.error}"
                               + (f"; it had printed: {run.printed.strip()[-600:]}" if run.printed.strip() else ""))
        with np.load(got, allow_pickle=False) as f:
            z = {k: f[k] for k in f.files}
    b = gmsh.model.getBoundingBox(-1, -1)
    diag = float(np.linalg.norm(np.subtract(b[3:], b[:3]))) or 1.0
    ents = [tuple(map(int, e)) for e in z["entities"]]
    if sorted(ents) != sorted(mine):
        raise RuntimeError("the script's mesh is not of the spot's faces")
    mesh.clear([(2, f) for f in faces] + [(1, e) for e in free])
    old_tags, old_xyz, _ = mesh.getNodes()
    tree = cKDTree(np.asarray(old_xyz).reshape(-1, 3))
    nxt = int(mesh.getMaxNodeTag()) + 1
    xyz, tags = z["xyz"].reshape(-1, 3), z["node_tags"]
    if not np.isfinite(xyz).all():
        raise RuntimeError("the script's mesh holds points that are not numbers")
    new: dict[int, int] = {}
    for i, (dim, t) in enumerate(ents):
        a, e = int(z["node_start"][i]), int(z["node_start"][i + 1])
        if e <= a:
            continue
        near = np.asarray(gmsh.model.getClosestPoint(dim, t, xyz[a:e].ravel().tolist())[0]).reshape(-1, 3)
        off = float(np.linalg.norm(near - xyz[a:e], axis=1).max())
        if off > ON_CAD * diag:
            raise RuntimeError(f"the script's mesh leaves {'F' if dim == 2 else 'E'}{t} by {off:.3g} mm")
        ids = np.arange(nxt, nxt + e - a)
        nxt += e - a
        mesh.addNodes(dim, t, ids, near.ravel())
        new.update(zip(map(int, tags[a:e]), map(int, ids), strict=True))
    # every other node a triangle names is one of the kept surface's, at its own place
    rest = {int(n): x for n, x in zip(z["other_tags"], z["other_xyz"].reshape(-1, 3), strict=True)}
    if rest:
        far, at = tree.query(np.array(list(rest.values())))
        if float(np.max(far)) > SAME * diag:
            raise RuntimeError("the script moved the edge of the spot: the faces round it are kept as they are")
        new.update(zip(rest, (int(old_tags[k]) for k in at), strict=True))
    for i, kind, a, e in z["blocks"]:
        dim, t = ents[int(i)]
        mesh.addElementsByType(t, int(kind), [], [new[int(n)] for n in z["conn"][int(a):int(e)]])
    return (f"{_names(faces)} meshed by the script, every other face kept; {covers(gmsh, faces)}"
            + (f"; it printed: {run.printed.strip()[-400:]}" if run.printed.strip() else ""))


# ------------------------------------------------------------------------------------------------- what Opus is offered here
def _filling(raw: dict[str, Any]) -> bool:
    """Whether the surface stood and it was the volume that failed."""
    return raw.get("kind") == "volume" or bool(raw.get("surface_kept") and not raw.get("faces"))


def step(raw: dict[str, Any]) -> str:
    if raw.get("kind") == FX.UNFORESEEN:
        return "the mesh of the whole part"
    if raw.get("kind") == "no_solid":
        return "the part, before it was meshed"
    return "filling the volume" if _filling(raw) else "the surface mesh" if raw.get("faces") else "before any face was meshed"


def ways(raw: dict[str, Any]) -> dict[str, Way]:
    """Everything that can be done to the part's mesh, by contracts/fix_spot's names, at every stop; what cannot run at this one
    with the fact why."""
    none, crossing, faces, fills = raw.get("kind") == "no_solid", raw.get("kind") == "crossing", bool(raw.get("faces")), _filling(raw)
    if none:            # (the mesh a script leaves, or the skin made from its triangles, is the solid then: script_part, kernel_surface)
        fact = "the file has no solid yet, so no part to do it on: resurface or script makes one"
    elif raw.get("surface_made"):
        fact = ("it works on gmsh's own faces, and this surface was made from the part's triangles: a size on faces is set with "
                "set_size (the surface is then made anew with it), or resurface again")
    else:
        fact = ""
    crosses = crossing or fills and faces       # (a filler that names faces found their triangles one on another)
    by_size = ("With a size_mm: the stop's faces, or the ones you name, meshed whole at it, or a place, finer inside it only; every "
               "face it does not reach is kept")
    touch = _touch_only(raw.get("pairs") or []) if crosses else ""
    finer = Way(("With no size_mm: finer where the surface crosses itself, round after round, only there (right for two faces of one "
                 "part closer than the triangles are long), at every crossing, or only those of the faces or in the place you name. "
                 if crosses else "") + by_size + (f". Measured here: {touch}" if touch else ""),
                needs=() if crosses else ("size_mm",) if faces else ("size_mm", "faces|at_mm|where"),
                takes=("faces", *FA.PLACE, "size_mm"), cannot=fact)
    if crosses or fills:
        again = Way("no faces named: the volume filled by it, on this same surface (one often takes what another cannot, tiny "
                    "crossings too); faces named: those faces", by=tuple(dict.fromkeys([*FILLERS, *MESHERS])), needs=("by",),
                    takes=("faces", "size_mm"))
    else:
        again = Way(("the stop's faces, or the ones you name" if faces else "the faces you name") + " (meshadapt takes awkward faces). "
                    f"The volume's fillers ({', '.join(f for f in FILLERS if f not in MESHERS)}) come once the surface stands",
                    by=tuple(MESHERS), needs=("by",) if faces else ("by", "faces"), takes=("faces", "size_mm"),
                    cannot=fact)
    one = int(raw.get("parts_in_all") or 0) == 1
    whole = "" if crossing or fills else "faces of this surface are still missing, and it closes crossings of a whole one"
    out = {"size": finer, "again": again,
           "apart": Way("name parts. Right for two parts that only touch along a line or at a point: their triangles cross at any "
                        "size, and the joints tie them. It closes no part that is open", needs=("parts",),
                        cannot=fact if none else "this file is one part" if one else ""),
           "cut_out": Way("the few triangles where one part's surface crosses itself cut out, and the hole closed between the "
                          "same points: nothing is meshed again, and the mesh stands a little off the CAD there",
                          cannot=fact or whole),
           "resurface": _resurface(raw)}
    if none or raw.get("read_from_triangles") or not faces:      # (no CAD face for a script to mesh on: the whole part is its)
        out["script"] = _whole(raw)
    else:
        out["script"] = Way(
            "with faces: gmsh is open on the part (mm) with its whole surface mesh, FACES are empty (numbered as this copy has them, in the order you named), CURVES are the ones only "
            "they bound (meshed; clear one to make it anew), np is numpy; mesh the faces on the CAD, joined to the nodes round "
            "them, which stay (generate(2) is run for what you leave empty; a face it refuses: mesh it flat in its own "
            "parameters in a model of its own, and put it back with getValue). Without faces: " + _whole(raw).says,
            needs=("code",), takes=("faces",))
    return {**out, "repair": Way("when the CAD itself has to be mended first. Not yet a fix here: faces that nearly meet are sewn by "
                                 "read_cad_again with heal true, and faces that are sheets by design are set_mesh_as thin_sheet "
                                 "for 'all', with the thickness the user gives" if none else "")}


def _whole(raw: dict[str, Any]) -> Way:
    """Opus's own script for the whole part, whatever it was read from."""
    none = raw.get("kind") == "no_solid"
    if raw.get("read_from_triangles"):
        here = ("gmsh is open on its triangles (mm), one discrete surface for each face by its own number"
                + (", which do not close: put in what is missing and a volume of your own" if none else
                   " and a volume for each part, so generate(3) fills them as they are")
                + "; NODES, TRIANGLES and FACE are the same as arrays, to mend or make anew")
    elif none:
        here = ("gmsh is open on its faces, with no solid: make one (occ.healShapes with sewFaces and makeSolids, a face "
                "over each open loop), which is then the part")
    else:
        here = "gmsh is open on it, empty"
    return Way("the whole part, in place of the build's own meshing: " + here + "; np is numpy, CORES the cores you have; set "
               "your sizes in it (set_* ones do not reach it), leave a linear volume mesh of every part, and print what you "
               "want to read back" + (". What it lacks of the file's faces, and what you added, is measured and told"
                                      if none or raw.get("read_from_triangles") else ""), needs=("code",))


def _resurface(raw: dict[str, Any]) -> Way:
    return Way(
        "the whole surface made without gmsh's own faces, for a part whose faces it cannot mesh at all (many of them, a file "
        "of triangles, a loop that never closes). remeshed: the part's triangles (the CAD kernel's, or the file's own) meshed "
        "again to every size asked, each face held to its own size and curvature; as_drawn: those triangles as they are, "
        "crossings mended; wrapped: a closed skin round the outside, for triangles that cross everywhere (edges are rounded "
        "and narrow gaps closed by about distance_mm: tell the user)" + (
            "; mended: this surface opened and closed again where the volume mesher stopped on it" if raw.get("surface_made") else "")
        + ". In more: distance_mm (how far it may stand off) and fold_deg (the turn past which a fold stays an edge), both "
          "measured on the part when left out", by=tuple(x for x in SURFACES if x != "mended" or raw.get("surface_made")),
        needs=("by",), more=("distance_mm", "fold_deg"))


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this step's own command."""
    how, faces, by = str(a["how"]), list(a.get("faces") or []), a.get("by")
    here = faces or list(raw.get("faces") or [])
    place = {k: a[k] for k in FA.PLACE if FA.given(a.get(k))} if how == "size" else {}
    if place:
        round_ = place_of(place, raw)           # (refused here when it cannot be read)
        if set(place) == {"reach_mm"}:          # (round the stop's own places: written out, the build knows no stop)
            place["at_mm"] = [b[:3] for b in round_.balls]
    if how == "script":
        return {"op": OP, "how": "script", "faces": faces, "code": a["code"]} if faces else {"op": "script", "code": a["code"]}
    if how == "apart":
        return {"op": OP, "how": "fill_apart", "parts": list(a["parts"])}
    if how == "cut_out":
        return {"op": OP, "how": "cut_out"}
    if how == "resurface":
        more = {**dict(a.get("more") or {}), **a}
        fix = {"op": OP, "how": "resurface", "surface": by, **{k: more[k] for k in ("distance_mm", "fold_deg") if more.get(k) is not None}}
        if bad := problems(fix):
            raise ValueError("; ".join(bad))
        return fix
    if how == "size" and not a.get("size_mm"):
        return {"op": OP, "how": "finer", **({"faces": faces} if faces else {}), **place}
    if place:
        return {"op": OP, "how": "remesh", **({"faces": faces} if faces else {}), "size_mm": a["size_mm"], **place}
    if how == "again" and not faces and (by not in MESHERS or raw.get("kind") == "crossing" or _filling(raw)) and by in FILLERS:
        if a.get("size_mm"):
            raise ValueError("size_mm: a filler has no size of its own - name the faces to mesh again at it, or leave it out")
        return {"op": OP, "how": "fill_with", "volume_mesher": by}
    return {"op": OP, "how": "remesh", "faces": here, **({"size_mm": a["size_mm"]} if a.get("size_mm") else {}),
            **({"mesher": by} if by else {})}
