# Responsibility: Read a flow mesh's stored inside (engines/flow_section.py) back, as the page does (viewer/flow_section.js):
#   the head, and for a plane the faces a cut draws there.
# Boundaries: written from the file's description alone, so that a wrong file and a wrong reader do not agree by chance.
from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path

import numpy as np


class Inside:
    def __init__(self, path: Path) -> None:
        self.raw = Path(path).read_bytes()
        assert self.raw[:4] == b"HXFS"
        n = struct.unpack("<I", self.raw[4:8])[0]
        self.head = json.loads(zlib.decompress(self.raw[8:8 + n], 31))
        at = self.head["at"]
        keys = self._numbers(self.piece(at, self.head["skin"]), 0, 3 * sum(k for _n, k in self.head["patches"]), 2,
                             rows=3)
        self.skin = keys
        self.where, at = [], at + self.head["skin"]
        for axis in self.head["axes"]:
            here = []
            for row in axis["slabs"]:
                here.append(at)
                at += sum(row[4:])
            self.where.append(here)
        assert at == len(self.raw), "every byte of the file is in one piece"

    def piece(self, at: int, size: int) -> bytes:
        return zlib.decompress(self.raw[at:at + size], 31)

    @staticmethod
    def _numbers(b: bytes, at: int, n: int, size: int, rows: int = 1) -> np.ndarray:
        """`n` whole numbers of `size` bytes from `at`: in each row all their first bytes, then all their second ones ..."""
        out, k = [], n // rows
        for r in range(rows):
            planes = np.frombuffer(b, np.uint8, k * size, at + r * k * size).reshape(size, k)
            out.append(sum(planes[i].astype(np.int64) << (8 * i) for i in range(size)))
        return out[0] if rows == 1 else np.stack(out)

    def slab(self, axis: int, position: int) -> tuple[int, list]:
        rows = self.head["axes"][axis]["slabs"]
        s = max(i for i, r in enumerate(rows) if r[0] <= position)
        return s, rows[s]

    def cut(self, axis: int, position: int) -> list[dict]:
        """The faces drawn at `position`: {"points" (n, 3), "layer": (low side, high side), "figures": {key: (low, high)}}."""
        s, row = self.slab(axis, position)
        first, F, P, V = row[:4]
        b = self.piece(self.where[axis][s], row[4])
        assert len(b) == 6 * F + 4 * V + 12 * P
        low, high, size = (self._numbers(b, 2 * F * i, F, 2) for i in range(3))
        under = self._numbers(b, 6 * F, V, 4)
        steps = self._numbers(b, 6 * F + 4 * V, 3 * P, 4)
        steps = np.where(steps % 2, -(steps // 2) - 1, steps // 2).reshape(3, P)
        points = np.cumsum(steps, axis=1).T * self.head["step"] + np.array(self.head["origin"])
        figures, at = {}, self.where[axis][s] + row[4]
        for (key, levels), k in zip(self.head["figures"], row[5:], strict=True):
            figures[key] = np.array(levels)[np.frombuffer(self.piece(at, k), np.uint8).reshape(2, F)]
            at += k
        out, k, met = [], 0, 0
        for f in range(F):
            ids = []
            for _ in range(size[f] & 0x3FFF):
                ids.append(met - under[k])
                met += under[k] == 0
                k += 1
            if low[f] <= position - first < high[f]:
                out.append({"points": points[ids], "layer": (bool(size[f] & 0x4000), bool(size[f] & 0x8000)),
                            "figures": {key: tuple(v[:, f]) for key, v in figures.items()}})
        return out


__all__ = ["Inside"]
