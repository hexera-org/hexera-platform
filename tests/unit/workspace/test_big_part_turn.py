# A turn of Opus's costs about the same on a bracket and on an assembly of 1,000 parts: what it does with the whole of the part's
# facts and with a card of thousands of lines it does once.
from __future__ import annotations

import json

import pytest
from tests.object_store_double import InMemoryObjectStore

from meshpipeline.application import card_older
from meshpipeline.application import card_rule as CR
from meshpipeline.contracts import object_storage
from meshpipeline.engineer import numbers as NUM


@pytest.fixture
def store(monkeypatch):
    kept = InMemoryObjectStore()
    monkeypatch.setattr(object_storage, "get_object_store", lambda: kept)
    CR._AS_READ.clear()
    yield kept
    CR._AS_READ.clear()


def test_the_open_card_is_read_as_todays_once_for_what_is_stored(store, monkeypatch):
    read, own = [], card_older.card
    monkeypatch.setattr(card_older, "card", lambda row: read.append(1) or own(row))
    row = {"id": "c_1", "kind": "repair", "revision": 1, "state": CR.WAITING, "rows": [["Repair", "yes"]], "at": 5.0, "ref": "r"}
    assert CR._write("s1", row)
    first = CR.front("s1")
    assert first["rows"] == [["Repair", "yes"]] and CR.front("s1") == first and len(read) == 1
    # what one reader does with it is not what the next one gets
    first["rows"].append(["Mine", "x"])
    assert CR.front("s1")["rows"] == [["Repair", "yes"]] and len(read) == 1
    # another card stored, in this program or in any other: read anew, and never another part's
    assert CR._write("s1", {**row, "state": CR.APPROVED})
    assert CR.front("s1")["state"] == CR.APPROVED and len(read) == 2
    assert CR._write("s2", row) and CR.front("s2")["state"] == CR.WAITING and len(read) == 3
    for n in range(20):
        CR._write("s1", {**row, "revision": n + 1})
        assert CR.front("s1")["revision"] == n + 1
    assert len(CR._AS_READ) <= CR._CARDS_HELD


def test_no_card_and_one_that_is_none_are_none(store):
    assert CR.front("nobody") is None
    for name, said in (("a", "no json"), ("b", "[1, 2]"), ("c", json.dumps({"kind": 3}))):
        store.put_bytes(object_key=CR._key(name), payload=said.encode())
        assert CR.front(name) is None


def test_the_numbers_of_a_record_come_in_its_order_and_names_hold_none():
    record = {"a": [1, 2.5, {"b": "3 mm and F12, then .25"}], "c": (True, None, float("inf"), -4), "d": "P100", "e": "E_7", "f": "words"}
    assert list(NUM.values(record)) == [1.0, 2.5, 3.0, 0.25, -4.0]
    assert [v for _r, v, _t in NUM.numbers_in("F12 of P3 is 12.5 mm, 1,200 in all")] == [12.5, 1200.0]
    assert NUM.numbers_in("P1000") == [] == NUM.numbers_in("the outer wall")
