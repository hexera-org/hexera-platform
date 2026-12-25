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
import os
import re
import shutil
import tarfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

STAGES = ("castellated", "snapped", "layered")
#: the mesh a build finished, as a stage to go on from: nothing is made again, only its flagged faces closed
FINISHED = "finished"
#: what a build says beside its case: the wall faces with fewer layers than asked, and what closing faces did
CLOSED = "faces_closed.json"
#: the faces checkMesh flags that closing them can mend: its own sets of faces
FLAGGED = ("skewFaces", "wrongOrientedFaces")
#: the kept stages beside the case: <stage>.tgz of every rank's mesh, and RECORD saying what they are
KEPT, RECORD = "snappy_stages", "stages.json"
#: the case's plan: {"from": stage or "", "close": true to close the flagged faces of the finished mesh, "areas": [{"name", "layers", "spheres", "boxes", "faces"}]} (metres)
PLAN = "snappy_spot.json"
#: the programs round snappyHexMesh and what each does, as a stop says it; OWN: a step of this run's own code, CHECK: the check
OWN, CHECK = "run", "checkMesh"
HELPERS = {"surfaceFeatureExtract": "reading the part's sharp edges", "blockMesh": "laying the background cells",
           "decomposePar": "sharing the background cells out over the cores", "split": "giving areas of the wall their own layers",
           "createPatch": "putting the areas of the wall together", "reconstructParMesh": "putting the cores' parts of the mesh together",
           OWN: "preparing or reading a step", CHECK: "checking the finished mesh"}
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


def edge_files(ws: Path) -> tuple[str, ...]:
    """The sharp-edge files surfaceFeatureExtract has to leave: of those the case makes snappyHexMesh read, the ones of the
    surfaces it takes edges from. An edge file written with the case (the line where the body meets a raised floor) is not one."""
    def said(name: str) -> str:
        f = Path(ws) / "system" / name
        return f.read_text() if f.exists() else ""
    of = {Path(s).stem for s in re.findall(r'^\s*"?([^\s"{};]+)"?\s*\{[^{}]*extractionMethod', said("surfaceFeatureExtractDict"), re.M)}
    return tuple(f"constant/triSurface/{n}" for n in dict.fromkeys(
        re.findall(r'file\s+"([^"]+\.eMesh)"', said("snappyHexMeshDict"))) if Path(n).stem in of)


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
def broken_file(mesh: Path) -> str:
    """The first file of a polyMesh folder that is not there, is empty, or was cut off before its end, and which of these;
    "" when it is whole. OpenFOAM writes its banner first and closes the file with a line of stars."""
    from meshpipeline.engines.snappy.parallel_stages import REQUIRED_POLYMESH
    for name in REQUIRED_POLYMESH:
        f = Path(mesh) / name
        if not f.is_file():
            return f"{name} is not there"
        if not f.stat().st_size:
            return f"{name} is empty"
        with f.open("rb") as fh:
            banner = fh.read(8).startswith(b"/*---")
            fh.seek(-min(200, f.stat().st_size), 2)
            if banner and not fh.read().rstrip().endswith(b"*** //"):
                return f"{name} stops before its end ({f.stat().st_size:,} bytes)"
    return ""


def broken(ws: Path, folder: str) -> str:
    """The first broken file of a mesh in the case's parts (`folder`: constant, or a stage's time), named as it lies there."""
    said = ((r.relative_to(ws) / folder / "polyMesh", broken_file(r / folder / "polyMesh")) for r in roots(ws))
    return next((f"{at.as_posix()}/{why}" for at, why in said if why), "")


def collect(ws: Path, ran: list[str], wrote: int, *, done: bool) -> tuple[list[str], str]:
    """After one snappyHexMesh (not -overwrite: each stage it ran wrote its mesh to a time of its own, 1, 2, 3): the
    last whole stage becomes the case's mesh, the ones before it are held beside it - that one too when the run was
    not `done`, or ended as if done with a stage missing. `wrote`: the meshes its log says it finished writing. (The whole
    stages, the first file of those it finished that is not whole): one reading for both, or a file that goes between two is unnamed."""
    where, whole, lost = roots(ws), [], ""
    for k, stage in enumerate(ran[:wrote], start=1):
        lost = broken(ws, str(k))
        if lost:
            break
        whole.append(stage)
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
    if whole and (not done or whole != ran) and whole[-1] in STAGES[:2]:
        hold_current(ws, whole[-1])
    return whole, lost


def _held(ws: Path, stage: str) -> Path:
    return Path(ws) / KEPT / stage


def _hold(ws: Path, stage: str, root: Path, src: Path, *, copy: bool = False) -> None:
    dst = _held(ws, stage) / (root.name if root != Path(ws) else "serial")
    shutil.rmtree(dst, ignore_errors=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    (shutil.copytree if copy else shutil.move)(str(src), str(dst))


def hold_current(ws: Path, stage: str) -> None:
    """The case's mesh as it stands, held as `stage` before a step works on it. One with a broken file is no good stage."""
    if broken(ws, "constant"):
        return
    for r in roots(ws):
        _hold(ws, stage, r, r / "constant" / "polyMesh", copy=True)


def pack(ws: Path, *, ranks: int, **more: Any) -> list[str]:
    """The held stages packed for the way home (one file each) and recorded; the stages kept (TIME-tmp1: a run that was
    stopped keeps its good steps)."""
    from meshpipeline.sandbox.safe_extract import measured
    kept, sizes = [], dict(record_of(ws).get("sizes") or {})
    for stage in STAGES:
        d = _held(ws, stage)
        if d.is_dir():
            sizes[stage] = measured(d.rglob("*"))
            with tarfile.open(d.with_suffix(".tgz"), "w:gz", compresslevel=1) as tf:
                for c in sorted(d.iterdir()):
                    tf.add(str(c), arcname=c.name)
            shutil.rmtree(d, ignore_errors=True)
            sizes[stage]["packed"] = d.with_suffix(".tgz").stat().st_size
        if d.with_suffix(".tgz").is_file():
            kept.append(stage)
    if kept:
        write_record(ws, stages=kept, ranks=ranks, sizes=sizes, **more)
    return kept


def _open(ws: Path, stage: str, dest: Path) -> None:
    """A packed stage unpacked into `dest`, by the sizes it was packed at (pack): a stage is a whole mesh, however big."""
    from meshpipeline.sandbox.safe_extract import limits_for, safe_extract_tar
    safe_extract_tar(path=_held(ws, stage).with_suffix(".tgz"), dest=dest,
                     limits=limits_for((record_of(ws).get("sizes") or {}).get(stage)))


def drop(ws: Path) -> None:
    shutil.rmtree(Path(ws) / KEPT, ignore_errors=True)


def put_back(ws: Path, stage: str) -> int:
    """A kept stage as the case's mesh again, on the ranks it was made on (their number); 0 when it is not here."""
    ws = Path(ws)
    if not _held(ws, stage).with_suffix(".tgz").is_file():
        return 0
    for r in ws.glob("processor[0-9]*"):
        shutil.rmtree(r, ignore_errors=True)
    tmp = ws / KEPT / "_open"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    _open(ws, stage, tmp)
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
        # (the triangle itself: a CAD kernel's are long strips beside tiny ones, and by their middles 19,685 wall faces
        # were on a face that has 14,715 nodes, b003_003, 22 Dec)
        from meshpipeline.cad.nearest_triangle import nearest
        hit |= np.isin(np.asarray(tri["F"])[nearest(C, np.asarray(tri["X"], dtype=float))[1]], [int(f) for f in area["faces"]])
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
            tri = {"X": z["X"][z["T"]], "F": z["F"]}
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
def at_fault(ws: Path, sh: Callable[[str, str], bool], *, fatal: bool, skewed: int, last: str) -> tuple[str, int]:
    """The stage that left the faults, and how many too skewed faces were there before the layers: "snapped" when the held
    snapped mesh has invalid cells already - or, where skewed faces are the only fault, all of them - else "layered".
    `last`: the last stage this mesh has (a mesh with no layers was left so by the one before). "": it is not known."""
    from meshpipeline.engines.checkmesh_validity import fatal_defects
    ws = Path(ws)
    d, tar = _held(ws, "snapped"), _held(ws, "snapped").with_suffix(".tgz")
    if not d.is_dir() and tar.is_file():           # (the run went on from the snapped mesh: it is here as it was packed)
        d = ws / KEPT / "_snapped"
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir()
        _open(ws, "snapped", d)
    if last != "layered":
        return last, skewed
    if not d.is_dir():
        return "", 0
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
    told = sh(f"mpirun --allow-run-as-root --oversubscribe -np {len(names)} checkMesh -constant -parallel -case {rel}"
              if names != ["serial"] else f"checkMesh -constant -case {rel}", "checkMesh.snapped.log")
    try:
        said = (ws / "checkMesh.snapped.log").read_text(errors="replace")
    except OSError:
        said = ""
    n = re.search(r"(\d+)\s+highly skew faces", said)
    before = int(n.group(1)) if n else 0
    first = bool(fatal_defects(said)) if fatal else before >= skewed
    shutil.rmtree(case, ignore_errors=True)
    for n in names:
        shutil.rmtree(d / n / "sets", ignore_errors=True)
    if d != _held(ws, "snapped"):
        shutil.rmtree(d, ignore_errors=True)
    if not told:
        return "", 0
    return ("snapped" if first else "layered"), before


def said(log: Path, how: str = "", *, rc: int = 0, missing: Any = ()) -> str:
    """Why a program of the run stopped, facts first: how it was ended or ended itself, what it did not leave, its own words."""
    import signal
    try:
        own = last_words(Path(log).read_text(errors="replace"))
    except OSError:
        own = ""
    n = -rc if rc < 0 else rc - 128
    if not how and rc != -1 and 0 < n < 65 and "it ended on signal" not in own:
        how = f"it was killed by signal {n}" + (f" ({signal.Signals(n).name})" if n in {s.value for s in signal.Signals} else "")
    if not how and missing:
        first, *more = missing                      # (the rest of the same folder by their names alone)
        rest = [m.rsplit("/", 1)[1] if m.rsplit("/", 1)[0] == first.rsplit("/", 1)[0] else m for m in more]
        how = "it ended " + ("as if done" if not rc else f"with code {rc}") + f" and left no {', '.join([first, *rest])}"
    return "; ".join(x for x in (how, own) if x) or f"it ended with code {rc} and said nothing"


def last_words(log: str) -> str:
    """What a snappyHexMesh that stopped said itself: OpenFOAM's own error, else what it was doing last and how it ended
    - without the launcher's lines round them, which say nothing of the mesh."""
    from meshpipeline.contracts.own_words import own_words
    lines = [re.sub(r"^\[\d+\]\s?", "", x).strip() for x in own_words(log).splitlines()]
    at = next((i for i, x in enumerate(lines) if "FOAM FATAL" in x), None)
    if at is not None:
        end = next((i for i in range(at, len(lines)) if lines[i].startswith(("FOAM exiting", "FOAM aborting", "FOAM parallel run"))),
                   len(lines))
        return " ".join(x for x in dict.fromkeys(lines[at:end]) if x and not set(x) <= {"-"})[:900]
    said = [x for x in lines if x]
    launcher = next((i for i, x in enumerate(said) if set(x) == {"-"} and len(x) > 40 and i + 1 < len(said)
                     and ("job" in said[i + 1] or "mpirun" in said[i + 1])), len(said))
    how = next((x.split("exited on ", 1)[1].rstrip(".") for x in said[launcher:] if "exited on " in x), "")
    last = next((x for x in reversed(said[:launcher]) if any(c.isalnum() for c in x)), "")        # (not a heading's underline)
    return "; ".join([*([f"the last it did: {last}"] if last else []), *([f"it ended on {how}"] if how else [])])


# ----------------------------------------------------------------------------------------- the flagged faces, closed
def keep_finished(case: Path, ws: Path) -> None:
    """A finished mesh, with what its build said of it, put into another build's case as the mesh to go on from."""
    dst = Path(ws) / KEPT / FINISHED
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(Path(case) / "constant" / "polyMesh", dst)
    for name in ("snappyHexMesh.log", "mesh_quality.json"):
        if (Path(case) / name).is_file():
            shutil.copy2(Path(case) / name, Path(ws) / name)


#: in PLAN, from FINISHED: that mesh lies where a mesh lies already (the run before made it, on a smaller machine), and the
#: last stage it has
LIES_THERE = "lies_there"


def finished_back(ws: Path, *, lies_there: bool = False) -> bool:
    src, poly = Path(ws) / KEPT / FINISHED, Path(ws) / "constant" / "polyMesh"
    if lies_there and (poly / "owner").is_file():
        _of_now(poly)
        return True
    if not (src / "owner").is_file():
        return False
    shutil.rmtree(poly, ignore_errors=True)
    poly.parent.mkdir(exist_ok=True)
    src.rename(poly)
    _of_now(poly)
    return True


def _of_now(poly: Path) -> None:
    """A mesh put back is this run's own from here (parallel_stages.polymesh_complete reads the files' times; the clock
    read here, as the file system's own can be a few ms behind it)."""
    now = time.time()
    for f in poly.iterdir():
        os.utime(f, (now, now))


#: OpenFOAM's collapseEdges on the flagged faces alone: each is closed onto an edge or a point, and a closing that would
#: leave a face checkMesh flags (skewness 4), or one further out of square than a mesh is held to (or than this one already
#: has, where that is more), is not made. No edge outside them is touched (minimumEdgeLength, maximumMergeAngle: nothing else is short or straight enough)
_CLOSE = """FoamFile { version 2.0; format ascii; class dictionary; object collapseDict; }
controlMeshQuality on;
collapseEdgesCoeffs { minimumEdgeLength 1e-12; maximumMergeAngle 0; }
collapseFacesCoeffs { initialFaceLengthFactor %(f)g; maxCollapseFaceToPointSideLengthCoeff %(f)g;
  allowEarlyCollapseToPoint on; allowEarlyCollapseCoeff 0.2; guardFraction 0.1; }
controlMeshQualityCoeffs { edgeReductionFactor 0.5; faceReductionFactor 0.5; maximumSmoothingIterations 2;
  maximumIterations 10; maxPointErrorCount 5; maxNonOrtho %(bar)g; maxBoundarySkewness 4; maxInternalSkewness 4;
  maxConcave 180; minVol -1e30; minTetQuality -1e30; minArea -1; minTwist -1; minDeterminant -1; minFaceWeight -1;
  minVolRatio -1; minTriangleTwist -1; }
"""


def _points(poly: Path):
    import numpy as np

    from meshpipeline.engines.snappy.polymesh_surface import read_points
    return np.asarray(read_points(poly), dtype=float)


def _worst_square(log: Path) -> float:
    """How far out of square (degrees) the mesh's worst face is, from checkMesh's log; 0 where it is not said."""
    try:
        m = re.search(r"non-orthogonality Max:\s*([\d.eE+-]+)", log.read_text(errors="replace"))
    except OSError:
        m = None
    return float(m.group(1)) if m else 0.0


def close_faces(ws: Path, sh: Callable[[str, str], str]) -> dict[str, Any]:
    """The faces checkMesh flags in the finished mesh closed onto their neighbours, wider while that leaves fewer; what
    it did, measured (CLOSED). The mesh is left as it was when nothing got better. `sh` runs one program and says why it
    stopped, "" when it did its work: one that did not ends the closing there, told as that (`stopped`)."""
    import numpy as np

    from meshpipeline.contracts.quality_limits import NON_ORTHO_LIMIT
    ws = Path(ws)
    poly = ws / "constant" / "polyMesh"
    sets, was = poly / "sets", ws / KEPT / "_was"
    head = "FoamFile { version 2.0; format ascii; class dictionary; object %s; }\n"

    def flagged() -> int:
        n = 0
        for name in FLAGGED:
            if (sets / name).is_file():
                n += _counted(_body(sets / name)[0], 0)[0]
        return n
    try:
        square = float(json.loads((ws / "mesh_quality.json").read_text())["max_non_ortho"])
    except (OSError, ValueError, KeyError, TypeError):
        square = None
    # (a measurement of the mesh put back is of that mesh, not of what this run hands over)
    (ws / "mesh_quality.json").unlink(missing_ok=True)
    stopped = ""
    if square is None or not any((sets / n).is_file() for n in FLAGGED):
        shutil.rmtree(sets, ignore_errors=True)
        stopped = sh("checkMesh -constant", "checkMesh.close.log")
        square = _worst_square(ws / "checkMesh.close.log")
    before = left = flagged()
    done: dict[str, Any] = {"flagged": before, "left": before, "points_moved": 0, "farthest_mm": 0.0,
                            "non_ortho": [square, square]}
    bar = max(square, float(NON_ORTHO_LIMIT))
    old = _points(poly) if before else None
    wide = 1.0
    while left:
        (ws / "system" / "topoSetDict").write_text(head % "topoSetDict" + "actions ( " + " ".join(
            f"{{ name toClose; type faceSet; action {'add' if k else 'new'}; source faceToFace; set {n}; }}"
            for k, n in enumerate(n for n in FLAGGED if (sets / n).is_file())) + " );\n")
        (ws / "system" / "collapseDict").write_text(_CLOSE % {"f": wide, "bar": bar})
        shutil.rmtree(was, ignore_errors=True)
        was.parent.mkdir(exist_ok=True)
        shutil.copytree(poly, was)
        stopped = sh("topoSet -constant", "topoSet.log") or sh("collapseEdges -constant -overwrite -collapseFaceSet toClose",
                                                               "collapseEdges.log")
        if not stopped:
            shutil.rmtree(sets, ignore_errors=True)
            stopped = sh("checkMesh -constant", "checkMesh.close.log")
        ok = not stopped
        worst = _worst_square(ws / "checkMesh.close.log")
        now = flagged() if ok else left
        if now >= left:
            shutil.rmtree(poly, ignore_errors=True)
            was.rename(poly)
            _of_now(poly)
            if not ok or wide > 1.0:
                break
        else:
            done["non_ortho"] = [square, worst]
        left, wide = min(now, left), 2 * wide
    shutil.rmtree(was, ignore_errors=True)
    for name in ("topoSetDict", "collapseDict"):
        (ws / "system" / name).unlink(missing_ok=True)
    if left < before:
        from scipy.spatial import cKDTree
        new = _points(poly)
        row = np.dtype((np.void, 24))
        gone = old[~np.isin(np.ascontiguousarray(old).view(row).ravel(), np.ascontiguousarray(new).view(row).ravel())]
        if len(gone):
            d = cKDTree(new).query(gone)[0]
            done.update(points_moved=len(gone), farthest_mm=float(f"{1e3 * d.max():.3g}"))
    done["left"] = left
    if stopped:
        done["stopped"] = stopped
    (ws / CLOSED).write_text(json.dumps(done), encoding="utf-8")
    return done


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
