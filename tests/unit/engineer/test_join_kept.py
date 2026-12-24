"""An assembly joined once: the scene keeps the joined part, and every build reads it back with the scene's own numbers
(engineer/gmsh_prep.Joined, engineer/gmsh_facts._loaded)."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pytest

gmsh = pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer import gmsh_prep as PREP  # noqa: E402


@pytest.fixture()
def assembly(tmp_path) -> Path:
    """A plate, a pin through it, a block beside it that touches, a ball that bites the block, one body on its own."""
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        occ.addBox(0, 0, 0, 40, 30, 4)
        occ.addCylinder(10, 10, -5, 0, 0, 20, 3)
        occ.addBox(40, 0, 0, 10, 30, 12)
        occ.addSphere(45, 15, 12, 4)
        occ.addBox(100, 0, 0, 5, 6, 7)
        occ.synchronize()
        gmsh.write(str(tmp_path / "parts.step"))
    finally:
        gmsh.finalize()
    return tmp_path / "parts.step"


@pytest.fixture()
def joins(monkeypatch) -> list[int]:
    """How often bodies were joined; every join takes a while longer than reading so small a part does."""
    made: list[int] = []
    real = PREP._fragment

    def slow(g, bodies, within, numbers):
        made.append(len(bodies))
        time.sleep(1.5)
        return real(g, bodies, within, numbers)
    monkeypatch.setattr(PREP, "_fragment", slow)
    return made


def _numbered() -> dict:
    """Every entity in gmsh by its number, with what it is."""
    m = gmsh.model
    out = {f"{d}/{t}": (sorted(map(int, m.getAdjacencies(d, t)[1])), [round(v, 7) for v in m.occ.getCenterOfMass(d, t)], round(m.occ.getMass(d, t), 6))
           for d in (1, 2, 3) for _d, t in m.getEntities(d)}
    return out | {f"0/{t}": [round(v, 7) for v in m.getValue(0, t, [])] for _d, t in m.getEntities(0)} | \
        {f"name {t}": m.getEntityName(3, t) for _d, t in m.getEntities(3)}


def _load(step: Path, **how) -> tuple[dict, dict, list[list[int]]]:
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        loaded = GF.load(gmsh, str(step), **how)
        return loaded, _numbered(), PREP.mesh_groups(gmsh)
    finally:
        gmsh.finalize()


def _tolerances(brep: Path) -> dict[str, list[float]]:
    """How far the kernel lets each face, edge and point of a part be off, in their order."""
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_VERTEX
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS, TopoDS_Shape
    from OCP.TopTools import TopTools_IndexedMapOfShape
    shape, out = TopoDS_Shape(), {}
    BRepTools.Read_s(shape, str(brep), BRep_Builder())
    for name, kind, cast in (("faces", TopAbs_FACE, TopoDS.Face_s), ("edges", TopAbs_EDGE, TopoDS.Edge_s), ("points", TopAbs_VERTEX, TopoDS.Vertex_s)):
        found = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shape, kind, found)
        out[name] = [BRep_Tool.Tolerance_s(cast(found.FindKey(i))) for i in range(1, found.Extent() + 1)]
    return out


def test_a_kept_join_has_every_tolerance_it_was_made_with(assembly, tmp_path, monkeypatch, joins):
    made: list[Path] = []
    real = PREP.Joined._open

    def opened(self, brep, model):              # (the join as OpenCascade made it is still in gmsh here)
        made.append(tmp_path / f"as_made_{len(made)}.brep")
        self.gmsh.write(str(made[-1]))
        real(self, brep, model)
        self.gmsh.write(str(tmp_path / "taken.brep"))
    monkeypatch.setattr(PREP.Joined, "_open", opened)
    _load(assembly, keep=tmp_path)
    first, taken = _tolerances(made[0]), _tolerances(tmp_path / "taken.brep")
    assert len(first["faces"]) > 22 and first == taken


def _scene(folder: Path, loaded: dict) -> Path:
    (folder / "scene.json").write_text(json.dumps({"loaded": loaded}))
    return folder / "scene.json"


@pytest.mark.parametrize("reading", [None, {"apart": ["P4"]}])
def test_a_build_reads_the_join_its_scene_made_number_for_number(assembly, tmp_path, joins, reading):
    keep = tmp_path / "scene"
    keep.mkdir()
    loaded, first, groups = _load(assembly, keep=keep, reading=reading)
    made = len(joins)
    assert made and loaded["join_kept"] is True and {p.name for p in keep.iterdir()} >= {PREP.JOINED_BREP, PREP.JOINED_FACTS} <= set(PREP.KEPT_FILES)
    scene = _scene(keep, loaded)
    again, same, same_groups = _load(assembly, kept=keep, reading=reading, scene=scene)
    assert len(joins) == made                                   # (nothing was joined)
    assert same == first and same_groups == groups
    assert json.loads(json.dumps(again)) == json.loads(scene.read_text())["loaded"]
    if reading:
        assert len(groups) == 2 and f"P{groups[1][0]} left out of the join" in loaded["bond_words"] and first[f"3/{groups[1][0]}"][2] == pytest.approx(4 / 3 * 3.14159265 * 64, rel=1e-3)
    # THE FILE IS GONE (another machine), or is another part's: joined again, and every number is the same
    (keep / PREP.JOINED_BREP).unlink()
    shutil.copy(keep / PREP.KEPT_BREP, keep / PREP.JOINED_BREP) if (keep / PREP.KEPT_BREP).exists() else None
    later, once_more, _g = _load(assembly, kept=keep, reading=reading, scene=scene)
    assert len(joins) > made and once_more == first and later["bodies"] == loaded["bodies"]


def test_what_each_body_became_is_said_in_the_numbers_it_has_now(assembly, tmp_path, joins):
    loaded, now, _g = _load(assembly, keep=tmp_path)
    drawn = {"body1": 40 * 30 * 4, "body2": 3.14159265 * 9 * 20, "body3": 10 * 30 * 12, "body4": 4 / 3 * 3.14159265 * 64, "body5": 5 * 6 * 7}
    for body, volume in drawn.items():
        assert sum(now[f"3/{p[1:]}"][2] for p in loaded["bodies"][body]) == pytest.approx(volume, rel=1e-4)
    assert set(loaded["bodies"]["body1"]) & set(loaded["bodies"]["body2"])          # (where the pin bites the plate)
    assert loaded["as_drawn"] == {"bodies": 5, "faces": 6 + 3 + 6 + 1 + 6}


def test_a_join_quicker_than_the_reading_is_made_again_and_numbered_as_ever(assembly, tmp_path, monkeypatch):
    clock = iter(range(1000))           # (reading: one tick, joining: one tick)
    monkeypatch.setattr(GF.time, "monotonic", lambda: float(next(clock)))
    loaded, first, _g = _load(assembly, keep=tmp_path)
    assert "join_kept" not in loaded and not (tmp_path / PREP.JOINED_BREP).exists()
    assert _load(assembly, kept=tmp_path, scene=_scene(tmp_path, loaded))[1] == first


@pytest.mark.parametrize("reading, unit", [({"apart": ["P4"]}, 1.0), ({"bond": False}, 1.0), ({"join_within_mm": 0.01}, 1.0), ({"heal": True}, 1.0),
                                          ({"scaling": "gmsh"}, 1.0), (None, 25.4)])
def test_a_plan_changed_after_the_card_never_takes_the_join_made_before_it(assembly, tmp_path, joins, reading, unit):
    """Another body left out, no join wanted, another gap, another unit: the part a build then reads is the one asked for now, the
    same as if nothing had ever been kept."""
    keep, bare = tmp_path / "scene", tmp_path / "bare"
    keep.mkdir(), bare.mkdir()
    loaded, first, _g = _load(assembly, keep=keep)
    assert loaded["join_kept"] is True
    fresh, wanted, _g = _load(assembly, kept=bare, reading=reading, unit_to_mm=unit, scene=_scene(bare, loaded))
    made = len(joins)
    got, now, _g = _load(assembly, kept=keep, reading=reading, unit_to_mm=unit, scene=_scene(keep, loaded))
    assert len(joins) > made or reading == {"bond": False}
    assert now == wanted and got.get("bodies") == fresh.get("bodies") and got["bonded"] == fresh["bonded"]
    if reading not in ({"heal": True}, {"scaling": "gmsh"}, {"join_within_mm": 0.01}):
        assert now != first


@pytest.mark.parametrize("name", [PREP.JOINED_BREP, PREP.JOINED_FACTS])
@pytest.mark.parametrize("left", [0.0, 0.5, 0.99])
def test_a_kept_join_half_written_is_made_again_and_never_ends_a_build(assembly, tmp_path, joins, name, left):
    loaded, first, groups = _load(assembly, keep=tmp_path)
    whole = (tmp_path / name).read_bytes()
    (tmp_path / name).write_bytes(whole[:int(left * len(whole))])
    made = len(joins)
    again, now, same_groups = _load(assembly, kept=tmp_path, scene=_scene(tmp_path, loaded))
    assert len(joins) > made and now == first and same_groups == groups and again["bodies"] == loaded["bodies"]


def test_a_build_planned_on_a_join_of_its_own_never_takes_a_kept_one(assembly, tmp_path, joins):
    loaded, _n, _g = _load(assembly, keep=tmp_path)
    before = {k: v for k, v in loaded.items() if k != "join_kept"}
    made = len(joins)
    got, _n, _g = _load(assembly, kept=tmp_path, scene=_scene(tmp_path, before))
    assert len(joins) > made and "join_kept" not in got


def test_no_answer_of_the_kernel_is_never_kept(assembly, tmp_path, monkeypatch):
    def fails(*_a):
        time.sleep(1.0)
        raise RuntimeError("no memory")
    monkeypatch.setattr(PREP, "_fragment", fails)
    loaded, _n, _g = _load(assembly, keep=tmp_path)
    assert loaded["not_joined"] and "join_kept" not in loaded and not (tmp_path / PREP.JOINED_FACTS).exists()


def test_a_join_that_does_not_read_back_as_it_was_leaves_the_scene_its_own(assembly, tmp_path, monkeypatch, joins):
    real = PREP.Joined._whole
    seen: list[dict] = []

    def whole(self):
        seen.append(real(self))
        if len(seen) == 2:
            seen[-1]["faces"][0][1] = []           # (a face that lost its body on the way)
        return seen[-1]
    monkeypatch.setattr(PREP.Joined, "_whole", whole)
    loaded, now, _g = _load(assembly, keep=tmp_path)
    assert len(seen) == 2 and "join_kept" not in loaded and not (tmp_path / PREP.JOINED_BREP).exists()
    assert sum(k.startswith("3/") for k in now) == len(seen[0]["bodies"])
