# Responsibility: Verify that an FEA solid's mesher corrects its own size for a count at most once, that both counts and the change
#   are read with the mesh or with the stop, that a build going on from a stop never does it, and that a count aim that fails is told.
# Boundaries: real builds of the route in this process on a small block; only the first size and the aim's surface step are put wrong.
# Collaborates with: meshpipeline.engineer.routes.gmsh_fea (_aim, _build).
from __future__ import annotations

import importlib.util
import json

import pytest

from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes import gmsh_fea as GF

pytestmark = pytest.mark.skipif(not importlib.util.find_spec("gmsh"), reason="gmsh")
ASK = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 1}, {"id": "C2", "op": "size", "where": ["all"], "size_mm": 6.0},
       {"id": "C3", "op": "count_target", "elements": 4000}]


@pytest.fixture
def lab(tmp_path, monkeypatch):
    import gmsh
    f = str(tmp_path / "block.step")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 60, 40, 20)
        gmsh.model.occ.synchronize()
        gmsh.write(f)
    finally:
        gmsh.finalize()
    route = GF.GmshFea(f, 1.0, threads=1)
    route.scene(tmp_path)
    made = []
    real = GF._generate

    def generate(*a, **k):
        real(*a, **k)
        made.append(sum(len(t) for t in a[0].model.mesh.getElements(3)[1]))
    monkeypatch.setattr(GF, "_generate", generate)

    def child(_module, args, **_k):
        GF._build(json.loads(open(args[1], encoding="utf-8").read()))
        return 0, 1.0, ""
    monkeypatch.setattr(GF, "run_child", child)
    return tmp_path, route, made


def _row(r):
    return next(a for a in r.applied if a["op"] == "count_target")["note"]


@pytest.mark.parametrize("off", [2.5, 0.3])
def test_a_count_far_off_is_corrected_once_and_both_counts_are_said(lab, monkeypatch, off):
    run, route, made = lab
    monkeypatch.setattr(GF, "_aim", lambda *a: (off, [], ""))
    r = route.build(run, "b1", ASK)
    assert r.ok and len(made) == 2, (r.error, made)
    said = next(n for n in r.notes if "changed once" in n)
    assert f"{made[0]:,} elements where 4,000 were asked" in said and f"x {off:g} to x" in said and said.endswith(f"{made[1]:,} elements")
    assert said in _row(r)                              # (the row is what the user reads)


def test_it_is_never_corrected_twice(lab, monkeypatch):
    run, route, made = lab
    monkeypatch.setattr(GF, "_aim", lambda *a: (2.5, [], ""))
    monkeypatch.setattr(GF, "COUNT_BAND", (0.9999, 1.0001))         # (nothing lands inside it)
    r = route.build(run, "b1", ASK)
    assert r.ok and len(made) == 2 and f"{made[1]:,} elements" in _row(r), (made, _row(r))


@pytest.mark.parametrize("op", ["fix_spot", "fix_split"])
def test_a_build_that_goes_on_from_a_stop_keeps_its_size(lab, monkeypatch, op):
    run, route, made = lab
    b0 = run / "builds" / "b0"
    b0.mkdir(parents=True)
    (b0 / "job.json").write_text(json.dumps({"controls": []}))
    monkeypatch.setattr(GF, "_aim", lambda *a: (2.5, [], ""))
    fix = {"fix_spot": {"how": "remesh", "faces": ["F1"], "size_mm": 6.0}, "fix_split": {"how": "script", "code": "pass"}}[op]
    r = route.build(run, "b1", [*ASK, {"id": "C4", "op": op, "base": "b0", **fix}])
    assert r.ok and len(made) == 1, (r.error, made)
    assert f"{made[0]:,} elements in one build (asked 4,000)" in _row(r), _row(r)


def test_a_count_aim_that_fails_reaches_opus_with_the_mesh(lab, monkeypatch):
    run, route, _made = lab
    monkeypatch.setattr(GF, "_surface", lambda *a: (_ for _ in ()).throw(RuntimeError("no room for this face")))
    r = route.build(run, "b1", ASK)
    assert r.ok, r.error
    said = next(n for n in r.notes if "no room for this face" in n)
    assert "4,000 elements asked" in said and "surface mesh 1" in said and "every size is x 1" in said and said in _row(r)


def test_and_with_the_stop_when_the_build_stops_too(lab, monkeypatch):
    run, route, _made = lab
    monkeypatch.setattr(GF, "_surface", lambda *a: (_ for _ in ()).throw(RuntimeError("no room for this face")))
    monkeypatch.setattr(GF, "_generate", lambda *a, **k: (_ for _ in ()).throw(SPOT.Stopped("it stopped", [1], [1], [])))
    r = route.build(run, "b1", ASK)
    at = SPOT.read(run / "builds" / "b1")
    assert not r.ok and "no room for this face" in at["count_not_aimed"]
