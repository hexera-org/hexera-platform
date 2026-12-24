# Responsibility: Verify what Opus is told, and told to say, while the part is still being read (Areen, 19 Dec): the
# step its reading is at, since when and what the file holds, never a time that is left; the turn carries it only while the
# part is unread, and the guidance says what to say (and never "I'll read this").
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from meshpipeline.application import engineer_part as EP
from meshpipeline.application import geometry_progress as GP
from meshpipeline.engineer import kept_reading as KEPT
from meshpipeline.engineer import part_input as PI
from meshpipeline.engineer import prompts as PR
from meshpipeline.engineer.session import EngineerSession

SHA = "a" * 64
SRC = {"source_id": "s1", "original_filename": "bracket.step", "size_bytes": 4_000_000}


@pytest.fixture
def store(monkeypatch):
    from tests.object_store_double import InMemoryObjectStore

    from meshpipeline.contracts import object_storage

    s = InMemoryObjectStore()
    object_storage.set_object_store(s)
    monkeypatch.setattr(EP, "_sha", lambda source: SHA if source else "")
    monkeypatch.setattr(EP, "_stored_check", lambda sid: None)
    monkeypatch.setattr(GP, "read_progress", lambda sid: None)
    yield s
    object_storage.set_object_store(None)


def _marker(store, state, ago, now):
    KEPT.put_marker(store, "s1", {"sha": SHA, "state": state, "since": now - ago, "beat": now})


def _check(faces=None, open_edges=None, open_boundaries=None):
    measured = {k: v for k, v in (("faces", faces), ("open_edges", open_edges)) if v is not None}
    reasons = [{"code": "open_shell", "count": open_boundaries}] if open_boundaries else []
    return {"facts": {"solids": 1, "validity": {"measured": measured, "reasons": reasons}}}


def test_only_what_is_measured_on_this_part_is_said_and_never_a_time_that_is_left(store, monkeypatch):
    """Twice a time made from the file's size was wrong by minutes: "about a minute" for a part read in 10 s, "roughly 3 minutes" with
    the card up 70 s later."""
    now = time.time()
    KEPT.put_marker(store, "s1", {"sha": SHA, "state": "reading", "since": now - 42, "beat": now, "step": "finding its faces",
                                 "step_at": now - 30})
    monkeypatch.setattr(EP, "_stored_check", lambda sid: _check(faces=2076, open_edges=238))
    got = EP.reading_stands("s1", {**SRC, "size_bytes": 40_000_000}, now=now)
    assert got == {"state": "reading", "step": "finding its faces", "elapsed_s": 42.0, "step_s": 30.0,
                   "holds": ["1 body", "2076 faces", "238 open edges (its surface is not closed: it is sewn before it can be read)",
                             "40.0 MB"]}
    said = PI.stands_said(got)
    assert said.startswith("step: finding its faces, for 30 s; it has been going 42 s; the file holds 1 body, 2076 faces, 238 open")
    assert said.endswith("nothing can say how long is left.")
    assert PI.stands_said(None) == "step: starting; nothing can say how long is left."


def test_a_reading_that_waits_says_what_for(store, monkeypatch):
    now = time.time()
    _marker(store, "waits_check", 40.0, now)
    monkeypatch.setattr(GP, "read_progress", lambda sid: {"scout": {"current": GP.MEASURING}})
    got = EP.reading_stands("s1", SRC, now=now)
    assert got["state"] == "waits_check" and got["step"].startswith("waiting on the geometry check (") and got["step_s"] is None
    _marker(store, "queued", 3.0, now)
    assert EP.reading_stands("s1", SRC, now=now)["step"] == "waiting for a free worker"


def test_where_it_stands_never_raises(monkeypatch):
    from meshpipeline.contracts import object_storage

    monkeypatch.setattr(object_storage, "get_object_store", lambda: (_ for _ in ()).throw(OSError("store down")))
    assert EP.reading_stands("s1", SRC)["state"] == "none"


def test_a_chat_turn_on_an_unread_part_carries_where_it_stands(store, monkeypatch, tmp_path):
    _marker(store, "reading", 5.0, time.time())
    monkeypatch.setattr(EP, "_facts_now", lambda sid: (None, {}))
    monkeypatch.setattr(EP, "take_reading", lambda *a, **k: {"state": "running"})
    monkeypatch.setattr(EP, "_understanding", lambda sid: None)
    part = EP.chat_part(tmp_path, "s1", "u1", SRC)
    assert part.reading["state"] == "running" and part.reading["stands"]["elapsed_s"] == pytest.approx(5.0, abs=2)


# ------------------------------------------------------------------------------------------- what Opus is told
class _Scene:
    def summary(self):
        return {"file": {"name": "bracket.step"}}


def _said(state, s_was, stands=None):
    me = SimpleNamespace(part_reading={"state": state, **({"stands": stands} if stands else {})},
                         s={"part_reading": s_was})
    return EngineerSession._reading_said(me, _Scene())


def test_the_turn_is_told_where_the_reading_stands_only_while_the_part_is_unread(store, monkeypatch):
    now = time.time()
    _marker(store, "reading", 12.0, now)
    monkeypatch.setattr(EP, "_stored_check", lambda sid: _check(faces=100, open_edges=238))
    told = _said("running", "done", EP.reading_stands("s1", SRC, now=now))
    assert "STILL BEING READ" in told and "bracket.step" in told
    assert "238 open edges" in told and "going 12 s" in told
    # a part read all along: nothing of it; once it lands, the plan in one message
    assert _said("done", "done") == ""
    landed = _said("done", "running")
    assert "HAS BEEN READ" in landed and "STILL BEING READ" not in landed and "238 open edges" not in landed
    assert "ONE message" in landed and "card" in landed and "answer anything the user said" in landed
    # nothing known of it: the step it is at is still given
    assert "step: starting" in _said("running", "done")


def test_the_guidance_says_what_to_say_and_forbids_ill_read_this():
    running = PI.READING_SAID["running"]
    for text in (running, " ".join(PR.ENGINEER.split())):
        assert "I'll read this" in text and ("Never say \"I'll read this\"" in text or "never \"I'll read this\"" in text)
        assert "still reading" in text and "how long it has been going" in text and "how long it will take" in text
        assert "never ask them to send anything" in text.lower() or "never ask them to" in text.lower()
        assert "cannot see" in text
    assert "as soon as it is read" in running and "BY ITSELF" in running
    # where it stands is formatted into it, never a stray brace left
    out = running.format(known=json.dumps({"a": 1}), why="", stands="x.")
    assert "{" not in out.replace('{"a": 1}', "")


def test_a_size_disagreement_is_a_plain_fact_not_my_reading():
    """clean-out re-audit 8, end_to_end R10: the line Opus reads is a fact about the engineer's reading ("my" was
    code speaking as Opus)."""
    got = PI.agreement([0, 0, 0, 100, 50, 10], [0, 0, 0, 80, 50, 10])
    assert got["agrees"] is False
    assert got["says"].startswith("The engineer's reading of the part's size (100 x 50 x 10 mm)")
    assert "My " not in got["says"] and "my " not in got["says"]
    assert "says" not in PI.agreement([0, 0, 0, 100, 50, 10], [0, 0, 0, 100, 50, 10])
