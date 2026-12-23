# Responsibility: Write the long parts of an FEA solver file - its nodes, its elements, its sets - as each format lays them out, from whole arrays, on every core.
# Owns: the rows of the three formats: Abaqus / CalculiX (comma separated), Nastran (8-place fields, "+" lines, GRID*), Ansys (NBLOCK, EBLOCK, CMBLOCK).
# Boundaries: rows only. Which elements, which numbers and what is said round them are the writers'.
# Collaborates with: engines/gmsh/abaqus_deck.py, engines/fea_writers.py and engines/fea_assembly_deck.py (the writers), engines/number_text.py (numbers as text).
from __future__ import annotations

from collections.abc import Sequence
from typing import BinaryIO

import numpy as np

from meshpipeline.engines import number_text as T

#: CalculiX reads every number of a data line as a Fortran f20.0 field: a value written in more than
#: 20 characters is cut, silently ("-5.76226301486252e-18" was read as -0.576, which turned a
#: groove's elements inside out - FEA build step 7's accuracy suite found it). 13 significant
#: figures fit any value in 20 characters, and still resolve a nanometre on a 10 km part.
COORD_DIGITS = 13
#: THE MOST ENTRIES ON ONE DATA LINE: CalculiX stops on more ("*ERROR in splitline: there should not be more than
#: 16 entries in a line") and Abaqus reads 16 a line too. A 20-node brick (C3D20, and a pyramid written as one) is its
#: number and 20 nodes, so it goes on over a second line: the first ends with a comma.
MAX_ENTRIES = 16
#: Nastran's fields: this many places each, this many after the card's name on every line
_NAS, _NAS_FIELDS = 8, 8
_NL = 10


# --------------------------------------------------------------------------------------------- Abaqus / CalculiX
def inp_nodes(fh: BinaryIO, ids: np.ndarray, xyz: np.ndarray) -> None:
    """"number, x, y, z" of every node."""
    w, g = T.width(ids), T.general_width(COORD_DIGITS)

    def block(a: int, b: int) -> np.ndarray:
        out = np.zeros((b - a, w + 3 * (g + 2) + 1), np.uint8)
        T.digits(ids[a:b], out[:, :w], fill=0)
        at = w
        for k in range(3):
            T.put(out[:, at:at + 2], ", ")
            T.general(xyz[a:b, k], COORD_DIGITS, out[:, at + 2:at + 2 + g])
            at += 2 + g
        out[:, at] = _NL
        return T.joined(out)
    T.write_rows(fh, len(ids), block, w + 3 * (g + 2) + 1)


def inp_elements(fh: BinaryIO, first: int, conn: np.ndarray) -> None:
    """"number, node, node, ..." of every element, numbered on from `first`, at most MAX_ENTRIES a line."""
    if not len(conn):
        return
    k = conn.shape[1] + 1
    w = max(T.width(conn), len(str(first + len(conn) - 1)))
    after = [", "] * k
    for j in range(MAX_ENTRIES - 1, k, MAX_ENTRIES):
        after[j] = ",\n"
    after[-1] = "\n\0"

    def block(a: int, b: int) -> np.ndarray:
        out = np.zeros((b - a, k * (w + 2)), np.uint8)
        for j in range(k):
            at = j * (w + 2)
            T.digits(conn[a:b, j - 1] if j else np.arange(first + a, first + b), out[:, at:at + w], fill=0)
            T.put(out[:, at + w:at + w + 2], after[j])
        return T.joined(out)
    T.write_rows(fh, len(conn), block, k * (w + 2))


# ------------------------------------------------------------------------------------------------------- Nastran
def bdf_nodes(fh: BinaryIO, ids: np.ndarray, xyz: np.ndarray) -> None:
    """GRID* (large field: 16-place reals) of every node."""
    row = 8 + 16 + 16 + 16 + 16 + 1 + 1 + 8 + 16 + 1

    def block(a: int, b: int) -> np.ndarray:
        out = np.full((b - a, row), 32, np.uint8)
        T.put(out[:, :5], "GRID*")
        T.digits(ids[a:b], out[:, 8:24])
        T.scientific(xyz[a:b, 0], 9, out[:, 40:56])
        T.scientific(xyz[a:b, 1], 9, out[:, 56:72])
        T.put(out[:, 72:75], "*\n*")
        T.scientific(xyz[a:b, 2], 9, out[:, 82:98])
        out[:, 98] = _NL
        return out
    T.write_rows(fh, len(ids), block, row)


def bdf_elements(fh: BinaryIO, card: str, first: int, prop: int | np.ndarray, conn: np.ndarray) -> None:
    """`card` of every element: its number (on from `first`), its property, its nodes."""
    k = conn.shape[1] + 2
    lines = -(-k // _NAS_FIELDS)
    row = _NAS * (lines + k) + lines
    prop = np.broadcast_to(np.asarray(prop), (len(conn),))

    def block(a: int, b: int) -> np.ndarray:
        out = np.empty((b - a, row), np.uint8)
        at = 0
        for j in range(k):
            if j % _NAS_FIELDS == 0:
                if j:
                    out[:, at] = _NL
                    at += 1
                T.put(out[:, at:at + _NAS], f"{card if not j else '+':<{_NAS}}")
                at += _NAS
            v = np.arange(first + a, first + b) if j == 0 else prop[a:b] if j == 1 else conn[a:b, j - 2]
            T.digits(v, out[:, at:at + _NAS])
            at += _NAS
        out[:, at] = _NL
        return out
    T.write_rows(fh, len(conn), block, row)


def bdf_card(name: str, lead: Sequence[int | str], values: np.ndarray) -> np.ndarray:
    """One card: its first fields as they are, then every whole number of `values`, on as many lines as they take."""
    head = "".join(f"{v:<{_NAS}}"[:_NAS] if isinstance(v, str) else f"{int(v):>{_NAS}d}" for v in lead)
    v = np.asarray(values, np.int64)
    fields = np.empty((len(lead) + len(v), _NAS), np.uint8)
    fields[:len(lead)] = np.frombuffer(head.encode("ascii"), np.uint8).reshape(-1, _NAS)
    T.digits(v, fields[len(lead):])
    return T.fixed_lines(f"{name:<{_NAS}}", f"{'+':<{_NAS}}", fields, _NAS_FIELDS)


# --------------------------------------------------------------------------------------------------------- Ansys
def cdb_nodes(fh: BinaryIO, ids: np.ndarray, xyz: np.ndarray) -> None:
    """NBLOCK's rows, in its format (3i9,6e21.13e3)."""
    row = 3 * 9 + 3 * 21 + 1

    def block(a: int, b: int) -> np.ndarray:
        out = np.empty((b - a, row), np.uint8)
        T.digits(ids[a:b], out[:, :9])
        T.put(out[:, 9:27], f"{0:>9d}{0:>9d}")
        for k in range(3):
            T.scientific(xyz[a:b, k], 13, out[:, 27 + 21 * k:48 + 21 * k])
        out[:, -1] = _NL
        return out
    T.write_rows(fh, len(ids), block, row)


def cdb_elements(fh: BinaryIO, first: int, conn: np.ndarray, *, material: int | np.ndarray = 1, kind: int = 1,
                 real: int = 1) -> None:
    """EBLOCK's rows (solid format, 19i9): material, element type, real constant, section, coordinate system, birth and
    death, solid model, shape, how many nodes, a place not used, the element's number (on from `first`), then its nodes, those
    past the eighth on a line of their own."""
    k = conn.shape[1]
    more = max(0, k - 8)
    row = 9 * (11 + k) + 1 + (1 if more else 0)
    material = np.broadcast_to(np.asarray(material), (len(conn),))

    def block(a: int, b: int) -> np.ndarray:
        out = np.empty((b - a, row), np.uint8)
        T.digits(material[a:b], out[:, :9])
        T.put(out[:, 9:90], "".join(f"{v:>9d}" for v in (kind, real, 1, 0, 0, 0, 0, k, 0)))
        T.digits(np.arange(first + a, first + b), out[:, 90:99])
        at = 99
        for j in range(k):
            if j == 8:
                out[:, at] = _NL
                at += 1
            T.digits(conn[a:b, j], out[:, at:at + 9])
            at += 9
        out[:, at] = _NL
        return out
    T.write_rows(fh, len(conn), block, row)


def cmblock(name: str, ids: np.ndarray, kind: str = "NODE") -> bytes:
    """A component of these node or element numbers, once each in order."""
    v = np.unique(np.asarray(ids, np.int64))
    head = f"CMBLOCK,{name},{kind},{len(v):>8d}\n(8i10)\n".encode("ascii")
    if not len(v):
        return head
    fields = np.empty((len(v), 10), np.uint8)
    T.digits(v, fields)
    return head + T.fixed_lines("", "", fields, 8).tobytes()


__all__ = ["COORD_DIGITS", "MAX_ENTRIES", "bdf_card", "bdf_elements", "bdf_nodes", "cdb_elements", "cdb_nodes", "cmblock",
           "inp_elements", "inp_nodes"]
