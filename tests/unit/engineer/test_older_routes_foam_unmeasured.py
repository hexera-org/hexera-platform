# Responsibility: Verify wave 7 cfd R4: a snappyHexMesh / cfMesh build (engineer/routes/foam_cfd._measure) with no
# checkMesh record (mesh_quality.json) is never measured as "checkMesh faults: 1" / "see the failed checks" - an
# unmeasured check is not a failed one (nor a passed one): the build fails as unmeasured, as the hex core's does.
# Boundaries: the build's case is stood in (patches, wall facts, downloads); no OpenFOAM.
# Collaborates with: engineer/routes/foam_cfd.py, engineer/routes/hexcore.py.
from __future__ import annotations

import json

from meshpipeline.engineer.routes import foam_cfd as FC
from meshpipeline.engineer.routes import hexcore as HC
from meshpipeline.engines.bodyfit import polymesh_surface as PS


def _job(tmp_path, *, with_quality: bool) -> dict:
    out = tmp_path / "b1"
    (out / "case").mkdir(parents=True)
    (out / "plan.json").write_text(json.dumps({"wall": "wall", "domain_min": [0, 0, 0], "domain_max": [1, 1, 1]}))
    if with_quality:
        (out / "case" / "mesh_quality.json").write_text(json.dumps({"cells": 10, "hexahedra": 10, "mesh_ok": True}))
    scene = tmp_path / "scene.json"
    scene.write_text(json.dumps({"parts": [], "faces": []}))
    return {"out": str(out), "scene": str(scene), "engine": "snappy"}


def _stand_in(monkeypatch):
    monkeypatch.setattr(PS, "read_boundary_patches", lambda path: [{"name": "wall", "type": "wall"}])
    monkeypatch.setattr(HC, "_wall_facts", lambda *a, **k: ({}, {}))
    monkeypatch.setattr(HC, "downloads", lambda ws: {})


def test_a_build_with_no_checkmesh_record_fails_as_unmeasured_never_as_a_checkmesh_fault(tmp_path, monkeypatch):
    _stand_in(monkeypatch)
    job = _job(tmp_path, with_quality=False)
    FC._measure(job)
    result = json.loads((tmp_path / "b1" / "result.json").read_text())
    assert result["ok"] is False and "checkMesh" in result["error"]
    assert not (tmp_path / "b1" / "mesh_facts.json").exists()
    assert not any("see the failed checks" in n for n in result.get("notes") or [])


def test_a_build_with_its_checkmesh_record_is_measured(tmp_path, monkeypatch):
    _stand_in(monkeypatch)
    job = _job(tmp_path, with_quality=True)
    FC._measure(job)
    result = json.loads((tmp_path / "b1" / "result.json").read_text())
    assert result["ok"] is True, result["error"]
    facts = json.loads((tmp_path / "b1" / "mesh_facts.json").read_text())
    assert facts["quality"]["mesh_ok"] is True and "checkMesh: Mesh OK" in result["notes"]
