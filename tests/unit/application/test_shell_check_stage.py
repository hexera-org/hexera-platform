# Responsibility: Verify that a shell is meshed ONLY when the user's words ask for one (SHSTAGE-2..5): plain "FEA"
# is a solid with no shell view, no shell check and nothing said; "shell", "mid-surface" and the element names are a
# shell, its check started, its mid-surface drawn; a shell asked for on a part that cannot be one (a chunky block, a
# triangle file) is a solid with a one-sentence reason. The shell check runs in a child process on small synthetic
# parts (a T-joint: all shell; a plate with a 30 mm boss: mixed; a block: solid).
# Boundaries: an in-memory object store; the real extraction (cad/midsurface) on parts that take under a second.
# Every word reader here is a kept route's (re-audit 3 tests R11): the shell check reads the user's words only on a part
# no Opus path owns (owned=False, as the caller's engineer_chat.owns reads it); on Opus's part view_for and
# start_if_asked read none (the twins below). A shell asked in a note after Proceed on a triangle file (the old
# TRIANGLES_WHY story) reached no real run and went (R12): a structural 3D part the stage left a solid is Opus's run
# (application/pipeline_run.mesh_as_for_run reads no note there), and a settled shell reads no note.
from __future__ import annotations

import base64
import json
import time
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.application import shell_check as sc
from meshpipeline.contracts import object_storage

SID = "5e55-1011"
CAD = {"source_format": "step", "validity": {"kind": "brep"}, "scale_to_m": 0.001}


class _Store:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]

    def upload_file(self, *, local_path, object_key, **_):
        self.objects[object_key] = Path(local_path).read_bytes()


@pytest.fixture
def store(monkeypatch):
    s = _Store()
    monkeypatch.setattr(object_storage, "get_object_store", lambda: s)
    return s


@pytest.fixture(scope="module")
def parts(tmp_path_factory):
    """Each synthetic part's shell check, as the worker runs it: (shell.json, overlay.json)."""
    from tests import shell_fixtures as sf

    from meshpipeline.cad import shell_preview

    root = tmp_path_factory.mktemp("shell_parts")
    out = {}
    for name, shape in (("tjoint", sf.t_joint()), ("boss", sf.plate_with_boss()), ("block", sf.chunky_block())):
        step = sf.write_step(shape, root / f"{name}.step")
        assert shell_preview.main([str(step), str(root / name), "1.0"]) == 0
        out[name] = (json.loads((root / name / "shell.json").read_text()),
                     json.loads((root / name / "overlay.json").read_text()), step)
    return out


def _ready(summary, scale=0.001):
    return {"status": sc.READY, "scale_to_m": scale, "summary": summary}


SHELL = {"value": "shell", "by": "table"}


def test_the_drawing_holds_the_mid_surface_with_each_wall(parts):
    rec, drawn, _ = parts["tjoint"]
    xyz = np.frombuffer(base64.b64decode(drawn["xyz"]), dtype=np.float32).reshape(-1, 3)
    tri = np.frombuffer(base64.b64decode(drawn["tri"]), dtype=np.uint32).reshape(-1, 3)
    wall = np.frombuffer(base64.b64decode(drawn["wall"]), dtype=np.float32)
    assert len(tri) == drawn["triangles"] == len(wall) > 0 and tri.max() < len(xyz)
    # the T-joint: a 5 mm plate and a 4 mm web, every triangle carries one of them
    assert set(np.round(wall, 3)) == {4.0, 5.0} and (drawn["t_min"], drawn["t_max"]) == (4.0, 5.0)
    assert rec["bodies"][0]["verdict"] == "shell"
    # no Auto: the check no longer measures a shell + solid recommendation
    assert "mixed_auto" not in rec


@pytest.mark.parametrize("words", ["FEA", "Static FEA of this bracket, 40k elements", "stress testing",
                                   "Modal analysis, solid mesh please"])
def test_plain_fea_is_a_solid_with_no_shell_view(parts, words):
    """(a) The words alone decide: plain FEA - even on a part that is all plate - is a solid, as before shell
    existed. No view, nothing settled, nothing said in the declaration."""
    rec, drawn, _ = parts["tjoint"]
    msgs = [{"role": "user", "content": words}]
    assert not sc.wants_shell({}, msgs)
    assert sc.shell_view(_ready(sc.summarise(rec, drawn)), CAD, sc.said_of({}, msgs)) is None
    settled = sc.settle(None)
    assert settled == {"mesh_as": "solid", "picked": "", "by": "", "why": ""}
    assert sc.declaration_words(settled) == ""


@pytest.mark.parametrize("words", ["FEA, shell meshing", "please do a mid-surface mesh", "midsurface model",
                                   "CQUAD4 plate elements", "Abaqus S4 shells", "Ansys SHELL181", "2D elements"])
def test_shell_words_are_a_shell(parts, words):
    """(b)/(c) "shell", "mid-surface" and the solvers' element names are a shell: the view says it, the
    mid-surface's legend is served, and Proceed settles a shell."""
    rec, drawn, _ = parts["tjoint"]
    msgs = [{"role": "user", "content": words}]
    assert sc.wants_shell({}, msgs), words
    view = sc.shell_view(_ready(sc.summarise(rec, drawn)), CAD, sc.said_of({}, msgs))
    assert view["mesh_as"] == "shell" and view["said_words"] == sc.SAID_SHELL and view["reason"] == ""
    assert view["label"] == sc.SHELL_LABEL and view["overlay"] and view["legend_mm"] == [4.0, 5.0]
    assert "options" not in view and "recommend" not in view and "default" not in view
    settled = sc.settle(view)
    assert settled == {"mesh_as": "shell", "picked": "shell", "by": "words", "why": sc.SAID_SHELL}
    assert sc.declaration_words(settled).startswith("Meshed as: a shell")


def test_the_latest_word_stands_and_a_later_shell_counts():
    """A shell asked for in a later message (a note after the check) is a shell; taken back later, a solid."""
    named = {"mesh_as_words": {"value": "", "by": "", "why": "no mesh-as words"}}
    first = [{"role": "user", "content": "FEA of my bracket"}]
    assert not sc.wants_shell(named, first)
    later = first + [{"role": "assistant", "content": "Shell or solid?"}, {"role": "user", "content": "make it a shell"}]
    assert sc.wants_shell(named, later)
    back = later + [{"role": "user", "content": "actually a solid mesh"}]
    assert not sc.wants_shell(named, back)
    # the naming's own reading (the model's, for a paraphrase) stands when no later message says either
    assert sc.wants_shell({"mesh_as_words": {"value": "shell", "by": "model"}}, first)


def test_a_mixed_part_asked_as_a_shell_is_a_shell_and_says_what_is_not_in_it(parts):
    """A plate with a thick boss, asked for as a shell: a shell, the boss listed as kept as solid elements in the same
    mesh (MIXED-15: one mixed body MIXED-12 will try to keep whole; before, "not in this shell mesh")."""
    rec, drawn, _ = parts["boss"]
    view = sc.shell_view(_ready(sc.summarise(rec, drawn)), CAD, SHELL)
    assert view["mesh_as"] == "shell"
    # MIXED-15 (SHSTAGE-9 when the join is not tried): first the totals and what if the join fails, then the boss
    head, row = view["not_shelled"]
    assert head["kind"] == "solid_head" and head["id"] == "" and head["words"] == view["reason"]
    assert view["reason"].startswith("1 thick region (about 30 x 30 x 30 mm, 26% of the part's volume) is kept as solid elements in the same mesh.")
    assert view["reason"].endswith("If it cannot be joined to the shell, it is left out and the result says so.")
    assert row["id"] == "S1" and row["kind"] == "solid"
    assert row["words"] == ("A thick region of the part (5 faces, about 30 x 30 x 30 mm, 26% of the part's "
                            "volume) is kept as solid elements: it is 30 mm thick or more, too thick for a shell.")
    assert row["at_mm"] == pytest.approx([100.0, 50.0, 22.0], abs=0.5)
    assert sc.settle(view)["mesh_as"] == "shell"


def test_shell_asked_on_a_chunky_part_is_a_solid_with_the_plain_reason(parts):
    """(d) A 50 x 40 x 30 block asked for as a shell: a solid, said in one sentence with the measured wall; the
    shell's list and legend are not shown. Never a refusal."""
    rec, drawn, _ = parts["block"]
    view = sc.shell_view(_ready(sc.summarise(rec, drawn)), CAD, SHELL)
    assert view["mesh_as"] == "solid" and view["label"] == "Solid"
    assert view["reason"].startswith("You asked for a shell, but this part has no plate or thin wall to make one from (")
    assert "30 mm thick" in view["reason"] and view["reason"].endswith("), so it is meshed as a solid.")
    assert view["reason"].count(". ") == 0                                 # one sentence
    assert "not_shelled" not in view and "overlay" not in view and view["measuring_words"] == ""
    settled = sc.settle(view)
    assert settled == {"mesh_as": "solid", "picked": "shell", "by": "words", "why": view["reason"]}
    assert sc.declaration_words(settled) == f"Meshed as: a solid. {view['reason']}"
    # with no measured detail: the plain sentence
    plain = {"bodies": [{"body": "Part_1", "verdict": "solid"}],
             "solid_regions": [{"body": "Part_1", "whole": True, "why": "no wall is thin against its size"}]}
    assert sc.shell_view(_ready(plain), CAD, SHELL)["reason"] == sc.NOTHING_TO_SHELL


def test_open_edges_are_listed_and_marked_on_a_said_shell():
    summary = {"bodies": [{"body": "Part_1", "verdict": "shell"}], "share": 1.0, "t_min_mm": 2.0, "t_max_mm": 2.0,
               "solid_regions": [], "open_edges": 3, "open_places": [{"at_mm": [1, 2, 3]}, {"at_mm": [4, 5, 6]}],
               "open_at_mm": [[1, 2, 3], [4, 5, 6], [4, 5, 7]], "overlay": True}
    view = sc.shell_view(_ready(summary), CAD, SHELL)
    assert view["mesh_as"] == "shell"
    words = [r["words"] for r in view["not_shelled"]]
    assert words[0] == "The plates do not meet at 2 places: shown in red. A shell mesh has a gap there."
    assert [r["id"] for r in view["not_shelled"]] == ["", "O1", "O2"] and view["open_edges"] == 3


def test_proceed_while_measuring_is_still_a_shell():
    """Proceed before the check lands: the said shell is settled now, and the run makes it itself."""
    view = sc.shell_view({"status": sc.MEASURING, "started_at": time.time()}, CAD, SHELL)
    assert view["state"] == "measuring" and view["measuring_words"] == sc.MEASURING_WORDS
    assert sc.settle(view)["mesh_as"] == "shell"
    # a check that never came back is read as stopped, and said: still a shell (the run extracts it)
    stale = sc.shell_view({"status": sc.MEASURING, "started_at": time.time() - sc.STALE_AFTER_S - 5}, CAD, SHELL)
    assert stale["state"] == "unavailable" and stale["mesh_as"] == "shell" and "took longer" in stale["reason"]
    # not started yet: measuring
    assert sc.shell_view(None, CAD, SHELL)["state"] == "measuring"


def test_a_triangle_file_asked_as_a_shell_is_a_solid_and_says_why():
    stl = {"source_format": "stl", "validity": {"kind": "triangles"}}
    view = sc.shell_view(None, stl, SHELL)
    assert view["state"] == "unavailable" and view["mesh_as"] == "solid" and view["reason"] == sc.TRIANGLES_WHY
    assert sc.settle(view) == {"mesh_as": "solid", "picked": "shell", "by": "words", "why": sc.TRIANGLES_WHY}


def test_a_unit_corrected_after_the_check_rereads_its_lengths(parts):
    rec, drawn, _ = parts["boss"]
    view = sc.shell_view(_ready(sc.summarise(rec, drawn), scale=0.001), {**CAD, "scale_to_m": 0.0254}, SHELL)
    assert view["scale"] == pytest.approx(25.4)
    assert view["t_min_mm"] == pytest.approx(4.0 * 25.4) and "762 mm thick or more" in view["not_shelled"][1]["words"]
    # SHSTAGE-9: the sizes of what is left out are re-read too (the shares have no unit)
    assert "about 762 x 762 x 762 mm" in view["not_shelled"][1]["words"]
    assert view["reason"].startswith("1 thick region (about 762 x 762 x 762 mm, 26% of the part's volume)")


def test_the_worker_runs_it_in_a_child_process_and_stores_it(parts, store, monkeypatch):
    _rec, _drawn, step = parts["tjoint"]
    monkeypatch.setattr(sc, "_cad_of", lambda stored, interpretation, work: (step, 1.0))
    store.objects[f"sessions/{SID}/geometry_check/scout.json"] = json.dumps({"status": "ready", "facts": CAD}).encode()
    assert sc.run_shell_check(session_id=SID) == {"status": "ready"}
    status = sc.read_status(SID)
    assert status["status"] == "ready" and status["summary"]["bodies"] == [{"body": "Part_1", "verdict": "shell"}]
    for name in (sc.RECORD_FILE, sc.SURFACE_FILE, sc.OVERLAY_FILE):
        assert f"sessions/{SID}/geometry_check/{name}" in store.objects
    assert sc.view_for(SID, CAD, owned=False) is None                     # nothing said: no shell view
    shelled = sc.view_for(SID, CAD, [{"role": "user", "content": "shell mesh"}], owned=False)
    assert shelled["mesh_as"] == "shell" and shelled["overlay"]
    # on Opus's part the same words draw nothing: shell or solid is Opus's call
    assert sc.view_for(SID, CAD, [{"role": "user", "content": "shell mesh"}], owned=True) is None


def test_a_check_that_cannot_run_is_unavailable_and_the_shell_is_still_meshed(store, monkeypatch):
    def _boom(*a):
        raise ValueError("not a CAD file")
    monkeypatch.setattr(sc, "_cad_of", _boom)
    store.objects[f"sessions/{SID}/geometry_check/scout.json"] = json.dumps({"status": "ready", "facts": CAD}).encode()
    assert sc.run_shell_check(session_id=SID) == {"status": "unavailable"}
    view = sc.view_for(SID, CAD, [{"role": "user", "content": "shell mesh"}], owned=False)
    assert view["state"] == "unavailable" and view["mesh_as"] == "shell"
    assert view["reason"].startswith("The mid-surface could not be drawn here (the part could not be read for it")


def test_start_marks_it_measuring_and_hands_it_to_the_worker(store, monkeypatch):
    from meshpipeline.contracts import geometry_check as seam

    got = []
    seam.set_shell_check_enqueuer(lambda **kw: got.append(kw))
    try:
        assert sc.start(SID, "alice", facts=CAD, interpretation=None)
    finally:
        seam.set_shell_check_enqueuer(None)
    assert got == [{"session_id": SID, "owner_id": "alice", "interpretation": None}]
    assert sc.read_status(SID)["status"] == sc.MEASURING
    # nothing set up to run it: said, never measuring forever
    assert not sc.start(SID, "alice", facts=CAD, interpretation=None)
    assert sc.read_status(SID)["status"] == sc.UNAVAILABLE
    # a triangle file is not checked
    assert not sc.start(SID, "alice", facts={"source_format": "stl"}, interpretation=None)


def test_the_check_starts_only_when_a_shell_was_asked_for(store):
    """(a)/(b) No worker time on a plain FEA part: the check starts only for a said shell, once, and only after the
    FEA naming stored its reading - a shell asked for after the naming starts it then."""
    from meshpipeline.contracts import geometry_check as seam

    got = []
    seam.set_shell_check_enqueuer(lambda **kw: got.append(kw) or True)
    named = {**CAD, "mesh_as_words": {"value": "", "by": "", "why": "no mesh-as words"}}
    try:
        assert not sc.start_if_asked(SID, "alice", facts=named, messages=[{"role": "user", "content": "FEA"}],
                                    owned=False)
        assert got == [] and sc.read_status(SID) is None
        # before the naming: the naming itself starts it
        assert not sc.start_if_asked(SID, "alice", facts=CAD, messages=[{"role": "user", "content": "shell"}],
                                    owned=False)
        later = [{"role": "user", "content": "FEA"}, {"role": "user", "content": "mesh it as a shell please"}]
        # on Opus's part the same words start nothing: they are Opus's to read
        assert not sc.start_if_asked(SID, "alice", facts=named, messages=later, owned=True) and got == []
        assert sc.start_if_asked(SID, "alice", facts=named, messages=later, owned=False)
        assert len(got) == 1 and sc.read_status(SID)["status"] == sc.MEASURING
        # once
        assert not sc.start_if_asked(SID, "alice", facts=named, messages=later, owned=False) and len(got) == 1
    finally:
        seam.set_shell_check_enqueuer(None)


def test_the_background_check_is_unseen_on_the_stage(store):
    """The BACKGROUND MID-SURFACE (8 Dec) is unseen unless a shell is said (view_for). Which namings
    start it - a part the older FEA route answers, never Opus's - is tested on the naming itself
    (test_older_routes_fea_sizing)."""
    assert sc.view_for(SID, {}, [], owned=False) is None   # (nothing on the stage for a part no shell was said for)


def test_the_confirmed_choice_is_read_into_the_run(store):
    assert sc.confirmed_choice(SID)[0] == "solid"
    store.objects[f"sessions/{SID}/geometry_check/confirmed.json"] = json.dumps({"fea_mesh_as": "shell"}).encode()
    assert sc.confirmed_choice(SID)[0] == "shell"
    store.objects[f"sessions/{SID}/geometry_check/confirmed.json"] = json.dumps({"fea_mesh_as": "mixed"}).encode()
    assert sc.confirmed_choice(SID)[0] == "mixed"
    store.objects[f"sessions/{SID}/geometry_check/confirmed.json"] = json.dumps({"fea_mesh_as": "beam"}).encode()
    assert sc.confirmed_choice(SID)[0] == "solid"
    assert sc.confirmed_choice("")[0] == "solid"
    # a shell asked for in a request-card note after Proceed is a shell...
    store.objects[f"sessions/{SID}/geometry_check/confirmed.json"] = json.dumps({"fea_mesh_as": "solid"}).encode()
    assert sc.confirmed_choice(SID, [{"text": "mesh it as a shell"}])[0] == "shell"
    assert sc.confirmed_choice(SID, [{"text": "40k elements"}])[0] == "solid"
    # ...unless the stage already found the shell asked for could not be made
    store.objects[f"sessions/{SID}/geometry_check/confirmed.json"] = json.dumps(
        {"fea_mesh_as": "solid", "fea_mesh_as_picked": "shell (words)"}).encode()
    assert sc.confirmed_choice(SID, [{"text": "mesh it as a shell"}])[0] == "solid"
