# Responsibility: Verify NOTE-17 on the solid FEA route: a size typed with a face picked on the model sizes THAT face in the built mesh (cad/part_words.with_picks: a Pick_n area re-checked on the run's own surface, held by the plan as any sized area, PLAN-fea-32) - the faces far from it keep the global size, the result's row says applied with the size measured on the picked face - and a picked face that is no longer on the model is told, never guessed.
# Boundaries: one plate with a bore built in the test and meshed for real (gmsh + OCP, skipped without them); the model is a fake router that answers the mesh-requirements question only.
from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("OCP.BRepPrimAPI")
gmsh = pytest.importorskip("gmsh")

from tests import fea_fixtures as fx  # noqa: E402
from tests.unit.engines.test_fea_driver import _stage  # noqa: E402

from meshpipeline.cad import face_map as FM  # noqa: E402
from meshpipeline.cad import part_words as PW  # noqa: E402
from meshpipeline.engines import fea_requirements as FR  # noqa: E402

GLOBAL, LOCAL = "Global mesh size = 8 mm", "1 mm here"


def _block():
    """A 120 x 60 x 30 mm block with a 15 mm bore through it (thick enough that the global size holds far off)."""
    return fx._cut(fx._box(0, 0, 0, 120, 60, 30), fx._cyl(60, 30, -1, 7.5, 32))


def _bore(ws):
    """The bore face as the geometry check's face map names it, read off the upload (mm), with its label and
    signature: what the console sends with the note."""
    from meshpipeline.cad.scout import read_cad

    fm = FM.from_cad(read_cad(ws / "upload.step"), mm_per_unit=1.0, scale_to_m=0.001)
    k = FM.face_at(fm, [0.060 + 0.0075, 0.030, 0.010], [-1.0, 0.0, 0.0])
    assert k is not None and "round Ø15 mm" in FM.label(fm, k)
    return {"id": fm.names[k], "label": FM.label(fm, k), "sig": FM.signature(fm, k)}


def test_a_picked_face_no_longer_on_the_model_is_told_and_nothing_is_guessed(tmp_path):
    ws = _stage(_block(), tmp_path / "block")
    bore = _bore(ws)
    from meshpipeline.engines import fea_driver as FD

    _record, surface, _diag = FD.measure_staged(ws)
    moved = {**bore, "sig": {**bore["sig"], "centroid_m": [0.010, 0.010, 0.002]}}      # the bore was moved away
    req = {"local": [{"id": "r2", "where": "the face you picked (x)", "what": "size", "mm": 1.0, "quote": LOCAL,
                      "faces": [moved["id"]], "labels": [moved["label"]], "sigs": [moved["sig"]], "rule": "NOTE-17"}]}
    ps = PW.with_picks({"status": "failed", "note": "down"}, req, surface)
    assert ps["status"] == "used" and ps["entries"] == [] and "Pick_1" not in ps["features"]
    assert ps["dropped"] == [f'"{LOCAL}": {PW.face_said(bore["label"])} {PW.GONE_WORDS}']
    # the same face, unmoved, is kept: one area of its own, an entry with the user's own numbers
    req["local"][0]["sigs"] = [bore["sig"]]
    ps = PW.with_picks(None, req, surface)
    assert ps["features"] == {"Pick_1": [bore["id"]]} and ps["dropped"] == []
    (e,) = ps["entries"]
    assert e["parts"] == ["Pick_1"] and e["min_mm"] == e["max_mm"] == 1.0 and e["rule"] == "NOTE-17"
    # the report row of a pick that was not kept says why, in the reader's words
    rep = FR.report(_one_tet(), {"rows": [{"id": "r2", "field": "local", "asked": "1 mm on x", "quote": LOCAL}],
                                 "local": [{**req["local"][0], "sigs": [moved["sig"]]}]},
                    places=PW.with_picks(None, {"local": [{**req["local"][0], "sigs": [moved["sig"]]}]}, surface))
    (r,) = rep["rows"]
    assert r["applied"] is False and "is no longer on the model as meshed" in r["delivered"]
    assert "no other face was guessed" in r["delivered"]


def test_a_unit_typed_with_the_pick_is_read_back_in_its_own_unit():
    assert PW._unit_of(2.54, "0.1 in here") == pytest.approx((0.1, "in"))
    assert PW._unit_of(2.0, "2 mm here") == (2.0, "mm")


def _one_tet():
    from meshpipeline.engines.gmsh.abaqus_deck import SolidMesh

    pts = [(0, 0, 0), (10, 0, 0), (5, 8.660254, 0), (5, 2.886751, 8.164966)]
    return SolidMesh(node_ids=np.arange(1, 5), xyz=np.array(pts, dtype=float) * 1e-3,
                     elements=np.array([[1, 2, 3, 4]], dtype=np.int64), element_volume=np.ones(1, dtype=np.int64))
