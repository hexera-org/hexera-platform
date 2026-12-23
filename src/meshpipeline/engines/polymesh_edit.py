# Responsibility: Change a built flow mesh in place: cells taken out of it (the cells kept, their faces and points numbered again, the faces the cut opens put on a patch - what OpenFOAM's subsetMesh does, on the mesh already read), points moved, one area's cells put in place of others.
# Boundaries: numpy only; which cells go and where a point goes are the caller's. A mesh with zones of its own is not cut (None): the caller cuts it with subsetMesh.
# Collaborates with: engines/bodyfit/enclosed_air.py (rooms the flow cannot reach), engines/bodyfit/skew_mend.py (moved points), engines/bodyfit/spot_mesh.py (an area put back), engines/flow_files.py (numbers as text).
"""subsetMesh read the text of a 2.3 M-cell mesh, built it, and wrote it back in 14.6 s, and 35 s on a 9 M-cell one (22 Dec).
The lists here are the same, number for number, in the same order: the inner faces kept, then the patches as they were, with
the opened faces at the end of theirs, each turned to look out of the cell that stays. A kept point's own text is copied, so
no point moves by a digit."""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path

import numpy as np

from meshpipeline.engines.flow_files import BLOCK, _digits, _joined, _width
from meshpipeline.engines.in_order import in_order

_LISTS = {"points", "faces", "owner", "neighbour", "boundary"}
_NL, _SPACE, _OPEN, _CLOSE = 10, 32, 40, 41
#: the classes of the files that go by the mesh's numbers: the zones, and a value for each cell or point
_NUMBERED = re.compile(rb"\bclass\s+(regIOobject|\w*Zone\w*|\w*List|refinementHistory)\s*;")
_NOTE = re.compile(rb'(note\s+)"[^"]*"')
_START = re.compile(r"(\bstartFace\s+)\d+")
_COUNT = re.compile(r"(\bnFaces\s+)\d+")


def _label_text(v: np.ndarray, width: int) -> np.ndarray:
    rows = np.empty((len(v), width + 1), np.uint8)
    _digits(v, 10, rows[:, :width])
    rows[:, width] = _NL
    return _joined(rows)


def _face_text(size: np.ndarray, verts: np.ndarray, width: int) -> np.ndarray:
    """"4(a b c d)" of each face, its corners end to end in `verts`."""
    first = np.cumsum(size) - size
    k = int(size.max())
    wn = _width(k, 10)
    rows = np.zeros((len(size), wn + 1 + k * (width + 1) + 1), np.uint8)
    _digits(size, 10, rows[:, :wn])
    rows[:, wn] = _OPEN
    for c in range(k):
        on = np.flatnonzero(size > c)
        part = np.zeros((len(on), width + 1), np.uint8)
        _digits(verts[first[on] + c], 10, part[:, :width])
        part[:, width] = np.where(size[on] - 1 == c, _CLOSE, _SPACE)
        rows[on, wn + 1 + c * (width + 1):wn + 1 + (c + 1) * (width + 1)] = part
    rows[:, -1] = _NL
    return _joined(rows)


def _write(path: Path, count: int, pieces: Iterator[np.ndarray], note: bytes = b"") -> None:
    """The list file of the same name and header with a new list in it."""
    with open(path, "rb") as fh:
        head = fh.read(1 << 16)
    head = head[:head.index(b"}", head.index(b"FoamFile")) + 1]
    if note:
        head = _NOTE.sub(lambda m: m.group(1) + b'"' + note + b'"', head)
    part = path.with_name(path.name + ".part")
    try:
        with open(part, "wb") as fh:
            fh.write(head + f"\n\n{count}\n(\n".encode())
            for p in pieces:
                fh.write(np.ascontiguousarray(p).data)
            fh.write(b")\n")
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def _lines(path: Path, n: int) -> tuple[bytes, np.ndarray, np.ndarray]:
    """(the file of a list of `n` entries up to its first, the entries' text, where each one's line ends in it)."""
    from meshpipeline.engines.foam_text import span
    got = span(path)
    if got is None:
        raise ValueError(f"the {path.name} are not text")
    _n, a, b = got
    raw = np.fromfile(path, np.uint8, count=b)
    first = a + int(np.argmax(raw[a:] > _SPACE))
    body = raw[first:]
    if len(body) and body[-1] != _NL:                   # (the list closed on its last entry's own line)
        body = np.append(body, np.uint8(_NL))
    ends = np.flatnonzero(body == _NL) + 1
    if len(ends) != n:
        raise ValueError(f"the {path.name} are not a line each")
    return raw[:first].tobytes(), body[:ends[-1]], ends


def put_in_order(pm: Path, first: int, order: np.ndarray) -> None:
    """The boundary faces first .. first + len(order) of the text mesh in `pm` and the cells they are of, in `order`
    (each one's place now, counted from `first`): the entries' own text moved, every other byte as it was. Nothing is
    written unless both files can be."""
    new = []
    for path in (Path(pm) / "faces", Path(pm) / "owner"):
        head, body, ends = _lines(path, _entries(path))
        begins = np.append(0, ends[:-1])
        if first + len(order) > len(ends):
            raise ValueError(f"the {path.name} are fewer than the patch says")
        a, b = begins[first:first + len(order)], ends[first:first + len(order)]
        long = (b - a)[order]
        at = np.repeat(a[order] - (np.cumsum(long) - long), long) + np.arange(int(long.sum()))
        new.append((path, head, body[:int(a[0])], body[at], body[int(b[-1]):]))
    for path, *parts in new:
        part = path.with_name(path.name + ".part")
        try:
            with open(part, "wb") as fh:
                for p in parts:
                    fh.write(memoryview(p))
                fh.write(b")\n")
            os.replace(part, path)
        finally:
            part.unlink(missing_ok=True)


def _entries(path: Path) -> int:
    """How many entries the list in this file says it has."""
    from meshpipeline.engines.foam_text import span
    got = span(path)
    if got is None:
        raise ValueError(f"the {path.name} are not text")
    return got[0]


def _kept_lines(path: Path, used: np.ndarray) -> np.ndarray:
    """The text of the points in `used`, a line each, as it stands in the file."""
    _head, body, ends = _lines(path, len(used))
    return body[np.repeat(used, np.diff(ends, prepend=0))]


def move_points(pm: Path, X: np.ndarray, moved: np.ndarray, digits: int) -> None:
    """The points `moved` (one bool a point) of the text mesh in `pm` set to X, written to `digits` figures; every other
    byte of the file as it was."""
    path = Path(pm) / "points"
    head, body, ends = _lines(path, len(X))
    part = path.with_name("points.part")
    at = 0
    try:
        with open(part, "wb") as fh:
            fh.write(head)
            for i in np.flatnonzero(moved).tolist():
                fh.write(body[at:int(ends[i - 1]) if i else 0].data)
                fh.write(("(" + " ".join(f"{v:.{digits}g}" for v in X[i]) + ")\n").encode())
                at = int(ends[i])
            fh.write(body[at:].data)
            fh.write(b")\n")
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def _lists_something(path: Path) -> bool:
    """Whether a file beside the mesh's five lists is an OpenFOAM one that goes by the mesh's numbers (a zone with cells
    in it, a level for each cell): an empty one, which stitchMesh leaves, says nothing of any cell."""
    with open(path, "rb") as fh:
        text = fh.read(1 << 16)
    if b"FoamFile" not in text or not _NUMBERED.search(text):
        return False
    said = re.sub(rb"//[^\n]*", b"", text[text.index(b"}", text.index(b"FoamFile")) + 1:])
    return not re.fullmatch(rb"\s*0?\s*\(?\s*\)?\s*", said)


def _lists(pm: Path, points: list[np.ndarray], n_pts: int, corners: Callable[[int, int], tuple[np.ndarray, np.ndarray]],
           owner: np.ndarray, neighbour: np.ndarray, n_cells: int) -> None:
    """The four lists of a mesh written over those in `pm`: the points' own text, `corners(a, b)` the (sizes, corners) of
    the faces a .. b, on every core."""
    def blocks(n: int) -> list[tuple[int, int]]:
        return [(a, min(n, a + BLOCK)) for a in range(0, n, BLOCK)]
    n_faces = len(owner)
    # (the text waiting to be written, at most: as much as half the mesh is, and a few blocks whatever its size)
    room = 0.5 * 4 * n_faces * 40 + 40 * 40 * BLOCK
    note = f"nPoints:{n_pts}  nCells:{n_cells}  nFaces:{n_faces}  nInternalFaces:{len(neighbour)}".encode()
    wp, wc = _width(max(n_pts - 1, 0), 10), _width(max(n_cells - 1, 0), 10)
    _write(pm / "points", n_pts, iter(points))

    def labels(v: np.ndarray, ab: tuple[int, int]) -> np.ndarray:
        return _label_text(v[ab[0]:ab[1]], wc)
    _write(pm / "faces", n_faces, in_order(lambda ab: _face_text(*corners(*ab), wp), blocks(n_faces),
                                           piece_bytes=400 * BLOCK, room_bytes=room))
    for name, v in (("owner", owner), ("neighbour", neighbour)):
        _write(pm / name, len(v), in_order(partial(labels, v), blocks(len(v)), piece_bytes=60 * BLOCK, room_bytes=room),
               note)


def rewrite(pm: Path, M: dict) -> None:
    """The mesh `M`, made from the text mesh in `pm` (spot_mesh.put_back: "kept_points" the old points it still has,
    "new_points" the ones after them), written over it: a kept point's own text is copied, a new one is written to its last
    bit. ValueError, and nothing written, when the old points are not text. The boundary is the caller's."""
    pm = Path(pm)
    kept = _kept_lines(pm / "points", M["kept_points"])
    new = "".join(f"({x!r} {y!r} {z!r})\n" for x, y, z in np.asarray(M["new_points"], float).reshape(-1, 3).tolist())
    size, start, verts = M["size"].astype(np.int64), M["start"], M["verts"]

    def corners(a: int, b: int) -> tuple[np.ndarray, np.ndarray]:
        return size[a:b], verts[int(start[a]):int(start[b - 1]) + int(size[b - 1])]
    _lists(pm, [kept, np.frombuffer(new.encode("ascii"), np.uint8)], len(M["points"]), corners, M["owner"], M["neighbour"],
           int(M["n_cells"]))


def cut(pm: Path, m: dict, keep: np.ndarray, patch: str) -> dict | None:
    """The mesh `m` in the folder `pm` (as cfd_cell_measures.read_polymesh read it) made of its cells `keep` (one bool a
    cell) alone, the faces the cut opens on `patch`. {"cells", "faces", "points"}: the old number of each new one. None,
    and nothing changed, for a mesh with zones of its own, or no such patch."""
    from meshpipeline.engines.polymesh_surface import read_boundary_patches
    pm = Path(pm)
    if any(_lists_something(p) for p in pm.iterdir() if p.is_file() and p.name not in _LISTS):
        return None
    patches = read_boundary_patches(pm)
    at = next((i for i, p in enumerate(patches) if p["name"] == patch), None)
    if at is None:
        return None
    own, nei, size, first, verts = m["owner"], m["neighbour"], m["size"], m["start"], m["verts"]
    ni = len(nei)
    keep = np.asarray(keep, bool)
    has_o, has_n = keep[own], keep[nei]
    both = has_o[:ni] & has_n
    opened = np.flatnonzero(has_o[:ni] ^ has_n)
    parts, counts = [np.flatnonzero(both)], []
    for i, p in enumerate(patches):
        a = int(p["start_face"])
        mine = a + np.flatnonzero(has_o[a:a + int(p["n_faces"])])
        parts.append(mine)
        counts.append(len(mine))
        if i == at:
            parts.append(opened)
            counts[-1] += len(opened)
    faces = np.concatenate(parts)
    n_in = len(parts[0])
    cell = np.cumsum(keep, dtype=np.int64) - 1
    turned = np.zeros(len(own), bool)
    turned[opened] = ~has_o[opened]                 # (its owner went: the cell that stays has it from now on)
    new_own = cell[np.where(turned[faces], nei[np.minimum(faces, max(ni - 1, 0))], own[faces])] if ni else cell[own[faces]]
    new_nei = cell[nei[faces[:n_in]]]
    used = np.zeros(len(m["points"]), bool)
    face_on = np.zeros(len(own), bool)
    face_on[faces] = True
    used[verts[np.repeat(face_on, size)]] = True
    point = np.cumsum(used, dtype=np.int64) - 1
    n_pts, n_cells = int(used.sum()), int(keep.sum())
    fsize = size[faces].astype(np.int64)
    lines = _kept_lines(pm / "points", used)

    def corners(a: int, b: int) -> tuple[np.ndarray, np.ndarray]:
        f, sz = faces[a:b], fsize[a:b]
        loc = np.arange(int(sz.sum())) - np.repeat(np.cumsum(sz) - sz, sz)
        # a turned face keeps its first corner and goes round the other way
        back = np.repeat(turned[f], sz) & (loc > 0)
        loc = np.where(back, np.repeat(sz, sz) - loc, loc)
        return sz, point[verts[np.repeat(first[f], sz) + loc]]

    _lists(pm, [lines], n_pts, corners, new_own, new_nei, n_cells)
    text = (pm / "boundary").read_text(encoding="utf-8", errors="surrogateescape")
    start = n_in
    for p, n in zip(patches, counts, strict=True):
        head = re.search(rf'(?m)^\s*"?{re.escape(p["name"])}"?\s*\{{', text)
        if head is None:
            raise ValueError(f"the patch {p['name']} is not in the boundary file")
        j = text.index("}", head.end())
        body = _START.sub(rf"\g<1>{start}", _COUNT.sub(rf"\g<1>{n}", text[head.end():j]))
        text = text[:head.end()] + body + text[j:]
        start += n
    (pm / "boundary").write_text(text, encoding="utf-8", errors="surrogateescape")
    return {"cells": np.flatnonzero(keep), "faces": faces, "points": np.flatnonzero(used)}


__all__ = ["cut", "move_points", "put_in_order", "rewrite"]
