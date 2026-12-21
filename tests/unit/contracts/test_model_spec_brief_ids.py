# Responsibility: Verify a brief's rows get ids of their own, whatever ids they come with.
# Boundaries: contracts/model_spec.brief_rows only.
from __future__ import annotations

from meshpipeline.contracts import model_spec as MS


def _row(i):
    return {"id": i, "point": "steel", "quote": "it is steel"}


def test_a_repeated_id_gets_the_next_free_one():
    # (B3, B5, B3: the first id tried for the repeat is B5, taken too - this never returned)
    assert [r["id"] for r in MS.brief_rows([_row("B3"), _row("B5"), _row("B3")])] == ["B3", "B5", "B6"]
    assert [r["id"] for r in MS.brief_rows([_row("B1"), _row("B1")])] == ["B1", "B3"]
