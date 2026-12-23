# Responsibility: Write a mesh held in memory as an OpenFOAM polyMesh - in plain text, its rows made into text on several cores and put together in their own order, or as raw numbers for a file the next step reads and replaces.
# Owns: the five files (points, faces, owner, neighbour, boundary) and nothing else of the case.
# Boundaries: numbers in, files out; it checks and changes nothing. Text carries DIGITS digits, raw files every bit.
# Collaborates with: cad/fork_map.py (the cores and memory this process may use), engines/bodyfit/prism_layers.py (the band), engines/bodyfit/hexcore_block.py (the sewn mesh, moved points), engines/cfd_cell_measures.read (reads both back).
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np

DIGITS = 12
#: rows of a file made into text at once
ROWS = 100_000
#: what a worker's rows and their text hold, MB
WORKER_MB = 200.0


def _head(cls: str, name: str, note: str = "", raw: bool = False) -> str:
    said = f'    note        "{note}";\n' if note else ""
    form = 'binary;\n    arch        "LSB;label=32;scalar=64"' if raw else "ascii"
    return (f"FoamFile\n{{\n    version     2.0;\n    format      {form};\n    class       {cls};\n{said}"
            f'    location    "constant/polyMesh";\n    object      {name};\n}}\n\n')


def _points(p: np.ndarray) -> str:
    row = f"(%.{DIGITS}g %.{DIGITS}g %.{DIGITS}g)\n"
    return row * len(p) % tuple(p.ravel().tolist())


def _faces(verts: np.ndarray, size: np.ndarray) -> str:
    kinds = {int(k): f"{int(k)}(" + " ".join(["%d"] * int(k)) + ")\n" for k in np.unique(size)}
    return "".join([kinds[k] for k in size.tolist()]) % tuple(verts.tolist())


def _labels(a: np.ndarray) -> str:
    return "%d\n" * len(a) % tuple(a.tolist())


def write_points(pm: Path, points: np.ndarray) -> None:
    write(pm, {"points": points})


def write(pm: Path, mesh: dict, *, raw: bool = False) -> None:
    """The files of `mesh` ({points} alone, or {points, verts, size, owner, neighbour, n_cells, patches}) into `pm`."""
    from meshpipeline.cad.fork_map import fork_map
    pm.mkdir(parents=True, exist_ok=True)
    P = np.asarray(mesh["points"], float)
    lists: dict[str, tuple[str, int, str]] = {"points": ("vectorField", len(P), "")}
    start = np.zeros(1, np.int64)
    if "size" in mesh:
        verts, size, own, nei = (np.asarray(mesh[k]) for k in ("verts", "size", "owner", "neighbour"))
        start = np.concatenate([[0], np.cumsum(size, dtype=np.int64)])
        note = f"nPoints:{len(P)}  nCells:{int(mesh['n_cells'])}  nFaces:{len(own)}  nInternalFaces:{len(nei)}"
        lists |= {"faces": ("faceCompactList" if raw else "faceList", len(size), ""),
                  "owner": ("labelList", len(own), note), "neighbour": ("labelList", len(nei), note)}
    for name in lists:
        (pm / f"{name}.gz").unlink(missing_ok=True)
    if "patches" in mesh:
        rows = "".join(f"    {p['name']}\n    {{\n        type            {p['type']};\n        nFaces          "
                       f"{int(p['nFaces'])};\n        startFace       {int(p['startFace'])};\n    }}\n"
                       for p in mesh["patches"])
        (pm / "boundary").write_text(f"{_head('polyBoundaryMesh', 'boundary')}{len(mesh['patches'])}\n(\n{rows})\n")
    if raw:
        numbers = {"points": [P.astype("<f8", copy=False)]}
        if "size" in mesh:
            numbers |= {"faces": [start.astype("<i4"), verts.astype("<i4", copy=False)],
                        "owner": [own.astype("<i4", copy=False)], "neighbour": [nei.astype("<i4", copy=False)]}
        for name, (cls, _n, note) in lists.items():
            with open(pm / name, "wb") as fh:
                fh.write(_head(cls, name, note, raw=True).encode())
                for a in numbers[name]:
                    fh.write(f"{len(a)}\n(".encode())
                    a.tofile(fh)
                    fh.write(b")\n")
        return

    def part(piece: tuple[str, int]) -> Path:
        name, s = piece
        if name == "points":
            text = _points(P[s:s + ROWS])
        elif name == "faces":
            f = size[s:s + ROWS]
            text = _faces(verts[start[s]:start[s + len(f)]], f)
        else:
            text = _labels((own if name == "owner" else nei)[s:s + ROWS])
        at = pm / f".{name}.{s}"
        at.write_text(text)
        return at
    pieces = [(name, s) for name, (_c, n, _n) in lists.items() for s in range(0, n, ROWS)]
    made = dict(zip(pieces, fork_map(part, pieces, what="mesh files", min_items=4, worker_mb=WORKER_MB), strict=True))
    for name, (cls, n, note) in lists.items():
        with open(pm / name, "wb") as fh:
            fh.write(f"{_head(cls, name, note)}{n}\n(\n".encode())
            for s in range(0, n, ROWS):
                with open(made[(name, s)], "rb") as p:
                    shutil.copyfileobj(p, fh, 1 << 20)
                made[(name, s)].unlink()
            fh.write(b")\n")


__all__ = ["DIGITS", "write", "write_points"]
