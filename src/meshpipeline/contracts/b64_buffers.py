# Responsibility: Read a buffer sent as base64 text into numbers, as the parts model's readers take it.
# Owns: CPython's non-strict base64 decode and numpy's little-endian buffers, called as those readers call them.
# Boundaries: pure; the standard library and numpy only. It decides nothing about a part.
# Collaborates with: application/model_spec_facts (the parts model's points, triangles and part numbers); the Rust
# readers (rust/b64-buffers-rs) are checked against this module.
"""Buffers sent as base64 text, read as numbers: `base64.b64decode` without validation (characters outside the
alphabet skipped, the data ended by a complete padding) and `np.frombuffer` of little-endian values, in rows of
`width` when it is over 1."""
from __future__ import annotations

import base64

import numpy as np


def b64decode(data):
    """`base64.b64decode(data)`, as the parts model's readers decode a buffer."""
    return base64.b64decode(data)


def _read(data, dtype: str, width: int) -> list:
    a = np.frombuffer(base64.b64decode(data), dtype=dtype)
    return (a.reshape(-1, width) if width > 1 else a).tolist()


def floats32(data, width: int = 1) -> list:
    """The buffer's 32-bit floats, widened to Python floats."""
    return _read(data, "<f4", width)


def uint32s(data, width: int = 1) -> list:
    """The buffer's unsigned 32-bit ints."""
    return _read(data, "<u4", width)


def uint16s(data, width: int = 1) -> list:
    """The buffer's unsigned 16-bit ints."""
    return _read(data, "<u2", width)


__all__ = ["b64decode", "floats32", "uint16s", "uint32s"]
