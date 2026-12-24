# Responsibility: A BUILD THAT FAILS AT ONE SPOT IS FIXED THERE (Areen, 22 Dec: "when it fails on the spot, Opus goes in and
#   fixes the spot"): the build stops where it failed and keeps the surface it had made; Opus is told the place and says
#   what to do there; the next build starts from that surface, changes the spot alone, and carries on.
# Owns: what is kept of a stopped build (SURFACE, FILE), the fixes (HOWS), and which failures stop a build.
# Boundaries: inside a gmsh child. It decides no fix: the command fix_spot is Opus's. Everything outside the spot stays
#   node for node, by construction: only the spot's own faces, and curves none but they bound, take a script's mesh.
# Collaborates with: engineer/routes/gmsh_fea.py (the build), engineer/surface_cross.py (crossings, faces meshed again),
#   engineer/session.py (fix_spot, what Opus is told), sandbox/picture_jail.py (a script runs locked down).
from __future__ import annotations

import functools
import hashlib
import json
import tempfile
import time
from collections.abc import Set
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engineer import bodies as BODIES
from meshpipeline.engineer import fix_args as FA
from meshpipeline.engineer import gmsh_script as GS
from meshpipeline.engines.bodyfit import wall_spot as WS
from meshpipeline.engines.gmsh import flat_face, gmsh_log
from meshpipeline.engines.mesher_log import STEP_DONE, VOLUME_DONE

OP = "fix_spot"
HOWS = (
    "cut_out",
    "remesh",
    "finer",
    "script",
    "resurface",
    "fill_apart",
    "fill_with",
    "one_by_one",
)
#: how a resurface makes the part's surface without gmsh's own faces: its triangles (the CAD kernel's, or the file's own)
#: meshed again to the sizes asked; those triangles as they are; wrapped from outside; the last one made this way opened
#: and closed again where the volume mesher stopped on it
SURFACES = ("remeshed", "as_drawn", "wrapped", "mended")
#: (EDGES: the edges' mesh, kept before the first face is meshed)
FILE, SURFACE, EDGES = "spot.json", "spot_surface.npz", "spot_edges.npz"
#: gmsh's own 2D algorithms a face can be meshed with
MESHERS = {"meshadapt": 1, "delaunay": 5, "frontal": 6}
#: the volume meshers the kept surface can be filled with (gmsh's Mesh.Algorithm3D)
FILLERS = {"delaunay": 1, "frontal": 4, "hxt": 10}
#: an entity stands where it stood when its middle is this close, of the part's size
SAME = 1e-6
#: crossings within this many of the triangles' own edges of each other are one place
ONE_PLACE_EDGES = 6.0
#: a fix that says no reach goes this many triangle edges past what is bad at its place (as the flow steps do in cells)
REACH_EDGES = 3.0
#: a script's nodes lie on the CAD face this closely (of the part's size)
ON_CAD = 1e-4


class Stopped(RuntimeError):
    """The build stops at a spot: `faces`, `parts` (tags) and `at` (mm) say where, `kind` what stopped (join, crossing,
    surface, volume, curving, crash, quiet, fix), `count` how much of it there is, `size` the triangles there now (mm),
    `places` every place with what was measured of it ({at_mm, faces, how_many ...}), `every` each bad point (mm)."""

    def __init__(self, why: str, faces: list[int], parts: list[int], at: list[list[float]], touch: bool = False,
                 kind: str = "crossing", count: int = 0, size: float | None = None,
                 pairs: list[dict[str, Any]] | None = None, more: dict[str, Any] | None = None,
                 places: list[dict[str, Any]] | None = None, every: Any = None):
        super().__init__(why)
        self.places, self.every = places or [], every
        self.faces, self.parts, self.at, self.touch = faces, parts, at or [p["at_mm"] for p in self.places], touch
        self.pairs = pairs or []
        #: what else was measured there, told as it is
        self.more = more or {}
        #: gmsh named no face, only what it could not do: the faces are the ones with no mesh yet, the nodes the ones it
        #: named, and `took` how long the step had taken (look)
        self.unnamed, self.took = False, 0.0
        self.nodes: list[int] = []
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
    return "; ".join(map(str, PLACES.names([" and ".join(p["faces"]) for p in pairs])))


def _touch_only(pairs: list[dict[str, Any]]) -> str:
    """Why a finer size does nothing for these crossings: every one is of two faces that touch or lie on each other in the CAD
    ("" when not)."""
    if not pairs or not all(p.get("touch_in_the_cad") for p in pairs):
        return ""
    parts = sorted({q for p in pairs for q in p.get("parts") or []}, key=lambda q: int(q[1:]))
    how = "lie on each other in the CAD itself, on one part" if len(parts) < 2 else f"only touch in the CAD, on {', '.join(parts)}"
    return f"{_crossings(pairs)} {how}: they cross at every size, so finer changes nothing there"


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
    """The place a fix names; a reach alone goes round the stop's own places, and a place given with none has the reach of the
    stop's place nearest to it (places[i].radius_mm)."""
    a = FA.area({k: c[k] for k in FA.PLACE if FA.given(c.get(k))})
    if a.radius:
        at = (stop or {}).get("all_mm") or (stop or {}).get("at_mm")
        if not at:
            raise ValueError("reach_mm: there is no place of the stop to go round, so give the places too (at_mm)")
        a.balls, a.radius = [[*map(float, p[:3]), a.radius] for p in at], None
    if a.at:
        known = [(p["at_mm"], float(p["radius_mm"])) for p in (stop or {}).get("places") or [] if p.get("radius_mm")]
        if not known:
            raise ValueError("at_mm: this stop knows no reach of its own round a place, so give reach_mm too")
        P = np.array([p for p, _r in known], float)
        a.balls, a.at = [*a.balls, *([*p, known[int(np.linalg.norm(P - p, axis=1).argmin())][1]] for p in a.at)], []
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


def sizes(controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The sizes Opus gave spots, as size commands: a surface made anew holds them too, whatever way the place was named (faces,
    points with a reach, boxes, or a place on some faces only: `only_on`)."""
    out = []
    for c in of(controls):
        if c.get("how") == "remesh" and c.get("size_mm"):
            where, faces = FA.refs(c), [str(f) for f in c.get("faces") or []]
            out.append({"id": c.get("id"), "op": "size", "where": where, "size_mm": c["size_mm"],
                        **({"only_on": faces} if faces and where != faces else {}), **({"only_finer": True} if where != faces else {})})
    return out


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


def one_by_one(controls: list[dict[str, Any]]) -> bool:
    """Whether Opus asked for the faces one at a time."""
    return any(c.get("how") == "one_by_one" for c in of(controls))


def edges_from(run_dir: Path, controls: list[dict[str, Any]]) -> Path | None:
    """The build whose mesher died on the faces and left only the edges' mesh, when the same faces are now meshed one at a
    time and nothing else changed (another size, or a count, makes other edges)."""
    fixes = of(controls)
    if [c.get("how") for c in fixes] != ["one_by_one"] or any(c.get("op") == "count_target" for c in controls):
        return None
    folder = run_dir / "builds" / str(fixes[0].get("base") or "")
    try:
        was = json.loads((folder / "job.json").read_text(encoding="utf-8")).get("controls") or []
    except (OSError, ValueError):
        return None
    same = _plain(was) == _plain([c for c in controls if c is not fixes[0]])
    return folder if same and (folder / EDGES).exists() else None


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


def arrays(gmsh, dims: int = 3) -> dict[str, np.ndarray]:
    """The mesh of the model's points, curves and faces (the first `dims` of them) as plain arrays, by the entity each node
    and element lies on."""
    ents = [(d, t) for d, t in gmsh.model.getEntities() if d < dims]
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


def keep(gmsh, folder: Path, name: str = SURFACE) -> None:
    """The surface as it stands (or, as EDGES, its edges alone), beside the build. Never fails the build."""
    try:
        tmp = Path(folder) / f"{name}.part"
        with open(tmp, "wb") as fh:
            np.savez(fh, **arrays(gmsh, 2 if name == EDGES else 3))
        tmp.replace(Path(folder) / name)
    except Exception as exc:  # noqa: BLE001 - then a fix starts from the part instead
        print(f"spot: the surface was not kept ({type(exc).__name__}: {exc})")


def say(folder: Path, stop: Stopped, scene: dict[str, Any] | None = None, **more: Any) -> None:
    """The spot written beside the build, every place in it, the worst first. A face or part gmsh gave no place for is
    placed by its own middle, and the record says so."""
    places = sorted(stop.places or [{"at_mm": p} for p in stop.at], key=lambda p: -PLACES.many(p))
    places = [{**p, "at_mm": [round(float(x), 4) for x in p["at_mm"]]} for p in places]
    if stop.size:           # (how far round it a fix reaches when it says no reach)
        places = [{**p, "radius_mm": float(f"{float(p.get('across_mm') or 0) / 2 + REACH_EDGES * stop.size:.4g}")} for p in places]
    faces, parts = [f"F{f}" for f in stop.faces], [f"P{p}" for p in stop.parts]
    rows = {str(r.get("id")): r for k in ("faces", "parts") for r in (scene or {}).get(k) or []}
    if not parts:
        parts = sorted({str(p) for f in faces for p in (rows.get(f) or {}).get("parts") or []})
    if not places:
        kind = "faces" if faces else "parts"
        places = [{"at_mm": rows[i]["centre_mm"], kind: [i]} for i in (faces or parts) if (rows.get(i) or {}).get("centre_mm")]
        if places:
            more = {"places_are": f"the middles of the {kind} named: the step gave no place of its own", **more}
    try:
        made = json.loads((Path(folder) / "job.json").read_text(encoding="utf-8")).get("resurface") or {}
    except (OSError, ValueError):
        made = {}
    (Path(folder) / FILE).write_text(json.dumps({
        "why": str(stop), "kind": stop.kind, "count": stop.count, "faces": faces, "parts": parts,
        "at_mm": [p["at_mm"] for p in places], "places": places,
        **({"all_mm": np.asarray(stop.every, dtype=float).reshape(-1, 3).round(4).tolist()} if stop.every is not None else {}),
        "they_touch_in_the_cad": stop.touch, "surface_kept": (Path(folder) / SURFACE).exists(),
        **({"parts_in_all": n} if (n := len((scene or {}).get("parts") or [])) else {}),
        **({"bodies_of_the_file": of} if (of := {p: " and ".join(b) for p in parts if (b := BODIES.of_part(p, scene))}) else {}),
        **({"parts_that_share_faces": PLACES.words(both)} if (both := _sharing(scene)) else {}),
        **({"pairs": stop.pairs} if stop.pairs else {}), **({"surface_made": made["surface"]} if made else {}),
        **({"triangles_there_mm": float(f"{stop.size:.4g}")} if stop.size else {}), **stop.more, **more}),
        encoding="utf-8")


def _sharing(scene: dict[str, Any] | None) -> list[str]:
    """The pairs of parts with a face in common (bonded: one mesh there)."""
    of_ = [sorted(map(str, r.get("parts") or []), key=lambda p: (len(p), p)) for r in (scene or {}).get("faces") or []]
    return list(dict.fromkeys(" and ".join(p) for p in of_ if len(p) > 1))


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
        filled = VOLUME_DONE.search(text, text.rfind("filling: "))
        return Stopped(f"the mesher {word} {'after' if filled else 'while'} filling {filling[-1].strip()}: {why}", [],
                       tags_of(filling[-1].split()), [], kind=kind)
    if group := gmsh_log.as_one(text):
        return Stopped(f"the mesher {word} while meshing {_names(group)} as one: {why}", sorted(group), [], [], kind=kind)
    rows = gmsh_log.meshings(text)
    if not rows and not quiet:
        return Stopped(f"the mesher {word} before it meshed any face: {why}", [], [], [], kind=kind)
    last = rows[-1][0] if rows else "surface"
    if not quiet and (done := list(STEP_DONE.finditer(text))) and done[-1].start() > text.rfind(f"Meshing {last} "):
        # (that step had ended: none of its faces or edges is what it stopped on)
        return Stopped(f"the mesher {word} after it had meshed every {'edge' if last == 'curve' else 'face'}: {why}", [], [], [],
                       kind=kind)
    names = quiet or list(dict.fromkeys(n for what, n in reversed(rows) if what == last))[:max(1, threads)]
    if last == "curve":
        return Stopped(f"the mesher {word} on the edges it was on last, {PLACES.words([f'E{n}' for n in names])}: {why}", [],
                       [], [], kind=kind)
    return Stopped(f"the mesher {word} while meshing {_names(names)} (the faces it was on last"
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
    filler = next((filler_of(c) for c in reversed(fixes) if c.get("how") == "fill_with"), "")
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


def restore(gmsh, folder: Path, name: str = SURFACE) -> bool:
    """The kept surface (or EDGES) put back on the part read again, node for node; False (nothing changed) when an entity
    stands elsewhere now. (gmsh_prep.generate_volumes fills it as it is: gmsh itself would mesh it again.)"""
    with np.load(Path(folder) / name, allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    now = [(d, t) for d, t in gmsh.model.getEntities() if d < (2 if name == EDGES else 3)]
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


def _shared(gmsh, a: int, b: int) -> dict[str, Any]:
    """How much of two faces that lie on each other does: the area, and each face's share of its own, by its own triangles
    (their middles inside the other face); and what the CAD has between them there."""
    on, whole = {}, {}
    for f, other in ((a, b), (b, a)):
        area, inside = 0.0, 0.0
        for k in gmsh.model.mesh.getElementTypes(2, f):
            corners = np.reshape(gmsh.model.mesh.getNodesByElementType(int(k), f)[1], (-1, gmsh.model.mesh.getElementProperties(int(k))[3], 3))[:, :3]
            size = 0.5 * np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1)
            area += float(size.sum())
            inside += float(sum(v for v, x in zip(size, corners.mean(axis=1), strict=True)
                                if gmsh.model.isInside(2, other, gmsh.model.getClosestPoint(2, other, x.tolist())[0].tolist())))
        on[f], whole[f] = inside, area or 1.0
    return {"over_mm2": float(f"{min(on.values()):.3g}"), "which_is_pct_of": {f"F{f}": round(100 * on[f] / whole[f]) for f in (a, b)},
            "between_them": "nothing, neither metal nor room: no element fits there, so a mesh cannot have both as walls"}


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
        return "; ".join(map(str, PLACES.names([f"F{a} and F{b}" if a != b else f"F{a} with itself" for a, b in keys])))
    most = sorted(pairs, key=lambda k: -pairs[k][0])
    on = [k for k in most if touch[k]]
    said = f"the surface mesh crosses itself at {len(most)} pair(s) of faces: {named(most)}"
    if len(on) == len(pairs):
        said += f". The two faces of each {_how_they_touch(gmsh, on)}, so they cross at every size"
    elif on:
        said += (f". Of these, {len(on)} (touch_in_the_cad true) {_how_they_touch(gmsh, on)}, so those cross at every size")
    rows = [{"faces": [f"F{f}" for f in dict.fromkeys(k)], "crossings": int(n), "touch_in_the_cad": touch[k],
             "parts": [f"P{p}" for p in sorted(owners(gmsh, k[0]) | owners(gmsh, k[1]))],
             "at_mm": [round(float(v), 3) for v in at]} for k, (n, at) in pairs.items()]
    size, places = float(np.median(got["edge"])), []
    for r, k in zip(rows, pairs, strict=True):
        mid = got["mid"][(got["rows"] == k).all(axis=1)]
        places += [{**p, "faces": r["faces"], "parts": r["parts"],
                    "touch_in_the_cad": "not measured" if touch[k] is None else touch[k]} for p, _on in PLACES.rows(mid, ONE_PLACE_EDGES * size)]
    raise Stopped(said, faces, sorted({p for f in faces for p in owners(gmsh, f)}), [], len(on) == len(pairs),
                  count=int(got["count"]), size=size, pairs=rows, places=places, every=got["mid"],
                  more=_narrow(gmsh, faces, [k for k in on if owners(gmsh, k[0]) & owners(gmsh, k[1])]))


def _narrow(gmsh, faces: Any, lying: Any = ()) -> dict[str, Any]:
    """The narrowest things the CAD draws at a stop's faces, told whatever they are: whether they are what is wrong there
    is Opus's to say. `lying`: pairs of them that lie on each other, on one part."""
    from meshpipeline.engineer.edge_cross import narrowest
    try:
        rows = [{"faces": [f"F{a}", f"F{b}"], "lie on each other": True, "mm": 0.0, **_shared(gmsh, a, b)} for a, b in lying] \
            + narrowest(gmsh, faces)
    except Exception as exc:  # noqa: BLE001 - a face with no CAD behind it
        print(f"spot: nothing narrow was measured ({exc})")
        return {}
    return {"narrowest_in_the_cad": rows} if rows else {}


def _which(gmsh, faces: list[int], until: float) -> tuple[set[int], list[int]]:
    """Of these faces, none meshed yet, the one gmsh cannot mesh when its message names none ("impossible to recover the
    edge 19 20", with 350 faces waiting): each is made on its own until one fails, and what is made on the way is kept.
    Never past `until`: the faces not looked at then are given back too."""
    from meshpipeline.engineer.gmsh_prep import surfaces
    want = {"Mesh.MeshOnlyEmpty": 1, "Mesh.MeshOnlyVisible": 1, "Mesh.Renumber": 0}
    was = {k: gmsh.option.getNumber(k) for k in want}
    try:
        for k, v in want.items():
            gmsh.option.setNumber(k, v)
        for i, f in enumerate(faces):
            if time.monotonic() > until:
                return set(), faces[i:]
            gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
            gmsh.model.setVisibility([(2, f)], 1)
            try:
                surfaces(gmsh, curves=False)
            except Exception:  # noqa: BLE001 - the failure looked for
                return {f}, []
        return set(), []
    finally:
        gmsh.model.setVisibility(gmsh.model.getEntities(), 1)
        for k, v in was.items():
            gmsh.option.setNumber(k, v)


def _edges_cross(gmsh, faces: list[int], nodes: list[int], until: float) -> tuple[list[dict[str, Any]], list[int]]:
    """Where the edges' own mesh crosses itself on these faces, those with the nodes gmsh named first (it stops one face
    and leaves every face it had not reached as empty: 22 Dec, twelve). The faces not looked at by `until` with it."""
    from meshpipeline.engineer import edge_cross as EDGES

    def has(f: int) -> bool:
        return bool(nodes) and set(nodes) <= {int(n) for c in curves_of(gmsh, [f]) for n in gmsh.model.mesh.getNodes(1, c, True)[0]}
    first = [f for f in faces if has(f)]
    for some in (first, [f for f in faces if f not in first]):
        rows: list[dict[str, Any]] = []
        for i, f in enumerate(some):
            if time.monotonic() > until:
                return rows, some[i:] + ([g for g in faces if g not in first] if some is first else [])
            try:
                rows += EDGES.crossed(gmsh, f)
            except Exception as exc:  # noqa: BLE001 - this face is not measured
                print(f"spot: the edges of F{f} were not measured ({exc})")
        if rows:
            return rows, []
    return [], []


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
        raise RuntimeError("the surface does not cross itself there; it does at " + "; ".join(map(str, PLACES.names([
            f"F{x} and F{y} near ({', '.join(f'{v:.4g}' for v in at)}) mm" for (x, y), (_n, at) in got["pairs"].items()]))))
    return frozenset(k for k in got["pairs"] if k not in keep)


def as_given(gmsh, folder: Path | None) -> bool:
    """THE FACTS OF A STOP ARE OF THE SURFACE THE FILLER WAS GIVEN, never of what it left behind when it failed. The surface kept in `folder` put back; False when it cannot be: what is there now is then not known to be what was given."""
    try:
        return folder is None or (Path(folder) / SURFACE).exists() and restore(gmsh, folder)
    except Exception as exc:  # noqa: BLE001 - then nothing is said of it
        print(f"spot: the surface the filler was given was not put back ({type(exc).__name__}: {exc})")
        return False


def filled(gmsh, folder: Path | None = None) -> None:
    """Raise Stopped when a part came out of the volume step empty (gmsh does not always call that an error). `folder`: where the
    surface it was given is kept."""
    none = [t for _d, t in gmsh.model.getEntities(3) if not any(len(e) for e in gmsh.model.mesh.getElements(3, t)[1])]
    if none:
        raise as_given(gmsh, folder) and left_open(gmsh, none) or Stopped(f"the volume of {PLACES.words([f'P{t}' for t in none])} was left empty", [],
                                               none, [], kind="volume", count=len(none))


def _skin(gmsh, v: int) -> list[int]:
    """A part's faces. The faces themselves say whose they are: gmsh's Delaunay filler puts every face of the parts it fills together
    on the first one's list, and takes them off again only when it did not fail (23 Dec: a closed part was told as open round the
    faces of the part beside it)."""
    faces = [abs(t) for _d, t in gmsh.model.getBoundary([(3, v)], combined=False, oriented=False)]
    return [f for f in faces if v in (own := owners(gmsh, f)) or not own]


def _one_sided(gmsh, faces) -> np.ndarray:
    """(n, 2) the edges of these faces' mesh with a triangle on one side only: together they are not closed there."""
    edge, times = np.unique(_edges(gmsh, faces), axis=0, return_counts=True)
    return edge[times % 2 == 1]


def _beside(gmsh, faces, edge: np.ndarray) -> list[dict[str, Any]]:
    """Where each of the edges is (mm), and those of these faces it belongs to."""
    on = {f: np.unique(np.concatenate([gmsh.model.mesh.getNodes(1, c, True)[0] for c in curves_of(gmsh, [f])]
                                      + [_edges(gmsh, [f]).ravel()])) for f in faces}
    of = {f: np.isin(edge, n).all(axis=1) for f, n in on.items()}
    return [{"at_mm": np.mean([gmsh.model.mesh.getNode(int(k))[0] for k in e], axis=0).tolist(),
             "faces": [f"F{f}" for f in sorted(of) if of[f][i]]} for i, e in enumerate(edge)]


def _off_curve(model, c: int, x: np.ndarray, lines: dict[int, tuple[np.ndarray, float]]) -> np.ndarray:
    """How far points are from a curve. One with no curve of its own in space (an IGES may draw it on its face alone) cannot
    be projected on (22 Dec: two aircraft): the points are held to a line through many of its own, kept in `lines` with
    how far the line cuts its corners."""
    if c not in lines:
        try:
            return np.linalg.norm(np.reshape(model.getClosestPoint(1, c, x.ravel())[0], (-1, 3)) - x, axis=1)
        except Exception:  # noqa: BLE001 - gmsh: "curve is null in projection"
            ends = [float(v[0]) for v in model.getParametrizationBounds(1, c)]
            p = np.reshape(model.getValue(1, c, np.linspace(ends[0], ends[1], 401)), (-1, 3))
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
        at.append({"at_mm": lone[c][1].tolist(), "faces": [f"F{by[c][0]}"]})
        faces.add(by[c][0])
    raise Stopped(f"the file holds {len(model.getEntities(2))} faces but no solid, so there is nothing to fill: " + (
        f"{len(at)} of their {len(by)} edges belong to one face only, so the faces do not close" if at else
        "the faces do close, but the file does not say what is inside them"), sorted(faces), [], [], kind="no_solid", count=len(at), places=at)


def left_open(gmsh, parts: list[int]) -> Stopped | None:
    """The place where the surface of one of these parts is open, when it is: what a volume mesher then says names no
    face ("HXT 3D mesh failed"), and it is the surface that has to be mended (22 Dec, a hinge)."""
    places: list[dict[str, Any]] = []
    for v in parts:
        skin = set(_skin(gmsh, v))
        if skin & empty(gmsh) or not len(edge := _one_sided(gmsh, sorted(skin))):
            continue
        places += _beside(gmsh, skin, edge)
    if not places:
        return None
    on = PLACES.by_name(places, "faces")
    faces = sorted(tags_of(on))
    return Stopped(f"the surface mesh is open at {len(places)} edge(s) of {PLACES.words([f for f, _n in on.most_common()])}: a "
                   "triangle on one side only, so nothing can fill the part", faces, sorted(
                       {p for f in faces for p in owners(gmsh, f)} & set(parts) or set(parts)), [], kind="open",
                   count=len(places), places=places, size=_edge_long(gmsh, faces))


def _edge_long(gmsh, faces) -> float | None:
    """How long the mesh's edges are on the curves round these faces (mm, the middle one), None when they have none."""
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    X = {int(n): x for n, x in zip(tags, np.reshape(xyz, (-1, 3)), strict=True)}
    ends = [np.reshape(n, (-1, gmsh.model.mesh.getElementProperties(int(k))[3]))[:, :2] for c in curves_of(gmsh, faces)
            for k, n in zip(*[gmsh.model.mesh.getElements(1, c)[i] for i in (0, 2)], strict=True)]
    long = [float(np.linalg.norm(X[int(a)] - X[int(b)])) for e in ends for a, b in e]
    return float(np.median(long)) if long else None


def failed(gmsh, exc: Exception, folder: Path | None = None) -> Stopped:
    """Where a mesh step failed: the faces, parts and nodes gmsh itself names, else the faces left with no mesh or the
    parts being filled together (gmsh_prep.generate_volumes hangs them on the error). `folder`: where the surface a filler was given
    is kept (as_given); a crossing it was given with, as asked, is hung on the error too (`crosses`)."""
    why, group = str(exc), [int(t) for t in getattr(exc, "parts", None) or []]
    try:
        ents = [(int(d), int(t)) for d, t in gmsh.model.mesh.getLastEntityError()]
        nodes = [int(n) for n in gmsh.model.mesh.getLastNodeError()]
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
    given = as_given(gmsh, folder) if group else True
    # (what its words name: "Impossible to mesh periodic surface 1", "... on curve 12")
    for what, n in gmsh_log.named(why):
        dim, tag = {"curve": 1, "surface": 2, "volume": 3}[what], int(n)
        if (dim, tag) in gmsh.model.getEntities(dim):
            faces |= {tag} if dim == 2 else {int(f) for f in gmsh.model.getAdjacencies(1, tag)[0]} if dim == 1 else set()
            parts |= {tag} if dim == 3 else set()
    # (faces it could not mesh as one: engines/gmsh/as_one. The surface gmsh names is then its own, over them all, and none of the CAD's)
    ones = {int(f) for f in getattr(exc, "faces", None) or []}
    faces = ones or faces
    kind, size = "volume" if group or parts else "surface", None
    try:
        if kind == "surface" and not faces and any(len(e) for e in gmsh.model.mesh.getElements(1)[1]):
            faces = empty(gmsh)
            if faces:           # (what it had not reached yet beside what it stopped on: told as that)
                why += f". It named no face: the {len(faces)} given are all it had made no mesh on when it stopped"
            else:               # (every face has its mesh: what failed came after the surface)
                kind, parts = "volume", {int(t) for _d, t in gmsh.model.getEntities(3)}
        parts |= {p for f in faces for p in owners(gmsh, f)}
        if kind == "volume" and given and (stop := left_open(gmsh, sorted(parts or group))) is not None:
            stop.args = (f"{stop} ({why})",)
            return stop
        if (crosses := getattr(exc, "crosses", None)) is not None:
            crosses.args = (f"{crosses}. The volume could not be filled in it as it stands ({why})",)
            return crosses
        size = _edge_long(gmsh, faces) if at and faces else None
    except Exception:  # noqa: BLE001, S110 - no model left to ask: what is known is said
        pass
    stop = Stopped(why, sorted(faces), sorted(parts or group), at, kind=kind, count=len(faces) or len(parts or group),
                   size=size)
    stop.unnamed, stop.nodes, stop.took = not (ones or gmsh_log.named(why)), nodes, float(getattr(exc, "took", 0.0))
    return stop


def look(gmsh, stop: Stopped, folder: Path, base: Path | None) -> list[str]:
    """What gmsh itself does not say of a face it could not mesh, measured and put on the stop: which face it is, where
    its edges' own mesh crosses, the narrowest things there, and a face beside it whose edges were cut again (cut_beside,
    whose faces it returns). A STOP NEVER WAITS FOR THIS (22 Dec: half an hour on a part of 86): only the faces the log says
    were begun, and no longer than the step that failed took; the faces it did not get to are told."""
    from meshpipeline.engineer.gmsh_prep import from_triangles
    until = time.monotonic() + stop.took
    try:
        if stop.kind == "surface" and stop.faces and not stop.more and not from_triangles(gmsh):
            begun = {n for what, n in gmsh_log.meshings(_log(folder)) if what == "surface"}
            ask = [f for f in stop.faces if f in begun or not stop.unnamed] or list(stop.faces)
            rows, left = _edges_cross(gmsh, ask, stop.nodes, until)
            if rows:
                from meshpipeline.engineer.edge_cross import words
                stop.args = (f"{stop}: {words(rows)}",)
                stop.faces, stop.at = sorted({int(r["face"][1:]) for r in rows}), [r["at_mm"] for r in rows]
                stop.places = [{"at_mm": r["at_mm"], "faces": [r["face"]], "how_many": r["crossings"],
                                "edges": r["edges"], "apart_mm": r["apart_mm"]} for r in rows]
                stop.size = _edge_long(gmsh, stop.faces) or stop.size
                stop.more["edges_that_cross"] = rows
            elif stop.unnamed and len(ask) > 1:
                one, left = _which(gmsh, ask, until)
                stop.faces = sorted(one) or left or stop.faces
                if not one and not left:
                    stop.args = (f"{stop}: each of the {len(ask)} faces it had begun meshes when it is made on its own",)
            else:
                stop.faces = ask
            if left:
                stop.more["faces_not_looked_at"] = [f"F{f}" for f in left]
            stop.parts = sorted({p for f in stop.faces for p in owners(gmsh, f)}) or stop.parts
            stop.count = len(stop.faces)
            stop.more |= _narrow(gmsh, stop.faces)
    except Exception as exc:  # noqa: BLE001 - what is known is told
        print(f"spot: the face was not looked at ({exc})")
    return cut_beside(gmsh, stop, folder, base)


def _log(folder: Path) -> str:
    try:
        return (Path(folder) / "build.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def cut_beside(gmsh, stop: Stopped, folder: Path, base: Path | None) -> list[str]:
    """The faces round which gmsh cut the edges finer (gmsh_log.cut_again), in this build and the ones it goes on from; the
    ones beside the stop's are said and named with it. gmsh cuts the edges two faces share too, and the other face may then
    not be meshed at all (22 Dec: a face that meshes well alone, beside a sliver of a torus 0.06 mm wide)."""
    log = _log(folder)
    cut = list(dict.fromkeys([*((read(base) or {}).get("cut_again") or [] if base else []), *(f"F{f}" for f in gmsh_log.cut_again(log))]))
    if stop.kind != "surface" or not stop.faces or stop.more.get("edges_that_cross"):
        return cut
    have, mine = {t for _d, t in gmsh.model.getEntities(2)}, curves_of(gmsh, stop.faces)
    beside = [f for f in tags_of(cut) if f in have and f not in stop.faces and mine & curves_of(gmsh, [f])]
    if beside:
        said = ", ".join(f"F{f}" for f in stop.faces)
        stop.args = (f"{stop}: {', '.join(f'F{f}' for f in beside)} came out with triangles inside out, gmsh cut the edges round "
                     f"{'it' if len(beside) == 1 else 'them'} finer for that, and {said} shares some of those edges",)
        stop.faces = [*beside, *stop.faces]
        stop.more |= _narrow(gmsh, stop.faces)
    return cut


# ------------------------------------------------------------------------------------------------- the fixes
def tags_of(refs: Any) -> list[int]:
    return [int(str(r)[1:]) for r in refs or []]


def named(c: dict[str, Any]) -> frozenset[int]:
    return frozenset(tags_of(c.get("faces")))


def curves_of(gmsh, faces) -> set[int]:
    return {abs(int(c)) for f in faces for _d, c in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False)}


#: what the fix "one_by_one" did
ONE_BY_ONE = "the faces meshed one at a time, by the same mesher at the same sizes"


class NothingThere(RuntimeError):
    """What this fix is for is not on this surface."""


def fix(gmsh, c: dict[str, Any], *, cores: int, stop: dict[str, Any] | None = None) -> str:
    """One fix_spot on the surface in the model (`stop`: the one it is for); what it did, in words. Raises with why."""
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
                "shared, and where two only touch, only a joint set for them holds them together")
    if how == "fill_with":
        gmsh.option.setNumber("Mesh.Algorithm3D", FILLERS[filler_of(c)])
        return f"the volume filled by {filler_of(c)}"
    if how == "finer":          # (surface_cross.mend, run by gmsh_fea._volume: its rounds are said in the notes)
        only = [*([FA.words(place_of(c))] if placed(c) else []), *([f"on {_names(faces)}"] if faces else [])]
        return "the places where the surface crosses itself meshed finer, round after round" \
            + (f", only {' and '.join(only)}: the other crossings stay as they are" if only else "")
    if how == "one_by_one":     # (gmsh_fea._prepared sets it; here the faces that have no mesh yet are made)
        return ONE_BY_ONE + _rest(gmsh)
    if how == "cut_out":
        from meshpipeline.engineer import surface_cross as CROSS
        CROSS.cut_out_stays(gmsh)
        CROSS.same_rims(gmsh)
        did = CROSS.refill(gmsh)
        if not did:
            raise NothingThere("no part's surface crosses itself, so there is nothing to cut out")
        if not did["bodies"]:
            raise RuntimeError(f"nothing was cut out: {did['refused']}")
        return cut_out_words(did) + _rest(gmsh)
    if how == "remesh":
        return _remesh(gmsh, faces, c)
    if how == "resurface":      # (made before the volume: gmsh_fea._prepared, whose notes say what it did)
        return "the surface made from the part's triangles, not by gmsh's own faces"
    said = scripted(gmsh, faces, str(c.get("code") or ""), cores, stop)
    if rest := _rest(gmsh):
        covers(gmsh, faces)         # (the edges they share with the faces only meshed now)
    return said + rest


def cut_out_words(did: dict[str, Any]) -> str:
    """What surface_cross.refill did, with what it cost the part's shape."""
    from meshpipeline.engineer import surface_cross as CROSS
    said = ["the surface " + CROSS.slits_words(did["slits"])] if did["slits"] else []
    if did["spots"]:
        said.append(f"{did['spots']} small spot(s) where a part's surface crossed itself cut out and closed again between the "
                    f"same points, at most {100 * did['share']:.2g}% of a part's surface")
    if did["gone"]:
        said.append(f"{_names(did['gone'])} had no width there and keep one triangle each")
    return "; ".join(said) + (f". The new triangles stand up to {did['off_mm']:.2g} mm off the surface that was there, and the volume inside "
                              f"changed by {did['volume']:+.2g} mm3") + (f". Not done: {did['refused']}" if did["refused"] else "")


def _torn(gmsh) -> set[int]:
    """The faces that do not stand on their edges as these are meshed now: gmsh splits the edges round a face it cannot mesh,
    and when another face stops it first, the faces beside keep the old ones (22 Dec: 62 open edges on 19 faces of a part
    that stopped at three). They are to be made again with the faces not made yet."""
    torn: set[int] = set()
    skins = [_skin(gmsh, int(v)) for _d, v in gmsh.model.getEntities(3)]
    while True:
        waits = empty(gmsh) | torn
        seg = [flat_face.steps(gmsh, c).reshape(-1, 2) for c in curves_of(gmsh, waits)]
        there = {tuple(sorted(e)) for rows in seg for e in rows.tolist()}
        new: set[int] = set()
        for skin in skins:
            left = [f for f in skin if f not in waits]
            edge = np.array([e for e in _one_sided(gmsh, left).tolist() if tuple(e) not in there], np.int64).reshape(-1, 2)
            if len(edge):
                new |= {f for f in left if (e := _edges(gmsh, [f])).size and (e[:, None] == edge[None]).all(axis=2).any()}
        if not new:
            return torn
        torn |= new


def _rest(gmsh) -> str:
    """The faces still empty, meshed: gmsh stops at the first face it cannot mesh, so the ones after it are made once
    that one is fixed. Another face it cannot mesh is the next spot, with this fix kept."""
    from meshpipeline.engineer import surface_cross as CROSS
    if torn := _torn(gmsh):
        gmsh.model.mesh.clear([(2, f) for f in sorted(torn)])
    rest = sorted(empty(gmsh))
    if not rest:
        return ""
    try:
        cut = CROSS.again(gmsh, [(2, f) for f in rest])
    except Exception as exc:
        stop = failed(gmsh, exc)
        if stop.unnamed:        # (it was on these; one it had put back already is no suspect)
            stop.faces = sorted(set(rest) & set(stop.faces)) or rest
            stop.parts, stop.count = sorted({p for f in stop.faces for p in owners(gmsh, f)}), len(stop.faces)
        raise stop from exc
    return f"; the {len(rest)} face(s) the mesher had not reached were meshed after it{cut}"


def _asked(gmsh, faces: list[int], c: dict[str, Any]) -> str:
    """The size and the 2D mesher a remesh asks for, set on its faces and their curves; what was asked, in words."""
    from meshpipeline.engineer.gmsh_sizes import background_now, use
    from meshpipeline.engineer.surface_cross import growth_rate
    from meshpipeline.engines.gmsh.flat_face import own_way
    size, said = c.get("size_mm"), []
    if size:
        # (gmsh multiplies every size by its factor: the triangles come out at the size asked)
        said.append(f" at {float(size):g} mm")
        size = float(size) / (float(gmsh.option.getNumber("Mesh.MeshSizeFactor")) or 1.0)
        a = place_of(c) if placed(c) else None
        said += [f" {FA.words(a)}"] if a else []
        # (in force for the faces made unrolled too, which are given the field and not gmsh's background)
        use(gmsh, WS.size_on(gmsh, faces, size, growth_rate(gmsh), background_now(),
                             {"balls": a.balls, "boxes": a.boxes} if a else None))
    if c.get("mesher"):
        for f in faces:
            gmsh.model.mesh.setAlgorithm(2, f, MESHERS[str(c["mesher"])])
        own_way(gmsh, faces)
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
    cut = CROSS.again(gmsh, [(2, f) for f in sorted(redo)] + [(1, e) for e in curves])
    return f"{_names(faces)} meshed again{said}{cut}. " + WS.remeshed_words(gmsh, faces, c.get("size_mm"), was, state, "F", place) + _rest(gmsh)


def _names(faces: list[int]) -> str:
    return PLACES.words([f"F{f}" for f in faces])


def afresh(gmsh, fixes: list[dict[str, Any]], surface: Any) -> list[str]:
    """The surface made from nothing with the fixes on it: sizes and meshers are set before the faces are meshed, and a
    face a script meshes is never given to gmsh (it may be the very face that hangs it). `surface()` makes the rest."""
    said, own = {}, set()
    for i, c in enumerate(fixes):
        if c.get("how") == "remesh":
            said[i] = f"{', '.join(c.get('faces') or []) or 'the part'} meshed{_asked(gmsh, tags_of(c.get('faces')), c)}"
        elif c.get("how") == "script":
            own |= named(c)
        elif c.get("how") == "one_by_one":
            said[i] = ONE_BY_ONE
        elif c.get("how") == "cut_out":         # (there is a surface to cut it out of only after it is made)
            pass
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
    return set(flat_face.empty(gmsh))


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
                                   f"first near {_near(X[n[k[times > 1][0]]].mean(axis=0))}")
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
                               f"side only, the first near {_near(X[edge[0]].mean(axis=0))}. It must use every node of the "
                               "edges round it")
    bend = 0.0
    for c in sorted(curves_of(gmsh, faces)):
        for kind, on in zip(*[mesh.getElements(1, c)[i] for i in (0, 2)], strict=True):
            mid = X[np.asarray(on, dtype=np.int64).reshape(-1, mesh.getElementProperties(int(kind))[3])[:, :2]].mean(axis=1)
            close = np.reshape(model.getClosestPoint(1, c, mid.ravel())[0], (-1, 3))
            bend = max(bend, float(np.linalg.norm(close - mid, axis=1).max()))
    return (f"between its nodes the mesh stands up to {off:.3g} mm off the CAD, the edges round it up to {bend:.3g} mm"
            + (f"; {turned} triangle(s) of it {FOLDED}, the first near {_near(away[0])}"
               if turned else ""))


#: how covers() says that triangles lie the wrong way round on the CAD
FOLDED = "stand square to the CAD or face away from it"


def _near(p: np.ndarray) -> str:
    return f"({p[0]:.4g}, {p[1]:.4g}, {p[2]:.4g}) mm"


def scripted(gmsh, faces: list[int], code: str, cores: int, stop: dict[str, Any] | None = None,
             names: dict[tuple[int, int], int] | None = None) -> str:
    """Opus's own script for these faces: it runs locked down on the part with the surface mesh on it, the faces (and
    the curves only they bound) empty, and what it makes on those alone comes back. Raises with why and all it said; a fault of
    ours after it is told as ours. `names`: what the stop calls each entity (dimension, number) of a model opened again, when that
    gave them other numbers."""
    from meshpipeline.sandbox import picture_jail as JAIL
    try:
        said, run = _script_on(gmsh, faces, code, cores, stop, names or {})
    except RuntimeError:
        raise
    except Exception as exc:  # noqa: BLE001 - our own code round the script
        raise JAIL.Refused(f"{JAIL.NOT_JUDGED}{type(exc).__name__}: {exc}", ours=True) from exc
    return "\n".join(x for x in (said, run.print_out()) if x)


def _drawn(z: dict[str, np.ndarray] | None) -> tuple[np.ndarray, np.ndarray] | None:
    """The triangles of what a script for some faces left, to be drawn (picture_child._spot_run writes them)."""
    try:
        if not z or not len(z["blocks"]):
            return None
        tags, X = np.concatenate([z["node_tags"], z["other_tags"]]), np.concatenate([z["xyz"].reshape(-1, 3), z["other_xyz"].reshape(-1, 3)])
        order, rows = np.argsort(tags), []
        for i, kind, a, e in z["blocks"].tolist():
            if int(z["entities"][i][0]) == 2 and kind in (2, 3):
                c = z["conn"][a:e].reshape(-1, kind + 1)
                rows += [c[:, [0, j, j + 1]] for j in range(1, kind)]
        return (X[order], np.searchsorted(tags[order], np.concatenate(rows))) if rows else None
    except Exception:  # noqa: BLE001 - a picture is a courtesy
        return None


def _script_on(gmsh, faces: list[int], code: str, cores: int, stop: dict[str, Any] | None, names: dict[tuple[int, int], int]) -> tuple[str, Any]:
    from scipy.spatial import cKDTree

    from meshpipeline.engineer.gmsh_prep import from_triangles
    from meshpipeline.sandbox import picture_jail as JAIL
    from meshpipeline.sandbox.picture_lib.script_room import numbers, renamed

    def called(e: tuple[int, int]) -> tuple[int, int]:
        return e[0], names.get(e, e[1])

    def told(ours: str) -> str:
        return renamed(ours, lambda d, tag: called((d, tag))[1]) if names else ours
    if from_triangles(gmsh):
        raise RuntimeError("the part stands here as triangles alone (read from them, or its surface was made anew), so there is no CAD "
                           "face for a script to mesh on; a script that names no faces is given those triangles")
    mesh = gmsh.model.mesh
    free = [e for e in sorted(curves_of(gmsh, faces))
            if {int(f) for f in gmsh.model.getAdjacencies(1, e)[0]} <= set(faces)]
    mine = [(1, e) for e in free] + [(2, f) for f in faces]
    before = arrays(gmsh)
    with tempfile.TemporaryDirectory(prefix="gmsh_spot_") as d:
        part, surf, got = Path(d) / "part.brep", Path(d) / "surface.npz", Path(d) / "mesh.npz"
        gmsh.write(str(part))
        at, near = numbers(gmsh)
        before["entities"] = np.array([called((int(d), int(t))) for d, t in before["entities"]], dtype=np.int64).reshape(-1, 2)
        np.savez(surf, **before, near=near[at[:, 0] < 3], spot=np.array([called(e) for e in mine], dtype=np.int64))
        run = JAIL.run_mesh(code, part.read_bytes(), got, cores=cores, surface=surf.read_bytes(), spot=stop)
        if run.printed:
            print(run.printed)
        if not run.ok:
            raise run.refused(_drawn(run.left))
        with np.load(got, allow_pickle=False) as f:
            z = {k: f[k] for k in f.files}
    b = gmsh.model.getBoundingBox(-1, -1)
    diag = float(np.linalg.norm(np.subtract(b[3:], b[:3]))) or 1.0
    here = {called(e): e for e in mine}
    ents = [here.get((int(d), int(t)), (-1, -1)) for d, t in z["entities"]]

    def no(why: str, at: Any = None) -> JAIL.Refused:
        return JAIL.Refused("\n".join(x for x in (told(why), run.print_out()) if x), [] if at is None else [[round(float(v), 4) for v in at]], _drawn(z))
    if sorted(ents) != sorted(mine):
        raise no("the script's mesh is not of the spot's faces")
    mesh.clear([(2, f) for f in faces] + [(1, e) for e in free])
    old_tags, old_xyz, _ = mesh.getNodes()
    tree = cKDTree(np.asarray(old_xyz).reshape(-1, 3))
    nxt = int(mesh.getMaxNodeTag()) + 1
    xyz, tags = z["xyz"].reshape(-1, 3), z["node_tags"]
    if not np.isfinite(xyz).all():
        raise no("the script's mesh holds points that are not numbers")
    new: dict[int, int] = {}
    put_on: list[str] = []
    for i, (dim, t) in enumerate(ents):
        a, e = int(z["node_start"][i]), int(z["node_start"][i + 1])
        if e <= a:
            continue
        near = np.asarray(gmsh.model.getClosestPoint(dim, t, xyz[a:e].ravel().tolist())[0]).reshape(-1, 3)
        off = np.linalg.norm(near - xyz[a:e], axis=1)
        if off.max() > ON_CAD * diag:       # (told, not refused: covers() then judges the mesh as it lies on the CAD)
            put_on.append(f"{int((off > ON_CAD * diag).sum())} point(s) of {'F' if dim == 2 else 'E'}{t} stood up to {off.max():.3g} mm off "
                          f"it, the furthest near {_near(xyz[a + int(off.argmax())])}, and were put on it")
        ids = np.arange(nxt, nxt + e - a)
        nxt += e - a
        mesh.addNodes(dim, t, ids, near.ravel())
        new.update(zip(map(int, tags[a:e]), map(int, ids), strict=True))
    # every other node a triangle names is one of the kept surface's, at its own place
    rest = {int(n): x for n, x in zip(z["other_tags"], z["other_xyz"].reshape(-1, 3), strict=True)}
    if rest:
        X = np.array(list(rest.values()))
        far, at = tree.query(X)
        # (by its own number first: where two parts touch, a node of each stands at the one place, and the other part's was taken:
        # every script for a face there was refused as leaving its part open)
        old, own_xyz = {int(n): k for k, n in enumerate(old_tags)}, np.asarray(old_xyz).reshape(-1, 3)
        for i, n in enumerate(rest):
            if (k := old.get(n)) is not None and np.linalg.norm(own_xyz[k] - X[i]) <= SAME * diag:
                far[i], at[i] = 0.0, k
        if float(np.max(far)) > SAME * diag:
            k = int(np.argmax(far))
            raise no(f"the script moved the edge of the spot, which the faces round it keep: {int((far > SAME * diag).sum())} node(s) of it, the "
                     f"furthest by {float(far[k]):.3g} mm near {_near(list(rest.values())[k])}", list(rest.values())[k])
        new.update(zip(rest, (int(old_tags[k]) for k in at), strict=True))
    for i, kind, a, e in z["blocks"]:
        dim, t = ents[int(i)]
        mesh.addElementsByType(t, int(kind), [], [new[int(n)] for n in z["conn"][int(a):int(e)]])
    try:
        held = covers(gmsh, faces)
    except RuntimeError as exc:
        raise no(str(exc)) from exc
    if put_on and FOLDED in held:
        raise no("; ".join([*put_on, f"on it the mesh folds over: {held}"]))
    return told("; ".join([f"{_names(faces)} meshed by the script, every other face kept", *put_on, held])), run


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
        fact = "the file has no solid yet, so no part to do it on"
    elif raw.get("surface_made"):
        fact = "it works on gmsh's own faces, and this surface was made from the part's triangles"
    elif raw.get("kind") == "join":
        fact = "the parts are not joined yet, so no face has a triangle to change"
    else:
        fact = ""
    out: dict[str, Way] = {}
    crosses = crossing or fills and faces       # (a filler that names faces found their triangles one on another)
    if between := bool(raw.get("between_parts")):       # (two parts, each filled on its own: what mends one surface sees no crossing)
        crosses = crossing = False
    if between:
        out["again"] = Way("faces named: those faces, by it. No faces named: the volume filled by it, on this same surface: the parts then "
                           "go through each other as they do now, and the user is told", by=tuple(dict.fromkeys([*FILLERS, *MESHERS])),
                           needs=("by",), takes=("faces", "size_mm"))
    elif crosses or fills:
        out["again"] = Way("no faces named: the volume filled by it, on this same surface; faces named: those faces",
                           by=tuple(dict.fromkeys([*FILLERS, *MESHERS])), needs=("by",), takes=("faces", "size_mm"))
    else:
        out["again"] = Way(("the stop's faces, or the ones you name" if faces else "the faces you name") + ". The volume's fillers ("
                           + ", ".join(f for f in FILLERS if f not in MESHERS) + ") come once the surface stands",
                           by=tuple(MESHERS), needs=("by",) if faces else ("by", "faces"), takes=("faces", "size_mm"), cannot=fact)

    touch = _touch_only(raw.get("pairs") or []) if crosses or between else ""
    out["size"] = Way(
        ("With no size_mm: finer where the surface crosses itself, round after round, only there, at every crossing, or only those of "
         "the faces or in the place you name. With a size_mm: " if crosses else "")
        + "the stop's faces, or the ones you name, meshed whole at it, or a place, finer inside it only; every face it does not reach is "
          "kept" + (f". Measured here: {touch}" if touch else ""),
        needs=() if crosses else ("size_mm",) if faces else ("size_mm", "faces|at_mm|where"),
        takes=("faces", *FA.PLACE, "size_mm"), cannot=fact)

    one = int(raw.get("parts_in_all") or 0) == 1
    out["apart"] = Way("name parts. The faces they share stay shared; where two only touch, only a joint set for them holds them "
                       "together. It closes no part that is open", needs=("parts",), cannot=fact if none else "this file is one part" if one else "")

    at_once = int(raw.get("faces_meshed_at_once") or 0)
    out["one_by_one"] = Way("the faces that have no mesh yet meshed one at a time, by the same mesher at the same sizes",
                            cannot=fact or ("every face is meshed" if crossing or fills or between else
                                            "they are meshed one at a time already" if at_once == 1 else ""))

    if none or raw.get("read_from_triangles") or not faces:      # (no CAD face for a script to mesh on: the whole part is its)
        out["script"] = _whole(raw)
    else:
        out["script"] = Way(
            "with faces: gmsh is open on the part (mm) with its whole surface mesh, FACES are empty (numbered as this copy has them, in the order you named), CURVES are the ones only "
            "they bound (meshed; clear one to make it anew), np is numpy; mesh the faces on the CAD, joined to the nodes round "
            "them, which stay (generate(2) meshes only FACES and CURVES; a face it refuses: mesh it flat in its own "
            "parameters in a model of its own, and put it back with getValue). Without faces: " + _whole(raw).says,
            needs=("code",), takes=("faces",))

    whole = "no part's own surface crosses itself here, two parts go through each other" if between else "" if crossing or fills else "faces of this surface are still missing, and it closes crossings of a whole one"
    out["cut_out"] = Way("two faces of one part that lie on each other are joined where their edges have the same points: neither is a wall any more, "
                         "and the shape stays. Everywhere else the triangles where one part's surface crosses itself are cut out, and the hole is closed "
                         "between the same points: the mesh stands off the CAD there, and the answer says by how much. Nothing is meshed again", cannot=fact or whole)

    out["repair"] = Way()
    out["resurface"] = _resurface(raw)
    return out


def _whole(raw: dict[str, Any]) -> Way:
    """Opus's own script for the whole part, whatever it was read from."""
    none = raw.get("kind") == "no_solid"
    if raw.get("read_from_triangles"):
        here = ("gmsh is open on its triangles (mm), one discrete surface for each face by its own number"
                + (", which do not close: put in what is missing and a volume of your own" if none else
                   " and a volume for each part, so generate(3) fills them as they are")
                + "; NODES, TRIANGLES and FACE are the same as arrays, to mend or make anew, FACES_OF['P3'] the faces round a part")
    elif none:
        here = ("gmsh is open on its faces, with no solid: make one (occ.healShapes with sewFaces and makeSolids, a face "
                "over each open loop), which is then the part")
    else:
        here = ("gmsh is open on it (mm), empty. In the names of this stop: TAG['F12'] and TAG['P3'] are their numbers here, FACES_OF['P3'] the "
                "faces round a part. NODES, TRIANGLES and FACE (the face number of each) are the surface mesh the stopped build made, "
                "when it made one. size(points) is the element size (mm) the build has in force at each point, from every set_* command and "
                "its own refinement (on='F12', or one face number for each point, where a size is one face's or edge's alone); "
                "use_sizes() has gmsh mesh by those same sizes and the build's own meshers, and gives back the Mesh.MeshSizeFactor the build fills the inside at, "
                "after its faces: generate(2), that factor, generate(3)")
    return Way("the whole part, in place of the build's own meshing: " + here + ". SPOT is this stop with every place, np is numpy, CORES "
               "the cores you have. bodies() lists every body in rows of name, body (its number), volume_mm3, box_mm and middle_mm; join([bodies], 'fuse' or 'fragment') joins them "
               "and stops, saying which, when the CAD kernel loses or changes one; fill(NODES, triangles, size_mm) gives the new nodes "
               "and the tetrahedra inside closed triangles; check() is the check the build makes: '' or what is missing now, and where. "
               + ("Set your sizes in it (set_* ones do not reach it). " if none or raw.get("read_from_triangles") else "") + "Leave a linear volume mesh of every part in gmsh"
               + ("" if none else ", or as arrays: TETS['P3'] = rows of four of NODES, for every part, with TRIANGLES and FACE round them")
               + ". Print as you go: it runs as long as it or gmsh says something, is ended after 5 minutes of silence, and what it prints is read back" + (". What it lacks of the file's faces, and what you added, is measured and told"
                                      if none or raw.get("read_from_triangles") else ""), needs=("code",))


#: the surfaces made of one part's own closed skin: a face two parts share is in neither (engineer/kernel_surface refuses them)
OF_ONE_SKIN = ("wrapped", "mended")


def _resurface(raw: dict[str, Any]) -> Way:
    if raw.get("kind") == "join":
        return Way(cannot="a surface made anew has each part as it is, and how they are joined is what this step still lacks")
    # (a file of triangles has no faces its parts share: each is its own skin)
    both = "" if raw.get("read_from_triangles") else str(raw.get("parts_that_share_faces") or "")
    says = {"wrapped": "a closed skin round the outside (edges are rounded and narrow gaps closed by about distance_mm: tell the user)",
            "mended": "this surface opened and closed again where the volume mesher stopped on it"}
    can = [x for x in SURFACES if x != "mended" or raw.get("surface_made")]
    by = tuple(x for x in can if not (both and x in OF_ONE_SKIN))
    return Way(
        "the whole surface made without gmsh's own faces. remeshed: the part's triangles (the CAD kernel's, or the file's own) meshed "
        "again to every size asked, each face held to its own size and curvature; as_drawn: those triangles as they are, "
        "crossings mended" + "".join(f"; {x}: {w}" for x, w in says.items() if x in by)
        + (f". Not here: {' and '.join(x for x in can if x not in by)}, made of one part's own closed skin: {both} share faces, which would be "
           "lost" if len(by) < len(can) else "")
        + ". In more: distance_mm (how far it may stand off) and fold_deg (the turn past which a fold stays an edge), both "
          "measured on the part when left out", by=by, needs=("by",), more=("distance_mm", "fold_deg"))


def try_script(fix: dict[str, Any], folder: Path) -> Any:
    """What runs a script at the stop kept in `folder`, for the whole part or for some of its faces; None when that build kept
    nothing to run it on (the next build then does, before anything else)."""
    from meshpipeline.engineer import script_faces as FACES
    from meshpipeline.engineer.routes.gmsh_fea import machine_cpus
    if fix["op"] == OP and fix.get("how") == "script" and all((Path(folder) / f).is_file() for f in (SURFACE, GS.PART)):
        return functools.partial(FACES.tried, folder, fix, cores=machine_cpus())
    if fix["op"] != GS.OP or not (Path(folder) / GS.WHOLE).is_file():
        return None
    return functools.partial(GS.tried, folder, str(fix["code"]), cores=machine_cpus(), stop=read(folder))


def own(a: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this step's own command."""
    how, faces, by = str(a["how"]), list(a.get("faces") or []), a.get("by")
    if how not in (can := ways(raw)):
        raise ValueError(f"how: {how} is no way on from this stop, one of {', '.join(can)}")
    here = faces or list(raw.get("faces") or [])
    place = {k: a[k] for k in FA.PLACE if FA.given(a.get(k))} if how == "size" else {}
    if place:
        round_ = place_of(place, raw)           # (refused here when it cannot be read)
        # (what comes from the stop is written out: the build knows no stop)
        if set(place) == {"reach_mm"}:
            place["at_mm"] = [b[:3] for b in round_.balls]
        elif place.get("at_mm") and not place.get("reach_mm"):          # (one reach for all of them: the longest)
            given_ = [list(map(float, p)) for p in place["at_mm"]]
            place["reach_mm"] = max(b[3] for b in round_.balls if b[:3] in given_)
    if how == "one_by_one":
        return {"op": OP, "how": "one_by_one"}
    if how == "script":
        return {"op": OP, "how": "script", "faces": faces, "code": a["code"]} if faces else {"op": "script", "code": a["code"], "for": GS.SOLID}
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
