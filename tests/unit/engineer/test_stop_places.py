# Responsibility: Verify that a stop's places are all kept, that what Opus reads of them adds up to all of them, and that how
#   much is written out comes from how many there are (contracts/stop_places).
from __future__ import annotations

import re

import numpy as np
import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import stop_places as SP


def _rest(said: str) -> tuple[int, int]:
    got = re.match(r"([\d,]+) more places with ([\d,]+), no more than ([\d,]+) at one", said)
    assert got, said
    return int(got[1].replace(",", "")), int(got[2].replace(",", ""))


def test_every_bad_point_is_in_one_place_and_a_place_is_one_of_them():
    P = np.random.default_rng(3).uniform(0, 100, (400, 3))
    got = SP.rows(P, 8.0)
    assert sorted(np.concatenate([on for _p, on in got]).tolist()) == list(range(400))
    assert all((np.abs(P - p["at_mm"]).max(axis=1) < 1e-3).any() and p["how_many"] == len(on) for p, on in got)
    assert [p["how_many"] for p, _on in got] == sorted((p["how_many"] for p, _on in got), reverse=True)
    assert SP.rows([], 1.0) == [] and SP.rows([[1, 2, 3]], 1.0)[0][0] == {"at_mm": [1.0, 2.0, 3.0], "how_many": 1}


def test_few_places_are_all_told_as_they_are():
    places = [{"at_mm": [float(i), 0, 0], "how_many": i + 1, "faces": [f"F{i}"], "room_mm": 0.1 * i} for i in range(9)]
    rows, rest = SP.told(places)
    assert rest == "" and rows == places[::-1]
    assert SP.told([]) == ([], "")


@pytest.mark.parametrize("n", [40, 700, 20000])
@pytest.mark.parametrize("lying", ["anywhere", "one_far_worse", "all_at_one_point"])
def test_many_places_are_told_by_the_ones_that_hold_most_and_add_up_to_all(n, lying):
    g = np.random.default_rng(n)
    P = np.zeros((n, 3)) if lying == "all_at_one_point" else g.uniform(0, 500, (n, 3)) * [1, 1, 0]
    places = [{"at_mm": p, "how_many": int(k), "faces": [f"F{i % 60}"], "room_mm": float(i % 7), "touch_in_the_cad": i % 2 == 0}
              for i, (p, k) in enumerate(zip(P.round(3).tolist(), g.integers(1, 9, n), strict=True))]
    if lying == "one_far_worse":
        places[n // 2]["how_many"] = 100 * n
    total = sum(p["how_many"] for p in places)
    rows, rest = SP.told(places)
    held = sum(p["how_many"] for p in rows)
    more, less = _rest(rest) if rest else (0, 0)
    assert len(rows) <= SP.few(n) < 20 and 2 * held >= total and held + less == total
    assert sum(p.get("places", 1) for p in rows) + more == n
    if lying == "one_far_worse":
        assert rows[0] == {**places[n // 2]}
    for p in rows:
        if "box" in p:
            assert p["at_mm"] in P.round(3).tolist() and np.all(np.array(p["box"][:3]) <= np.array(p["box"][3:]) + 1e-3)
            assert re.fullmatch(r"\d to \d", str(p["room_mm"])) or lying != "anywhere" or p["places"] < 7


def test_faces_are_counted_not_listed_by_the_hundred():
    places = [{"at_mm": [float(i), 0, 0], "how_many": 1 + (i == 5), "faces": [f"F{i}"], "parts": ["P1"]} for i in range(1200)]
    raw = {"why": "w", "kind": "crossing", "count": 1201, "faces": [f"F{i}" for i in range(1200)], "parts": ["P1"],
           "places": places, "all_mm": [p["at_mm"] for p in places], "pairs": places, "suspects_there": list(range(900))}
    told = FX.told(raw, "the step", {})
    assert told["places_in_all"] == 1200 and told["how_much"] == 1201 and told["parts"] == ["P1"]
    assert list(told["faces"])[0] == "F5" and sum(told["faces"].values()) == 1201 and len(told["faces"]) == SP.few(1200) + 1
    assert told["suspects_there"][-1] == f"and {900 - SP.few(900)} more" and not {"all_mm", "pairs"} & set(told)
    # (faces no place is known on: their names, a few, and how many more)
    bare = FX.told({"why": "w", "faces": raw["faces"], "places": [], "parts": []}, "the step", {})
    assert bare["faces"][-1] == f"and {1200 - SP.few(1200):,} more" and "place" not in bare


def test_a_stop_with_no_word_and_no_place_says_both():
    told = FX.told({"why": "", "kind": "crash"}, "the step", {})
    assert told["reason"].startswith("unknown") and told["place"] == "none is known" and told["places"] == []


def test_the_worst_place_is_the_first_row_however_few_lie_round_it():
    """Folded elements, one a place, in the step's own order: the worst stands alone, far from the crowds."""
    g = np.random.default_rng(3)
    crowds = [{"at_mm": p, "shape": round(-0.2 * i / 400, 4)} for i, p in enumerate((g.normal(0, 1, (400, 3)) + np.repeat([[0, 0, 0], [90, 0, 0]], 200, axis=0)).tolist())]
    places = [{"at_mm": [500.0, 0.0, 0.0], "shape": -0.9}, *sorted(crowds, key=lambda p: p["shape"])]
    rows, _rest = SP.told(places)
    assert rows[0]["at_mm"] == [500.0, 0.0, 0.0] and rows[0]["shape"] == -0.9
    assert 2 * sum(SP.many(r) for r in rows) >= len(places)
