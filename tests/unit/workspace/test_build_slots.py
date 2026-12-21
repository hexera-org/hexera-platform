# Responsibility: Verify the slot fields of the builds list (wave 8, lead decision 2): a family's rows carry their slot,
#   try and name from the family's plan, a rebuild is the same slot with try + 1 and its round's why, a study's rows are
#   its meshes in number order, a single build has none, and the endpoint sends them (with null on a row the records
#   do not place); and the picker's name of every build (Build k, Build k · Medium) is the console's, never "#n".
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

import pytest

from meshpipeline.application import build_slots as BS

SID = str(uuid.UUID(int=91))


def _row(n, study=None, rnd=None):
    return {"number": n, "study_id": study, "round": rnd, "status": "passed"}


def test_a_single_build_has_no_slot():
    got = BS.place([_row(1)], [], {})
    assert [got[0][k] for k in BS.FIELDS] == [None] * len(BS.FIELDS)


def test_a_family_of_three_with_one_rebuild_is_three_slots():
    rows = [_row(1), _row(2, "f", 1), _row(3, "f", 1), _row(4, "f", 1), _row(5, "f", 2)]
    studies = [{"id": "f", "kind": "family", "rounds": [{"n": 1, "why": "Coarse, medium and fine"},
                                                         {"n": 2, "why": "same smoothing as coarse and fine"}]}]
    plan = [{"role": "coarse", "build": 2}, {"role": "medium", "build": 5, "earlier": [3]},
            {"role": "fine", "build": 4}]
    got = {r["number"]: r for r in BS.place(rows, studies, {"f": plan})}
    assert got[1]["slot"] is None and got[1]["study_kind"] is None
    assert [(got[n]["slot"], got[n]["try"], got[n]["slot_name"]) for n in (2, 3, 4, 5)] == [
        (0, 1, "coarse"), (1, 1, "medium"), (2, 1, "fine"), (1, 2, "medium")]
    assert got[5]["why"] == "same smoothing as coarse and fine" and got[3]["why"] is None
    assert {got[n]["study_kind"] for n in (2, 3, 4, 5)} == {"family"}


def test_a_family_rebuild_not_yet_in_the_plan_stays_unplaced():
    rows = [_row(2, "f", 1), _row(3, "f", 2)]
    got = BS.place(rows, [{"id": "f", "kind": "family", "rounds": []}], {"f": [{"role": "coarse", "build": 2}]})
    assert got[1]["slot"] is None and got[1]["try"] is None and got[1]["study_kind"] == "family"


def test_a_two_round_study_is_its_meshes_in_number_order():
    rows = [_row(4, "s", 2), _row(1, "s", 1), _row(2, "s", 1), _row(3, "s", 2)]
    studies = [{"id": "s", "kind": "study", "rounds": [{"n": 1, "why": "spread"}, {"n": 2, "why": "narrow"}]}]
    got = {r["number"]: r for r in BS.place(rows, studies, {})}
    assert [(got[n]["slot"], got[n]["try"]) for n in (1, 2, 3, 4)] == [(0, 1), (1, 1), (2, 1), (3, 1)]
    assert {got[n]["study_kind"] for n in got} == {"study"} and all(got[n]["slot_name"] is None for n in got)


def test_a_study_whose_record_was_not_read_is_left_unplaced():
    got = BS.place([_row(1, "s", 1)], [], {})
    assert got[0]["slot"] is None and got[0]["study_kind"] is None


def test_the_builds_list_sends_the_slots(monkeypatch, fake_ledger):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from meshpipeline.api.security import owner_dep
    from meshpipeline.api.v1.workspace import builds as B
    from meshpipeline.api.v1.workspace.deps import Part, part_session
    from meshpipeline.application import study_service as SS
    from meshpipeline.application import version_service as VS

    for _ in range(4):
        fake_ledger.reserve_build(SID, parent=None, study_id="fam", round=1, started_by="opus", worker_mode="as_set",
                                  engine="gmsh")
    fake_ledger.reserve_build(SID, parent=None, study_id="fam", round=2, started_by="opus", worker_mode="as_set",
                              engine="gmsh")

    class _Study:
        def __init__(self, d):
            self.d = d

    monkeypatch.setattr(SS, "list_studies", lambda sid: [_Study({"id": "fam", "kind": "family",
                                                                 "rounds": [{"n": 1, "why": ""},
                                                                            {"n": 2, "why": "medium missed a pass"}]})])
    monkeypatch.setattr(SS, "dump", lambda s: s.d)
    plan = [{"role": "coarse", "build": 1}, {"role": "medium", "build": 5, "earlier": [2]},
            {"role": "fine", "build": 3}]

    async def found(**kw):
        return [{"id": "p1", "session_id": SID, "status": "started", "payload": {"plan": plan}}]
    monkeypatch.setattr(VS, "store", lambda: type("S", (), {"find_proposals": staticmethod(found)})())

    app = FastAPI()
    app.include_router(B.router, prefix="/api/v1")

    async def mine(sid: uuid.UUID) -> Part:
        return Part(session_id=sid, session=None, owner_id="u1", organization_id="")
    app.dependency_overrides[part_session] = mine
    app.dependency_overrides[owner_dep] = lambda: "u1"
    monkeypatch.setattr(B, "_prefetch", lambda builds: None)
    rows = TestClient(app).get(f"/api/v1/parts/{SID}/builds").json()["builds"]
    got = [(r["number"], r["slot"], r["try"], r["slot_name"], r["why"]) for r in rows]
    assert got == [(1, 0, 1, "coarse", None), (2, 1, 1, "medium", None), (3, 2, 1, "fine", None),
                   (4, None, None, None, None), (5, 1, 2, "medium", "medium missed a pass")]
    assert {r["study_kind"] for r in rows} == {"family"}


# ------------------------------------------------------------------------ the picker's names (wave 10)
#: a single mesh, a family (with a rebuild and a row its plan has not placed) and studies: the names the console's
#: picker gives (tests/ui/test_build_picker.py pins picker.js rowLabel to the same file)
PICKER_CASES = json.loads((Path(__file__).resolve().parents[2] / "fixtures" / "build_picker" / "picker_names.json")
                          .read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", sorted(PICKER_CASES))
def test_the_server_names_every_build_the_pickers_way(case):
    c = PICKER_CASES[case]
    got = BS.picker_names(c["rows"], c["studies"])
    assert {str(k): v for k, v in got.items()} == c["names"]
    assert not any("#" in v for v in got.values())


def test_a_build_that_cannot_be_named_is_the_build_never_its_number():
    assert BS.said({}, 14) == "the build" and BS.said({}, 14, start=True) == "The build"
    assert BS.said({14: "Build 3"}, "14") == "Build 3"
    assert BS.picker_names([], ()).get(14, "") == ""


def test_a_reason_written_for_opus_reaches_the_window_without_the_ledger_number():
    assert BS.this_build("build #4 kept no mesh") == "this build kept no mesh"
    assert BS.this_build("Build #12 has no mesh") == "This build has no mesh"
    assert BS.this_build("its mesh could not be read") == "its mesh could not be read"


def test_the_names_are_read_for_a_part_and_are_empty_when_the_ledger_cannot_answer(monkeypatch):
    from meshpipeline.application import build_ledger as BL

    async def rows(_sid, **_k):
        return [_row(1), _row(2)]
    monkeypatch.setattr(BL, "alist_builds", rows)
    assert asyncio.run(BS.anames(SID)) == {1: "Build 1", 2: "Build 2"}

    async def down(_sid, **_k):
        raise RuntimeError("ledger down")
    monkeypatch.setattr(BL, "alist_builds", down)
    assert asyncio.run(BS.anames(SID)) == {}
