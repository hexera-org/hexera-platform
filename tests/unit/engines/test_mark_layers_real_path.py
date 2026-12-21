# Responsibility: Verify VER-mark26 on the kept cfMesh flow route - a layer ask at a mark is read from the console's
# real request, the wall measures read the wall's own faces, and an ask that could not be made where the mesh was
# finished says the first layer as it stands, in mm; Opus's Netgen route sends no marks file (Opus reads the words).
# The request body is the console's real one (c07, dev-areen 10 Dec).
# Collaborates with: engines/mark_rework.py, engineer/routes/netgen_cfd.py, engines/mesh_requirements.py (mark_told).
from __future__ import annotations

from pathlib import Path

import pytest

from meshpipeline.application import mark_asks as MA
from meshpipeline.contracts import user_notes as UN
from meshpipeline.engines import mark_rework as MRW
from meshpipeline.engines import mesh_requirements as MR

#: the console's real POST /dispute body for c07 (base job 6c5db789, change job cca55539)
C07_BODY = {"flags": [{"x": 0.2423395812511444, "y": 0.009350017334024149, "z": 0.2328060418367386,
                       "span": 0.06430780618346943, "patch": "wall",
                       "normal": [0, 0.06020749807273363, 0.9981858830778073],
                       "note": "make the first layer thinner here"}], "comment": "", "mode": "rebuild"}
RADIUS_M = 0.02572312247338777          # the mark's radius as the route resolved it (the job's mark_results)


def _c07_note(words: str | None = None) -> dict:
    flag = dict(C07_BODY["flags"][0])
    if words is not None:
        flag["note"] = words
    ask = MA.for_flags([flag], C07_BODY["comment"])[0]
    assert ask is not None
    return UN.make(flag["note"], source=UN.SOURCE_CONSOLE, change_of="6c5db789",
                   mark={"ordinal": 1, "center_m": [flag["x"], flag["y"], flag["z"]], "radius_m": RADIUS_M,
                         "normal": flag["normal"], "ask": ask.as_dict() if hasattr(ask, "as_dict") else dict(ask)})


def _box(case: Path, n=4):
    from tests.unit.engines.test_cfd_requirements import _box_mesh
    _box_mesh(case, n=n)
    internal, outer = 3 * n * n * (n - 1), 6 * n * n
    (case / "constant" / "polyMesh" / "boundary").write_text(
        "FoamFile\n{ version 2.0; format ascii; class polyBoundaryMesh; object boundary; }\n"
        f"1\n(\n    walls\n    {{\n        type wall;\n        nFaces {outer};\n        startFace {internal};\n    }}\n)\n")
    return internal, outer


# -- the asks go with the case ---------------------------------------------------------------------------------------

def test_the_real_request_asks_a_thinner_first_layer(tmp_path):
    asks = MRW.write_asks(tmp_path, [_c07_note()])
    assert asks[0]["ask"]["kind"] == "layers" and asks[0]["ask"].get("first_factor")
    assert MRW.read_asks(tmp_path)[0]["ordinal"] == 1


def test_the_netgen_route_on_opus_sends_no_marks_file(tmp_path):
    # Opus's Netgen route: Opus reads a mark's words itself; nothing on that route reads mark_asks.json, so a file left
    # in the workspace is not sent with the case
    from meshpipeline.engineer.routes.netgen_cfd import NetgenCfd
    from meshpipeline.engines.netgen.plan import PAYLOAD
    MRW.write_asks(tmp_path, [_c07_note()])
    got = NetgenCfd.__new__(NetgenCfd).payload(tmp_path)
    assert MRW.FILE not in got and got == list(PAYLOAD)


# -- the wall's own faces ----------------------------------------------------------------------------------------------

def test_the_wall_faces_are_read_from_their_start(tmp_path):
    internal, outer = _box(tmp_path)
    assert MRW._boundary(tmp_path) == [{"name": "walls", "start": internal, "n": outer, "type": "wall"}]
    import numpy as np

    from meshpipeline.engines import cfd_cell_measures as CM
    m = CM.read(tmp_path)
    _v, cc = CM.volumes_and_centres(m)
    walls = [b for b in MRW._boundary(tmp_path) if b["type"] == "wall"]
    # every cell of the box is 1 x 1 x 1: the first cell on the wall is 1 tall (the internal faces read 0 or 2 apart)
    h = MRW._first_layer(tmp_path, m, cc, np.ones(m["n_cells"], bool), walls)
    assert h == pytest.approx(1.0)


# -- told where the mesh is finished ----------------------------------------------------------------------------------

def _layer_case(tmp_path):
    _box(tmp_path)
    note = UN.make("make the first layer thinner here", source=UN.SOURCE_CONSOLE, change_of="p",
                   mark={"ordinal": 1, "center_m": [0.5, 0.5, 0.5], "radius_m": 0.8,
                         "ask": {"kind": "layers", "first_factor": 0.5}})
    MRW.write_asks(tmp_path, [note])


def test_a_layer_ask_that_could_not_run_says_the_first_layer_as_it_stands(tmp_path):
    _layer_case(tmp_path)
    r = MRW.rework(tmp_path, bashrc=str(tmp_path / "no-openfoam-here"))[0]
    assert r["status"] == "not_done"
    assert "the first layer there is still 1e+03 mm and the layers were kept as they were" in r["said"]
    assert r["measured"][0]["what"] == "first layer" and r["measured"][0]["after"] is None


def test_split_words_say_the_layer_count_before_and_after():
    said = MRW._words_of({"kind": "layers", "splits": 2, "before": {"first_layer_m": 2.46e-3, "layers": 8},
                          "after": {"first_layer_m": 0.509e-3, "layers": 10}})
    assert said == "first layer at the mark 2.46 -> 0.509 mm; layers there 8 -> 10"


# -- the plan does not say it was not applied --------------------------------------------------------------------------

def test_a_marks_layer_words_are_not_said_not_applied_in_the_plan():
    notes = UN.own_notes([_c07_note()])
    words = C07_BODY["flags"][0]["note"]
    assert MR.mark_told([words, "use polyhedra"], notes) == ["use polyhedra"]
    # a mark asking a size keeps the words to the size path (a place entry), never dropped here
    finer = UN.own_notes([_c07_note("finer here")])
    assert MR.mark_told(["finer here"], finer) == ["finer here"]
    assert MR.mark_told([words], []) == [words]
