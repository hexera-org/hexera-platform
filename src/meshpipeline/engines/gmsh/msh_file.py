# Responsibility: gmsh's binary mesh file (MSH 4.1) read, changed in place of a few elements, and written again, without loading it into gmsh: a local fix on a mesh of millions of elements touches a few thousand rows, and every other block goes back byte for byte.
# Owns: the file's layout (its sections, node blocks and element blocks) and the few gmsh calls the measuring code asks of a mesh, answered from the file; and a solid read from either form of the file, binary or text (solid_of).
# Boundaries: files and arrays only; it never meshes and never judges.
# Collaborates with: application/build_inside.py (a stored mesh's inside), engines/gmsh/local_window.py (the change), engineer/gmsh_facts.py and engines/gmsh/abaqus_deck.from_gmsh (they read a MshFile as they read gmsh), engineer/routes/gmsh_fea.py.
from __future__ import annotations

import mmap
from dataclasses import dataclass
from pathlib import Path

import numpy as np

#: gmsh element type -> (dimension, nodes): the straight and second-order kinds the FEA routes write
KINDS = {1: (1, 2), 8: (1, 3), 2: (2, 3), 9: (2, 6), 3: (2, 4), 10: (2, 9), 16: (2, 8), 4: (3, 4), 11: (3, 10),
         5: (3, 8), 12: (3, 27), 17: (3, 20), 6: (3, 6), 13: (3, 18), 18: (3, 15), 7: (3, 5), 14: (3, 14), 19: (3, 13),
         15: (0, 1)}
_I4, _U8, _F8 = np.dtype("<i4"), np.dtype("<i8"), np.dtype("<f8")


@dataclass
class Nodes:
    """The nodes on one CAD entity. `par` counts the parametric coordinates kept after x, y, z (0 on a changed block)."""

    dim: int
    ent: int
    tags: np.ndarray
    xyz: np.ndarray
    par: int = 0


@dataclass
class Elements:
    """The elements of one kind on one CAD entity: a row is the element's tag, then its nodes in gmsh's order."""

    dim: int
    ent: int
    kind: int
    rows: np.ndarray


class MshFile:
    """A mesh file as arrays, answering the gmsh calls that read a mesh (`model`, `model.mesh`), so a reader written
    for gmsh takes it as it is."""

    def __init__(self, head: bytes, tail: bytes, bounds: dict[int, list[int]], nodes: list[Nodes],
                 elements: list[Elements]):
        self.head, self.tail, self.bounds = head, tail, bounds
        self.nodes, self.elements = nodes, elements
        self._all: tuple[np.ndarray, np.ndarray] | None = None
        self.model = self
        self.mesh = self

    # ---------------------------------------------------------------------------------------------- reading
    @classmethod
    def read(cls, path: str | Path) -> MshFile:
        """The file at `path`; ValueError when it is not a binary MSH 4.1 file of this machine's byte order."""
        with open(path, "rb") as fh:
            buf = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        first = buf[:200].split(b"\n", 2)
        if first[0].strip() != b"$MeshFormat" or first[1].split()[:3] != [b"4.1", b"1", b"8"]:
            raise ValueError("not a binary MSH 4.1 file")
        one = len(first[0]) + len(first[1]) + 2
        if int(np.frombuffer(buf, _I4, 1, one)[0]) != 1:
            raise ValueError("a mesh file of the other byte order")
        at = buf.find(b"$Entities\n")
        n_at = buf.find(b"$Nodes\n", max(at, 0))
        if at < 0 or n_at < 0:
            raise ValueError("a mesh file with no entities or no nodes")
        bounds = cls._bounds(buf, at + len(b"$Entities\n"))
        p = n_at + len(b"$Nodes\n")
        blocks = int(np.frombuffer(buf, _U8, 4, p)[0])
        p += 32
        nodes = []
        for _ in range(blocks):
            dim, ent, par = (int(v) for v in np.frombuffer(buf, _I4, 3, p))
            n = int(np.frombuffer(buf, _U8, 1, p + 12)[0])
            p += 20
            wide = 3 + (dim if par else 0)
            nodes.append(Nodes(dim, ent, np.frombuffer(buf, _U8, n, p),
                               np.frombuffer(buf, _F8, n * wide, p + 8 * n).reshape(n, wide), wide - 3))
            p += 8 * n * (1 + wide)
        p = cls._after(buf, p, b"$EndNodes")
        if buf[p:p + 10] != b"$Elements\n":
            raise ValueError("a mesh file whose elements do not follow its nodes")
        p += 10
        blocks = int(np.frombuffer(buf, _U8, 4, p)[0])
        p += 32
        elements = []
        for _ in range(blocks):
            dim, ent, kind = (int(v) for v in np.frombuffer(buf, _I4, 3, p))
            n = int(np.frombuffer(buf, _U8, 1, p + 12)[0])
            p += 20
            if kind not in KINDS:
                raise ValueError(f"gmsh element type {kind} is not one this reader knows")
            wide = 1 + KINDS[kind][1]
            elements.append(Elements(dim, ent, kind, np.frombuffer(buf, _U8, n * wide, p).reshape(n, wide)))
            p += 8 * n * wide
        p = cls._after(buf, p, b"$EndElements")
        return cls(buf[:n_at], buf[p:], bounds, nodes, elements)

    @staticmethod
    def _after(buf, p: int, word: bytes) -> int:
        at = buf.find(word, p, p + 64)
        if at < 0:
            raise ValueError(f"a mesh file that ends before {word.decode()}")
        return buf.find(b"\n", at) + 1

    @staticmethod
    def _bounds(buf, p: int) -> dict[int, list[int]]:
        """Each solid's bounding faces, from the file's entities."""
        count = [int(v) for v in np.frombuffer(buf, _U8, 4, p)]
        p += 32
        out: dict[int, list[int]] = {}
        for dim, many in enumerate(count):
            for _ in range(many):
                tag = int(np.frombuffer(buf, _I4, 1, p)[0])
                p += 4 + 8 * (3 if dim == 0 else 6)
                p += 8 + 4 * int(np.frombuffer(buf, _U8, 1, p)[0])          # its physical groups
                if dim:
                    n = int(np.frombuffer(buf, _U8, 1, p)[0])
                    if dim == 3:
                        out[tag] = [abs(int(v)) for v in np.frombuffer(buf, _I4, n, p + 8)]
                    p += 8 + 4 * n
        return out

    # ---------------------------------------------------------------------------------------------- writing
    def write(self, path: str | Path) -> None:
        """The mesh as a file gmsh reads, put in place whole: a file already there may be the one these arrays are read
        from, or shared with another build."""
        def header(n_blocks: int, tags: list[np.ndarray]) -> bytes:
            full = [t for t in tags if len(t)]
            return np.array([n_blocks, sum(len(t) for t in full), min((int(t.min()) for t in full), default=0),
                             max((int(t.max()) for t in full), default=0)], _U8).tobytes()

        part = Path(path).with_name(Path(path).name + ".part")
        with open(part, "wb") as fh:
            fh.write(self.head)
            fh.write(b"$Nodes\n" + header(len(self.nodes), [b.tags for b in self.nodes]))
            for b in self.nodes:
                fh.write(np.array([b.dim, b.ent, 1 if b.par else 0], _I4).tobytes()
                         + np.array([len(b.tags)], _U8).tobytes())
                fh.write(np.ascontiguousarray(b.tags, _U8).data)
                fh.write(np.ascontiguousarray(b.xyz, _F8).data)
            fh.write(b"\n$EndNodes\n$Elements\n" + header(len(self.elements), [b.rows[:, 0] for b in self.elements]))
            for e in self.elements:
                fh.write(np.array([e.dim, e.ent, e.kind], _I4).tobytes() + np.array([len(e.rows)], _U8).tobytes())
                fh.write(np.ascontiguousarray(e.rows, _U8).data)
            fh.write(b"\n$EndElements\n")
            fh.write(self.tail)
        part.replace(path)

    def without_periodic(self) -> bytes:
        """What follows the elements, less the periodic links (they name nodes a change may have taken out)."""
        a, b = self.tail.find(b"$Periodic\n"), self.tail.find(b"$EndPeriodic\n")
        return self.tail if a < 0 or b < 0 else self.tail[:a] + self.tail[b + len(b"$EndPeriodic\n"):]

    # ------------------------------------------------------------------------------ gmsh's own reading calls
    def getEntities(self, dim: int = -1) -> list[tuple[int, int]]:  # noqa: N802 - gmsh's name
        got = {(b.dim, b.ent) for b in self.elements} | {(b.dim, b.ent) for b in self.nodes}
        got |= {(3, v) for v in self.bounds} | {(2, f) for fs in self.bounds.values() for f in fs}
        return sorted(e for e in got if dim < 0 or e[0] == dim)

    def getBoundary(self, dimtags, combined: bool = True, oriented: bool = True, recursive: bool = False):  # noqa: N802, ARG002
        return [(2, f) for d, t in dimtags if d == 3 for f in self.bounds.get(int(t), [])]

    def getNodes(self, dim: int = -1, tag: int = -1, includeBoundary: bool = False,  # noqa: N802, N803
                 returnParametricCoord: bool = True):  # noqa: ARG002, N803
        if dim < 0:
            if self._all is None:
                self._all = (np.concatenate([b.tags for b in self.nodes]),
                             np.concatenate([b.xyz[:, :3] for b in self.nodes]).ravel())
            return (*self._all, np.zeros(0))
        mine = [b for b in self.nodes if b.dim == dim and (tag < 0 or b.ent == tag)]
        if not mine:
            return np.zeros(0, np.int64), np.zeros(0), np.zeros(0)
        return (np.concatenate([b.tags for b in mine]), np.concatenate([b.xyz[:, :3] for b in mine]).ravel(),
                np.zeros(0))

    def getElements(self, dim: int = -1, tag: int = -1):  # noqa: N802
        mine = [b for b in self.elements if (dim < 0 or b.dim == dim) and (tag < 0 or b.ent == tag)]
        kinds = sorted({b.kind for b in mine})
        rows = [[b.rows for b in mine if b.kind == k] for k in kinds]
        return (kinds, [np.concatenate([r[:, 0] for r in rs]) for rs in rows],
                [np.concatenate([r[:, 1:].reshape(-1) for r in rs]) for rs in rows])

    @staticmethod
    def getElementProperties(kind: int):  # noqa: N802
        dim, n = KINDS[int(kind)]
        return "", dim, 0, n, [], 0


# ------------------------------------------------------------------------------------------ a solid, from any mesh file
@dataclass
class Solid:
    """A mesh file's tetrahedra and the triangles on its CAD faces, as places in `points`."""

    points: np.ndarray                      # (P, 3)
    tets: np.ndarray                        # (T, 4 or 10), a second-order one's nodes in the solver's order
    faces: dict[int, np.ndarray]            # a CAD face's number -> its triangles' corners (n, 3)


#: a tetrahedron's kinds and a triangle's
_TETS, _TRIS = (4, 11), (2, 9)


def solid_of(path: str | Path) -> Solid:
    """The solid of the mesh file at `path`, whichever way it was written: MSH 4.1, binary or text, is read here (a
    text file of 1.5 million second-order elements in 12 s and 0.2 GB, where opening it in gmsh takes 1.2 GB); any
    other form is gmsh's to read."""
    with open(path, "rb") as fh:
        fh.readline()
        form = fh.readline().split()[:2]
    if form == [b"4.1", b"1"]:
        m = MshFile.read(path)
        return _solid([(b.tags, b.xyz[:, :3]) for b in m.nodes], [(b.ent, b.kind, b.rows[:, 1:]) for b in m.elements])
    if form == [b"4.1", b"0"]:
        return _solid(*_text(path))
    return _through_gmsh(path)


def _text(path: str | Path) -> tuple[list, list]:
    """The nodes [(numbers, places)] and the triangles and tetrahedra [(CAD entity, kind, nodes)] of a text file."""
    nodes, elements = [], []
    with open(path, "rb") as fh:
        def to(word: bytes) -> int:
            for line in fh:
                if line.startswith(word):
                    return int(fh.readline().split()[0])                    # how many blocks follow
            raise ValueError(f"a mesh file with no {word.decode()}")

        def table(n: int, wide: int, kind: np.dtype) -> np.ndarray:
            got = np.fromfile(fh, kind, n * wide, " ")
            if len(got) != n * wide:
                raise ValueError("a mesh file that ends in the middle")
            return got.reshape(n, wide)

        for _ in range(to(b"$Nodes")):
            dim, _ent, par, n = (int(v) for v in fh.readline().split())
            if n:
                nodes.append((table(n, 1, _U8)[:, 0], table(n, 3 + (dim if par else 0), _F8)[:, :3]))
        for _ in range(to(b"$Elements")):
            _dim, ent, kind, n = (int(v) for v in fh.readline().split())
            if kind not in KINDS:
                raise ValueError(f"gmsh element type {kind} is not one this reader knows")
            if n:
                rows = table(n, 1 + KINDS[kind][1], _U8)
                if kind in _TETS + _TRIS:
                    elements.append((ent, kind, rows[:, 1:].astype(np.int32)))
    return nodes, elements


def _solid(nodes: list, elements: list) -> Solid:
    from meshpipeline.engines.gmsh.abaqus_deck import GMSH_TET10_TO_SOLVER
    if not nodes:
        return Solid(np.empty((0, 3)), np.empty((0, 4), np.int32), {})
    tags = np.concatenate([t for t, _x in nodes])
    place = np.full(int(tags.max()) + 1, -1, dtype=np.int32)
    place[tags] = np.arange(len(tags), dtype=np.int32)
    tets: list[np.ndarray] = []
    faces: dict[int, list[np.ndarray]] = {}
    for ent, kind, rows in elements:
        if kind in _TETS:
            tets.append(place[rows[:, list(GMSH_TET10_TO_SOLVER)] if kind == 11 else rows])
        elif kind in _TRIS:
            faces.setdefault(ent, []).append(place[rows[:, :3]])
    wide = min((t.shape[1] for t in tets), default=4)                       # (both orders in one mesh: the corners)
    return Solid(np.concatenate([x for _t, x in nodes]),
                 np.concatenate([t[:, :wide] for t in tets]) if tets else np.empty((0, 4), np.int32),
                 {e: np.concatenate(t) for e, t in faces.items()})


def _through_gmsh(path: str | Path) -> Solid:
    import gmsh
    mine = not gmsh.isInitialized()
    if mine:
        gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.open(str(path))
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        of = [(dim, ent, kind, nodes) for dim in (2, 3) for _d, ent in gmsh.model.getEntities(dim)
              for kind, _t, nodes in zip(*gmsh.model.mesh.getElements(dim, ent)) if kind in _TETS + _TRIS]
        got = _solid([(np.asarray(tags, _U8), np.asarray(xyz, _F8).reshape(-1, 3))] if len(tags) else [],
                     [(ent, int(kind), np.asarray(nodes, _U8).reshape(-1, KINDS[int(kind)][1]))
                      for _dim, ent, kind, nodes in of])
        gmsh.model.remove()
        return got
    finally:
        if mine:
            gmsh.finalize()
