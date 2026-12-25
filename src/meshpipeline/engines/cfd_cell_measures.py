# Responsibility: Measure every cell of an OpenFOAM polyMesh the way checkMesh does - non-orthogonality, skewness, aspect ratio, determinant, volume, orthogonal quality - so a user's limit that allows a share of cells past it ("non-ortho under 65 for 99% of cells") is measured as a share, not only as the worst cell; in blocks of faces, with a working set held to a share of the machine's memory (RUN-17).
# Boundaries: pure numpy over the polyMesh files (points, faces, owner, neighbour; ascii or binary); it writes nothing and runs no OpenFOAM. A mesh it cannot read (missing, past the size it measures, past the memory it may use) gives None, and the caller says the share was not measured.
# Collaborates with: engines/cfd_requirements.py (the user's limits, asked against delivered), engines/cfd_picked.py (read, _faces on the walls), engines/snappy/polymesh_surface.py (the same ascii format).
"""HOW EACH FIGURE IS MEASURED (OpenFOAM's primitiveMeshTools definitions):

* face centres and areas by triangles fanned from the face's mean point; cell volumes and centres by pyramids from
  the mean of the cell's face centres.
* non-orthogonality (degrees): on each internal face, the angle between the face normal and the line joining the two
  cell centres; a cell's figure is the worst of its faces (checkMesh reports the worst face).
* skewness: the distance from the face centre to where the line between the cell centres crosses the face, over the
  face's own size in that direction (checkMesh's measure); boundary faces too. A cell's figure is its worst face.
* aspect ratio: the larger of the ratio of the cell's projected areas and (1/6) x its face area over volume^(2/3)
  (1 for a cube).
* determinant: det(sum over the faces of S S / |S|) over 8 x (sum |S| / 6)^3 (1 for a cube; near 0 for a flat cell).
* orthogonal quality (Fluent's): the smallest cosine, over a cell's faces, between the face normal and the lines
  from the cell centre to the face centre and to the next cell centre (1 is perfect).
* volume: the cell volume, m^3.

RUN-17, MEMORY HELD TO A SHARE OF THE MACHINE. The first version built every face-vertex temporary of the whole mesh at
once (P[V] three times, cross products, sums): 14.6 GB at its peak on a 4.36 M-cell cfMesh mesh in the lab, and the
16 GB worker of the aircraft run (4.88 M snappy cells, 13 M faces) was killed by it in the finalize step, the job left
hanging. Now the mesh is read in blocks of the file (labels as int32, no Python object per number), the face
geometry and every figure are computed FACE_BLOCK faces at a time in three passes (cell centres estimated, cell
volumes and centres, the figures), and only the per-cell sums and results live across blocks. Before reading, the
working set is estimated from the counts in the owner file's note; a mesh whose estimate passes MEMORY_SHARE of the
process's memory is not measured (the row says the worst figures are the measure), never measured into an OOM kill.
"""
from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, TypeVar

import numpy as np

from meshpipeline.engines.cell_size import of_cells

logger = logging.getLogger(__name__)
T = TypeVar("T")

RULE_MEMORY = "RUN-17"
#: the share of this process's memory the measure may hold (the 16 GB worker: 4 GB)
MEMORY_SHARE = 0.25
#: faces per block: the block's own temporaries are about 1.5 kB a face (~100 MB; measured, 1 M-cell grid)
FACE_BLOCK = 1 << 16
#: face vertices per face assumed when a mesh's own count is not yet known (hex faces 4; cfMesh polyhedra 5-6)
FACE_VERTS_EST = 6
#: float64 arrays per cell held at once (centres, volumes, the figures, the aspect and determinant sums)
PER_CELL_FLOATS = 24
BLOCK_BYTES = 1500 * FACE_BLOCK
#: a mesh's cells read from its faces when its owner file has no note: hex meshes have 3 faces a cell, polyhedra more
FACES_PER_CELL_LOW = 2.5
_ASCII = re.compile(rb"format\s+ascii\s*;")
_LIST = re.compile(rb"\n\s*(\d+)\s*\n?\s*\(")
_TR = bytes.maketrans(b"()", b"  ")
_NOTE = re.compile(rb"nPoints:\s*(\d+)\s+nCells:\s*(\d+)\s+nFaces:\s*(\d+)\s+nInternalFaces:\s*(\d+)")


# #
# RUN-17: the working set, before anything is read
# #

def _limit_bytes() -> int:
    """The memory this process may use: its cgroup's limit (v2 memory.max, v1 limit_in_bytes), else the machine's
    total (/proc/meminfo), else 16 GiB."""
    for p in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            v = Path(p).read_text().strip()
            if v and v != "max" and 0 < int(v) < (1 << 62):
                return int(v)
        except (OSError, ValueError):
            continue
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 16 << 30


def _pm(case, region: str | None) -> Path:
    return Path(case) / "constant" / (f"{region}/polyMesh" if region else "polyMesh")


def counts(case, region: str | None = None) -> dict | None:
    """{"points", "cells", "faces", "internal"} from the owner file's note (OpenFOAM writes it), or None."""
    return counts_of(_pm(case, region))


def counts_of(pm: Path) -> dict | None:
    """counts() of a polyMesh folder itself."""
    try:
        with open(pm / "owner", "rb") as fh:
            head = fh.read(4096)
    except OSError:
        return None
    m = _NOTE.search(head)
    if m is not None:
        return dict(zip(("points", "cells", "faces", "internal"), (int(x) for x in m.groups()), strict=True))
    # no note (cfMesh writes none): the lists' own counts, the cells taken as faces / FACES_PER_CELL_LOW (more cells
    # than any real mesh has for its faces, so the estimate errs high)
    try:
        nf = _list_count(pm / "owner")
        npts = _list_count(pm / "points")
    except OSError:
        return None
    if not nf or not npts:
        return None
    return {"points": npts, "cells": int(nf / FACES_PER_CELL_LOW), "faces": nf, "internal": None, "estimated": True}


def _list_count(path: Path) -> int | None:
    with open(path, "rb") as fh:
        head = fh.read(1 << 16)
    end = head.find(b"}", head.find(b"FoamFile")) + 1 if b"FoamFile" in head[:4096] else 0
    m = _LIST.search(head, end)
    return int(m.group(1)) if m else None


def working_set(*, points: int, cells: int, faces: int, face_verts: int | None = None) -> int:
    """RUN-17: the bytes measure() holds at its peak for a mesh of these counts - the mesh as read (points float64,
    labels int32), the larger of the read's token list and the per-cell sums and figures, and one block of faces."""
    fv = int(face_verts) if face_verts else FACE_VERTS_EST * int(faces)
    mesh = 24 * int(points) + 4 * fv + 16 * int(faces)          # points, verts, first+size, owner+neighbour
    read = 5 * (fv + int(faces))                                  # the faces' tokens (int32) and their mask
    per_cell = PER_CELL_FLOATS * 8 * int(cells)
    return int(mesh + max(read, per_cell) + BLOCK_BYTES)


def fits(case, region: str | None = None) -> tuple[bool, str]:
    """RUN-17: (whether measure() may run in this process, why not in words). A mesh whose working set would pass
    MEMORY_SHARE of the process's memory is not measured - said - never a worker killed for it."""
    c = counts(case, region)
    if c is None:
        return True, ""
    need, have = working_set(points=c["points"], cells=c["cells"], faces=c["faces"]), _limit_bytes()
    if need > MEMORY_SHARE * have:
        return False, (f"not measured cell by cell: a mesh of {c['cells']:,} cells needs about {need / 2**30:.1f} GB "
                       f"to measure, more than {MEMORY_SHARE:.0%} of the {have / 2**30:.0f} GB here ({RULE_MEMORY})")
    return True, ""


# #
# reading
# #

def _labels(a: np.ndarray) -> np.ndarray:
    return a.astype(np.int32) if len(a) and int(a.max()) < (1 << 31) - 1 else a


def _is_binary(path: Path) -> bool:
    with open(path, "rb") as fh:
        head = fh.read(4096)
    return b"FoamFile" in head and not _ASCII.search(head) and bool(re.search(rb"format\s+binary\s*;", head))


def _blist(raw: bytes, at: int, dtype, width: int = 1):
    """(the binary list starting after `at`, where it ends): its count, '(' and count x width items of dtype."""
    m = _LIST.search(raw, at)
    if m is None:
        raise ValueError("no list")
    n, s = int(m.group(1)), m.end()
    nbytes = n * width * np.dtype(dtype).itemsize
    a = np.frombuffer(raw[s:s + nbytes], dtype=dtype)
    a = a.astype(np.float64) if dtype == "<f8" else _labels(a.astype(np.int64))
    return (a.reshape(-1, width) if width > 1 else a), s + nbytes


def owners(pm: str | Path) -> np.ndarray | None:
    """The cell each face of a polyMesh folder belongs to, ascii or binary; None when it cannot be read."""
    try:
        return _list_of(Path(pm), "owner")["owner"]
    except (OSError, ValueError):
        return None


def _trim(nei: np.ndarray) -> np.ndarray:
    """The internal faces' neighbours: some writers (cfMesh) list every face with -1 for the boundary ones - the
    first version's bincount then failed and the measure was silently skipped on every cfMesh mesh. ValueError when the
    -1s are not the list's end: a file nothing may be measured from."""
    if not len(nei) or int(nei.min()) >= 0:
        return nei
    n = int(np.argmax(nei < 0))
    if (nei[n:] >= 0).any():
        raise ValueError("the boundary faces are not the end of the neighbour list")
    return nei[:n]


def _list_of(pm: Path, name: str) -> dict:
    """One of a polyMesh's lists - "points", "faces" (its "verts", "start" and "size"), "owner" or "neighbour" - as
    read() names it, from its own file, ascii or binary (label size from the header's arch, faces as a compact list).
    ValueError when the file does not hold it."""
    path = pm / name
    if _is_binary(path):
        raw = path.read_bytes()
        head, at = raw[:4096], raw.find(b"}", raw.find(b"FoamFile")) + 1
        lab = "<i8" if re.search(rb"label\s*=\s*64", head) else "<i4"
        if name == "points":
            return {name: _blist(raw, at, "<f8", 3)[0]}
        if name != "faces":
            got = _blist(raw, at, lab)[0]
            return {name: _trim(got) if name == "neighbour" else got}
        if b"faceCompactList" not in head:
            raise ValueError("binary faces that are not a compact list")
        offs, end = _blist(raw, at, lab)
        return {"verts": _blist(raw, end, lab)[0], "start": offs[:-1].astype(np.int64),
                "size": np.diff(offs).astype(np.int32)}
    from meshpipeline.engines import foam_text as FT
    if name == "faces":
        faces = FT.faces(path)
        if faces is None:
            raise ValueError("no faces")
        return dict(zip(("verts", "start", "size"), faces, strict=True))
    v = FT.numbers(path, np.float64 if name == "points" else np.int32)
    if v is None or (name == "points" and len(v) % 3):
        raise ValueError(f"no {name}")
    return {name: v.reshape(-1, 3) if name == "points" else _trim(v) if name == "neighbour" else v}


def read(case, region: str | None = None) -> dict | None:
    """{"points", "verts" (every face's vertices end to end), "start" (each face's first), "size", "owner",
    "neighbour", "n_cells"} of the case's constant/polyMesh (a region's: constant/<region>/polyMesh), ascii or
    binary, or None when it cannot be read."""
    return read_polymesh(_pm(case, region))


def _read(pm: Path) -> dict | None:
    try:
        m: dict = {k: v for name in ("points", "owner", "neighbour", "faces") for k, v in _list_of(pm, name).items()}
    except (OSError, ValueError):
        return None
    own, nei = m["owner"], m["neighbour"]
    if not len(own) or len(m["size"]) != len(own):
        return None
    m["n_cells"] = int(max(int(own.max()), int(nei.max()) if len(nei) else -1)) + 1
    return m


# #
# ONE READ OF A MESH (22 Dec). Checking, measuring and delivering one flow mesh read its polyMesh about ten times over
# and worked out the same faces and cells as often. While read_once() is open, every reader in this process gets the one
# read of it, and what was worked out from it (kept), for as long as its files are the ones read
# #

_FILES = ("points", "faces", "owner", "neighbour", "boundary")
#: what read() gives
_READ = ("points", "verts", "start", "size", "owner", "neighbour", "n_cells")
_WORKED_OUT = "_kept"


class _Once:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.opened = 0
        self.stamps: tuple | None = None
        self.mesh: dict | None = None


_ONCE = _Once()


@contextmanager
def read_once() -> Iterator[None]:
    """Until it is closed, a polyMesh is read once in this process, whoever asks: the last one read is held, with what
    was worked out from it, within MEMORY_SHARE of the process's memory. Its arrays cannot be written to."""
    with _ONCE.lock:
        _ONCE.opened += 1
    try:
        yield
    finally:
        with _ONCE.lock:
            _ONCE.opened -= 1
            if not _ONCE.opened:
                _ONCE.stamps = _ONCE.mesh = None


def holding() -> bool:
    """Whether a read is held for the next reader (read_once is open)."""
    return bool(_ONCE.opened)


def hold(pm, m: dict) -> None:
    """The mesh `m`, the one now in the polyMesh folder `pm`, given to the next reader while read_once() is open: a mesh
    just written is not read back."""
    with _ONCE.lock:
        _ONCE.stamps = _ONCE.mesh = None
        if not _ONCE.opened or _bytes_of({k: m[k] for k in _READ}) >= MEMORY_SHARE * _limit_bytes():
            return
        held = _sealed({k: m[k] for k in _READ})
        held[_WORKED_OUT] = m.get(_WORKED_OUT, {})
        _ONCE.stamps, _ONCE.mesh = _stamps(Path(pm)), held


def let_go() -> None:
    """What read_once() holds given back: before a mesher or an OpenFOAM tool, which needs the memory and changes the
    mesh."""
    with _ONCE.lock:
        _ONCE.stamps = _ONCE.mesh = None


def _stamps(pm: Path) -> tuple:
    out: list = [str(pm.resolve())]
    for name in _FILES:
        try:
            st = (pm / name).stat()
            out.append((st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino))
        except OSError:
            out.append(None)
    return tuple(out)


def _bytes_of(v: Any) -> int:
    if isinstance(v, np.ndarray):
        return int(v.nbytes)
    if isinstance(v, dict):
        return sum(_bytes_of(x) for x in v.values())
    return sum(_bytes_of(x) for x in v) if isinstance(v, tuple | list) else 0


def _sealed(v: Any) -> Any:
    """`v` with its arrays made read-only: what is held for every reader is changed by none."""
    if isinstance(v, np.ndarray):
        v.flags.writeable = False
    elif isinstance(v, dict | tuple | list):
        for x in v.values() if isinstance(v, dict) else v:
            _sealed(x)
    return v


def read_polymesh(pm) -> dict | None:
    """read() of a polyMesh folder itself."""
    pm = Path(pm)
    if not _ONCE.opened:
        return _read(pm)
    with _ONCE.lock:
        now = _stamps(pm)
        if _ONCE.mesh is not None and _ONCE.stamps == now:
            return _ONCE.mesh
        _ONCE.stamps = _ONCE.mesh = None                     # (let go before the next is read)
        m = _read(pm)
        if m is not None and _ONCE.opened and _bytes_of(m) < MEMORY_SHARE * _limit_bytes():
            m = _sealed(m)
            m[_WORKED_OUT] = {}
            _ONCE.stamps, _ONCE.mesh = now, m
        return m


def lists_of(pm, *names: str) -> dict | None:
    """Only these lists of a polyMesh folder ("points", "faces", "owner", "neighbour"), as read() names what is in them:
    from the one read of the whole mesh while read_once() is open, else from their own files and no other. None when one
    cannot be read."""
    pm = Path(pm)
    if _ONCE.opened and (m := read_polymesh(pm)) is not None:
        return m
    try:
        return {k: v for name in names for k, v in _list_of(pm, name).items()}
    except (OSError, ValueError):
        return None


def _held(m: dict) -> dict | None:
    """What was worked out so far from the mesh read_once() holds. None for any other: a copy of it with other points
    ({**m, "points": X}, a mend's) carries the same entry and is another mesh."""
    return m.get(_WORKED_OUT) if m is _ONCE.mesh else None


def kept(m: dict, name: str, make: Callable[[], T]) -> T:
    """make(), worked out once for the mesh read_once() holds while there is room for it; for any other mesh, anew."""
    held = _held(m)
    if held is None:
        return make()
    if name not in held:
        v = make()
        if _bytes_of(m) + _bytes_of(v) >= MEMORY_SHARE * _limit_bytes():
            return v
        held[name] = _sealed(v)
    return held[name]


def cell_faces(m: dict) -> tuple[np.ndarray, np.ndarray]:
    """(where each cell's faces start, the faces cell by cell): those it owns by their number, then those it is the
    neighbour of - OpenFOAM's own order."""
    return kept(m, "cell_faces", lambda: _cell_faces(m))


def _cell_faces(m: dict) -> tuple[np.ndarray, np.ndarray]:
    from scipy.sparse import csr_matrix
    nf, cells = len(m["owner"]), np.concatenate([m["owner"], m["neighbour"]])
    n = len(cells)
    # one entry to a row, its cell the column: turned to columns, every cell lists its rows in their order
    by = csr_matrix((np.ones(n, np.int8), cells, np.arange(n + 1)), shape=(n, m["n_cells"])).tocsc()
    at = by.indices.astype(np.int32, copy=False)
    return by.indptr.astype(np.int64), np.where(at < nf, at, at - nf)


# #
# face geometry, a block of faces at a time
# #

def _face_block(P, V, first, size, f0: int, f1: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(face centres, face area vectors, the block's vertex points, each vertex's face in the block) of faces
    f0..f1 by triangles fanned from the mean point (OpenFOAM's makeFaceCentresAndAreas)."""
    s = size[f0:f1].astype(np.int64)
    v0 = int(first[f0])
    v1 = int(first[f1 - 1]) + int(size[f1 - 1])
    fb = (first[f0:f1] - v0).astype(np.int64)
    pts = P[V[v0:v1]]
    fid = np.repeat(np.arange(f1 - f0), s)
    est = np.add.reduceat(pts, fb, axis=0) / s[:, None]
    nxt = np.arange(len(pts)) + 1
    nxt[fb + s - 1] = fb
    b = pts[nxt]
    c = est[fid]
    n = np.cross(b - pts, c - pts)
    mag = np.linalg.norm(n, axis=1)
    sum_n = np.add.reduceat(n, fb, axis=0)
    sum_a = np.add.reduceat(mag, fb)
    sum_ac = np.add.reduceat(mag[:, None] * (pts + b + c), fb, axis=0)
    with np.errstate(divide="ignore", invalid="ignore"):
        ctr = np.where(sum_a[:, None] > 0, sum_ac / (3.0 * sum_a[:, None]), est)
    return ctr, 0.5 * sum_n, pts, fid


def _blocks(nf: int):
    for f0 in range(0, nf, FACE_BLOCK):
        yield f0, min(nf, f0 + FACE_BLOCK)


def _each_block(fn, m: dict, doing: str = ""):
    """fn(f0, f1) of every block of `m`'s faces, in order, on this process's cores (engines/in_order) - as many blocks at
    once as the measure's share of the memory (MEMORY_SHARE) holds beside the mesh and its figures. `doing`: what a program of its
    own says of it, with how far it is (engines/child_says)."""
    from meshpipeline.engines.child_says import say
    from meshpipeline.engines.in_order import in_order
    nf = len(m["size"])
    # (a wall measured by its faces alone holds no cells: engines/cfd_picked)
    held = working_set(points=len(m["points"]), cells=m.get("n_cells", 0), faces=nf, face_verts=len(m["verts"])) - BLOCK_BYTES
    made = in_order(lambda b: fn(*b), _blocks(nf), piece_bytes=BLOCK_BYTES, room_bytes=MEMORY_SHARE * _limit_bytes() - held)
    for done, got in enumerate(made, 1):
        if doing:
            say("measuring", doing, n=min(nf, done * FACE_BLOCK), of=nf, unit="faces")
        yield got


def _faces(m: dict) -> tuple[np.ndarray, np.ndarray]:
    """(face centres, face area vectors) of every face of `m`, a block at a time."""
    P, V, first, size = m["points"], m["verts"], m["start"], m["size"]
    nf = len(size)
    ctr, area = np.empty((nf, 3)), np.empty((nf, 3))

    def of(f0: int, f1: int) -> None:
        ctr[f0:f1], area[f0:f1], _p, _f = _face_block(P, V, first, size, f0, f1)
    for _ in _each_block(of, m):
        pass
    return ctr, area


# #
# measuring
# #

def measure(case) -> dict | None:
    """Every cell's figures ({name: array over cells}, plus "n_cells"), or None when the mesh cannot be read or is
    past the memory this process may give it (RUN-17: the worst figures are then the measure). A
    multi-region case with no single polyMesh is measured region by region (constant/<region>/polyMesh) and the
    cells put together."""
    if not (Path(case) / "constant" / "polyMesh" / "owner").exists():
        regions = sorted(p.parent.parent.name for p in (Path(case) / "constant").glob("*/polyMesh/owner"))
        parts = [f for f in (_one(case, r) for r in regions) if f]
        if not parts or len(parts) < len(regions):
            return None
        return {"n_cells": sum(f["n_cells"] for f in parts),
                **{k: np.concatenate([f[k] for f in parts]) for k in parts[0] if k != "n_cells"}}
    return _one(case, None)


def _one(case, region: str | None) -> dict | None:
    ok, why = fits(case, region)
    if not ok:
        logger.warning("cell measures: %s", why)
        return None
    try:
        m = read(case, region)
    except Exception:  # noqa: BLE001 - a mesh that cannot be read is unmeasured, never a failed run
        logger.warning("cell measures: the polyMesh could not be read", exc_info=True)
        return None
    return measure_read(m)


class _Side:
    """The cells one side of a block's faces adds to. A block's sums are made on the core that has the block; only
    putting them into the whole mesh's arrays waits its turn, so the figures are those of one block after another."""

    def __init__(self, idx: np.ndarray) -> None:
        self.order = np.argsort(idx, kind="stable")
        s = idx[self.order]
        new = np.ones(len(s), bool)
        new[1:] = s[1:] != s[:-1]
        self.first = np.flatnonzero(new)
        self.cells = s[self.first]
        self.place = np.empty(len(s), np.intp)
        self.place[self.order] = np.cumsum(new) - 1

    def sums(self, v: np.ndarray) -> np.ndarray:
        """Each cell's sum of its faces' `v` (n,) or (n, k)."""
        if v.ndim == 1:
            return np.bincount(self.place, v, len(self.cells))
        return np.stack([np.bincount(self.place, v[:, k], len(self.cells)) for k in range(v.shape[1])], axis=1)

    def worst(self, v: np.ndarray, of: np.ufunc) -> np.ndarray:
        """Each cell's largest (np.maximum) or smallest (np.minimum) of its faces' `v`."""
        return of.reduceat(v[self.order], self.first) if len(self.first) else v[:0]


def _geometry(m: dict) -> tuple[np.ndarray, np.ndarray] | None:
    """_faces of a mesh read_once() holds, held with it where there is room for them; None for any other mesh."""
    held = _held(m)
    if held is None or ("faces" not in held
                        and _bytes_of(m) + 6 * 8 * len(m["size"]) >= MEMORY_SHARE * _limit_bytes()):
        return None
    return kept(m, "faces", lambda: _faces(m))


def volumes_and_centres(m: dict) -> tuple[np.ndarray, np.ndarray]:
    """(every cell's volume, every cell's centre) of a mesh as read() reads it, a block of faces at a time - passes 1
    and 2 of measure(), shared with the measures that need only the volumes (engines/size_smoothness)."""
    return kept(m, "volumes_and_centres", lambda: _volumes_and_centres(m))


def _volumes_and_centres(m: dict) -> tuple[np.ndarray, np.ndarray]:
    nc, own, nei = m["n_cells"], m["owner"], m["neighbour"]
    P, V, first, size = m["points"], m["verts"], m["start"], m["size"]
    ni = len(nei)
    known = _geometry(m)

    def faces_of(f0: int, f1: int) -> tuple[np.ndarray, np.ndarray]:
        return (known[0][f0:f1], known[1][f0:f1]) if known is not None else _face_block(P, V, first, size, f0, f1)[:2]

    # pass 1 - cells' estimated centres (the mean of their face centres)
    nfc = (np.bincount(own, minlength=nc) + np.bincount(nei, minlength=nc)).astype(np.float64)
    cEst = np.zeros((nc, 3))

    def centres(f0: int, f1: int) -> list[tuple[np.ndarray, np.ndarray]]:
        Cf, i1 = faces_of(f0, f1)[0], min(f1, ni)
        o = _Side(own[f0:f1])
        out = [(o.cells, o.sums(Cf))]
        if i1 > f0:
            n_ = _Side(nei[f0:i1])
            out.append((n_.cells, n_.sums(Cf[:i1 - f0])))
        return out
    for sides in _each_block(centres, m, "Finding the middle of every cell"):
        for cells, s in sides:
            cEst[cells] += s
    cEst /= np.maximum(nfc, 1.0)[:, None]
    del nfc

    # pass 2 - volumes and centres by pyramids (makeCellCentresAndVols)
    vol = np.zeros(nc)
    cc = np.zeros((nc, 3))

    def pyramids(f0: int, f1: int) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        Cf, Sf = faces_of(f0, f1)
        o, i1 = own[f0:f1], min(f1, ni)
        side = _Side(o)
        pv_o = np.einsum("ij,ij->i", Sf, Cf - cEst[o]) / 3.0
        out = [(side.cells, side.sums(pv_o), side.sums(pv_o[:, None] * (0.75 * Cf + 0.25 * cEst[o])))]
        if i1 > f0:
            n_ = nei[f0:i1]
            side = _Side(n_)
            pv_n = np.einsum("ij,ij->i", Sf[:i1 - f0], cEst[n_] - Cf[:i1 - f0]) / 3.0
            out.append((side.cells, side.sums(pv_n),
                        side.sums(pv_n[:, None] * (0.75 * Cf[:i1 - f0] + 0.25 * cEst[n_]))))
        return out
    for sides in _each_block(pyramids, m, "Measuring the volume of every cell"):
        for cells, pv, pvc in sides:
            vol[cells] += pv
            cc[cells] += pvc
    with np.errstate(divide="ignore", invalid="ignore"):
        cc = np.where(np.abs(vol)[:, None] > 0, cc / vol[:, None], cEst)
    return vol, cc


#: LAD-cfd-tmp11 (placeholder id): THE CELL KINDS BY VOLUME beside their counts. A hex core's wall band is many small
#: cells and its cubes few large ones: by count alone the cubes read 16% of a mesh where they fill most of the air (lab,
#: 4 Dec). A cell's kind by its faces (checkMesh's shapes): 6 quadrilaterals a hexahedron, 2 triangles + 3
#: quadrilaterals a prism, 4 triangles + 1 quadrilateral a pyramid, 4 triangles a tetrahedron, anything else a polyhedron


def kind_of_cells(m: dict) -> np.ndarray:
    """Each cell's kind (an index into cell_census.KINDS) of a mesh as read() reads it, by its faces' count and sizes."""
    return kept(m, "kinds", lambda: _kind_of_cells(m))


def _kind_of_cells(m: dict) -> np.ndarray:
    nc, own, nei, size = m["n_cells"], m["owner"], m["neighbour"], m["size"].astype(np.int64)
    ni = len(nei)
    nfc = np.bincount(own, minlength=nc) + np.bincount(nei, minlength=nc)
    tri = np.bincount(own, weights=(size == 3), minlength=nc) + np.bincount(nei, weights=(size[:ni] == 3), minlength=nc)
    quad = (np.bincount(own, weights=(size == 4), minlength=nc)
            + np.bincount(nei, weights=(size[:ni] == 4), minlength=nc))
    kind = np.full(nc, 4, np.int64)                           # polyhedra
    kind[(nfc == 6) & (quad == 6)] = 0                        # hexahedra
    kind[(nfc == 5) & (tri == 2) & (quad == 3)] = 1           # prisms
    kind[(nfc == 4) & (tri == 4)] = 2                         # tetrahedra
    kind[(nfc == 5) & (tri == 4) & (quad == 1)] = 3           # pyramids
    return kind


def kind_volume_shares(case) -> dict:
    """LAD-cfd-tmp11: {kind: % of the mesh's volume} (cell_census.KINDS) of the case's polyMesh, {} when it cannot be
    read or is past the memory this process may give it."""
    from meshpipeline.engines.cell_census import KINDS
    ok, _why = fits(case)
    if not ok:
        return {}
    try:
        m = read(case)
        if m is None:
            return {}
        vol, _cc = volumes_and_centres(m)
        kind = kind_of_cells(m)
    except (MemoryError, ValueError, IndexError, OSError):
        logger.warning("cell kinds by volume: not measured", exc_info=True)
        return {}
    v = np.abs(vol)
    tot = float(v.sum())
    if tot <= 0:
        return {}
    by = np.bincount(kind, weights=v, minlength=len(KINDS))
    return {k: round(100.0 * float(by[i]) / tot, 1) for i, k in enumerate(KINDS) if by[i] > 0}


def _skewness(Cf, Sf, magS, Cpf, d, pts, fid, fb) -> np.ndarray:
    """checkMesh's skewness of a block of faces (faceSkewness, boundaryFaceSkewness): `Cpf` from the owner's centre to the
    face's, `d` between the two cells' centres of the block's inner faces (they come first), `fb` where each face's
    points start in `pts`."""
    k_in = len(d)
    dd = np.empty_like(Cf)
    dd[:k_in] = d
    nb = Sf[k_in:] / np.maximum(magS[k_in:], 1e-300)[:, None]
    dd[k_in:] = nb * np.einsum("ij,ij->i", nb, Cpf[k_in:])[:, None]
    with np.errstate(divide="ignore", invalid="ignore"):
        sv = Cpf - (np.einsum("ij,ij->i", Sf, Cpf) / (np.einsum("ij,ij->i", Sf, dd) + 1e-300))[:, None] * dd
    msv = np.linalg.norm(sv, axis=1)
    svHat = sv / (msv + 1e-300)[:, None]
    reach = np.abs(np.einsum("ij,ij->i", svHat[fid], pts - Cf[fid]))
    # (the least reach counted: a share of the centres' distance, OpenFOAM's 0.2 inside and 0.4 on a boundary face)
    least = np.where(np.arange(len(dd)) < k_in, 0.2, 0.4)
    return msv / (np.maximum(least * np.linalg.norm(dd, axis=1), np.maximum.reduceat(reach, fb)) + 1e-300)


def face_skewness(m: dict, cc: np.ndarray) -> np.ndarray:
    """checkMesh's skewness of every face of `m`, whose cells' centres are `cc`."""
    own, nei, first = m["owner"], m["neighbour"], m["start"]
    out = np.empty(len(own))

    def of(f0: int, f1: int) -> None:
        Cf, Sf, pts, fid = _face_block(m["points"], m["verts"], first, m["size"], f0, f1)
        o, n = own[f0:f1], nei[f0:f1]
        out[f0:f1] = _skewness(Cf, Sf, np.linalg.norm(Sf, axis=1), Cf - cc[o], cc[n] - cc[o[:len(n)]], pts, fid,
                               (first[f0:f1] - int(first[f0])).astype(np.int64))
    for _ in _each_block(of, m):
        pass
    return out


def _measure(m: dict, volumes: tuple[np.ndarray, np.ndarray] | None = None, *, only: tuple[str, ...] = ()) -> dict:
    """measure()'s figures of a mesh as read() reads it. `volumes`: its volumes_and_centres where they are known; `only`:
    the figures wanted, of the two read from one face at a time (non_orthogonality, skewness)."""
    nc, own, nei = m["n_cells"], m["owner"], m["neighbour"]
    P, V, first, size = m["points"], m["verts"], m["start"], m["size"]
    ni = len(nei)
    known = _geometry(m)
    vol, cc = volumes if volumes is not None else volumes_and_centres(m)

    if set(only) - {"non_orthogonality", "skewness"}:
        raise ValueError(f"not figures of a face: {only}")
    # pass 3 - the figures, face by face, kept as each cell's worst
    non_ortho = np.full(nc, -np.inf)
    skew = np.full(nc, -np.inf)
    oq = np.full(nc, np.inf)
    smc = np.zeros((nc, 3))
    T6 = np.zeros((nc, 6))
    sumA = np.zeros(nc)
    pairs = ((0, 0), (0, 1), (0, 2), (1, 1), (1, 2), (2, 2))

    def figures(f0: int, f1: int) -> tuple:
        if known is not None:
            Cf, Sf = known[0][f0:f1], known[1][f0:f1]
            pts = P[V[int(first[f0]): int(first[f1 - 1]) + int(size[f1 - 1])]]
            fid = np.repeat(np.arange(f1 - f0), size[f0:f1])
        else:
            Cf, Sf, pts, fid = _face_block(P, V, first, size, f0, f1)
        o, i1 = own[f0:f1], min(f1, ni)
        k_in = i1 - f0 if i1 > f0 else 0
        n_ = nei[f0:i1] if k_in else nei[:0]
        magS = np.linalg.norm(Sf, axis=1)
        # non-orthogonality, internal faces
        d = cc[n_] - cc[o[:k_in]]
        with np.errstate(divide="ignore", invalid="ignore"):
            cos = np.einsum("ij,ij->i", Sf[:k_in], d) / (magS[:k_in] * np.linalg.norm(d, axis=1))
        q_d = np.nan_to_num(cos, nan=1.0)
        ortho = np.degrees(np.arccos(np.clip(q_d, -1.0, 1.0)))
        Cpf = Cf - cc[o]
        sk = _skewness(Cf, Sf, magS, Cpf, d, pts, fid, (first[f0:f1] - int(first[f0])).astype(np.int64))
        inner = []
        for idx in (o[:k_in], n_):
            if len(idx):
                s = _Side(idx)
                inner.append((s.cells, s.worst(ortho, np.maximum)))
        if only:
            return [(s.cells, s.worst(v, np.maximum)) for s, v in
                    ((_Side(idx), sk[:len(idx)]) for idx in (o, n_) if len(idx))], inner
        # aspect ratio and determinant sums (cellClosedness, cellDeterminant)
        absS = np.abs(Sf)
        w = 1.0 / np.maximum(magS, 1e-300)
        v6 = np.stack([Sf[:, a] * Sf[:, b] * w for a, b in pairs], axis=1)
        # orthogonal quality
        with np.errstate(divide="ignore", invalid="ignore"):
            q_own = np.einsum("ij,ij->i", Sf, Cpf) / (magS * np.linalg.norm(Cpf, axis=1))
            fn = Cf[:k_in] - cc[n_]
            q_nei = np.einsum("ij,ij->i", -Sf[:k_in], fn) / (magS[:k_in] * np.linalg.norm(fn, axis=1))
        q_o = np.minimum(np.nan_to_num(q_own, nan=1.0), np.r_[q_d, np.ones(len(o) - k_in)])
        q_n = np.minimum(np.nan_to_num(q_nei, nan=1.0), q_d)
        out = []
        for idx, top, q in ((o, slice(None), q_o), (n_, slice(k_in), q_n)):
            if len(idx):
                s = _Side(idx)
                out.append((s.cells, s.worst(sk[top], np.maximum), s.worst(q, np.minimum), s.sums(absS[top]),
                            s.sums(v6[top]), s.sums(magS[top])))
        return out, inner
    for sides, inner in _each_block(figures, m, "Measuring the shape of every cell"):
        for cells, sk, *sums in sides:
            skew[cells] = np.maximum(skew[cells], sk)
            if not sums:
                continue
            q, absS, v6, magS = sums
            oq[cells] = np.minimum(oq[cells], q)
            smc[cells] += absS
            T6[cells] += v6
            sumA[cells] += magS
        for cells, ortho in inner:
            non_ortho[cells] = np.maximum(non_ortho[cells], ortho)
    non_ortho[~np.isfinite(non_ortho)] = 0.0
    if only:
        return {"n_cells": nc, **{k: v for k, v in (("non_orthogonality", non_ortho), ("skewness", skew)) if k in only}}
    oq[~np.isfinite(oq)] = 1.0
    with np.errstate(divide="ignore", invalid="ignore"):
        ar = np.maximum(smc.max(1) / np.maximum(smc.min(1), 1e-300),
                        (smc.sum(1) / 6.0) / np.power(np.maximum(np.abs(vol), 1e-300), 2.0 / 3.0))
    del smc
    TT = np.empty((nc, 3, 3))
    for j, (a, b) in enumerate(pairs):
        TT[:, a, b] = TT[:, b, a] = T6[:, j]
    del T6
    with np.errstate(divide="ignore", invalid="ignore"):
        det = np.abs(np.linalg.det(TT)) / (8.0 * np.power(np.maximum(sumA / 6.0, 1e-300), 3))
    del TT
    return {"n_cells": nc, "non_orthogonality": non_ortho, "skewness": skew, "aspect_ratio": ar,
            "determinant": np.nan_to_num(det, nan=0.0), "min_volume": vol, "orthogonal_quality": oq,
            "cell_size_m": of_cells(m, vol, kind_of_cells(m))}


def measure_read(m: dict | None) -> dict | None:
    """measure() on a mesh already read (read()'s dict), for a caller that also needs the mesh itself; None when it
    cannot be measured."""
    if m is None:
        return None
    try:
        return dict(kept(m, "figures", lambda: _measure(m)))
    except (MemoryError, ValueError, IndexError):
        logger.warning("cell measures: not measured", exc_info=True)
        return None


__all__ = ["FACE_BLOCK", "MEMORY_SHARE", "RULE_MEMORY", "cell_faces", "counts", "counts_of", "fits", "holding", "kept", "let_go", "measure",
           "measure_read", "read", "read_once", "read_polymesh", "volumes_and_centres", "working_set"]
