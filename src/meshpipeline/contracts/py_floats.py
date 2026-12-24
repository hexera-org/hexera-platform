# Responsibility: CPython's own float routines as the model's facts call them.
# Owns: nothing but those calls: `sum` of floats and `sorted` of three.
# Boundaries: pure; the standard library only. It decides nothing about a part.
# Collaborates with: application/model_spec_facts (a ring's centre, a box's middle extent); the Rust routines
# (rust/py-floats-rs) are checked against this module.
"""CPython 3.12's `sum` of floats (Neumaier's compensation, added back only when finite) and `sorted` (a NaN stays where
the sort leaves it)."""
from __future__ import annotations


def float_sum(xs: list[float]) -> float:
    """`sum(xs)` of floats, as CPython 3.12 adds them."""
    return sum(map(float, xs), 0.0)


def middle(a: float, b: float, c: float) -> float:
    """`sorted([a, b, c])[1]` of floats."""
    return sorted([float(a), float(b), float(c)])[1]


__all__ = ["float_sum", "middle"]
