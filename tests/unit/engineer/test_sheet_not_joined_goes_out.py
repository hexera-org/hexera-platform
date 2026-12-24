"""A sheet Opus could not join as the CAD is goes to the user, with that told before anything else; one of the same run that is joined goes first."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from tests.unit.engineer.recorded import Recorded, checker_passes, decide, reply, session, user  # noqa: E402
from tests.unit.engineer.test_engineer_live import _Run, _stage  # noqa: E402
from tests.unit.engineer.test_mesh_as import _bracket  # noqa: E402
from tests.unit.engineer.test_older_routes_unmet_delivery import _status  # noqa: E402

from meshpipeline.contracts import narration  # noqa: E402
from meshpipeline.engineer import ports  # noqa: E402
from meshpipeline.engineer import ready_mesh as RM  # noqa: E402
from meshpipeline.engineer.routes.gmsh_fea import GmshFea  # noqa: E402
from meshpipeline.engines import fea_engineer as FE  # noqa: E402
from meshpipeline.engines.shell_loose import SAID_PLACES, not_joined  # noqa: E402
from meshpipeline.pipeline import opus_run as OR  # noqa: E402

WORDS = "Mesh it as a shell with 8 mm elements, or 5 mm if that is better."
PIECES = [{"elements": 33, "at_mm": [float(k), 5.0, 2.0], "gap_mm": 0.5, "part": 1} for k in range(8)]
LINES = [{"mm": 41.5, "slit": False, "at_mm": [10.0, 20.0, 1.0]}, {"mm": 24.5, "slit": False, "at_mm": [1.0, 20.0, 10.0]}]
KINDS = {"pieces": (PIECES, []), "lines": ([], LINES)}
SAID = {"pieces": "This mesh is in 9 pieces, the CAD has 1 body. Joined to nothing: 33 elements near (0, 5, 2) mm, 33 elements near (1, 5, 2) mm, "
                  "33 elements near (2, 5, 2) mm and 5 more pieces.",
        "lines": "2 joints are not connected, 66 mm in all: 41.5 mm near (10, 20, 1) mm and 24.5 mm near (1, 20, 10) mm."}


def _sheet(size: float):
    return ("set_size", {"where": ["all"], "size_mm": size, "sources": {"size_mm": user(WORDS)}})


FIRST = (("set_mesh_as", {"where": ["all"], "as": "thin_sheet"}), _sheet(8.0),
         ("state_plan", {"message": "A thin-sheet mesh on the middle of the walls.", "acceptance": [
             {"id": "A1", "says": "about 5 to 8 mm", "kind": "asked", "measure": {"what": "element_size", "where": ["all"]}, "target": 8.0,
              "tolerance_pct": 60}]}),
         ("build", {}))
GO = decide("deliver", "nothing I tried joins it")


@pytest.fixture
def apart(monkeypatch):
    """The builds named come back as from a part whose walls were not joined."""
    kinds: dict[str, str] = {}
    real = GmshFea.build

    def build(self, run, bid, controls, **more):
        got = real(self, run, bid, controls, **more)
        if got.ok and bid in kinds:
            f = Path(got.facts_path)
            facts = json.loads(f.read_text())
            facts[RM.NOT_JOINED] = not_joined(*KINDS[kinds[bid]], 1)
            facts["shape_faults"] = [{"what": "not joined", "mm": 1.0, "at_mm": [0, 0, 0], RM.NOT_JOINED: True}]
            f.write_text(json.dumps(facts))
        return got
    monkeypatch.setattr(GmshFea, "build", build)
    return kinds


def test_the_sentence_has_the_count_and_the_largest_places_not_a_list_of_all():
    for kind, (pieces, lines) in KINDS.items():
        (row,) = not_joined(pieces, lines, 1)
        assert row["words"] == SAID[kind] and row["words"].count("near") <= SAID_PLACES
    assert not_joined([], [], 3) == []
    assert not_joined(PIECES[:1], [], 40)[0]["words"].startswith("This mesh is in 41 pieces, the CAD has 40 bodies.")


def _drive(folder, monkeypatch, engineer):
    told: list[str] = []

    async def asay(publish, text, *, op_id="", quoted=()):
        told.append(text)
        return True
    monkeypatch.setattr(narration, "asay", asay)
    monkeypatch.setattr(ports, "router_engineer", lambda job_id="", user_id="": engineer)
    monkeypatch.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())
    ws = folder / "ws"
    _stage(_bracket(folder), ws)
    state = {"purpose": "structural", OR.RUN_OWNER: OR.OWNER_OPUS, "job_id": "j1",
             "user_notes": [{"text": WORDS, "source": "chat", "turn": 1}]}
    ok, _marker, _outcome = asyncio.run(FE.drive(ws, state, job_id="j1", publish=SimpleNamespace(), run=_Run()))
    return ok, ws, told


@pytest.mark.parametrize("kind", list(KINDS))
@pytest.mark.parametrize("ends", ["Opus delivers it", "Opus is out of reach"])
def test_a_mesh_that_stays_apart_is_delivered_and_that_is_read_first(tmp_path, monkeypatch, apart, kind, ends):
    apart["b1"] = kind
    engineer = Recorded([reply(*FIRST)]) if ends == "Opus is out of reach" else Recorded(
        [reply(*FIRST), reply(("look_views", {"show": ["iso"]}), GO), reply(GO)],
        when_empty=reply(("report", {"message": "Here is the mesh. A finer size did not join it."})))
    ok, ws, told = _drive(tmp_path, monkeypatch, engineer)
    assert ok, told
    assert (ws / "mesh.inp").stat().st_size and (ws / "mesh.msh").exists()
    # what the user reads: that first, whoever wrote the rest
    said = next(t for t in told if "This mesh is in" in t or "not connected" in t)
    assert said.startswith(SAID[kind]) and said.count(SAID[kind]) == 1, said
    # ... in the delivery's record, its check and the run's status, and nowhere a pass
    floor = json.loads((ws / "quality.json").read_text())["fea"]["floor"]
    assert not floor["met"] and floor["misses"][0]["words"] == SAID[kind]
    check = FE.engineer_results(ws)["check"]
    assert check["outcome"] == "concerns" and check["words"].startswith(SAID[kind]) and check["words"].count(SAID[kind]) == 1
    assert check["rows"][0]["ok"] is False and check["rows"][0]["words"] == SAID[kind]
    assert not any(w in check["words"].lower() for w in ("passed", "is valid", "every element meets", "every element is"))
    assert check["words"].count("was not reviewed") <= 1 and "the CAD's shape" not in check["words"]
    status, concerns = _status(ws)
    assert not str(status).startswith("passed") and (ends == "Opus is out of reach" or status == "delivered_with_concerns")
    assert concerns[0].rstrip(".") == SAID[kind].rstrip("."), concerns


def test_opus_gets_it_back_once_and_may_go_on(tmp_path, apart):
    apart["b1"] = "pieces"
    eng = Recorded([reply(*FIRST), reply(("look_views", {"show": ["iso"]}), GO),
                    reply(decide("rebuild", "a finer size may join it"), _sheet(5.0), ("build", {})),
                    reply(("look_views", {"show": ["iso"]}), GO)],
                   when_empty=reply(("report", {"message": "Joined now."})))
    s = session(tmp_path, _bracket(tmp_path), eng, checker_passes())
    s.final_check = FE.final_check
    out = asyncio.run(s.turn(WORDS))
    back = json.dumps([m for m in eng.requests[2][0] if m.get("role") == "tool"][-1])
    assert "9 pieces" in back and '\\"review\\": \\"failed\\"' in back
    assert out.delivered == "b2" and "pieces" not in out.messages[-1]


@pytest.mark.parametrize("loose", ["b1", "b2"])
def test_of_two_meshes_the_joined_one_goes_out_whichever_opus_names(tmp_path, apart, loose):
    apart[loose], joined = "lines", {"b1": "b2", "b2": "b1"}[loose]
    eng = Recorded([reply(*FIRST), reply(("look_views", {"show": ["iso"]}), decide("rebuild", "to compare"), _sheet(5.0), ("build", {})),
                    reply(("look_views", {"show": ["iso"], "build": loose}), ("decide", {**GO[1], "build": loose})),
                    reply(("look_views", {"show": ["iso"], "build": joined}), ("decide", {**GO[1], "build": joined}))],
                   when_empty=reply(("report", {"message": "Done."})))
    s = session(tmp_path, _bracket(tmp_path), eng, checker_passes())
    s.final_check = FE.final_check
    out = asyncio.run(s.turn(WORDS))
    refused = json.dumps([m for m in eng.requests[3][0] if m.get("role") == "tool"][-1])
    assert f"{loose} is not joined as the CAD is, and {joined} of this turn is" in refused
    assert out.delivered == joined
    # the one the user takes themselves is their order; a run that only ends hands over the joined one
    s.t["best"] = loose
    s.t["taken"] = {"build": loose}
    s._only_valid()
    assert s.t["best"] == loose
    s.t.pop("taken")
    s._only_valid()
    assert s.t["best"] == joined
