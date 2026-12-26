# Responsibility: Pen test A-06 - a size formula's evaluation cost is bounded; a power tower is refused at once.
from __future__ import annotations

import time

import numpy as np
import pytest

from meshpipeline.engineer.formula import FormulaError, evaluate

POINTS = np.zeros((4, 3))


@pytest.mark.parametrize("formula", ["9**9**9**9", "9^9^9^9", "2**100000", "10**(10**10)", "x + 2**5000",
                                     "pow(9, 99999)"])
def test_power_towers_are_refused_quickly(formula):
    start = time.monotonic()
    with pytest.raises(FormulaError):
        evaluate(formula, POINTS)
    assert time.monotonic() - start < 10.0


def test_numpy_pow_of_a_tower_is_bounded():
    # np.power on floats saturates to inf rather than growing an integer - fast either way
    start = time.monotonic()
    evaluate("pow(9, 9**9)", POINTS)
    assert time.monotonic() - start < 10.0


def test_overlong_and_overcomplex_formulas_are_refused():
    with pytest.raises(FormulaError, match="too long"):
        evaluate("1+" * 1500 + "1", POINTS)
    with pytest.raises(FormulaError, match="too complex"):
        evaluate("+".join(["x"] * 300), POINTS)


def test_ordinary_formulas_still_evaluate():
    pts = np.array([[1.0, 2.0, 3.0], [0.0, 0.0, 0.0]])
    assert evaluate("2 + x^2", pts).tolist() == [3.0, 2.0]
    assert evaluate("7 % 3 + 1/2", pts).tolist() == [1.5, 1.5]
    assert evaluate("sqrt(x*x + y*y) * 0 + 2**10", pts).tolist() == [1024.0, 1024.0]
