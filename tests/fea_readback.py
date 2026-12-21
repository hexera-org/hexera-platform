# Responsibility: Read the solid FEA decks back (Nastran .bdf, Ansys .cdb) for the round trip the tests hold every
# written file to. Tests only: the product writes these decks (engines/fea_writers) and never reads them back.
# Boundaries: pure parsers over the files engines/fea_writers writes; nothing here is product code.
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from meshpipeline.engines.fea_writers import NASTRAN_CARD
from meshpipeline.engines.gmsh.abaqus_deck import FACES


@dataclass
class ReadBack:
    nodes: dict[int, tuple[float, float, float]]
    elements: dict[int, tuple[int, ...]]
    face_nodes: dict[str, set[int]]                 # Face_k -> its node ids
    face_elements: dict[str, set[tuple[int, int]]]  # Face_k -> (element, face label 1..4; 1..6 by kind) [inp, bdf]
    #: element -> its card or element type as written ("CHEXA", "SOLID186", ...)
    element_kinds: dict[int, str] = field(default_factory=dict)


#: a Nastran solid card -> the element family (abaqus_deck.FACES)
_CARD_FAMILY = {v: k for k, v in NASTRAN_CARD.items()}


def _face_label(conn: tuple[int, ...], corners: tuple[int, int, int], family: str = "tet") -> int:
    """The face label (abaqus_deck.FACES) of the face of `conn` (corners first) holding these three corners."""
    c = set(corners)
    for lab, idx in enumerate(FACES[family], start=1):
        if idx and c <= {conn[i] for i in idx}:
            return lab
    return 0


def read_bdf(path: Path | str) -> ReadBack:
    nodes: dict[int, tuple[float, float, float]] = {}
    elements: dict[int, tuple[int, ...]] = {}
    sets: dict[str, set[int]] = {}
    surfs: dict[str, set[tuple[int, int]]] = {}
    lines = Path(path).read_text(encoding="ascii").splitlines()
    cards: list[tuple[str, list[str]]] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if not ln or ln.startswith("$") or ln.startswith(("BEGIN", "ENDDATA")):
            i += 1
            continue
        if ln.startswith("GRID*"):
            nid = int(ln[8:24])
            x, y = float(ln[40:56]), float(ln[56:72])
            z = float(lines[i + 1][8:24])
            nodes[nid] = (x, y, z)
            i += 2
            continue
        name = ln[:8].strip()
        fields = [ln[k:k + 8].strip() for k in range(8, len(ln), 8)]
        i += 1
        while i < len(lines) and lines[i].startswith("+"):
            fields += [lines[i][k:k + 8].strip() for k in range(8, len(lines[i]), 8)]
            i += 1
        cards.append((name, fields))
    kinds: dict[int, str] = {}
    for name, f in cards:
        if name in _CARD_FAMILY:
            elements[int(f[0])] = tuple(int(v) for v in f[2:] if v)
            kinds[int(f[0])] = name
    for name, f in cards:
        if name == "SET3":
            sets[f"Face_{int(f[0])}"] = {int(v) for v in f[2:] if v}
        elif name == "BSURFS":
            vals = [int(v) for v in f[4:] if v]
            got = set()
            for j in range(0, len(vals), 4):
                e = vals[j]
                got.add((e, _face_label(elements[e], (vals[j + 1], vals[j + 2], vals[j + 3]),
                                        _CARD_FAMILY[kinds[e]])))
            surfs[f"Face_{int(f[0])}"] = got
    return ReadBack(nodes, elements, sets, surfs, kinds)


def read_cdb(path: Path | str) -> ReadBack:
    nodes: dict[int, tuple[float, float, float]] = {}
    elements: dict[int, tuple[int, ...]] = {}
    comps: dict[str, set[int]] = {}
    ets: dict[int, int] = {}
    types: dict[int, int] = {}
    lines = Path(path).read_text(encoding="ascii").splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("ET,"):
            _et, num, typ = ln.split(",")[:3]
            ets[int(num)] = int(typ)
        elif ln.startswith("NBLOCK"):
            i += 2
            while not lines[i].startswith("N,"):
                row = lines[i]
                nodes[int(row[0:9])] = (float(row[27:48]), float(row[48:69]), float(row[69:90]))
                i += 1
        elif ln.startswith("EBLOCK"):
            i += 2
            while lines[i].strip() != "-1":
                vals9 = [int(lines[i][k:k + 9]) for k in range(0, len(lines[i]), 9)]
                n, e, conn = vals9[8], vals9[10], vals9[11:]
                if n > 8:
                    i += 1
                    conn += [int(lines[i][k:k + 9]) for k in range(0, len(lines[i]), 9)]
                elements[e] = tuple(conn[:n])
                types[e] = vals9[1]
                i += 1
        elif ln.startswith("CMBLOCK"):
            parts = ln.split(",")
            name, count = parts[1], int(parts[3])
            i += 2
            ids: list[int] = []
            while len(ids) < count:
                ids += [int(lines[i][k:k + 10]) for k in range(0, len(lines[i]), 10)]
                i += 1
            comps[name] = set(ids)
            continue
        i += 1
    faces = {f"Face_{n[5:]}": v for n, v in comps.items() if n.startswith("FACE_") and n[5:].isdigit()}
    kinds = {e: f"SOLID{ets.get(t, 0)}" for e, t in types.items()}
    return ReadBack(nodes, elements, faces, {}, kinds)

