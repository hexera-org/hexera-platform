# Responsibility: THE BUILDING OPUS HAS EVERYTHING (the_pipeline step 4: "The same Opus builds, with the card, the whole chat
#   and the part's facts"): what the model is given in the first request of a build, read from recorded conversations - a
#   solid, a flow, a study's worker - and what a run does when some of it cannot be read.
# Boundaries: recorded replies, a real gmsh reading of a synthetic part, an object store in memory. No model, no network.
# Collaborates with: engineer/record.py, engineer/session.py, engines/fea_engineer.py, application/study_workers.py,
#   tests/unit/engineer/recorded.py, recorded_run.py.
from __future__ import annotations

import asyncio
import io
import json
import tarfile
from pathlib import Path

import pytest
from tests.unit.engineer.test_engineer_review_3 import _Store

from meshpipeline.artifact_keys import engineer_record_key
from meshpipeline.contracts.object_storage import StorageError
from meshpipeline.engineer import record as REC

SID = "00000000-0000-0000-0000-0000000000aa"
JOB = "00000000-0000-0000-0000-0000000000bb"
ASKED = "Mesh it at 4 mm, and keep the round hole smooth."


class Store(_Store):
    """An object store in memory that is out of reach for its first `away` reads."""

    def __init__(self, away: int = 0):
        super().__init__()
        self.away = away

    def _up(self) -> None:
        if self.away > 0:
            self.away -= 1
            raise StorageError("the store is not reached")

    def exists(self, *, object_key):
        self._up()
        return super().exists(object_key=object_key)

    def get_bytes(self, *, object_key):
        self._up()
        return self.objects[object_key]


def _stored(tmp_path, store, **s) -> None:
    here = tmp_path / "talked"
    here.mkdir(parents=True, exist_ok=True)
    (here / "session.json").write_text(json.dumps({"purpose": "fea", "chat": [], "said": [], **s}))
    away, store.away = store.away, 0
    assert REC.save(here, SID, store=store)
    store.away = away


# ------------------------------------------------------------------------------------------- 1: read, or not to be read
def test_no_record_and_a_record_not_read_are_two_things(tmp_path):
    assert REC.restore(SID, tmp_path / "a", store=Store()) is False
    store = Store(away=1)
    _stored(tmp_path, store, said=[ASKED])
    with pytest.raises(REC.RecordUnread):
        REC.restore(SID, tmp_path / "b", store=store)
    assert not (tmp_path / "b" / "session.json").exists()
    assert REC.restore(SID, tmp_path / "b", store=store)
    assert json.loads((tmp_path / "b" / "session.json").read_text())["said"] == [ASKED]


def test_a_run_waits_for_the_conversation_and_says_so_once(tmp_path):
    store = Store(away=4)
    _stored(tmp_path, store, said=[ASKED])
    told, slept = [], []

    async def tell(words):
        told.append(words)

    async def sleep(s):
        slept.append(s)
    assert asyncio.run(REC.restored(SID, tmp_path / "r", tell=tell, store=store, sleep=sleep))
    assert told == [REC.UNREAD, REC.READ_AGAIN] and slept == list(REC.AGAIN_S[:4])
    # ... a gap of one try is not worth a word, and a part nobody talked about is not waited for
    store.away, told[:] = 1, []
    assert asyncio.run(REC.restored(SID, tmp_path / "r2", tell=tell, store=store, sleep=sleep)) and not told
    assert asyncio.run(REC.restored("nobody", tmp_path / "r3", tell=tell, store=store, sleep=sleep)) is False


def test_a_record_that_never_opens_ends_the_wait(tmp_path):
    store = Store()
    store.objects[engineer_record_key(SID)] = b"not an archive"

    async def sleep(s):
        return None
    with pytest.raises(REC.RecordDamaged):
        asyncio.run(REC.restored(SID, tmp_path / "r", store=store, sleep=sleep))
    # ... one cut short once is only fetched again
    good = io.BytesIO()
    with tarfile.open(fileobj=good, mode="w:gz") as tar:
        body = json.dumps({"said": [ASKED]}).encode()
        info = tarfile.TarInfo("session.json")
        info.size = len(body)
        tar.addfile(info, io.BytesIO(body))

    async def mended(s):
        store.objects[engineer_record_key(SID)] = good.getvalue()
    assert asyncio.run(REC.restored(SID, tmp_path / "r2", store=store, sleep=mended))


def test_messages_kept_beside_an_unread_record_are_still_found(tmp_path):
    from tests.unit.engineer.test_engineer_review_3 import _note
    store = Store()
    _stored(tmp_path, store)
    assert REC.add_midrun(tmp_path, SID, _note("finer at the hole", "m1"), store=store)
    store.objects[engineer_record_key(SID)] = b"not an archive"
    assert [n["words"] for n in REC.leftovers(SID, store=store)] == ["finer at the hole"]


# ---------------------------------------------------------------------------------- a part talked about, pressed, built
class Part:
    """One part: Opus and the user talk (recorded replies), its card is pressed, and its build starts through the real
    driver. The build's Opus asks a question and stops, so only what it was GIVEN is looked at, never a mesh."""

    def __init__(self, tmp_path, mp, flow: str = ""):
        from tests.unit.engineer import synthetic_parts as SP
        from tests.unit.engineer.recorded_run import Run

        import meshpipeline.settings.runtime as rtcfg
        self.tmp, self.mp, self.flow, self.n = tmp_path, mp, flow, 0
        self.run = Run(tmp_path, flow)
        self.run.store = self.store = Store()
        self.run.wire(mp)
        mp.setattr(rtcfg, "WORKSPACE_BASE", str(tmp_path / "base"))
        mp.setattr(REC, "AGAIN_S", (0.01, 0.01, 0.01))
        self.cad = self.run.cad = SP.two_blocks(tmp_path)
        self.said: list[tuple[str, str]] = []

        async def asay(publish, text, *, op_id="", quoted=()):
            self.said.append((op_id, text))
            return True
        from meshpipeline.contracts import narration
        mp.setattr(narration, "asay", asay)

    @property
    def engine(self) -> str:
        return "bodyfit" if self.flow else "gmsh"

    def talk(self, words: str, *calls, answer: str = "The plan: as you asked.", plan: str = "", flow: str | None = None, purpose: str = ""):
        """One message and Opus's answer, on the stored record; its plan goes on the card."""
        import time

        from tests.unit.engineer.recorded import Recorded, checker_passes, reply

        from meshpipeline.application import engineer_chat as EC
        from meshpipeline.engineer.session import EngineerSession
        self.n += 1
        here = self.tmp / f"talk{self.n}"
        REC.restore(SID, here)
        eng = Recorded([*(reply(c) for c in calls), reply(("reply", {"message": answer, **({"plan": plan} if plan else {})}))])
        purpose = purpose or ("cfd" if self.flow else "fea")
        s = EngineerSession(here, purpose=purpose, routes={self.engine: self.run.route(self.cad)}, engineer=eng,
                            checker=checker_passes(), session_id=SID)
        s.on_flow(self.flow if flow is None else flow)
        s.s["scene_from"] = {"file": "upload", "sha256": "the uploaded file's"}       # (the run stages its own copy of it)
        began = time.time()
        with self.run.ledger():
            asyncio.run(s.talk(words))
        last = str(eng.requests[-1][0][-1].get("content"))
        assert "refused" not in last, "a recorded reply was refused: " + last[:600]
        EC._plan_card(SID, s, began)
        assert REC.save(here, SID)
        return eng

    def _drawn(self) -> tuple[dict, dict | None, list]:
        """The card in front with the part it holds, and the rows its page draws beside the plan's own."""
        from meshpipeline.application import card_part as CARD
        from meshpipeline.application import card_rule as CR
        row = CR.front(SID)
        return row, row.get("part"), CARD.live_rows(None, row.get("form"), row.get("part"))

    def save(self, *ops) -> None:
        """The user changes rows of the card and presses Save."""
        from meshpipeline.application import card_form as CF
        row, part, live = self._drawn()
        got, _row, _change, why = CF.save(SID, row["id"], row["revision"], list(ops), live=live, holds=part)
        assert got == "ok", why

    def press(self, **started) -> dict:
        from meshpipeline.application import card_form as CF
        from meshpipeline.application import card_rule as CR
        row, _part, live = self._drawn()
        return CR.started(SID, row["id"], started or {"job_id": JOB}, CF.record_of(row, CF.with_live(row.get("form") or {}, live)))

    def build(self, *, kind=None, state=None, before=None, ask: str = "Which hole do you mean?"):
        """The run's first request to Opus: (its messages, the text of its last one, the driver's answer)."""
        from tests.unit.engineer.recorded import Recorded, checker_passes, reply
        from tests.unit.engineer.test_engineer_live import _Run, _stage

        from meshpipeline.contracts.model_inference import is_effort_mark
        from meshpipeline.engineer import ports
        from meshpipeline.engines import fea_engineer as FE
        eng = Recorded([reply(("ask_user", {"question": ask}))])
        self.mp.setattr(ports, "router_engineer", lambda job_id="", user_id="": eng)
        self.mp.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())
        ws = self.tmp / "base" / JOB / "generation_0" / "attempt_0"
        _stage(self.cad, ws)
        if before is not None:
            before(ws)
        state = {"purpose": "external_cfd" if self.flow else "structural", "session_id": SID, "user_notes": [], **(state or {})}
        with self.run.ledger():
            self.got = asyncio.run(FE.drive_with(ws, state, job_id=JOB, publish=None, run=_Run(), kind=kind or self.run.kind(self.mp)))
        self.ws = ws
        if not eng.requests:
            return [], ""
        sent = [m for m in eng.requests[0][0] if not is_effort_mark(m)]
        said = sent[-1]["content"]
        return sent, said if isinstance(said, str) else said[0]["text"]


def _all(sent) -> str:
    return "\n".join(m["content"] if isinstance(m["content"], str) else json.dumps(m["content"]) for m in sent if m.get("content"))


def _size(mm, where=("all",)):
    from tests.unit.engineer.recorded import derived
    return ("set_size", {"where": list(where), "size_mm": mm, "sources": {"size_mm": derived(f"asked: {mm} mm there")}})


def test_a_build_started_while_the_store_is_away_waits_and_then_has_the_chat(tmp_path, monkeypatch):
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), plan="4 mm tetrahedra")
    part.press()
    part.store.away = 3
    sent, text = part.build()
    assert ASKED in _all(sent) and "has no conversation on record" not in _all(sent)
    assert "The user pressed Proceed" in text
    assert [w for op, w in part.said if op.startswith("fea:engineer:record")] == [REC.UNREAD, REC.READ_AGAIN]


def test_a_build_never_starts_without_a_conversation_that_is_there(tmp_path, monkeypatch):
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), plan="4 mm tetrahedra")
    part.press()
    part.store.objects[engineer_record_key(SID)] = b"not an archive"
    sent, _text = part.build()
    assert not sent and part.said[-1][1] == REC.DAMAGED


# --------------------------------------------------------------------------- 2: the whole card, and the gaps, in the build
BODY = {"body_kind": "single_solid", "input_kind": "solid-body", "flow": "external", "size_mm": [40.0, 20.0, 20.0],
        "scale_to_m": 0.001, "unit": "mm", "openings": [], "reference_length_mm": 40.0, "grounded": "off"}


def _card_rows(row) -> list[str]:
    return [f"{a}: {b}" for a, b, *_ in row["record"]["rows"]]


def _around(monkeypatch) -> None:
    """The part is held as a body in a flow, as the part check's stage has it."""
    from meshpipeline.application import card_part as CARD
    from meshpipeline.application import plan_record as PLAN
    monkeypatch.setattr(CARD, "part_of", lambda sid: {"analysis": PLAN.EXTERNAL, "unit": "mm", "scale_to_m": 0.001, "stage": dict(BODY)})


def test_a_solid_s_build_reads_every_row_of_the_card_and_whose_it_is(tmp_path, monkeypatch):
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), plan="4 mm tetrahedra")
    part.save({"op": "set", "key": "size.base", "value": 3})
    rows = _card_rows(part.press())
    sent, text = part.build()
    assert len(rows) >= 3 and all(r in text for r in rows), (rows, text)
    assert text.count("(the user set this on the card)") == 1 and "3 mm (the user set this on the card)" in text
    # (the turn's own message has it, never the front the provider keeps)
    assert all(r not in str(sent[0]["content"]) for r in rows if "mm" in r)


def test_a_flow_s_build_reads_its_direction_ground_and_far_field(tmp_path, monkeypatch):
    _around(monkeypatch)
    part = Part(tmp_path, monkeypatch, "external")
    how = {"from": "derived", "how": "it lies along x in the file and stands on its -z side"}
    part.talk("Air flows round it at 20 m/s.", _size(4.0), ("set_flow", {"direction": "+x", "sources": {"direction": how}}),
              ("set_ground", {"up": "+z", "on": True, "sources": {"up": how, "on": how}}),
              ("set_domain", {"unit": "lengths", "upstream": 4, "downstream": 9, "sides": 3, "top": 3,
                              "sources": dict.fromkeys(("upstream", "downstream", "sides", "top"), how)}), plan="4 mm in the fluid round it")
    part.save({"op": "set", "key": "domain.downstream", "value": 30})
    row = part.press()
    rows = _card_rows(row)
    _sent, text = part.build()
    assert all(r in text for r in rows), (rows, text)
    from meshpipeline.application.card_form import SETTINGS
    labels = {r.split(": ")[0] for r in rows}
    assert {SETTINGS[k][1] for k in ("flow.direction", "ground", "domain.upstream", "domain.downstream", "domain.sides")} <= labels
    assert {"Above", "Reference length"} <= labels, rows        # (a body on the ground has nothing below it)
    theirs = [ln for ln in text.split("; ") if "(the user set this on the card)" in ln]
    assert len(theirs) == 1 and "30" in theirs[0] and SETTINGS["domain.downstream"][1] in theirs[0]


def test_a_build_is_told_the_gaps_and_what_the_card_says_to_do_with_them(tmp_path, monkeypatch):
    from meshpipeline.application import geometry_check as GC
    check = {"facts": {"validity": {"reasons": [{"code": "loose_tolerance", "severity": "error"}]}}}
    monkeypatch.setattr(GC, "read_check", lambda sid: check)
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), plan="4 mm tetrahedra")
    part.press()
    _sent, text = part.build()
    assert "GAPS IN THE CAD: The part check found gaps." in text and "the CAD is meshed as it is" in text


# ----------------------------------------------------------------------------------------------- 3: a study's worker
class _Seen(BaseException):
    """The worker's Opus was asked: what it was given is all that is looked at."""


def _worker(part, monkeypatch, tmp_path, study, brief):
    """The first request of a study's worker, run through its real runner on the part's stored record."""
    from types import SimpleNamespace

    from tests.unit.engineer.recorded import Recorded, checker_passes

    from meshpipeline.application import engineer_part as EP
    from meshpipeline.application import study_workers as W
    from meshpipeline.contracts.model_inference import is_effort_mark
    from meshpipeline.engineer import ports as P

    def seen(messages):
        raise _Seen
    eng = Recorded([seen])
    route = part.run.route(part.cad)
    monkeypatch.setattr(W, "_session_info", lambda sid: (None, "cfd" if part.flow else "fea", [], {"flow": part.flow}))
    monkeypatch.setattr(W, "worker_dir", lambda *a: tmp_path / "worker")
    monkeypatch.setattr(EP, "talk_part", lambda *a, **k: SimpleNamespace(name=part.engine, route=route, check=None))
    monkeypatch.setattr(P, "router_engineer", lambda *a: eng)
    monkeypatch.setattr(P, "router_checker", lambda *a: checker_passes())
    monkeypatch.setattr(W.SS, "stopping", lambda *a: False)
    study = {"id": "st_1", "session_id": SID, "owner_id": "o", "name": "Finer at the hole", "kind": "study", **study}
    with pytest.raises(_Seen), part.run.ledger():
        W.engineer_runner(study=study, build=2, round_n=1, brief={"mode": "fix", "commands": [], **brief}, doing=lambda *a, **k: None)
    sent = [m for m in eng.requests[0][0] if not is_effort_mark(m)]
    said = sent[-1]["content"]
    return sent, said if isinstance(said, str) else said[0]["text"]


def test_a_study_s_worker_has_the_whole_chat_and_the_card(tmp_path, monkeypatch):
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), answer="The plan: tetrahedra as you asked.", plan="4 mm tetrahedra")
    part.save({"op": "set", "key": "size.base", "value": 3})
    rows = _card_rows(part.press(study_id="st_1"))
    brief = {"commands": [{"op": "size", "where": ["all"], "size_mm": 2.0}], "note": "half the size"}
    sent, text = _worker(part, monkeypatch, tmp_path, {}, brief)
    assert f"USER: {ASKED}\nOPUS: The plan: tetrahedra as you asked." in text and "The lead's note: half the size" in text
    assert all(r in text for r in rows) and "3 mm (the user set this on the card)" in text
    assert "20,000,000" not in _all(sent) and "ever past" not in text       # (nobody typed a count: none is told)
    # ... and one that was typed is told as the user's, a family's level as the card's
    from meshpipeline.application import study_workers as W
    assert "The user typed a cell count for this study: never past 900,000 cells." in W.brief_words({"user_cells": 900_000}, {}, 1, 1)
    level = W.brief_words({"kind": "family", "user_cells": 900_000}, {"family_cells": 400_000, "family_band": 0.05}, 1, 1)
    assert "planned at 400,000 cells on the card" in level and "typed" not in level


def test_a_study_s_worker_is_not_told_a_card_put_up_for_something_else(tmp_path, monkeypatch):
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), plan="4 mm tetrahedra")
    part.press(study_id="st_1")
    part.talk("And now one at 9 mm.", _size(9.0), plan="9 mm tetrahedra")
    _sent, text = _worker(part, monkeypatch, tmp_path, {}, {})
    assert "waiting for its Proceed" not in text and "USER: And now one at 9 mm." in text


# ------------------------------------------------------------------------------------- 4: another analysis, the same chat
def test_a_changed_analysis_starts_its_thread_with_the_whole_chat(tmp_path, monkeypatch):
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), answer="The plan: tetrahedra as you asked.", plan="4 mm tetrahedra")
    part.flow = part.run.flow = "external"
    eng = part.talk("It is for air flow around it, 20 m/s.")
    system, front, *_ = eng.requests[0][0]
    assert system["role"] == "system" and ASKED not in str(system["content"])         # (never in the cached front)
    assert f"USER: {ASKED}\nOPUS: The plan: tetrahedra as you asked." in front["content"]
    assert "It is for air flow around it" not in front["content"]                      # (this message is the turn's own)
    # ... and a thread that goes on is not told its own chat again
    more = part.talk("And finer behind it.")
    assert _all(more.requests[0][0]).count("THE CHAT ABOUT THIS PART SO FAR") == 1


# --------------------------------------------------------------------------- 5: a place the run's own reading does not have
OLD = {"diag_mm": 100.0, "parts": [{"id": "P1", "kind": "solid", "volume_mm3": 1000.0, "centre_mm": [0, 0, 0]}],
       "faces": [{"id": "F1", "kind": "Cylinder", "area_mm2": 10.0, "centre_mm": [5, 5, 5]},
                 {"id": "F2", "kind": "Cylinder", "area_mm2": 20.0, "centre_mm": [5, 5, 5]},
                 {"id": "F3", "kind": "Plane", "area_mm2": 30.0, "centre_mm": [9, 0, 0]}], "edges": []}
NEW = {"diag_mm": 100.0, "parts": [{"id": "P1", "kind": "solid", "volume_mm3": 1000.0, "centre_mm": [0, 0, 0]}],
       "faces": [{"id": "F1", "kind": "Cylinder", "area_mm2": 20.0, "centre_mm": [5, 5, 5]},
                 {"id": "F2", "kind": "Cylinder", "area_mm2": 10.0, "centre_mm": [5, 5, 5]},
                 {"id": "F3", "kind": "Plane", "area_mm2": 80.0, "centre_mm": [0, 9, 0]}], "edges": []}


def test_a_command_on_a_place_that_is_gone_is_out_of_force():
    ids = REC.match_ids(OLD, NEW)
    # (a bore and the wall round it share their middle: told apart by their size)
    assert ids == {"P1": "P1", "F1": "F2", "F2": "F1"}
    commands = [{"id": "C1", "op": "size", "where": ["F1"], "size_mm": 1.0},
                {"id": "C2", "op": "size", "where": ["F3"], "size_mm": 2.0},
                {"id": "C3", "op": "group", "name": "clamp", "where": ["F2", "F3"]},
                {"id": "C4", "op": "size", "where": ["clamp"], "size_mm": 0.5},
                {"id": "C5", "op": "size", "where": ["all"], "size_mm": 4.0}]
    stands, waits, lost = REC.placed(commands, OLD, ids)
    assert [(c["id"], c["where"]) for c in stands] == [("C1", ["F2"]), ("C5", ["all"])]
    assert [c["id"] for c in waits] == ["C2", "C3", "C4"] and [r["id"] for r in lost] == ["F3"]


def test_opus_is_told_which_places_are_gone_and_what_waits_for_them(tmp_path, monkeypatch):
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), _size(1.5, ["F3"]), plan="4 mm tetrahedra, 1.5 mm on one face")
    part.press()
    old = json.loads((tmp_path / "talk1" / "scene" / "scene.json").read_text())
    gone = next(f for f in old["faces"] if f["id"] == "F3")

    # (the staged copy has no face where F3 was: the talk's reading is given one that is not in it)
    here = tmp_path / "talk1"
    for f in old["faces"]:
        if f["id"] == "F3":
            f["centre_mm"] = [v + 400.0 for v in f["centre_mm"]]
    (here / "scene" / "scene.json").write_text(json.dumps(old))
    assert REC.save(here, SID, store=part.store)
    _sent, text = part.build()
    assert "are not found in it" in text and "NOT in force" in text and str(gone["area_mm2"]) in text
    now = json.loads((part.ws / "engineer" / "session.json").read_text())
    assert [c["where"] for c in now["controls"] if c["op"] == "size"] == [["all"]]
    assert [c["where"] for c in now["not_placed"]] == [["F3"]]


# --------------------------------------------------------------------------------- 6: what the run cannot read is Opus's
def _breaks(monkeypatch, *names):
    from meshpipeline.engines import fea_engineer as FE

    def broken(*a, **k):
        raise RuntimeError("could not be read: /home/x/ws/geometry.brep holds no shape")
    for n in names:
        monkeypatch.setattr(FE, n, broken)


def test_the_run_reads_its_part_once_in_the_unit_it_is_staged_in(tmp_path, monkeypatch):
    """23 Dec: 2,000 faces were read in metres taken for millimetres, a box was measured apart to find that out, and then the
    part was read: over a minute before Opus was asked anything."""
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    from meshpipeline.engines import fea_engineer as FE
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), plan="4 mm tetrahedra")
    part.press()
    was = json.loads((tmp_path / "talk1" / "scene" / "scene.json").read_text())["diag_mm"]
    read, real = [], GmshFea.scene

    def scene(self, run_dir):
        if not (Path(run_dir) / "scene" / "scene.json").exists():
            read.append(self.k)
        return real(self, run_dir)
    monkeypatch.setattr(GmshFea, "scene", scene)
    monkeypatch.setattr(FE, "staged_box", lambda *a, **k: pytest.fail("the part's box is its reading's"))
    sent, _text = part.build()
    assert ASKED in _all(sent) and read == [1000.0]
    now = json.loads((part.ws / "engineer" / "scene" / "scene.json").read_text())
    assert now["diag_mm"] == pytest.approx(was, rel=1e-3) and now["loaded"]["unit_to_mm"] == 1000.0


def test_a_part_read_before_proceed_and_not_in_the_run_is_opus_s_to_settle(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    part = Part(tmp_path, monkeypatch)
    part.talk(ASKED, _size(4.0), plan="4 mm tetrahedra")
    part.press()

    def scene(self, run_dir):
        raise RuntimeError("the part could not be read: no shape in the file")
    monkeypatch.setattr(GmshFea, "scene", scene)
    _breaks(monkeypatch, "surface_route")
    sent, text = part.build()
    assert ASKED in _all(sent) and "THE RUN STOPPED AT ITS FIRST STEP, reading the part" in text and "no shape in the file" in text
    # NOTHING READ, IN THE RUN OR BEFORE IT: still Opus settles it, with the reason (nothing is decided by code)
    (tmp_path / "bare").mkdir()
    bare = Part(tmp_path / "bare", monkeypatch)
    monkeypatch.setattr(GmshFea, "scene", scene)
    sent, text = bare.build()
    assert sent and "THE RUN STOPPED AT ITS FIRST STEP, reading the part" in text and "no shape in the file" in text


# ----------------------------------------------------------------------------------- 7: a count is Opus's to lower, not code's
def test_a_count_past_what_is_built_goes_back_to_the_lead():
    from meshpipeline.application import study_service as SS
    briefs = [{"commands": [{"op": "count_target", "elements": 5_000}]},
              {"commands": [{"op": "count_target", "elements": 90_000_000}]}]
    why = SS.past_count(briefs)
    assert "build 2 asks for 90,000,000" in why and "typed no count" in why and "build 1" not in why
    assert briefs[1]["commands"][0]["elements"] == 90_000_000                                  # (never lowered here)
    assert SS.past_count(briefs, 100_000_000) == ""
    assert "the count the user typed" in SS.past_count(briefs, 10_000)
