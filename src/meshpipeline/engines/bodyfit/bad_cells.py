# Responsibility: Say where a checked polyMesh is broken or badly shaped: the centres of the faces and cells checkMesh put in its sets (wrong-oriented, negative or zero volume, open, skew, past 70 degrees, ...).
# Owns: the reading of constant/polyMesh/sets and of just enough of the mesh to place them.
# Boundaries: reads files only; it judges nothing (checkMesh did) and changes no mesh. Route A2 (LAD-cfd-18) uses the places to give up the layers there only.
# Collaborates with: engines/bodyfit/runner.py (after checkMesh, before the next pass).
from __future__ import annotations

import gzip
import re
from pathlib import Path

import numpy as np

#: the checkMesh sets that name a place the layers broke or folded (faces or cells; any not written is skipped)
SETS = ("wrongOrientedFaces", "zeroVolumeCells", "nonClosedCells", "concaveCells", "underdeterminedCells",
        "skewFaces", "nonOrthoFaces", "lowWeightFaces", "zeroAreaFaces", "lowVolRatioFaces", "concaveFaces",
        "warpedFaces", "lowQualityTetFaces", "negativeVolumeCells")
#: at most this many places are kept (evenly sampled): enough to mark every bad spot, never a huge list
MAX_PLACES = 20000


def _raw(p: Path) -> bytes:
    if p.exists():
        return p.read_bytes()
    gz = p.with_name(p.name + ".gz")
    if gz.exists():
        return gzip.open(gz, "rb").read()
    raise FileNotFoundError(p)


def _body(raw: bytes) -> tuple[str, str, bytes]:
    m = re.search(rb"FoamFile\s*\{(.*?)\}", raw, re.S)
    head = m.group(1) if m else b""
    fmt = re.search(rb"format\s+(\w+)", head)
    cls = re.search(rb"class\s+(\w+)", head)
    return ((fmt.group(1).decode() if fmt else "ascii"), (cls.group(1).decode() if cls else ""),
            re.sub(rb"//[^\n]*", b"", raw[m.end() if m else 0:]))


def _list(body: bytes) -> np.ndarray:
    """The first ascii label list of a file's body: `N ( a b c ... )`."""
    m = re.search(rb"(\d+)\s*\(", body)
    if not m:
        return np.zeros(0, dtype=np.int64)
    n = int(m.group(1))
    j = body.index(b")", m.end())
    return np.array(body[m.end():j].split()[:n], dtype=np.int64)


def _labels(p: Path) -> tuple[np.ndarray, str]:
    fmt, cls, body = _body(_raw(p))
    if fmt != "ascii":
        raise ValueError(f"{p.name} is {fmt}: only ascii sets are read")
    return _list(body), cls


def _points(pm: Path) -> np.ndarray:
    fmt, _cls, body = _body(_raw(pm / "points"))
    if fmt != "ascii":
        raise ValueError("points are not ascii")
    m = re.search(rb"(\d+)\s*\(", body)
    n = int(m.group(1)) if m else 0
    txt = body[m.end():].replace(b"(", b" ").replace(b")", b" ") if m else b""
    return np.array(txt.split()[:3 * n], dtype=float).reshape(-1, 3)


def _face_centres(pm: Path, faces: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """The centres of the given faces (ascii faceList `3(a b c)` one per line, or a faceCompactList)."""
    if not len(faces):
        return np.zeros((0, 3))
    fmt, cls, body = _body(_raw(pm / "faces"))
    if fmt != "ascii":
        raise ValueError("faces are not ascii")
    if "Compact" in cls:
        m = re.search(rb"(\d+)\s*\(", body)
        if m is None:
            raise ValueError("faces: no list")
        j = body.index(b")", m.end())
        off = np.array(body[m.end():j].split(), dtype=np.int64)
        rest = body[j + 1:]
        m2 = re.search(rb"(\d+)\s*\(", rest)
        if m2 is None:
            raise ValueError("faces: no second list")
        k = rest.index(b")", m2.end())
        flat = np.array(rest[m2.end():k].split(), dtype=np.int64)
        return np.array([pts[flat[off[f]:off[f + 1]]].mean(axis=0) for f in faces])
    m = re.search(rb"(\d+)\s*\(\s*\n", body)
    if m is None:
        raise ValueError("faces: no list")
    lines = body[m.end():].split(b"\n")
    out = []
    for f in faces:
        ln = lines[int(f)].strip()
        ids = np.array(ln[ln.index(b"(") + 1:ln.rindex(b")")].split(), dtype=np.int64)
        out.append(pts[ids].mean(axis=0))
    return np.array(out)


#: the sets of cells and faces no solver can run on; the others are only out of shape
BROKEN = ("wrongOrientedFaces", "zeroVolumeCells", "nonClosedCells", "negativeVolumeCells", "zeroAreaFaces")


def bad_places(workspace, most: int | None = MAX_PLACES) -> tuple[np.ndarray, dict]:
    """(places in metres (k, 3), {set name: count}) of everything checkMesh put in its sets beside the mesh.
    Empty when it wrote none. At most `most` of them, evenly taken (None: every one)."""
    pm = Path(workspace) / "constant" / "polyMesh"
    sets = pm / "sets"
    counts: dict = {}
    faces: list[tuple[str, np.ndarray]] = []
    cells: list[tuple[str, np.ndarray]] = []
    if not sets.is_dir():
        return np.zeros((0, 3)), counts
    for name in SETS:
        p = sets / name
        if not (p.exists() or p.with_name(name + ".gz").exists()):
            continue
        try:
            labels, cls = _labels(p)
        except (OSError, ValueError):
            continue
        counts[name] = int(len(labels))
        (cells if "cell" in cls.lower() else faces).append((name, labels))
    if not counts:
        return np.zeros((0, 3)), counts
    pts = _points(pm)
    f, c = (np.unique(np.concatenate([np.zeros(0, dtype=np.int64), *(v for _k, v in rows)]))
            for rows in (faces, cells))
    if len(c):
        # a cell is placed at the centre of a face it owns
        _fmt, _cls, ob = _body(_raw(pm / "owner"))
        own = _list(ob)
        first: dict[int, int] = {}
        for i in np.where(np.isin(own, c))[0]:
            first.setdefault(int(own[i]), int(i))
        f = np.unique(np.concatenate([f, np.array(list(first.values()), dtype=np.int64)]))
    if most is not None and len(f) > most:
        f = f[np.linspace(0, len(f) - 1, most).astype(np.int64)]
    return _face_centres(pm, f, pts), counts


#: checkMesh's line of the set it wrote for the check before it
_WROTE = re.compile(r"<<Writing\s+\d+\s.*\bset\s+(\S+)")
#: the figure (cfd_cell_measures) that says how bad a face or a cell of a set is, as checkMesh itself measures it
FIGURE = {"skewFaces": "skewness", "nonOrthoFaces": "non_orthogonality", "wrongOrientedFaces": "non_orthogonality",
          "highAspectRatioCells": "aspect_ratio", "zeroVolumeCells": "min_volume", "negativeVolumeCells": "min_volume",
          "underdeterminedCells": "determinant"}
#: the figures that are worse the smaller they are
LOW_IS_BAD = ("min_volume", "determinant")


def failed_checks(log: str) -> list[tuple[str, list[str]]]:
    """[(a check the mesh misses, in checkMesh's own words; the sets it wrote for it)] of a checkMesh log: its "***" lines. A
    set of a line with fewer stars is a remark (faces past 70 degrees), no missed check."""
    rows: list[tuple[str, list[str]]] = []
    here = False
    for line in (log or "").splitlines():
        t = line.strip()
        if t.startswith("***"):
            rows.append((t.lstrip("*").strip(), []))
            here = True
        elif (m := _WROTE.search(t)) is not None:
            if here:
                rows[-1][1].append(m.group(1))
        elif t:
            here = False
    return rows


def missed(workspace, names) -> list[dict]:
    """EVERY CELL AND EVERY FACE IN THESE SETS, none left out: [{"set", "cells" (whether its labels are cells), "at_m"
    (k, 3), "figure" and "value" (k,), how bad each one is}]. The value is left out where the mesh does not fit this
    process's memory or the set has no figure of its own; the place never is."""
    from meshpipeline.engines import cfd_cell_measures as CM
    ws = Path(workspace)
    pm = ws / "constant" / "polyMesh"
    m = CM.read(ws) if CM.fits(ws)[0] else None
    out: list[dict] = []
    for name in dict.fromkeys(names):
        try:
            labels, cls = _labels(pm / "sets" / name)
        except (OSError, ValueError):
            continue
        if not len(labels):
            continue
        labels = np.sort(labels)
        cells = "cell" in cls.lower()
        row: dict = {"set": name, "cells": cells}
        if m is None:
            row["at_m"] = _placed(pm, labels, cells)
        else:
            vol, cc = CM.volumes_and_centres(m)
            row["at_m"] = cc[labels] if cells else _middles(m, labels)
            if (what := FIGURE.get(name)) is not None:
                row.update(figure=what, value=_cells_value(m, labels, what, vol) if cells else _faces_value(m, labels, what, cc))
        out.append(row)
    return out


def _placed(pm: Path, labels: np.ndarray, cells: bool) -> np.ndarray:
    """The places of these faces, or of these cells by a face each owns, read from the files alone."""
    if cells:
        own = _list(_body(_raw(pm / "owner"))[2])
        first: dict[int, int] = {}
        for i in np.where(np.isin(own, labels))[0]:
            first.setdefault(int(own[i]), int(i))
        labels = np.array(sorted(first.values()), dtype=np.int64)
    return _face_centres(pm, labels, _points(pm))


def _some_faces(m: dict, f: np.ndarray) -> dict:
    """These faces of a mesh (in order) with the cells on them, as a mesh of the same cells."""
    from meshpipeline.engines.bodyfit.spot_mesh import _corners
    size = m["size"][f].astype(np.int64)
    inner = f[f < len(m["neighbour"])]
    return {"points": m["points"], "verts": m["verts"][_corners(m["start"][f], size)], "start": np.cumsum(size) - size,
            "size": size, "owner": m["owner"][f], "neighbour": m["neighbour"][inner], "n_cells": m["n_cells"]}


def _middles(m: dict, f: np.ndarray) -> np.ndarray:
    s = _some_faces(m, f)
    who = np.repeat(np.arange(len(f)), s["size"])
    X = s["points"][s["verts"]]
    return np.stack([np.bincount(who, weights=X[:, c], minlength=len(f)) for c in range(3)], axis=1) / s["size"][:, None]


def _faces_value(m: dict, f: np.ndarray, what: str, cc: np.ndarray) -> np.ndarray:
    from meshpipeline.engines import cfd_cell_measures as CM
    s = _some_faces(m, f)
    if what == "skewness":
        return CM.face_skewness(s, cc)
    _Cf, Sf = CM._faces(s)
    n = len(s["neighbour"])                                       # (a face on a patch has no angle between two cells)
    d = cc[s["neighbour"]] - cc[s["owner"][:n]]
    with np.errstate(divide="ignore", invalid="ignore"):
        cos = (Sf[:n] * d).sum(axis=1) / (np.linalg.norm(Sf[:n], axis=1) * np.linalg.norm(d, axis=1))
    return np.concatenate([np.degrees(np.arccos(np.clip(np.nan_to_num(cos, nan=1.0), -1.0, 1.0))), np.full(len(f) - n, np.nan)])


def _cells_value(m: dict, cells: np.ndarray, what: str, vol: np.ndarray) -> np.ndarray:
    from meshpipeline.engines import cfd_cell_measures as CM
    if what == "min_volume":
        return vol[cells]
    got = CM.measure_read(m)
    return got[what][cells] if got is not None else np.full(len(cells), np.nan)


__all__ = ["BROKEN", "FIGURE", "LOW_IS_BAD", "MAX_PLACES", "SETS", "bad_places", "failed_checks", "missed"]
