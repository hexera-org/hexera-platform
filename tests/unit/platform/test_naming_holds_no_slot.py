# Responsibility: Verify a geometry naming asked for while its part is still being measured holds no worker slot: it is left on the
#   session and queued by the scout's end, whichever of the two comes first (23 Dec: it slept in one of the worker's two slots, and
#   another user's part stood in the queue for minutes).
from __future__ import annotations

import json

import pytest
from tests.object_store_double import InMemoryObjectStore

from meshpipeline.adapters.pipeline_execution import celery as tasks
from meshpipeline.application import engineer_part, geometry_reuse
from meshpipeline.application import geometry_check as gc
from meshpipeline.contracts import geometry_check as port
from meshpipeline.contracts import object_storage

SID = "11111111-1111-1111-1111-111111111111"
ASKED = {"owner_id": "o", "purpose_text": "air through it", "interpretation": {"scale_to_metres": 0.001}}
FACTS = {"input_kind": "solid-body", "size_mm": [1.0, 1.0, 1.0], "scale_to_m": 0.001}


@pytest.fixture()
def world(monkeypatch):
    store, queued, named = InMemoryObjectStore(), [], []
    object_storage.set_object_store(store)
    port.set_naming_enqueuer(lambda **kw: queued.append(kw))
    monkeypatch.setattr(gc, "_name", lambda **kw: named.append(kw) or {"status": "ready"})
    monkeypatch.setattr(gc, "keep_early_face_map", lambda *a: False)
    monkeypatch.setattr(geometry_reuse, "remember_scout", lambda *a: None)
    monkeypatch.setattr(engineer_part, "queue_preread", lambda *a: True)
    monkeypatch.setattr(gc, "read_opus_stage", lambda sid: {})
    yield type("World", (), {"store": store, "queued": queued, "named": named})
    port.set_naming_enqueuer(None)
    object_storage.set_object_store(None)


def _scout_ends(monkeypatch, result):
    monkeypatch.setattr(gc, "_scout", lambda **k: dict(result))
    return gc.run_geometry_check(session_id=SID, owner_id="o", source={"sha256": "a" * 64}, interpretation=None)


@pytest.mark.parametrize("measuring", [{"status": gc.STATUS_PENDING}, {"status": gc.STATUS_SCOUTED, "preview": gc.PREVIEW_RUNNING}])
def test_it_ends_at_once_and_the_scouts_end_queues_it(world, monkeypatch, measuring):
    gc.write_status(SID, **measuring)
    gc.mark_naming_requested(SID, ASKED["purpose_text"])
    old = json.loads(world.store.get_bytes(object_key=gc.check_object_key(SID, "naming.json")))
    gc._store_json(gc.check_object_key(SID, "naming.json"), {**old, "requested_at": 5.0})
    assert tasks.name_geometry(session_id=SID, **ASKED) == {"status": gc.STATUS_PENDING, "named": False, "waits": True}
    assert not world.named and not world.queued
    _scout_ends(monkeypatch, {"status": gc.STATUS_SCOUTED, "facts": FACTS})
    assert world.queued == [{"session_id": SID, **ASKED}]
    assert gc.naming_requested(SID)["requested_at"] > 5.0, "its clock begins when it is queued"
    assert tasks.name_geometry(**world.queued[0]) == {"status": "ready"} and len(world.named) == 1
    _scout_ends(monkeypatch, {"status": gc.STATUS_SCOUTED, "facts": FACTS})
    assert len(world.queued) == 1, "queued once"


def test_a_part_that_is_measured_is_named_at_once(world):
    gc.write_status(SID, gc.STATUS_SCOUTED, facts=FACTS)
    assert tasks.name_geometry(session_id=SID, **ASKED) == {"status": "ready"} and world.named


def test_a_measuring_that_ends_while_it_is_left_is_not_missed(world, monkeypatch):
    gc.write_status(SID, gc.STATUS_PENDING)
    real = gc._store_json

    def lands(key, value):
        real(key, value)
        if key.endswith(gc.NAMING_WAITS):
            gc.write_status(SID, gc.STATUS_SCOUTED, facts=FACTS)
    monkeypatch.setattr(gc, "_store_json", lands)
    assert tasks.name_geometry(session_id=SID, **ASKED) == {"status": "ready"} and world.named
    # it is named: the next check of this conversation does not name with those words again
    _scout_ends(monkeypatch, {"status": gc.STATUS_SCOUTED, "facts": FACTS})
    assert world.queued == []


def test_a_measuring_whose_end_took_it_names_it_once(world, monkeypatch):
    gc.write_status(SID, gc.STATUS_PENDING)
    real = gc._store_json

    def lands(key, value):
        real(key, value)
        if key.endswith(gc.NAMING_WAITS):
            _scout_ends(monkeypatch, {"status": gc.STATUS_SCOUTED, "facts": FACTS})
    monkeypatch.setattr(gc, "_store_json", lands)
    assert tasks.name_geometry(session_id=SID, **ASKED)["waits"] and not world.named
    assert world.queued == [{"session_id": SID, **ASKED}]


def test_there_is_nothing_to_name_after_a_measuring_that_failed_or_a_request_taken_back(world, monkeypatch):
    gc.write_status(SID, gc.STATUS_PENDING)
    tasks.name_geometry(session_id=SID, **ASKED)
    _scout_ends(monkeypatch, {"status": gc.STATUS_FAILED, "reason": "no part in it"})
    gc.write_status(SID, gc.STATUS_PENDING)
    tasks.name_geometry(session_id=SID, **ASKED)
    gc.clear_naming_request(SID)
    _scout_ends(monkeypatch, {"status": gc.STATUS_SCOUTED, "facts": FACTS})
    assert world.queued == []


def test_scout_still_running_reads_the_stored_check(monkeypatch):
    monkeypatch.setattr(gc, "read_check", lambda sid: None)
    assert gc.scout_still_running("s") is True
    monkeypatch.setattr(gc, "read_check", lambda sid: {"status": gc.STATUS_PENDING})
    assert gc.scout_still_running("s") is True
    monkeypatch.setattr(gc, "read_check", lambda sid: {"status": gc.STATUS_SCOUTED, "proposal": {}})
    monkeypatch.setattr(gc, "is_preview", lambda st: False)
    assert gc.scout_still_running("s") is False
