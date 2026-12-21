# Responsibility: Verify VER-mark8..11 run WHERE THE MESHER RAN and VER-mark25 - a layer or cell-shape ask at a mark is
# met on the built mesh by the mesh runner (it carries OpenFOAM; the worker that finalizes has none), and a flow mesh
# with no such step says so before the run, starting nothing when that ask is all that was asked.
# Opus's flow engines (hex core, snappy, Netgen) never run the step: Opus reads a mark's words on its own run.
# Collaborates with: engines/mark_rework.py, engines/cfmesh/native.py, application/change_request.py,
# agents/intake/change_reply.py, api/v1/simulation.py (_change_facts).
from __future__ import annotations

import inspect
import json

import pytest

from meshpipeline.application import change_request as CR
from meshpipeline.application import mark_asks as MA
from meshpipeline.engines import mark_rework as MRW

THINNER = "make the first layer thinner here"


# -- the step runs beside the mesher ---------------------------------------------------------------------------------

def test_changed_mesh_counts_only_steps_that_moved_cells():
    assert MRW.changed_mesh([{"kept": True, "splits": 1}])
    assert not MRW.changed_mesh([{"kept": False}, {"status": "not_done"}])
    assert not MRW.changed_mesh([])


def test_rework_beside_mesher_says_whether_the_mesh_changed(monkeypatch, tmp_path):
    monkeypatch.setattr(MRW, "rework", lambda ws, bashrc=None: [{"kept": True, "splits": 1}])
    assert MRW.rework_beside_mesher(tmp_path, bashrc="/x/bashrc") is True
    monkeypatch.setattr(MRW, "rework", lambda ws, bashrc=None: [])
    assert MRW.rework_beside_mesher(tmp_path, bashrc="/x/bashrc") is False


def test_rework_beside_mesher_never_raises(monkeypatch, tmp_path):
    def boom(ws, bashrc=None):
        raise RuntimeError("x")
    monkeypatch.setattr(MRW, "rework", boom)
    assert MRW.rework_beside_mesher(tmp_path, bashrc="/x/bashrc") is False


def test_the_finalize_reads_the_rows_kept_beside_the_mesher(tmp_path):
    # the worker has no OpenFOAM: its call must read what the runner did, never say "did not run"
    rows = [{"ordinal": 1, "kind": "layers", "status": "done", "kept": True, "said": "first layer 3.56 -> 1.78 mm"}]
    (tmp_path / MRW.RESULTS).write_text(json.dumps(rows))
    assert MRW.rework(tmp_path, bashrc="/no/such/bashrc") == rows


def test_the_cfmesh_runner_meets_the_marks_beside_its_mesh():
    import importlib
    src = inspect.getsource(importlib.import_module("meshpipeline.engines.cfmesh.native"))
    assert "rework_beside_mesher(ws, bashrc=bashrc)" in src
    assert "_mark_rework(ws)" in inspect.getsource(importlib.import_module("meshpipeline.engines.cfmesh.finalize"))


@pytest.mark.parametrize("module", ["meshpipeline.engines.bodyfit.runner", "meshpipeline.engines.bodyfit.internal_run",
                                    "meshpipeline.engines.bodyfit.finalize", "meshpipeline.engines.bodyfit.driver",
                                    "meshpipeline.engines.netgen.runner", "meshpipeline.engines.netgen.finalize",
                                    "meshpipeline.engines.snappy.native", "meshpipeline.engines.snappy.finalize",
                                    "meshpipeline.engineer.routes.netgen_cfd",
                                    "meshpipeline.engines.snapgrid.runner", "meshpipeline.engines.vmtk.vmtk_runner",
                                    "meshpipeline.engines.snappy_multiregion.multiregion_runner"])
def test_no_other_flow_engine_reads_the_marks_asks(module):
    # Opus's engines (hex core, snappy, Netgen): Opus reads the mark's words; a mark_asks.json carried in a workspace
    # is never acted on there
    import importlib
    assert "mark_rework" not in inspect.getsource(importlib.import_module(module)), module


def test_rework_engines_say_who_meets_the_ask():
    # cfMesh: the step beside the mesher; Opus's engines: Opus, reading the mark's words on its own run
    assert set(CR.REWORK_ENGINES) == {"bodyfit", "cfmesh", "netgen", "snappy"}


# -- said before the run -------------------------------------------------------------------------------------------

def _asks(*notes):
    return MA.for_flags([{"note": n} for n in notes], "")


def test_a_layer_ask_on_a_mesh_without_the_step_is_found_before_the_run():
    got = CR.cannot_here(_asks(THINNER), engine="snapgrid", flow=True)
    assert got == [{"mark": 1, "asked": "a thinner first layer"}]
    assert CR.cannot_here(_asks(THINNER), engine="bodyfit", flow=True) == []
    assert CR.cannot_here(_asks(THINNER), engine="snappy", flow=True) == []
    assert CR.cannot_here(_asks(THINNER), engine="", flow=True) == []         # not known: the run says
    assert CR.cannot_here(_asks("better quality here"), engine="vmtk", flow=True)[0]["mark"] == 1
    assert CR.cannot_here(_asks("finer here"), engine="vmtk", flow=True) == []  # a size: the mesher makes it
    assert CR.cannot_here(_asks(THINNER), engine="gmsh", flow=False) == []     # a solid mesh has its own steps


def test_nothing_starts_when_that_ask_is_all_that_was_asked():
    flags = [{"note": THINNER}]
    asks = MA.for_flags(flags, "")
    cannot = CR.cannot_here(asks, engine="snapgrid", flow=True)
    assert CR.nothing_else_asked(flags, asks, cannot, "")
    flags2 = [{"note": THINNER}, {"note": "finer here"}]
    asks2 = MA.for_flags(flags2, "")
    assert not CR.nothing_else_asked(flags2, asks2, CR.cannot_here(asks2, engine="snapgrid", flow=True), "")
    assert not CR.nothing_else_asked(flags, asks, [], "")


def test_the_cannot_reply_is_one_plain_line_and_starts_nothing():
    f = CR.ChangeFacts(kind=CR.KIND_CANNOT, words=THINNER, marks=1,
                       cannot=[{"mark": 1, "asked": "a thinner first layer"}])
    said = CR.plain_reply(f)
    assert said == ("This kind of mesh can't make a thinner first layer at one spot, so nothing has started and your "
                    "mesh stays as it is.")
    d = f.as_dict()
    assert d["what_happens"].startswith("nothing starts") and d["cannot_at_a_spot"]["nothing_starts"] is True


def test_a_partly_possible_change_says_the_part_it_cannot_make():
    f = CR.ChangeFacts(kind=CR.KIND_CHANGE, words="x", marks=2,
                       each_mark=[{"mark": 2, "asked": "finer, about half the size it had", "where": ""}],
                       cannot=[{"mark": 1, "asked": "a thinner first layer"}])
    said = CR.plain_reply(f)
    assert "can't make a thinner first layer at one spot, so the new run won't do that part" in said
    assert "mark 1" not in said
    assert said.endswith(CR.ON_THE_CARD + ".") and "Starting a new run" not in said     # (only the card's Proceed starts it)


def test_the_model_reply_is_held_to_it():
    from meshpipeline.agents.intake import change_reply as RP
    facts = CR.ChangeFacts(kind=CR.KIND_CANNOT, words=THINNER, marks=1,
                           cannot=[{"mark": 1, "asked": "a thinner first layer"}]).as_dict()
    assert RP.own_check("This kind of mesh can't make a thinner first layer at one spot, so nothing has started.",
                        facts) == ""
    assert RP.own_check("Starting a new run with a thinner first layer there.", facts) != ""


def test_change_facts_starts_nothing_for_a_layer_ask_the_mesh_cannot_take():
    from meshpipeline.api.v1 import simulation as S
    flags = [{"note": THINNER, "point": [0.0, 0.0, 0.0]}]
    facts, _m = S._change_facts(flags, "", session_id="", payload={"purpose": "cfd", "mesh_engine": "snapgrid"},
                                started=None, ended=None, engine="snapgrid")
    assert facts.kind == CR.KIND_CANNOT and facts.cannot
    facts, _m = S._change_facts(flags, "", session_id="", payload={"purpose": "cfd", "mesh_engine": "bodyfit"},
                                started=None, ended=None, engine="bodyfit")
    assert facts.kind == CR.KIND_CHANGE and not facts.cannot
