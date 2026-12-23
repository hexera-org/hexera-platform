"""A rework made and checked on a small mesh of its area, and put back (engines/bodyfit/spot_rework.py): the same mesh and
the same record as the whole mesh's own way."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("gmsh")

from tests.unit.engines.test_local_rework import _hex_grid  # noqa: E402

from meshpipeline.engines import cfd_cell_measures as CM  # noqa: E402
from meshpipeline.engines.bodyfit import local_rework as LR  # noqa: E402
from meshpipeline.engines.bodyfit import spot_rework as SR  # noqa: E402
from meshpipeline.engines.bodyfit.hexcore_block import read_boundary  # noqa: E402

KINDS = ("hexahedra", "prisms", "tetrahedra", "pyramids", "polyhedra")


def _checkmesh(monkeypatch, *, broken=lambda _m, _case: False) -> list[int]:
    """checkMesh, played by our own measures of the case's mesh: its record and its log. Returns the cells of each mesh it
    was asked to read."""
    import meshpipeline.engines.bodyfit.foam_exec as FE
    import meshpipeline.engines.bodyfit.runner as RN
    seen: list[int] = []

    def check(ws, **_k):
        m = CM.read_polymesh(Path(ws) / "constant" / "polyMesh")
        q, kind = CM._measure(m), CM.kind_of_cells(m)
        seen.append(int(m["n_cells"]))
        bad = broken(m, Path(ws))
        got = {"mesh_ok": not bad, "fatal": ["negative volume cells"] if bad else [], "failed_checks": int(bad),
               "cells": int(m["n_cells"]), "faces": len(m["owner"]), "skew_faces": 0, "severe_non_ortho_faces": 0,
               "max_non_ortho": float(q["non_orthogonality"].max()), "max_skewness": float(q["skewness"].max()),
               **{k: int((kind == i).sum()) for i, k in enumerate(KINDS)}}
        got["skew_fraction"] = 0.0
        (Path(ws) / "log.checkMesh").write_text(f"    Max aspect ratio = {float(q['aspect_ratio'].max()):.9g} OK.\n")
        return got
    monkeypatch.setattr(FE, "check_mesh", check)
    monkeypatch.setattr(RN, "_census", lambda *_a, **_k: {})
    return seen


def _case(case: Path, reworks: list[dict], n: int = 22) -> None:
    from meshpipeline.engines.bodyfit.foam_exec import check_mesh
    if not case.exists():
        _hex_grid(case, n=n)
        (case / "system").mkdir()
    (case / LR.REWORK_FILE).write_text(json.dumps({"base": "b1", "reworks": reworks, "limit_deg": 65}))
    (case / "mesh_quality.json").write_text(json.dumps(check_mesh(case)))


def _ways(tmp_path: Path, monkeypatch, reworks: list[dict], **how) -> tuple[Path, Path, list[int]]:
    """The same reworks on the same mesh: on small meshes, and on the whole one."""
    seen = _checkmesh(monkeypatch, **how)
    a, b = tmp_path / "small", tmp_path / "whole"
    _case(a, reworks)
    shutil.copytree(a, b)
    seen.clear()
    LR.run_reworks(a, bashrc="/none")
    asked = list(seen)
    with monkeypatch.context() as mp:
        mp.setattr(SR, "on_spot", lambda *_a, **_k: None)
        LR.run_reworks(b, bashrc="/none")
    return a, b, asked


def _same(a: Path, b: Path) -> dict:
    """One mesh: every point, cell and inner face has the same number in both, every patch the same faces (a face made new
    comes after its patch's old ones on the small way; the whole way may put it where the old one stood)."""
    x, y = CM.read(a), CM.read(b)
    ni = len(x["neighbour"])
    for k in ("points", "neighbour"):
        assert np.array_equal(x[k], y[k]), k
    for k in ("size", "owner"):
        assert np.array_equal(x[k][:ni], y[k][:ni]), k
    assert np.array_equal(x["verts"][:x["start"][ni]], y["verts"][:y["start"][ni]])
    pa, pb = (read_boundary(c / "constant" / "polyMesh") for c in (a, b))
    assert [(p["name"], p["startFace"], p["nFaces"]) for p in pa] == [(p["name"], p["startFace"], p["nFaces"]) for p in pb]

    def faces(m: dict, p: dict) -> list[tuple]:
        return sorted((int(m["owner"][f]), *m["verts"][m["start"][f]:m["start"][f] + m["size"][f]].tolist())
                      for f in range(p["startFace"], p["startFace"] + p["nFaces"]))
    assert all(faces(x, p) == faces(y, p) for p in pa)
    return x


FINER = {"id": "c1", "tool": "remesh_size", "where": {"point": [45, 45, 45], "radius_mm": 12}, "args": {"factor": 0.5}}
AT_WALL = {"id": "c2", "tool": "remesh_size", "where": {"box": [28, 28, 0, 52, 52, 14]}, "args": {"factor": 0.5}}


@pytest.mark.parametrize("reworks", [[FINER], [AT_WALL], [FINER, {**AT_WALL, "where": {"box": [128, 128, 0, 152, 152, 14]}}]])
def test_the_small_way_gives_the_whole_ways_mesh_and_record(tmp_path, monkeypatch, reworks):
    a, b, asked = _ways(tmp_path, monkeypatch, reworks)
    m = _same(a, b)
    assert asked and max(asked) < 0.5 * m["n_cells"]               # checkMesh never read the whole mesh
    ra, rb = (json.loads((c / LR.RESULTS_FILE).read_text()) for c in (a, b))
    for x, y in zip(ra["rows"], rb["rows"], strict=True):
        assert x["done"] and y["done"]
        x, y = x["record"], y["record"]
        assert {k: x[k] for k in ("tool", "before", "after", "outside")} == {k: y[k] for k in ("tool", "before", "after", "outside")}
        assert x["area"] == y["area"]
    assert ra["views"] == rb["views"]
    qa, qb = (json.loads((c / "mesh_quality.json").read_text()) for c in (a, b))
    qa["bodyfit"], qb["bodyfit"] = None, None                      # (the rows' seconds)
    assert set(qa) == set(qb)
    for k, v in qb.items():
        assert qa[k] == (pytest.approx(v, rel=1e-6, abs=1e-6) if isinstance(v, float) else v), k
    assert np.array_equal(np.load(a / LR.MADE_FILE), np.load(b / LR.MADE_FILE))
    assert not (a / SR.SPOT_DIR).exists()


@pytest.mark.parametrize("rework", [FINER, AT_WALL])
def test_a_rework_tried_before_its_build_is_not_worked_out_again(tmp_path, monkeypatch, rework):
    seen = _checkmesh(monkeypatch)
    base, a = tmp_path / "base", tmp_path / "a"
    _case(base, [rework])
    shutil.copytree(base, a)
    files = {f: f.read_bytes() for f in base.rglob("*") if f.is_file()}
    said = json.loads((base / "mesh_quality.json").read_text())
    seen.clear()
    (out := tmp_path / "try").mkdir()
    rec = SR.try_out(base, rework, said, out, a / LR.TRIED_DIR, limit_deg=65.0)
    assert rec["changed"] and not seen and not any(out.iterdir())
    assert {f: f.read_bytes() for f in base.rglob("*") if f.is_file()} == files, "the base stays as it is"
    # a build has the base's worst aspect ratio from the file that asks for the reworks: its log stays with the base
    aspect = SR._aspect(a / "log.checkMesh")
    (a / "log.checkMesh").unlink()
    LR.run_reworks(b := Path(shutil.copytree(base, tmp_path / "b")), bashrc="/none")
    (a / LR.REWORK_FILE).write_text(json.dumps({"base": "b1", "reworks": [{**rework, "tried": True}], "limit_deg": 65,
                                                LR.ASPECT: aspect}))
    seen.clear()
    monkeypatch.setattr(LR, "run_one", lambda *_a, **_k: pytest.fail("worked out twice"))
    LR.run_reworks(a, bashrc="/none")
    m = _same(a, b)
    assert len(seen) == 2 and max(seen) < 0.5 * m["n_cells"], "checkMesh read the small mesh, before and after"
    row, plain = (json.loads((c / LR.RESULTS_FILE).read_text())["rows"][0] for c in (a, b))
    assert row["done"] and row["note"] == LR.rework_words(rework, rec, "b1")
    assert {k: row["record"][k] for k in ("before", "after", "outside")} == {k: plain["record"][k] for k in ("before", "after", "outside")}
    assert not (a / LR.TRIED_DIR).exists() and SR._aspect(a / "log.checkMesh") == pytest.approx(SR._aspect(b / "log.checkMesh"))


def test_a_change_checkmesh_refuses_never_reaches_the_mesh(tmp_path, monkeypatch):
    a, b, asked = _ways(tmp_path, monkeypatch, [FINER],
                        broken=lambda m, case: bool((CM.volumes_and_centres(m)[0] < 0.9e-6).any()))
    m = _same(a, b)
    assert m["n_cells"] == 22 ** 3 and max(asked) < m["n_cells"]
    row = json.loads((a / LR.RESULTS_FILE).read_text())["rows"][0]
    assert not row["done"] and "negative volume" in row["note"] and "undone" in row["note"]


def test_a_mesh_that_failed_a_check_is_checked_whole_after_it(tmp_path, monkeypatch):
    seen = _checkmesh(monkeypatch)
    a = tmp_path / "a"
    _case(a, [FINER])
    q = json.loads((a / "mesh_quality.json").read_text())
    (a / "mesh_quality.json").write_text(json.dumps({**q, "mesh_ok": False, "failed_checks": 1}))
    seen.clear()
    LR.run_reworks(a, bashrc="/none")
    got = json.loads((a / "mesh_quality.json").read_text())
    assert seen[-1] == got["cells"] > q["cells"] and got["mesh_ok"] and max(seen[:-1]) < 0.5 * q["cells"]


def test_a_fix_that_changed_nothing_leaves_the_record_as_it_was(tmp_path, monkeypatch):
    seen = _checkmesh(monkeypatch)
    a = tmp_path / "a"
    _case(a, [{"id": "c1", "tool": "improve_quality", "where": {"point": [45, 45, 45], "radius_mm": 12}}])
    files = {f.name: f.read_bytes() for f in (a / "constant" / "polyMesh").iterdir()}
    q, n = json.loads((a / "mesh_quality.json").read_text()), len(seen)
    LR.run_reworks(a, bashrc="/none")
    assert {f.name: f.read_bytes() for f in (a / "constant" / "polyMesh").iterdir()} == files
    got = json.loads((a / "mesh_quality.json").read_text())
    assert {k: got[k] for k in q} == q and max(seen[n:], default=0) < 0.5 * q["cells"]


def test_an_area_of_half_the_mesh_is_made_on_the_whole_one(tmp_path, monkeypatch):
    seen = _checkmesh(monkeypatch)
    a = tmp_path / "a"
    _hex_grid(a, n=6)
    (a / "system").mkdir()
    _case(a, [FINER])
    seen.clear()
    LR.run_reworks(a, bashrc="/none")
    assert seen[0] == 216 and json.loads((a / LR.RESULTS_FILE).read_text())["rows"][0]["done"]


WAS = {"mesh_ok": True, "fatal": [], "failed_checks": 0, "cells": 1000, "faces": 3000, "hexahedra": 900, "skew_faces": 0,
       "max_non_ortho": 70.0, "max_skewness": 3.0, "max_aspect_ratio": 50.0}
SMALL = {**WAS, "cells": 100, "faces": 330, "hexahedra": 90, "max_non_ortho": 60.0, "max_skewness": 1.0, "max_aspect_ratio": 9.0}


def test_what_two_small_checks_say_of_the_whole_mesh():
    better = {**SMALL, "cells": 120, "faces": 390, "hexahedra": 80, "max_non_ortho": 40.0}
    q = SR.after_of(WAS, SMALL, better)
    assert (q["cells"], q["faces"], q["hexahedra"]) == (1020, 3060, 890)
    assert (q["max_non_ortho"], q["max_skewness"], q["max_aspect_ratio"]) == (70.0, 3.0, 50.0)
    assert SR.after_of(WAS, SMALL, {**better, "max_non_ortho": 80.0})["max_non_ortho"] == 80.0
    # the worst cell was in the area and is gone: the next worst is not known from here
    assert SR.after_of(WAS, {**SMALL, "max_non_ortho": 70.0}, better) is None
    assert SR.after_of({**WAS, "mesh_ok": False}, SMALL, better) is None
