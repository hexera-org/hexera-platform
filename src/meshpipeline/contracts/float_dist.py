# Responsibility: The distance between two points, as CPython's `math.dist` computes it.
# Owns: nothing but that call, as the model's facts make it (the size of the model, from its bodies' boxes).
# Boundaries: pure; the standard library only.
# Collaborates with: application/model_spec_facts (neighbours); the Rust length (rust/float-dist-rs) is checked
# against this module.
"""`math.dist` as CPython 3.12 computes it (`vector_norm`: scaled, with the double-length sum and one correction)."""
from __future__ import annotations

import math


def dist(p: list[float], q: list[float]) -> float:
    """`math.dist(p, q)`."""
    return math.dist(p, q)


__all__ = ["dist"]
