# Responsibility: SNAPPYHEXMESH STAGE BY STAGE: each stage's own mesh (castellated, snapped, layered) is kept while it runs,
#   and a build that failed or came out with invalid cells is gone on from the last good one, one area changed.
# Owns: the kept stages (KEPT), the plan a case carries (PLAN: the stage to start from, the areas with their own layers),
#   which stage left the faults, and the wall split into those areas between snapping and layers.
# Boundaries: beside the mesher, files and OpenFOAM's own tools only. It decides no fix (engineer/foam_spot, Opus's).
#   What snappyHexMesh works out over the whole wall at once - the snap, the layers' shrinking of the mesh - is worked
#   out again over the whole wall: a stage is kept cell for cell only up to the one the build starts from. A castellated
#   mesh cannot be refined further (v2412: hexRef8 stops on it, lab 22 Dec): finer cells are cut from the start.
# Collaborates with: engines/snappy/native.py (the run), engineer/foam_spot.py (the plan).
from __future__ import annotations

import json
import re
import shutil
import tarfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

STAGES = ("castellated", "snapped", "layered")
#: the kept stages beside the case: <stage>.tgz of every rank's mesh, and RECORD saying what they are
KEPT, RECORD = "snappy_stages", "stages.json"
#: the case's plan: {"from": stage or "", "areas": [{"name", "layers", "spheres", "boxes", "faces"}]} (metres)
PLAN = "snappy_spot.json"
#: the part's triangles by CAD face, when an area names faces: X (metres), T, F
FACES = "snappy_spot_faces.npz"

_FLAGS = re.compile(r"castellatedMesh\s+\w+;\s*snap\s+\w+;\s*addLayers\s+\w+;")
_PATCH = re.compile(r"(?m)^\s*\"?([^\s{}\"()]+)\"?\s*\n?\s*\{([^{}]*)\}")


def plan_of(ws: Path) -> dict[str, Any]:
    try:
        got = json.loads((Path(ws) / PLAN).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def record_of(ws: Path) -> dict[str, Any]:
    try:
        got = json.loads((Path(ws) / KEPT / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def write_record(ws: Path, **more: Any) -> dict[str, Any]:
    rec = {**record_of(ws), **more}
    (Path(ws) / KEPT).mkdir(exist_ok=True)
    (Path(ws) / KEPT / RECORD).write_text(json.dumps(rec), encoding="utf-8")
    return rec


def flags(ws: Path, *, castellate: bool, snap: bool, layers: bool) -> None:
    """Which stages the next snappyHexMesh runs."""
    f = Path(ws) / "system" / "snappyHexMeshDict"
    if not f.exists():
        return
    yes = {True: "true", False: "false"}
    text, n = _FLAGS.subn(f"castellatedMesh {yes[castellate]}; snap {yes[snap]}; addLayers {yes[layers]};",
                          f.read_text())
    if n != 1:
        raise RuntimeError("the case's snappyHexMeshDict does not say which stages it runs")
    f.write_text(text)


def wants_layers(ws: Path) -> bool:
    f = Path(ws) / "system" / "snappyHexMeshDict"
    return not f.exists() or bool(re.search(r"addLayers\s+true;", f.read_text()))


def write_format(ws: Path, how: str) -> None:
    """The case's mesh files binary while the stages run (exact, so a stage read again is the stage that was written),
    and the case's own text format again for the mesh that is delivered."""
    f = Path(ws) / "system" / "controlDict"
    if not f.exists():
        return
    text, n = re.subn(r"\bwriteFormat\s+\w+;", f"writeFormat {how};", f.read_text())
    f.write_text(text if n else f"{text.rstrip()}\nwriteFormat {how};\n")


def roots(ws: Path) -> list[Path]:
    """Where the ranks' meshes are: every processor folder, or the case itself when it runs on one core."""
    got = sorted((p for p in Path(ws).glob("processor[0-9]*") if p.is_dir()), key=lambda p: int(p.name[9:]))
    return got or [Path(ws)]


# ------------------------------------------------------------------------------------------------- keep and put back
def collect(ws: Path, ran: list[str], wrote: int, *, done: bool) -> list[str]:
    """After one snappyHexMesh (not -overwrite: each stage it ran wrote its mesh to a time of its own, 1, 2, 3): the
    last whole stage becomes the case's mesh, the ones before it are held beside it - that one too when the run was
    not `done`. `wrote`: the meshes its log says it finished writing. The whole stages."""
    from meshpipeline.engines.snappy.parallel_stages import REQUIRED_POLYMESH
    where, whole = roots(ws), []
    for k, stage in enumerate(ran[:wrote], start=1):
        if all((r / str(k) / "polyMesh" / n).is_file() for r in where for n in REQUIRED_POLYMESH):
            whole.append(stage)
        else:
            break
    for r in where:
        for k, stage in enumerate(ran, start=1):
            src = r / str(k) / "polyMesh"
            if stage not in whole:
                shutil.rmtree(r / str(k), ignore_errors=True)
                continue
            if stage == whole[-1]:
                shutil.rmtree(r / "constant" / "polyMesh", ignore_errors=True)
                (r / "constant").mkdir(exist_ok=True)
                src.rename(r / "constant" / "polyMesh")
            else:
                _hold(ws, stage, r, src)
            shutil.rmtree(r / str(k), ignore_errors=True)
    if whole and not done and whole[-1] in STAGES[:2]:
        hold_current(ws, whole[-1])
    return whole


def _held(ws: Path, stage: str) -> Path:
    return Path(ws) / KEPT / stage


def _hold(ws: Path, stage: str, root: Path, src: Path, *, copy: bool = False) -> None:
    dst = _held(ws, stage) / (root.name if root != Path(ws) else "serial")
    shutil.rmtree(dst, ignore_errors=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    (shutil.copytree if copy else shutil.move)(str(src), str(dst))


def hold_current(ws: Path, stage: str) -> None:
    """The case's mesh as it stands, held as `stage` before a step works on it."""
    for r in roots(ws):
        _hold(ws, stage, r, r / "constant" / "polyMesh", copy=True)


def pack(ws: Path, *, ranks: int, **more: Any) -> list[str]:
    """The held stages packed for the way home (one file each) and recorded; the stages kept."""
    kept = []
    for stage in STAGES[:2]:
        d = _held(ws, stage)
        if d.is_dir():
            with tarfile.open(d.with_suffix(".tgz"), "w:gz", compresslevel=1) as tf:
                for c in sorted(d.iterdir()):
                    tf.add(str(c), arcname=c.name)
            shutil.rmtree(d, ignore_errors=True)
        if d.with_suffix(".tgz").is_file():
            kept.append(stage)
    if kept:
        write_record(ws, stages=kept, ranks=ranks, **more)
    return kept


def drop(ws: Path) -> None:
    shutil.rmtree(Path(ws) / KEPT, ignore_errors=True)


def put_back(ws: Path, stage: str) -> int:
    """A kept stage as the case's mesh again, on the ranks it was made on (their number); 0 when it is not here."""
    ws = Path(ws)
    tar = _held(ws, stage).with_suffix(".tgz")
    if not tar.is_file():
        return 0
    from meshpipeline.sandbox.safe_extract import safe_extract_tar
    for r in ws.glob("processor[0-9]*"):
        shutil.rmtree(r, ignore_errors=True)
    tmp = ws / KEPT / "_open"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    safe_extract_tar(path=tar, dest=tmp)
    names = sorted(p.name for p in tmp.iterdir())
    for name in names:
        root = ws if name == "serial" else ws / name
        shutil.rmtree(root / "constant" / "polyMesh", ignore_errors=True)
        (root / "constant").mkdir(parents=True, exist_ok=True)
        (tmp / name).rename(root / "constant" / "polyMesh")
    shutil.rmtree(tmp, ignore_errors=True)
    return len(names)


# ------------------------------------------------------------------------------------------------- the wall by areas
def _body(f: Path) -> tuple[bytes, bool]:
    raw = f.read_bytes()
    head = raw.index(b"}", raw.index(b"FoamFile"))
    return raw[head + 1:], b"binary" in raw[:head]


def _counted(raw: bytes, at: int) -> tuple[int, int]:
    """An OpenFOAM list's count and where its items start, from `at`."""
    m = re.compile(rb"\s*(?://[^\n]*\n\s*)*(\d+)\s*\(").match(raw, at)
    if not m:
        raise RuntimeError("an OpenFOAM list could not be read")
    return int(m.group(1)), m.end()


def wall_centres(poly: Path, start: int, count: int):
    """The middle of each boundary face start..start+count of a binary polyMesh (metres)."""
    import numpy as np
    raw, binary = _body(poly / "points")
    if not binary:
        raise RuntimeError("the stage's mesh is not in the binary form it was written in")
    n, a = _counted(raw, 0)
    pts = np.frombuffer(raw, dtype="<f8", count=3 * n, offset=a).reshape(-1, 3)
    raw, _b = _body(poly / "faces")
    n, a = _counted(raw, 0)
    off = np.frombuffer(raw, dtype="<i4", count=n, offset=a)
    m, b = _counted(raw, a + 4 * n + 1)
    labels = np.frombuffer(raw, dtype="<i4", count=m, offset=b)
    o = off[start:start + count + 1]
    if not count:
        return np.zeros((0, 3))
    ids = labels[o[0]:o[-1]]
    return np.add.reduceat(pts[ids], o[:-1] - o[0], axis=0) / np.diff(o)[:, None]


def patches(poly: Path) -> list[dict[str, Any]]:
    text = (poly / "boundary").read_text(errors="replace")
    out = []
    for m in _PATCH.finditer(text[text.index("}", text.index("FoamFile")) + 1:]):
        body = m.group(2)
        kind, n, s = (re.search(rf"\b{k}\s+([^;]+);", body) for k in ("type", "nFaces", "startFace"))
        if kind and n and s:
            out.append({"name": m.group(1), "type": kind.group(1).strip(), "n": int(n.group(1)),
                        "start": int(s.group(1))})
    return out


def inside(centres, area: dict[str, Any], tri: dict[str, Any] | None):
    """Which of these places are in an area: in a sphere or a box, or on one of its CAD faces (the nearest triangle)."""
    import numpy as np
    C = np.asarray(centres, dtype=float).reshape(-1, 3)
    hit = np.zeros(len(C), dtype=bool)
    for s in area.get("spheres") or []:
        hit |= np.linalg.norm(C - np.asarray(s[:3], dtype=float), axis=1) <= float(s[3])
    for b in area.get("boxes") or []:
        lo, hi = np.minimum(b[:3], b[3:6]), np.maximum(b[:3], b[3:6])
        hit |= ((C >= lo) & (C <= hi)).all(axis=1)
    if area.get("faces") and tri is not None and len(C):
        from scipy.spatial import cKDTree
        hit |= np.isin(tri["F"][cKDTree(tri["C"]).query(C)[1]], [int(f) for f in area["faces"]])
    return hit


def split(ws: Path, areas: list[dict[str, Any]], sh: Callable[[str, str], bool]) -> dict[str, int]:
    """The snapped wall split into the areas that have their own layers: each becomes a patch of its own (createPatch),
    the layer stage told its count, and the case told to put them back into the wall after it (system/createPatchDict,
    as the layer classes are). {area patch: wall faces}. Raises when an area holds no wall."""
    import numpy as np
    ws = Path(ws)
    tri = None
    if any(a.get("faces") for a in areas):
        with np.load(ws / FACES) as z:
            tri = {"C": z["X"][z["T"]].mean(axis=1), "F": z["F"]}
    where = roots(ws)
    walls = [p["name"] for p in patches(where[0] / "constant" / "polyMesh") if p["type"] == "wall"]
    names = {(i, w): f"{w}_{a['name']}" for i, a in enumerate(areas) for w in walls}
    made = dict.fromkeys(names.values(), 0)
    hdr = 'FoamFile { version 2.0; format ascii; class %s; object %s; }\n'
    for r in where:
        poly = r / "constant" / "polyMesh"
        (poly / "sets").mkdir(exist_ok=True)
        rows = {p["name"]: p for p in patches(poly)}
        for w in walls:
            p = rows[w]
            C = wall_centres(poly, p["start"], p["n"])
            free = np.ones(p["n"], dtype=bool)
            for i in reversed(range(len(areas))):         # (where two areas meet the last one said holds)
                on = inside(C, areas[i], tri) & free
                free &= ~on
                ids = p["start"] + np.flatnonzero(on)
                made[names[i, w]] += len(ids)
                (poly / "sets" / names[i, w]).write_text(
                    hdr % ("faceSet", names[i, w]) + f"{len(ids)}\n(\n" + "\n".join(map(str, ids)) + "\n)\n")
    empty = [a["name"] for i, a in enumerate(areas) if not any(made[names[i, w]] for w in walls)]
    if empty:
        raise RuntimeError("no wall lies in the area given for its own layers")
    used = {k: n for k, n in names.items() if made[n]}
    entry = "{ name %s; patchInfo { type wall; } constructFrom %s; %s }"
    after = ws / "system" / "createPatchDict"
    after.write_text(hdr % ("dictionary", "createPatchDict") + "pointSync false; patches ( " + " ".join(
        entry % (n, "set", f"set {n};") for n in used.values()) + " );\n")
    par = f"mpirun --allow-run-as-root --oversubscribe -np {len(where)} createPatch -overwrite -parallel" \
        if where != [ws] else "createPatch -overwrite"
    if not sh(par, "createPatchSpot.log"):
        raise RuntimeError("the wall could not be split into the areas with their own layers")
    for r in where:
        shutil.rmtree(r / "constant" / "polyMesh" / "sets", ignore_errors=True)
    back = [entry % (w, "patches", f"patches ( {' '.join(n for (_i, x), n in used.items() if x == w)} );")
            for w in walls if any(x == w for _i, x in used)]
    after.write_text(hdr % ("dictionary", "createPatchDict") + "pointSync false; patches ( " + " ".join(back) + " );\n")
    d = ws / "system" / "snappyHexMeshDict"
    rows_ = " ".join(f"{n} {{ nSurfaceLayers {int(areas[i].get('layers') or 0)}; }}" for (i, _w), n in used.items())
    text, k = re.subn(r"(addLayersControls\s*\{.*?\blayers\s*\{)", lambda m: f"{m.group(1)} {rows_}", d.read_text(),
                      count=1, flags=re.S)
    if k != 1:
        raise RuntimeError("the case's layer settings could not be read")
    d.write_text(text)
    return {n: made[n] for n in used.values()}


# ------------------------------------------------------------------------------------------------- which stage failed
def at_fault(ws: Path, sh: Callable[[str, str], bool]) -> str:
    """The stage that left the invalid cells: "snapped" when the held snapped mesh has them already, else "layered"."""
    from meshpipeline.engines.checkmesh_validity import fatal_defects
    ws = Path(ws)
    d = _held(ws, "snapped")
    if not d.is_dir():
        return "layered"
    case = ws / KEPT / "_check"
    shutil.rmtree(case, ignore_errors=True)
    case.mkdir(parents=True)
    (case / "system").symlink_to(ws / "system")
    names = sorted(p.name for p in d.iterdir())
    for n in names:
        root = case if n == "serial" else case / n
        (root / "constant").mkdir(parents=True, exist_ok=True)
        (root / "constant" / "polyMesh").symlink_to(d / n)
    rel = f"{KEPT}/_check"
    sh(f"mpirun --allow-run-as-root --oversubscribe -np {len(names)} checkMesh -constant -parallel -case {rel}"
       if names != ["serial"] else f"checkMesh -constant -case {rel}", "checkMesh.snapped.log")
    try:
        bad = fatal_defects((ws / "checkMesh.snapped.log").read_text(errors="replace"))
    except OSError:
        bad = []
    shutil.rmtree(case, ignore_errors=True)
    for n in names:
        shutil.rmtree(d / n / "sets", ignore_errors=True)
    return "snapped" if bad else "layered"


# ------------------------------------------------------------------------------------ a fix into the case's own text
def _once(pattern: str, repl: Any, text: str) -> str:
    got, n = re.subn(pattern, repl, text, count=1, flags=re.S)
    if n != 1:
        raise RuntimeError("the case could not take the fix (its settings read differently)")
    return got


def valued(text: str, key: str, value: float) -> str:
    """The case's text with one of its settings at another value."""
    return _once(rf"\b{key} [0-9.]+;", f"{key} {value:g};", text)


def refined(text: str, *, geometry: str, regions: str, more_cells: float, finer: int) -> str:
    """The case's text with regions of finer cells added: their shapes, their levels, room for the cells they make, and
    (`finer` levels under the wall's) the smallest cell volume allowed brought down to theirs."""
    text = _once(r"(\bgeometry\s*\{)", lambda m: m[1] + geometry, text)
    text = _once(r"(\brefinementRegions\s*\{)", lambda m: m[1] + regions, text)
    text = re.sub(r"\b(max(?:Local|Global)Cells) (\d+)", lambda m: f"{m[1]} {int(int(m[2]) + more_cells)}", text)
    return _once(r"\bminVol ([0-9.eE+-]+);", lambda m: f"minVol {float(m[1]) / 8 ** finer:.3g};", text)
