# Responsibility: Verify NOTE-17's face seam (engines/cfd_picked): a face picked on the uploaded CAD's face map is written as its own triangles (picked_<n>.stl), and the face map reaches an engine only through the contract seam.
# Boundaries: plain requirement sets; the plate case needs OCP (skipped without it); no mesher run. The snappyHexMesh levers that once sized these faces are gone (3D snappy is Opus's, engineer/routes/foam_cfd).
from __future__ import annotations

import json

import pytest

from meshpipeline.cad import face_map as FM
from meshpipeline.contracts import geometry_check as GC
from meshpipeline.engines import cfd_picked as CP
from meshpipeline.engines import mesh_requirements as MR

LOCAL = "1 mm here"


def _req(where: str, what: str = "size", value: float | None = 1, quote: str = LOCAL, faces=None) -> dict:
    args = json.dumps({"stated_unit": "none", "sizes": [], "counts": [], "layers": [], "physics": [],
                       "element_kind": [], "limits": [], "other": [],
                       "local": [{"where": where, "what": what, "value": value, "unit": "mm" if value else "none",
                                  "quote": quote}]})
    req, dropped, _na = MR.check(args, quote, route="flow")
    assert not dropped, dropped
    if faces:
        req = MR.bind_picks(req, [{"text": quote, "faces": faces}], cells=True)
    return req


def test_the_plate_s_bore_picked_on_the_cad_face_map_is_written_as_its_own_surface(tmp_path):
    pytest.importorskip("OCP.BRepPrimAPI")
    from tests import fea_fixtures as fx

    fm = FM.from_cad(fx.plate_with_hole(), mm_per_unit=1.0, scale_to_m=0.001)
    k = FM.face_at(fm, [0.0675, 0.030, 0.002], [-1.0, 0.0, 0.0])
    face = {"id": fm.names[k], "label": FM.label(fm, k), "sig": FM.signature(fm, k)}
    req = _req("here", faces=[face])
    rid = req["local"][0]["id"]
    got = CP.resolve(tmp_path, req, "", surface=CP.face_map_surface(fm, 1.0))
    assert got[rid]["file"] == "picked_1"
    assert len(CP.triangles(tmp_path, "picked_1")) == int((fm.label == k).sum())


def test_the_face_map_reaches_an_engine_only_through_the_contract_seam(monkeypatch):
    monkeypatch.setattr(GC, "_face_map_reader", None)
    assert GC.face_map("s1") == (None, 1.0)                        # nothing configured: every pick is told
    GC.set_face_map_reader(lambda sid: ("MAP-" + sid, 2.0))
    assert GC.face_map("s1") == ("MAP-s1", 2.0) and GC.face_map("") == (None, 1.0)

    def broken(_sid):
        raise OSError("store down")

    GC.set_face_map_reader(broken)
    assert GC.face_map("s1") == (None, 1.0)                        # never raises
    GC.set_face_map_reader(None)
