# Responsibility: A PART IS READ ONCE (23 Dec, Areen: the longest wait after Proceed was the same file read over again): a run
#   goes on with the reading made for its card - the same file by its content, by the same code, in the same unit - waits for
#   one still going on and says the step it is at, and reads the part itself only when there is none: once, in its own unit.
# Boundaries: a store in memory, a small part read by the real gmsh, recorded replies. No model, no network.
# Collaborates with: engineer/kept_reading.py, engines/fea_engineer.py, contracts/attempt_start.py, application/engineer_part.py.
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.engineer.recorded import Recorded, checker_passes, reply

from meshpipeline.contracts import attempt_start as START
from meshpipeline.engineer import kept_reading as KEPT

SID, JOB = "00000000-0000-0000-0000-0000000000aa", "00000000-0000-0000-0000-0000000000bb"
MM = 1e-3


@pytest.fixture
def store():
    from tests.object_store_double import InMemoryObjectStore

    from meshpipeline.contracts import object_storage
    s = InMemoryObjectStore()
    object_storage.set_object_store(s)
    yield s
    object_storage.set_object_store(None)


# ------------------------------------------------------------------------------------------ 1: kept, and found again
@pytest.fixture
def kept(store, tmp_path):
    """A finished reading as the upload's worker leaves it: a scene, the shapes a mesher takes, and its marker."""
    here, upload = tmp_path / "read", tmp_path / "bracket.step"
    upload.write_bytes(b"ISO-10303-21; the user's file")
    scene, work = here / "scene", here / "part_in"
    scene.mkdir(parents=True)
    work.mkdir()
    cad = work / "part.step"
    cad.write_bytes(upload.read_bytes())
    (work / "part.step.opened.brep").write_bytes(b"opened")
    (work / "part.step.opened.json").write_text("{}")
    for name, what in {"scene.json": json.dumps({"diag_mm": 5.0, "loaded": {"unit_to_mm": 1.0}}), "scene.npz": "arrays",
                       "prepared.brep": "prepared", "prepared.json": "{}", "step": "measuring", "fine.log": "no"}.items():
        (scene / name).write_text(what)
    sha = KEPT.file_sha256(upload)
    KEPT.keep_scene(store, SID, scene)
    marker = {"sha": sha, "state": "done", "since": time.time(), "scale_to_m": MM, "reader": KEPT.reader(), "read_as": "cad",
              "file": KEPT.keep_for_the_mesher(store, SID, scene, cad, sha)}
    KEPT.put_marker(store, SID, marker)
    return SimpleNamespace(store=store, sha=sha, upload=upload, scene=scene, cad=cad, marker=marker, run=tmp_path / "run")


def _found(kept, *, doing=None, sleep=None, **changed):
    said: list[str] = []

    async def at(step):
        said.append(step)

    async def no_wait(_s):
        raise AssertionError("it waited")
    asked = {"session_id": SID, "sha": kept.sha, "source": kept.upload, "scale": MM, **changed}
    got = asyncio.run(KEPT.behind_the_card(kept.run, doing=doing or at, sleep=sleep or no_wait, **asked))
    return got, said


def test_a_run_gets_the_scene_the_shapes_and_the_file_it_was_read_from(kept):
    got, said = _found(kept)
    assert not said and got.unit_to_mm == 1.0 and got.scene["diag_mm"] == 5.0
    assert {p.name for p in got.folder.iterdir()} == {"scene.json", "scene.npz", "prepared.brep", "prepared.json"}
    assert got.cad.name == "part.step" and got.cad.read_bytes() == kept.upload.read_bytes()
    assert (got.cad.parent / "part.step.opened.brep").read_bytes() == b"opened"


def test_a_chat_turn_carries_no_shapes(kept, tmp_path):
    assert KEPT.fetch(kept.store, SID, tmp_path / "turn")
    assert {p.name for p in (tmp_path / "turn" / "scene").iterdir()} == {"scene.json", "scene.npz"}


def test_the_file_a_reading_made_of_the_upload_comes_with_it(kept, tmp_path):
    made = kept.cad.with_name("sewn.brep")
    made.write_bytes(b"a solid of its loose faces")
    file = KEPT.keep_for_the_mesher(kept.store, SID, kept.scene, made, kept.sha)
    KEPT.put_marker(kept.store, SID, {**kept.marker, "file": file})
    got, _ = _found(kept)
    assert got.cad.name == "sewn.brep" and got.cad.read_bytes() == made.read_bytes()


@pytest.mark.parametrize("changed", [{"sha": "b" * 64}, {"scale": 1.0}, {"session_id": "another"}, {"session_id": ""}, {"source": ""}])
def test_another_upload_or_unit_is_not_this_reading(kept, changed):
    assert _found(kept, **changed)[0] is None


@pytest.mark.parametrize("marker", [{"reader": "other code"}, {"reader": None}, {"state": "failed"}, {"state": "off"}, {"state": "lost"},
                                    {"state": "queued", "since": time.time() - KEPT.BEAT_LOST_S}, {"state": "waits_check"},
                                    {"read_as": "skin"}, {"file": {}},
                                    {"state": "reading", "beat": 1.0}])
def test_a_reading_that_is_none_is_neither_taken_nor_waited_for(kept, marker):
    KEPT.put_marker(kept.store, SID, {**kept.marker, **marker})
    assert _found(kept)[0] is None


def test_a_run_whose_file_is_no_longer_the_upload_reads_it_itself(kept):
    kept.upload.write_bytes(b"ISO-10303-21; repaired since")
    assert _found(kept)[0] is None


def test_an_archive_that_does_not_open_is_no_reading(kept):
    kept.store._objects[KEPT.keys(SID)[2]] = b"cut short"
    assert _found(kept)[0] is None


def _going_on(kept, *steps):
    """The upload's reading while the run looks at it: one step further at every look, then what `steps` ends with."""
    left = list(steps)

    def next_one():
        if left:
            m = left.pop(0)
            KEPT.put_marker(kept.store, SID, {**kept.marker, "state": "reading", "beat": time.time(), "reader": None, **m})
    next_one()

    async def sleep(_s):
        next_one()
    return sleep


def test_a_reading_still_going_on_is_waited_for_and_its_steps_are_said(kept):
    opening, measuring = {"step": "opening the file"}, {"step": "measuring the walls", "reader": KEPT.reader()}
    got, said = _found(kept, sleep=_going_on(kept, opening, opening, measuring, measuring, kept.marker))
    assert got is not None and said == ["opening the file", "measuring the walls"]


def test_a_reading_that_was_just_asked_for_is_waited_for_too(kept):
    """Its program went away while the user pressed Proceed, and it was put in the queue again: a worker takes it at once."""
    queued, measuring = {"state": "queued", "since": time.time()}, {"step": "measuring the walls"}
    got, said = _found(kept, sleep=_going_on(kept, queued, queued, measuring, kept.marker))
    assert got is not None and said == ["", "measuring the walls"]


@pytest.mark.parametrize("end", [{"beat": 1.0}, {"state": "failed"}, {"state": "queued", "since": 1.0}, {"scale_to_m": 1.0}])
def test_the_wait_ends_when_that_reading_does(kept, end):
    got, said = _found(kept, sleep=_going_on(kept, {"step": "opening the file"}, end))
    assert got is None and said == ["opening the file"]


def test_a_store_away_for_a_moment_does_not_end_the_wait(kept, monkeypatch):
    sleep, real, looks = _going_on(kept, {"step": "opening the file"}, kept.marker), KEPT.marker, []

    def marker(store, session_id):
        looks.append(1)
        if len(looks) == 2:
            raise OSError("the store is not reached")
        return real(store, session_id)
    monkeypatch.setattr(KEPT, "marker", marker)
    assert _found(kept, sleep=sleep)[0] is not None and len(looks) == 3


# ----------------------------------------------------------------------------- 2: the attempt begins when the part is read
def test_what_is_held_is_said_once_and_only_where_it_is_held():
    said = []

    async def opening():
        said.append("begun")

    async def inside():
        # (a run's driver works in a task of its own)
        assert START.waits()
        await START.open_now()
        assert not START.waits()

    async def run():
        assert not START.waits()
        await START.open_now()
        assert START.speaker("the attempt") == "the attempt"
        with START.held(opening, "before it"):
            assert START.speaker("the attempt") == "before it"
            await asyncio.create_task(inside())
            assert not START.waits() and START.speaker("the attempt") == "the attempt"
            await START.open_now()
    asyncio.run(run())
    assert said == ["begun"]


# ------------------------------------------------------------------------------------------------- 3: a whole run's start
class Started:
    """One upload read for its card by the real reader, and an FEA run started on it: what was read, said and opened."""

    def __init__(self, tmp_path: Path, mp, store):
        import meshpipeline.settings.runtime as rtcfg
        from meshpipeline.application import engineer_part as EP
        from meshpipeline.contracts import narration
        from meshpipeline.engineer import ports
        from meshpipeline.engineer.routes.gmsh_fea import GmshFea
        from meshpipeline.engines import fea_engineer as FE
        self.tmp, self.store, self.EP, self.FE = tmp_path, store, EP, FE
        self.cad = _step(tmp_path / "upload.step")
        self.sha = hashlib.sha256(self.cad.read_bytes()).hexdigest()
        self.events: list[str] = []
        self.read: list[float] = []
        mp.setattr(rtcfg, "JOBS_DIR", str(tmp_path / "jobs"))
        mp.setattr(rtcfg, "WORKSPACE_BASE", str(tmp_path / "base"))
        mp.setattr(EP, "_sha", lambda source: self.sha if source else "")
        mp.setattr(EP, "_upload", lambda sid, src: str(self.cad))
        mp.setattr(EP, "_stored_check", lambda sid: {"facts": {"scale_to_m": MM}})
        mp.setattr(EP, "_understanding", lambda sid: None)
        mp.setattr(EP, "bound_unit", lambda sid: None)
        mp.setattr(EP, "_wake", lambda *a, **k: None)
        real = GmshFea.scene

        def scene(route, here):
            self.read.append(route.k)
            return real(route, here)
        mp.setattr(GmshFea, "scene", scene)

        async def asay(publish, text, *, op_id="", quoted=()):
            self.events.append(f"say {text}")
            return True
        mp.setattr(narration, "asay", asay)

        async def narrate(kind, text, **_k):
            self.events.append(f"{kind} {text}")
        self.page = SimpleNamespace(anarrate=narrate)
        self.eng = Recorded([reply(("ask_user", {"question": "Which hole do you mean?"}))])
        mp.setattr(ports, "router_engineer", lambda job_id="", user_id="": self.eng)
        mp.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())

    def upload(self) -> None:
        assert self.EP.preread(session_id=SID, owner_id="u1", source={"source_id": "s1"}, sha=self.sha) == {"state": "done"}
        self.read.clear()

    def build(self, *, as_step: bool = False) -> dict:
        from tests.unit.engineer.test_engineer_live import _Run, _stage
        ws = self.tmp / "base" / JOB / "generation_0" / "attempt_0"
        _stage(self.cad, ws)
        if as_step:                        # (the same solid in metres, in the other format a run is staged in)
            _as_step(ws / "geometry.brep")
        state = {"purpose": "structural", "session_id": SID, "user_notes": [],
                 "geometry": {"ref": {"sha256": self.sha}, "interpretation": {"scale_to_metres": MM}}}

        async def opening():
            self.events.append("the attempt begins")

        async def run():
            with START.held(opening, self.page):
                await self.FE.drive_with(ws, state, job_id=JOB, publish=None, run=_Run(), source_path=str(self.cad),
                                         kind=self.FE.EngineerJob())
        asyncio.run(run())
        self.here = ws / self.FE.ENGINEER_DIR
        assert self.eng.requests, "Opus was not asked"
        return json.loads((self.here / "scene" / "scene.json").read_text())


def _as_step(brep: Path) -> None:
    import gmsh
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.importShapes(str(brep))
        gmsh.model.occ.synchronize()
        gmsh.write(str(brep.with_suffix(".step")))
    finally:
        gmsh.finalize()
    brep.unlink()


def _step(path: Path) -> Path:
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
    w = STEPControl_Writer()
    w.Transfer(BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape(), STEPControl_AsIs)
    w.Write(str(path))
    return path


@pytest.fixture
def started(tmp_path, monkeypatch, store):
    return Started(tmp_path, monkeypatch, store)


def test_a_run_builds_on_the_reading_its_card_was_made_of(started):
    started.upload()
    scene = started.build()
    assert started.read == [], "the part was read again"
    assert scene["box_mm"] == pytest.approx([0, 0, 0, 10, 20, 30], abs=1e-3) and scene["loaded"]["unit_to_mm"] == 1.0
    job = json.loads((started.here / "scene" / "job.json").read_text())
    assert Path(job["cad"]).read_bytes() == started.cad.read_bytes(), "the CAD the scene names is the one this run holds"
    said = json.loads((started.here / "session.json").read_text())["scene_from"]
    assert said["file"] == "upload"
    assert started.events[0] == "the attempt begins"


@pytest.mark.parametrize("as_step", [False, True])
def test_a_part_nobody_has_read_is_read_once_in_its_own_unit(started, as_step):
    scene = started.build(as_step=as_step)
    assert started.read == [1000.0], "read in the staged file's own unit from the start, and once"
    assert scene["box_mm"] == pytest.approx([0, 0, 0, 10, 20, 30], abs=1e-3)
    begins = started.events.index("the attempt begins")
    assert started.events[0] == "read Reading your part" and all(e.startswith("read ") for e in started.events[:begins])


def test_a_run_started_while_the_part_is_read_waits_for_that_reading(started, monkeypatch):
    started.upload()
    done = KEPT.marker(started.store, SID)
    steps = [{"state": "reading", "step": "opening the file"}, {"state": "reading", "step": "measuring wall thickness"}, {}]

    async def sleep(_s):
        KEPT.put_marker(started.store, SID, {**done, "beat": time.time(), **steps.pop(0)})
    asyncio.run(sleep(0))
    real = KEPT.behind_the_card
    monkeypatch.setattr(KEPT, "behind_the_card", lambda *a, **k: real(*a, **k, sleep=sleep))
    started.build()
    assert started.read == [] and not steps
    assert started.events[:3] == ["read Reading your part · opening the file", "read Reading your part · measuring wall thickness",
                                  "the attempt begins"]


def test_a_part_whose_loose_faces_the_run_made_another_solid_of_is_read_here(started, monkeypatch):
    started.upload()
    monkeypatch.setattr(started.FE.EngineerJob, "prepare", lambda self, ws: {"solid_from_faces": 6})
    started.build()
    assert started.read == [1000.0]


def test_the_numbers_a_record_was_talked_about_in_are_matched_to_the_reading(started):
    """The user wrote while only an earlier reading was there: what they asked for goes to the same face of this one."""
    started.upload()
    found = asyncio.run(KEPT.behind_the_card(started.tmp / "look", session_id=SID, sha=started.sha, source=started.cad, scale=MM,
                                             doing=None))
    here = started.tmp / "record"
    (here / "scene").mkdir(parents=True)
    old = json.loads(json.dumps(found.scene))
    (here / "scene" / "scene.json").write_text(json.dumps(old))
    assert started.FE._placed(found, here, {"solid_from_faces": 1}) is None, "the same numbers: nothing to match"
    kept = json.loads((here / "scene" / "scene.json").read_text())
    assert kept["loaded"]["solid_from_faces"] == 1 and (here / "scene" / "scene.npz").exists()
    # ... and one whose faces were counted another way round is given back, for its numbers to be matched
    again = asyncio.run(KEPT.behind_the_card(started.tmp / "look", session_id=SID, sha=started.sha, source=started.cad, scale=MM,
                                             doing=None))
    ids = [f["id"] for f in old["faces"]]
    old["faces"] = [{**f, "id": i} for f, i in zip(old["faces"], reversed(ids), strict=True)]
    (here / "scene" / "scene.json").write_text(json.dumps(old))
    was = started.FE._placed(again, here, {})
    assert [f["id"] for f in was["faces"]] == ids[::-1]


@pytest.mark.parametrize("renumbered", [False, True])
def test_a_build_of_a_study_gets_the_shapes_its_record_has_no_room_for(started, renumbered):
    """Its worker starts from the part's record, which keeps a scene's facts and arrays alone: each build prepared and joined the
    part again. A scene that numbers the part another way gets none of them."""
    from meshpipeline.engineer import record as REC
    talk = started.tmp / "talk"
    (talk / "scene").mkdir(parents=True)
    made = {"prepared.brep": b"prepared", "prepared.json": b"{}", "joined.brep": b"joined", "joined.json": b"{}"}
    started.upload()
    assert started.EP.take_done(talk, SID, {"source_id": "s1"}, MM)
    scene = json.loads((talk / "scene" / "scene.json").read_text())
    scene["loaded"]["join_kept"] = True
    (talk / "scene" / "scene.json").write_text(json.dumps(scene))
    for name, what in made.items():
        (talk / "scene" / name).write_bytes(what)
    KEPT.keep_scene(started.store, SID, talk / "scene")
    KEPT.keep_for_the_mesher(started.store, SID, talk / "scene", started.cad, started.sha)
    here = started.tmp / "worker"
    for p in REC._members(talk):
        (here / p.relative_to(talk)).parent.mkdir(parents=True, exist_ok=True)
        (here / p.relative_to(talk)).write_bytes(p.read_bytes())
    assert not [p for p in (here / "scene").iterdir() if p.name in made], "a record keeps no shape, nor the facts of one"
    if renumbered:
        scene["faces"][0]["id"], scene["faces"][1]["id"] = scene["faces"][1]["id"], scene["faces"][0]["id"]
        (here / "scene" / "scene.json").write_text(json.dumps(scene))
    started.EP.talk_part(here, SID, {"source_id": "s1"})
    got = {n: (here / "scene" / n).read_bytes() for n in made if (here / "scene" / n).exists()}
    assert started.read == [] and got == ({} if renumbered else made)
    assert not [p for p in here.iterdir() if p.name.startswith("tmp")]
