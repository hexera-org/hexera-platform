# Responsibility: Write named arrays as the .npz np.load reads, deflated on every core this process has.
# Boundaries: numpy's own format and names; what the arrays are is the caller's.
# Collaborates with: engines/flow_files.write_zip (the zip), the routes' measures of a build (engineer/routes).
"""np.savez_compressed deflates on one core at zlib's level 6: 3.5 of the 19 seconds the worker measured a 2.9 M-cell mesh in
(22 Dec, lab)."""
from __future__ import annotations

import io
from collections.abc import Iterator, Mapping
from functools import partial
from pathlib import Path

import numpy as np

from meshpipeline.engines.flow_files import BLOCK, Piece, write_zip


def _bytes_of(v: np.ndarray) -> np.ndarray:
    return np.frombuffer(v.tobytes(), np.uint8)


def _pieces(a: np.ndarray) -> Iterator[Piece]:
    head = io.BytesIO()
    np.lib.format.write_array_header_2_0(head, np.lib.format.header_data_from_array_1_0(a))
    yield head.getvalue
    flat = a.reshape(-1, order="A") if a.flags.f_contiguous and not a.flags.c_contiguous else np.ascontiguousarray(a).reshape(-1)
    for i in range(0, len(flat), BLOCK):
        yield partial(_bytes_of, flat[i:i + BLOCK])


def save(path: Path, arrays: Mapping[str, np.ndarray]) -> None:
    """np.savez_compressed(path, **arrays), on every core. The same arrays give the same file."""
    from meshpipeline.engines.cfd_cell_measures import MEMORY_SHARE, _limit_bytes
    for name, a in arrays.items():
        if np.asarray(a).dtype.hasobject:
            raise ValueError(f"{name} holds objects, not numbers")
    write_zip(Path(path), ((f"{name}.npy", _pieces(np.asarray(a))) for name, a in arrays.items()),
              room_bytes=MEMORY_SHARE * _limit_bytes())


__all__ = ["save"]
