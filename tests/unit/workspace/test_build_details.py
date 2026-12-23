# Responsibility: Verify the Compare panel's record of one selected mesh (application/build_details and GET
#   /parts/{sid}/builds/{n}/details): elements and nodes, each measure's worst value / limit / share past it / small
#   histogram, sizes, time, mesher, the settings that differ from the builds compared, the verdict and the files - and
#   that every section with no data is left out (never null, zero or a guess).
from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from meshpipeline.application import build_ledger as BL
from meshpipeline.application.build_details import MAX_BARS, details_of, measures_of, settings_differ, verdict_of

SID = str(uuid.UUID(int=91))

SPREADS = {"build": 3, "default": "scaled_jacobian", "note": "", "measures": [
    {"measure": "scaled_jacobian", "label": "Element shape", "unit": "", "limit": 0.1, "n": 1000, "past": 25,
     "bins": [{"from": 0.0 + i / 40, "to": (i + 1) / 40, "count": 10 + i, "past": 5 if i < 4 else 0}
              for i in range(40)]},
    {"measure": "size", "label": "Cell size", "unit": "mm", "limit": None, "n": 1000, "past": 0,
     "bins": [{"from": 0.3, "to": 1.0, "count": 600, "past": 0}, {"from": 1.0, "to": 3.5, "count": 400, "past": 0}]},
    {"measure": "empty", "label": "Nothing", "unit": "", "limit": 1, "n": 0, "past": 0, "bins": []},
]}
METRICS = [{"key": "scaled_jacobian", "label": "Element shape", "better": "high", "limit": 0.1, "past": "below",
            "range": {"min": 0.177, "max": 1.0}},
           {"key": "size", "label": "Cell size", "better": None, "limit": None, "past": None,
            "range": {"min": 0.31, "max": 3.5}}]


def _row(n, **facts):
    return {"number": n, "status": "passed", "status_words": "Passed", "engine": "gmsh", "seconds": 4320,
            "summary": "Passed at 1.2 M cells; worst shape 0.18.", "facts": facts,
            "steps": [{"name": "Filling the volume", "seconds": 3000}, {"name": "Untimed", "seconds": None}]}


def test_measures_carry_worst_limit_share_and_a_small_histogram():
    got = measures_of(SPREADS, METRICS)
    assert [m["key"] for m in got] == ["scaled_jacobian", "size"], "a measure counted on nothing is left out"
    shape, size = got
    assert shape["worst"] == 0.177 and shape["limit"] == 0.1 and shape["past"] == 25
    assert shape["past_share"] == pytest.approx(0.025) and shape["past_side"] == "below"
    assert 0 < len(shape["bins"]) <= MAX_BARS
    assert sum(b["count"] for b in shape["bins"]) == sum(10 + i for i in range(40)), "merging never loses a count"
    assert sum(b["past"] for b in shape["bins"]) == 20
    # a size is not good or bad and has no limit: no worst, no past, no share
    assert not {"worst", "limit", "past", "past_share", "past_side"} & set(size)


def test_measures_without_spreads_are_absent():
    assert measures_of(None, METRICS) == []
    assert measures_of({"measures": []}, None) == []


def test_only_settings_both_recorded_and_different_are_said_to_differ():
    me = _row(3, base_size_mm=1.0, growth=1.2, element_kind="tet", cells=1213560)
    others = [_row(1, base_size_mm=1.2, growth=1.2), _row(2, base_size_mm=1.6), _row(4, growth=1.2)]
    got = settings_differ(me, others)
    assert [d["key"] for d in got] == ["base_size_mm"]
    assert got[0]["value"] == 1.0 and got[0]["others"] == {"1": 1.2, "2": 1.6} and got[0]["unit"] == "mm"
    # element_kind: none of the others recorded it - unknown is never a difference; cells is a measure, not a setting
    assert settings_differ(me, []) == []


def test_the_verdict_is_the_ledger_line_and_the_reviews_own_notes():
    from meshpipeline.application import final_result as FR
    fr = {"requirement_caveats": [{"kind": FR.REVIEWER_NOTES, "items": [{"label": "Fillet", "finding": "Fillet elements are fine."}]}]}
    got = verdict_of(_row(3), fr)
    assert got["status"] == "passed" and got["words"] == "Passed"
    assert got["summary"].startswith("Passed at 1.2 M cells")
    assert got.get("notes"), got
    assert "notes" not in verdict_of(_row(3), None) and "concerns" not in verdict_of(_row(3), {})


def test_the_whole_record_and_absent_sections():
    me = _row(3, element_kind="tet", element_order=2, cells=1213560, nodes=1781902, size_min_mm=0.31,
              size_median_mm=0.74, size_max_mm=3.5, volume_mesher="HXT", base_size_mm=1.0)
    got = details_of(me, others=[_row(1, base_size_mm=1.2)], spreads=SPREADS, metrics=METRICS,
                     outputs=[{"kind": "mesh", "label": "bracket_b3.inp", "bytes": 96_400_000, "url": "https://x/1"},
                              {"kind": "log", "label": "no link"}])
    assert got["build"] == 3 and got["status"] == "passed"
    assert got["elements"] == {"kind": "tet", "order": 2, "count": 1213560, "nodes": 1781902}
    assert got["size"] == {"min_mm": 0.31, "median_mm": 0.74, "max_mm": 3.5}
    assert got["time"] == {"seconds": 4320, "steps": [{"name": "Filling the volume", "seconds": 3000}]}
    assert got["mesher"] == {"engine": "Tetrahedral or shell mesh", "volume_mesher": "HXT"}      # (never its key)
    assert [d["key"] for d in got["differs"]] == ["base_size_mm"]
    assert got["files"] == [{"kind": "mesh", "label": "bracket_b3.inp", "bytes": 96_400_000, "url": "https://x/1"}]
    bare = details_of({"number": 5, "status": "passed", "facts": {}})
    assert bare == {"build": 5, "status": "passed", "verdict": {"status": "passed"}}, bare


# ---------------------------------------------------------------- the route


@pytest.fixture
def client(fake_ledger, monkeypatch):
    from meshpipeline.api.v1.workspace import builds as B
    from meshpipeline.api.v1.workspace.deps import Part, part_session

    app = FastAPI()
    app.include_router(B.router, prefix="/api/v1")

    async def mine(sid: uuid.UUID) -> Part:
        return Part(session_id=sid, session=None, owner_id="u1", organization_id="")

    from meshpipeline.api.security import owner_dep
    app.dependency_overrides[part_session] = mine
    app.dependency_overrides[owner_dep] = lambda: "u1"
    seen = {"spreads": [], "metrics": [], "outputs": []}

    async def spreads(build):
        seen["spreads"].append(build["number"])
        return {**SPREADS, "build": build["number"]}

    async def metrics(part, n):
        seen["metrics"].append(n)
        return METRICS

    async def outputs(part, build):
        seen["outputs"].append(build["number"])
        return [{"kind": "mesh", "label": "m.inp", "bytes": 10, "url": "https://x/m"}], {}
    monkeypatch.setattr(B, "_spreads", spreads)
    monkeypatch.setattr(B, "_metrics_of", metrics)
    monkeypatch.setattr(B, "_outputs_and_result", outputs)
    c = TestClient(app)
    c.seen = seen
    return c


def _builds(ledger, rows):
    for n, (status, facts) in enumerate(rows, 1):
        BL.reserve_build(SID, parent=None, study_id=None, round=None, started_by="user", worker_mode=None, engine="gmsh")
        ledger.attach_job(SID, n, str(uuid.UUID(int=n)))
        if status != "building":
            BL.finish_build(SID, n, status=status, facts=facts, steps=[], summary="Passed.")


def test_the_route_serves_one_build_against_the_ones_compared(client, fake_ledger):
    _builds(fake_ledger, [("passed", {"base_size_mm": 1.2, "cells": 845000}),
                          ("passed", {"base_size_mm": 1.0, "cells": 1213560, "nodes": 1781902}),
                          ("passed", {"base_size_mm": 1.0, "cells": 2060000})])
    got = client.get(f"/api/v1/parts/{SID}/builds/2/details?vs=1,2,3,x").json()
    assert got["build"] == 2 and got["elements"] == {"count": 1213560, "nodes": 1781902}
    assert got["differs"] == [{"key": "base_size_mm", "label": "Base size", "unit": "mm", "value": 1.0,
                               "others": {"1": 1.2, "3": 1.0}}]
    assert got["measures"][0]["worst"] == 0.177 and got["files"][0]["url"] == "https://x/m"
    alone = client.get(f"/api/v1/parts/{SID}/builds/2/details").json()
    assert "differs" not in alone


def test_a_running_build_reads_no_mesh_and_a_missing_one_is_a_404(client, fake_ledger):
    _builds(fake_ledger, [("passed", {"cells": 10}), ("building", {})])
    got = client.get(f"/api/v1/parts/{SID}/builds/2/details?vs=1")
    assert got.status_code == 200 and "measures" not in got.json() and "elements" not in got.json()
    assert client.seen["spreads"] == [] and client.seen["metrics"] == []
    miss = client.get(f"/api/v1/parts/{SID}/builds/9/details")
    assert miss.status_code == 404 and miss.json()["detail"] == "This part has no build #9."
