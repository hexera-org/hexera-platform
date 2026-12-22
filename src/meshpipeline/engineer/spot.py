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
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engines.gmsh import gmsh_log

OP = "fix_spot"
HOWS = ("fill_apart", "fill_with", "finer", "remesh", "script")
FILE, SURFACE = "spot.json", "spot_surface.npz"
#: gmsh's own 2D algorithms a face can be meshed with
MESHERS = {"meshadapt": 1, "delaunay": 5, "frontal": 6}
#: the volume meshers the kept surface can be filled with (gmsh's Mesh.Algorithm3D)
FILLERS = {"delaunay": 1, "frontal": 4, "hxt": 10}
#: an entity stands where it stood when its middle is this close, of the part's size
SAME = 1e-6
#: a script's nodes lie on the CAD face this closely (of the part's size), and its triangles cover the face's area this well
ON_CAD, AREA = 1e-4, 0.1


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
    if how == "fill_with" and c.get("volume_mesher") not in FILLERS:
        out.append("volume_mesher: one of " + ", ".join(FILLERS))
    if how in ("remesh", "script") and not named("faces", "F"):
        out.append("faces: F12... - the spot's own faces")
    size = c.get("size_mm")
    if how == "remesh" and not (isinstance(size, (int, float)) and size > 0) and c.get("mesher") not in MESHERS:
        out.append("size_mm above 0, or mesher: one of " + ", ".join(MESHERS))
    if how == "script" and not str(c.get("code") or "").strip():
        out.append("code: the python to run")
    return out


def of(controls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in controls or [] if c.get("op") == OP]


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
    return list(gmsh.model.getValue(0, tag, []) if dim == 0 else gmsh.model.occ.getCenterOfMass(dim, tag))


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
    at = [[round(float(x), 4) for x in p] for p in stop.at[:6]]
    faces, parts = [f"F{f}" for f in stop.faces], [f"P{p}" for p in stop.parts]
    rows = {str(r.get("id")): r for k in ("faces", "parts") for r in (scene or {}).get(k) or []}
    if not parts:
        parts = sorted({str(p) for f in faces for p in (rows.get(f) or {}).get("parts") or []})
    if not at:
        at = [rows[i]["centre_mm"] for i in (faces or parts) if (rows.get(i) or {}).get("centre_mm")][:6]
    (Path(folder) / FILE).write_text(json.dumps({
        "why": str(stop), "kind": stop.kind, "count": stop.count, "faces": faces, "parts": parts, "at_mm": at,
        "they_touch_in_the_cad": stop.touch, "surface_kept": (Path(folder) / SURFACE).exists(),
        **({"pairs": stop.pairs} if stop.pairs else {}),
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
        return Stopped(f"the mesher {word} while filling {filling[-1].strip()}: {why}", [], _tags(filling[-1].split()), [],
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
                       for k, v in c.items() if k not in ("id", "op", "base", "note") and v}, sort_keys=True)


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
    b = gmsh.model.getBoundingBox(-1, -1)
    diag = float(np.linalg.norm(np.subtract(b[3:], b[:3]))) or 1.0
    if np.abs(np.array([_place(gmsh, d, t) for d, t in now]) - z["place"]).max(initial=0.0) > SAME * diag:
        return False
    gmsh.model.mesh.clear()
    _put(gmsh, z, now, (0, 1, 2))
    return True


# ------------------------------------------------------------------------------------------------- where it failed
def owners(gmsh, face: int) -> set[int]:
    return {int(v) for v in gmsh.model.getAdjacencies(2, face)[0]}


def touching(gmsh, pairs) -> dict[tuple[int, int], bool | None]:
    """Each of these pairs of faces: whether the two touch in the CAD itself, on two parts and with no edge shared -
    their triangles cross at any size, so no finer size frees them. None: gmsh could not measure it."""
    x = gmsh.model.getBoundingBox(-1, -1)
    near = SAME * (float(np.linalg.norm(np.subtract(x[3:], x[:3]))) or 1.0)
    box = {f: np.reshape(gmsh.model.getBoundingBox(2, f), (2, 3)) for f in {int(f) for k in pairs for f in k}}
    out: dict[tuple[int, int], bool | None] = {}
    for a, b in pairs:
        # (boxes that stand apart hold faces that do: the distance itself is slow on a curved face)
        if a == b or owners(gmsh, a) & owners(gmsh, b) or (np.maximum(box[a][0], box[b][0])
                                                           - np.minimum(box[a][1], box[b][1])).max() > near:
            out[(a, b)] = False
            continue
        try:
            out[(a, b)] = bool(gmsh.model.occ.getDistance(2, int(a), 2, int(b))[0] <= near)
        except Exception:  # noqa: BLE001 - said as not measured; the finer sizes are open to it
            out[(a, b)] = None
    return out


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
        said += ": the two faces of each only touch in the CAD, on two parts, so no finer size frees them"
    elif on:
        said += f". Of these, {named(on)} only touch in the CAD, on two parts: no finer size frees those"
    rows = [{"faces": [f"F{f}" for f in dict.fromkeys(k)], "crossings": int(n), "touch_in_the_cad": touch[k],
             "parts": [f"P{p}" for p in sorted(owners(gmsh, k[0]) | owners(gmsh, k[1]))],
             "at_mm": [round(float(v), 3) for v in at]} for k, (n, at) in pairs.items()]
    raise Stopped(said, faces, sorted({p for f in faces for p in owners(gmsh, f)}), [list(v[1]) for v in pairs.values()],
                  len(on) == len(pairs), count=int(got["count"]), size=float(np.median(got["edge"])), pairs=rows)


def filled(gmsh) -> None:
    """Raise Stopped when a part came out of the volume step empty (gmsh does not always call that an error)."""
    none = [t for _d, t in gmsh.model.getEntities(3) if not any(len(e) for e in gmsh.model.mesh.getElements(3, t)[1])]
    if none:
        raise Stopped(f"the volume of {', '.join(f'P{t}' for t in none[:8])} was left empty", [], none, [],
                      kind="volume", count=len(none))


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
    except Exception:  # noqa: BLE001, S110 - no model left to ask: what is known is said
        pass
    return Stopped(why, sorted(faces), sorted(parts or group), at, kind=kind, count=len(faces) or len(parts or group))


# ------------------------------------------------------------------------------------------------- the fixes
def _tags(refs: Any) -> list[int]:
    return [int(str(r)[1:]) for r in refs or []]


def named(c: dict[str, Any]) -> frozenset[int]:
    return frozenset(_tags(c.get("faces")))


def curves_of(gmsh, faces) -> set[int]:
    return {abs(int(c)) for f in faces for _d, c in gmsh.model.getBoundary([(2, f)], combined=False, oriented=False)}


def fix(gmsh, c: dict[str, Any], *, cores: int) -> str:
    """One fix_spot on the surface in the model; what it did, in words. Raises with why."""
    how, faces, parts = str(c.get("how")), _tags(c.get("faces")), _tags(c.get("parts"))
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
        gmsh.option.setNumber("Mesh.Algorithm3D", FILLERS[str(c["volume_mesher"])])
        return f"the volume filled by {c['volume_mesher']}"
    if how == "finer":          # (surface_cross.mend, run by gmsh_fea._volume: its rounds are said in the notes)
        return "the places where the surface crosses itself meshed finer, round after round"
    if how == "remesh":
        return _remesh(gmsh, faces, c)
    said = _script(gmsh, faces, str(c.get("code") or ""), cores)
    return said + _rest(gmsh)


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
    field, size, said = gmsh.model.mesh.field, c.get("size_mm"), []
    if size:
        size = float(size)
        near = field.add("Distance")
        field.setNumbers(near, "SurfacesList", faces)
        grow = field.add("MathEval")
        field.setString(grow, "F", f"{size!r} + {growth_rate(gmsh)!r} * F{near}")
        here = field.add("Constant")
        field.setNumbers(here, "SurfacesList", faces)
        field.setNumbers(here, "CurvesList", sorted(curves_of(gmsh, faces)))
        field.setNumber(here, "VIn", size)
        field.setNumber(here, "VOut", 1e22)
        low = field.add("Min")
        base = background_now()
        field.setNumbers(low, "FieldsList", [grow, here] + ([base] if base is not None else []))
        field.setAsBackgroundMesh(low)
        said.append(f" at {size:g} mm")
    if c.get("mesher"):
        for f in faces:
            gmsh.model.mesh.setAlgorithm(2, f, MESHERS[str(c["mesher"])])
        said.append(f" by {c['mesher']}")
    return "".join(said)


def _remesh(gmsh, faces: list[int], c: dict[str, Any]) -> str:
    from meshpipeline.engineer import surface_cross as CROSS
    said, curves = _asked(gmsh, faces, c), sorted(curves_of(gmsh, faces)) if c.get("size_mm") else []
    # (a curve meshed again takes the faces on both its sides with it; another mesher alone needs no curve again)
    redo = {int(f) for e in curves for f in gmsh.model.getAdjacencies(1, e)[0]} | set(faces)
    CROSS.again(gmsh, [(2, f) for f in sorted(redo)] + [(1, e) for e in curves])
    return f"{_names(faces)} meshed again{said}, every other face kept" + _rest(gmsh)


def _names(faces: list[int]) -> str:
    return ", ".join(f"F{f}" for f in faces)


def afresh(gmsh, fixes: list[dict[str, Any]], surface: Any) -> list[str]:
    """The surface made from nothing with the fixes on it: sizes and meshers are set before the faces are meshed, and a
    face a script meshes is never given to gmsh (it may be the very face that hangs it). `surface()` makes the rest."""
    said, own = {}, set()
    for i, c in enumerate(fixes):
        if c.get("how") == "remesh":
            said[i] = f"{', '.join(c.get('faces') or [])} meshed{_asked(gmsh, _tags(c.get('faces')), c)}"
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


def _script(gmsh, faces: list[int], code: str, cores: int) -> str:
    """Opus's own script for these faces: it runs locked down on the part with the surface mesh on it, the faces (and
    the curves only they bound) empty, and what it makes on those alone comes back."""
    from scipy.spatial import cKDTree

    from meshpipeline.sandbox import picture_jail as JAIL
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
    for f in faces:
        made = float(sum(np.abs(mesh.getElementQualities(el, "volume")).sum()
                         for el in mesh.getElements(2, f)[1] if len(el)))
        cad = float(gmsh.model.occ.getMass(2, f))
        if abs(made - cad) > AREA * cad:
            raise RuntimeError(f"the script's mesh of F{f} covers {made:.4g} mm2 where the CAD face is {cad:.4g} mm2")
    return (f"{', '.join(f'F{f}' for f in faces)} meshed by the script, every other face kept"
            + (f"; it printed: {run.printed.strip()[-400:]}" if run.printed.strip() else ""))
