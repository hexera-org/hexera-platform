# Responsibility: Verify that a user can stop the reading of a part (Areen, 22 Dec): the mark, the workers asked, both records
#   closed with the way on, a queued task that never begins, and the part read again when asked.
# Boundaries: the store is in memory and the workers are stood in for.
from __future__ import annotations

import json

import pytest

from meshpipeline.application import card_press as CP
from meshpipeline.application import geometry_check as GC
from meshpipeline.application import reading_stop as RS
from meshpipeline.contracts import geometry_check as port
from meshpipeline.contracts import object_storage as OS
from meshpipeline.engineer import kept_reading as KEPT

SID = "11111111-1111-1111-1111-111111111111"


class Store:
    def __init__(self):
        self.kept: dict[str, bytes] = {}

    def exists(self, *, object_key):
        return object_key in self.kept

    def get_bytes(self, *, object_key):
        if object_key not in self.kept:
            raise OS.ObjectNotFound(object_key)
        return self.kept[object_key]

    def upload_file(self, *, local_path, object_key, content_type=None, **_):
        self.kept[object_key] = open(local_path, "rb").read()

    def delete_object(self, *, object_key):
        self.kept.pop(object_key, None)

    def put(self, key, value):
        self.kept[key] = json.dumps(value).encode()


@pytest.fixture
def store(monkeypatch):
    s = Store()
    monkeypatch.setattr(OS, "get_object_store", lambda: s)
    monkeypatch.setattr(GC, "_store_json", s.put)
    asked = []
    s.asked = asked
    port.set_reading_stopper(lambda sid: asked.append(sid) or 2)
    yield s
    port.set_reading_stopper(None)


def test_stop_ends_the_work_and_says_so_on_both_records(store):
    GC.write_status(SID, GC.STATUS_PENDING, soft_limit_s=600, hard_limit_s=660)
    KEPT.put_marker(store, SID, {"sha": "a", "state": "reading", "since": 1.0, "beat": 2.0})
    assert RS.stop(SID) == 2 and store.asked == [SID] and RS.stopped(SID)
    check = GC.read_check(SID)
    assert (check["status"], check["reason"], check["retry"]) == (GC.STATUS_FAILED, RS.STOPPED, GC.RETRY_SCOUT)
    assert GC.rerun_due(check, check) is None              # never read again by itself
    got = CP.part_reading(SID)
    assert (got["state"], got["why"]) == ("failed", RS.STOPPED)


def test_a_part_already_read_keeps_its_reading(store):
    GC.write_status(SID, GC.STATUS_READY, facts={"bodies": 1})
    KEPT.put_marker(store, SID, {"sha": "a", "state": "done", "since": 1.0})
    RS.stop(SID)
    assert GC.read_check(SID)["status"] == GC.STATUS_READY and KEPT.marker(store, SID)["state"] == "done"


def test_workers_that_cannot_be_asked_do_not_hold_the_user(store):
    def out(sid):
        raise OSError("broker out")
    port.set_reading_stopper(out)
    GC.write_status(SID, GC.STATUS_PENDING)
    assert RS.stop(SID) == 0 and GC.read_check(SID)["reason"] == RS.STOPPED


@pytest.mark.parametrize("task", ["scout_geometry", "name_geometry", "engineer_preread"])
def test_a_task_still_in_the_queue_never_begins(store, task):
    from meshpipeline.adapters.pipeline_execution import celery as tasks
    RS.stop(SID)
    assert getattr(tasks, task)(session_id=SID, owner_id="u", source={}) == {"status": "stopped"}


def test_check_again_reads_the_part_again(store, monkeypatch):
    queued = []
    port.set_scout_enqueuer(lambda **kw: queued.append(kw["session_id"]))
    try:
        GC.write_status(SID, GC.STATUS_PENDING)
        RS.stop(SID)
        assert GC.start_scout(SID, "u", source={}, interpretation=None, where="retry")
        assert not RS.stopped(SID) and queued == [SID] and GC.read_check(SID)["status"] == GC.STATUS_PENDING
    finally:
        port.set_scout_enqueuer(None)
