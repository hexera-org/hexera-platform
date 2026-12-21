# Responsibility: Verify what Opus is told, and told to say, while the part is still being read (Areen, 19 Dec): the
# reading's estimate comes from its real progress, past readings or the file's size - never a fixed number - the turn
# context carries it only while the part is unread, and the guidance says what to say (and never "I'll read this").
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from meshpipeline.application import engineer_part as EP
from meshpipeline.application import geometry_progress as GP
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
    EP._put_marker(store, "s1", {"sha": SHA, "state": state, "since": now - ago, "beat": now})


def _check(faces=None, open_edges=None, open_boundaries=None):
    measured = {k: v for k, v in (("faces", faces), ("open_edges", open_edges)) if v is not None}
    reasons = [{"code": "open_shell", "count": open_boundaries}] if open_boundaries else []
    return {"facts": {"solids": 1, "validity": {"measured": measured, "reasons": reasons}}}


def test_the_estimate_comes_from_the_measured_progress_of_the_check_the_reading_waits_on(store, monkeypatch):
    now = time.time()
    _marker(store, "waits_check", 40.0, now)
    # the check has read the file and is measuring it
    progress = {"scout": {"steps": {GP.READING: {"at": now - 40, "end": now - 25}, GP.MEASURING: {"at": now - 25}},
                          "work": {"size_bytes": SRC["size_bytes"]}}}
    monkeypatch.setattr(GP, "read_progress", lambda sid: progress)
    eta = EP.reading_eta("s1", SRC, now=now)
    assert eta["state"] == "waits_check" and eta["basis"] == "measured"
    assert 0.0 < eta["progress"] < 1.0
    assert eta["elapsed_s"] == pytest.approx(40.0)
    assert eta["expected_s"] == pytest.approx(40.0 / eta["progress"], rel=0.01)
    assert eta["remaining_s"] == pytest.approx(eta["expected_s"] - 40.0, abs=0.2)
    assert eta["started_at"] == pytest.approx(now - 40.0)
    # further on, more of it is done and less is left
    later = EP.reading_eta("s1", SRC, now=now + 20)
    assert later["progress"] > eta["progress"]


def test_with_no_progress_and_no_past_readings_no_time_is_said(store):
    """Live walk, 20 Dec (session b18633c2): a 596 kB five-plate STEP was said "about a minute" and read in 10.4 s.
    That number was the check's generous "still working" threshold for the file's size (geometry_progress.soft_limit_s:
    20 + 2/MB + 30 + 4/MB = 53.6 s), not a measured time. With nothing measured, no time is given."""
    now = time.time()
    _marker(store, "reading", 5.0, now)
    eta = EP.reading_eta("s1", {**SRC, "size_bytes": 596_000}, now=now)
    assert eta["basis"] == "none" and eta["expected_s"] is None and eta["remaining_s"] is None
    # (Areen, 21 Dec: never "still being read" with no time: the step and how long it has been going are said)
    said = PI.eta_said(eta)
    assert "step: reading the part's bodies and faces" in said and "it has been going 5 s" in said
    assert "nothing can say how long is left" in said
    assert PI.eta_said(None).startswith("step: starting")
    big = EP.reading_eta("s1", {**SRC, "size_bytes": 40_000_000}, now=now)
    assert big["remaining_s"] is None and any("big file" in w for w in big["why_slow"])


def test_the_five_plate_step_is_estimated_from_like_files_read_before(store, monkeypatch):
    """The reading's own recorded seconds per like file: STEP readings of a few faces give about 10 s for the
    five-plate STEP; slow IGES readings and big STEP readings far from its face count do not set it."""
    now = time.time()
    _marker(store, "reading", 2.0, now)
    step = {"original_filename": "plates.step", "size_bytes": 596_000}
    for faces, seconds in ((24, 8.0), (30, 10.5), (36, 12.0), (28, 9.5)):
        EP._remember_timing(store, seconds, {"faces": faces, "size_bytes": 500_000, "format": "step"})
    for faces in (30, 30, 30):
        EP._remember_timing(store, 120.0, {"faces": faces, "size_bytes": 600_000, "format": "iges"})
    for faces in (3000, 4000, 5000):
        EP._remember_timing(store, 30.0, {"faces": faces, "size_bytes": 9_000_000, "format": "step"})
    monkeypatch.setattr(EP, "_stored_check", lambda sid: _check(faces=30))
    eta = EP.reading_eta("s1", step, now=now)
    assert eta["basis"] == "past_readings" and eta["work"]["format"] == "step"
    assert 8.0 <= eta["expected_s"] <= 12.0, eta
    assert eta["remaining_words"] in ("a few seconds", "under a minute")
    assert "STEP" in eta["basis_words"]


def test_past_readings_give_a_rate_per_face_and_two_parts_get_different_estimates(store, monkeypatch):
    """Never a fixed number: the same past readings, two parts of different face counts, two different estimates."""
    now = time.time()
    _marker(store, "reading", 10.0, now)
    for faces, seconds in ((100, 10.0), (200, 20.0), (400, 40.0), (50, 5.0)):
        EP._remember_timing(store, seconds, {"faces": faces, "size_bytes": 1_000_000})
    got = []
    for faces in (300, 3000):
        monkeypatch.setattr(EP, "_stored_check", lambda sid, faces=faces: _check(faces=faces))
        got.append(EP.reading_eta("s1", SRC, now=now))
    assert [g["basis"] for g in got] == ["past_readings", "past_readings"]
    assert got[0]["expected_s"] == pytest.approx(30.0) and got[1]["expected_s"] == pytest.approx(300.0)
    assert got[0]["remaining_s"] != got[1]["remaining_s"]
    assert "0.1 s per face" in got[1]["basis_words"]
    assert any("many faces" in w for w in got[1]["why_slow"]) and not got[0]["why_slow"]


def test_an_open_part_is_estimated_from_open_parts_and_says_its_open_edges(store, monkeypatch):
    now = time.time()
    _marker(store, "reading", 10.0, now)
    for faces in (100, 100, 100):
        EP._remember_timing(store, 10.0, {"faces": faces})                       # closed: 0.1 s per face
        EP._remember_timing(store, 60.0, {"faces": faces, "open_edges": 50})     # open: 0.6 s per face
    monkeypatch.setattr(EP, "_stored_check", lambda sid: _check(faces=100, open_edges=238))
    eta = EP.reading_eta("s1", SRC, now=now)
    assert eta["expected_s"] == pytest.approx(60.0) and eta["work"]["open_edges"] == 238
    assert any("238 open edges" in w for w in eta["why_slow"])
    monkeypatch.setattr(EP, "_stored_check", lambda sid: _check(faces=100))
    assert EP.reading_eta("s1", SRC, now=now)["expected_s"] == pytest.approx(10.0)


def test_the_checks_own_time_on_the_same_file_is_used_before_the_files_size(store, monkeypatch):
    now = time.time()
    _marker(store, "reading", 10.0, now)
    progress = {"scout": {"steps": {GP.READING: {"at": now - 100, "end": now - 70},
                                    GP.MEASURING: {"at": now - 70, "end": now - 55}}, "ended_at": now - 30}}
    monkeypatch.setattr(GP, "read_progress", lambda sid: progress)
    eta = EP.reading_eta("s1", SRC, now=now)
    assert eta["basis"] == "check_timing" and eta["expected_s"] == pytest.approx(45.0)
    assert eta["remaining_s"] == pytest.approx(35.0) and eta["remaining_words"] == "under a minute"


def test_past_its_estimate_it_gives_no_new_number(store):
    now = time.time()
    _marker(store, "reading", 10_000.0, now)
    for mb in (1_000_000, 2_000_000, 3_000_000):
        EP._remember_timing(store, 10.0, {"size_bytes": mb})
    eta = EP.reading_eta("s1", SRC, now=now)
    assert eta["past_estimate"] and eta["remaining_s"] is None
    assert "no time to give" in PI.eta_said(eta)


def test_a_finished_reading_is_kept_for_the_next_estimate(store, monkeypatch):
    """preread keeps each finished reading's time beside what it read."""
    monkeypatch.setattr(EP, "_stored_check", lambda sid: _check(faces=120, open_boundaries=3))
    monkeypatch.setattr(EP, "_read_and_keep", lambda *a: ({"state": "done", "scale_to_m": 0.001}, {}))
    monkeypatch.setattr(EP, "_scale_now", lambda sid: None)
    monkeypatch.setattr(EP, "_wake_if_asked", lambda *a: None)
    import meshpipeline.application.geometry_reuse as GR
    monkeypatch.setattr(GR, "remember_scene", lambda *a: None)
    assert EP.preread(session_id="s1", owner_id="u1", source=SRC) == {"state": "done"}
    kept = EP._get_json(store, EP.READING_TIMINGS_KEY)["readings"]
    assert len(kept) == 1 and kept[0]["faces"] == 120 and kept[0]["open_boundaries"] == 3
    assert kept[0]["size_bytes"] == SRC["size_bytes"] and kept[0]["seconds"] >= 0
    assert kept[0]["format"] == "step"


def test_the_estimate_never_raises(monkeypatch):
    from meshpipeline.contracts import object_storage

    monkeypatch.setattr(object_storage, "get_object_store", lambda: (_ for _ in ()).throw(OSError("store down")))
    eta = EP.reading_eta("s1", SRC)
    assert eta["state"] == "none" and eta["remaining_s"] is None and eta["basis"] == "none"


def test_a_chat_turn_on_an_unread_part_carries_the_estimate(store, monkeypatch, tmp_path):
    now = time.time()
    _marker(store, "reading", 5.0, now)
    monkeypatch.setattr(EP, "_facts_now", lambda sid: (None, {}))
    monkeypatch.setattr(EP, "take_reading", lambda *a, **k: {"state": "running"})
    monkeypatch.setattr(EP, "_understanding", lambda sid: None)
    for faces, seconds in ((100, 10.0), (200, 20.0), (400, 40.0)):
        EP._remember_timing(store, seconds, {"faces": faces, "format": "step"})
    monkeypatch.setattr(EP, "_stored_check", lambda sid: _check(faces=300))
    part = EP.chat_part(tmp_path, "s1", "u1", SRC)
    assert part.reading["state"] == "running"
    assert part.reading["eta"]["basis"] == "past_readings" and part.reading["eta"]["remaining_s"] > 0


# ------------------------------------------------------------------------------------------- what Opus is told
class _Scene:
    def summary(self):
        return {"file": {"name": "bracket.step"}}


def _said(state, s_was, eta=None):
    me = SimpleNamespace(part_reading={"state": state, **({"eta": eta} if eta else {})},
                         s={"part_reading": s_was})
    return EngineerSession._reading_said(me, _Scene())


def test_the_turn_is_told_the_reading_and_its_estimate_only_while_the_part_is_unread(store, monkeypatch):
    now = time.time()
    _marker(store, "reading", 12.0, now)
    monkeypatch.setattr(EP, "_stored_check", lambda sid: _check(faces=100, open_edges=238))
    eta = EP.reading_eta("s1", SRC, now=now)
    told = _said("running", "done", eta)
    assert "STILL BEING READ" in told and "bracket.step" in told
    assert eta["remaining_words"] in told and "238 open edges" in told and "going 12 s" in told
    # a part read all along: nothing of it; once it lands, the plan in one message
    assert _said("done", "done") == ""
    landed = _said("done", "running")
    assert "HAS BEEN READ" in landed and "STILL BEING READ" not in landed and "238 open edges" not in landed
    assert "ONE message" in landed and "card" in landed and "answer anything the user said" in landed
    # no estimate at all: the step it is at is still given, never a time left of its own
    assert "step: starting" in _said("running", "done")


def test_the_guidance_says_what_to_say_and_forbids_ill_read_this():
    running = PI.READING_SAID["running"]
    for text in (running, " ".join(PR.ENGINEER.split())):
        assert "I'll read this" in text and ("Never say \"I'll read this\"" in text or "never \"I'll read this\"" in text)
        assert "still reading" in text and "roughly how long" in text
        assert "never ask them to send anything" in text.lower() or "never ask them to" in text.lower()
        assert "cannot see" in text
    assert "as soon as it is read" in running and "BY ITSELF" in running
    assert "never invent a time left" in running and "how long it has been going" in running
    # the estimate is formatted into it, never a stray brace left
    out = running.format(known=json.dumps({"a": 1}), why="", eta="x.")
    assert "{" not in out.replace('{"a": 1}', "")


def test_a_size_disagreement_is_a_plain_fact_not_my_reading():
    """clean-out re-audit 8, end_to_end R10: the line Opus reads is a fact about the engineer's reading ("my" was
    code speaking as Opus)."""
    got = PI.agreement([0, 0, 0, 100, 50, 10], [0, 0, 0, 80, 50, 10])
    assert got["agrees"] is False
    assert got["says"].startswith("The engineer's reading of the part's size (100 x 50 x 10 mm)")
    assert "My " not in got["says"] and "my " not in got["says"]
    assert "says" not in PI.agreement([0, 0, 0, 100, 50, 10], [0, 0, 0, 100, 50, 10])
