"""Proceed gives a run Opus's flow: openings confirmed before Opus set a flow around the part never reach it (22 Dec: a
propeller failed twice on an inlet and six outlets left from its part check)."""
from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from meshpipeline.application import card_press as CP
from meshpipeline.application import engineer_chat as EC
from meshpipeline.persistence.repositories.session_repository import SessionRepository

PORTS = [{"name": "inlet", "type": "inlet"}, {"name": "outlet_4", "type": "outlet"}, {"name": "wall", "type": "wall"}]


def _go(monkeypatch, *, flow, opus=True, record=True, patches=PORTS, kind="fluid-domain"):
    row = SimpleNamespace(id=uuid.uuid4(), intake_patches=list(patches), input_kind=kind, messages=[])
    put, commits = [], []

    class Store:
        def upload_file(self, *, local_path, object_key, content_type):
            put.append(json.loads(Path(local_path).read_text()))

    @asynccontextmanager
    async def db():
        async def commit():
            commits.append(1)
        yield SimpleNamespace(commit=commit)

    async def get(self, _db, _sid):
        return row
    monkeypatch.setattr(CP, "_opus", lambda s: opus)
    monkeypatch.setattr(EC, "set_flow", lambda s: flow)
    monkeypatch.setattr(CP, "_store_json", lambda k: {"flow": "internal", "openings": [{"name": "inlet"}], "unit": "mm",
                                                      "patches": PORTS, "input_kind": kind} if record else None)
    monkeypatch.setattr("meshpipeline.contracts.object_storage.get_object_store", lambda: Store())
    monkeypatch.setattr(SessionRepository, "get_internal", get)
    return asyncio.run(CP._settle_flow(row, db_factory=db)), row, put, commits


@pytest.mark.parametrize("record", [True, False])
def test_openings_go_when_opus_flows_around_the_part(monkeypatch, record):
    done, row, put, commits = _go(monkeypatch, flow="external", record=record)
    assert done and row.intake_patches == [] and row.input_kind == "body-surface" and commits
    if record:
        assert put[0]["flow"] == "external" and put[0]["openings"] == put[0]["patches"] == [] and put[0]["unit"] == "mm"


@pytest.mark.parametrize("case", [{"flow": "internal"}, {"flow": ""}, {"flow": "external", "opus": False},
                                  {"flow": "external", "patches": []}])
def test_nothing_else_is_touched(monkeypatch, case):
    before = case.get("patches", PORTS)
    done, row, put, commits = _go(monkeypatch, **case)
    assert not done and row.intake_patches == before and not put and not commits
