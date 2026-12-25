# Responsibility: Verify that flow inside a part never leaves the pipeline approved on 22 Dec: every reason no fluid was found is
#   one stop to Opus with a script that really runs there, whatever our staging called it.
# Boundaries: the reasons are read from the staging's own source, so one added later is tested too. The routes' code, the
#   staging, the locked box and the case's plan run; the hex core's own machine (hexcore.run_case) answers.
from __future__ import annotations

import inspect
import json
import re
from pathlib import Path

import numpy as np
import pytest
from tests.unit.engineer.recorded import SAID as FIX_WORDS
from tests.unit.engineer.test_any_failure import FLUID, SAID, Mesher, Opus, _children, _route, cads  # noqa: F401

from meshpipeline.cad.stl_io import write_stl_binary
from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import cfd_wall as CW
from meshpipeline.engineer.routes import hexcore_internal as HI
from meshpipeline.engines.bodyfit import internal as I
from meshpipeline.sandbox import picture_jail

jailed = pytest.mark.skipif(not picture_jail.available()[0], reason="no locked box on this machine")


def _reasons() -> list[str]:
    """Every reason the staging can stop for, from its source, and one nobody has thought of."""
    from meshpipeline.engines.bodyfit import fluid_solid as FS
    got = set(re.findall(r'(?:stopped|aside|refused)\(\s*"(\w+)"', inspect.getsource(I.stage_fluid))) | set(FS.WORDS)
    assert {"leak", "staging", "too_few_ports", "into_nothing", "volume_off"} <= got, got
    return sorted(got | {"a reason made up here"})


@pytest.mark.parametrize("why", _reasons())
def test_every_reason_no_fluid_was_found_is_a_stop_with_a_script(tmp_path, why):
    from meshpipeline.engines.bodyfit import fluid_solid as FS
    for problem in ({}, {"kind": FS.PROBLEM_KIND.get(why, "ours"), "users_to_settle": True}):
        (tmp_path / I.STAGING_STOP).write_text(json.dumps({"why": why, "words": SAID, "problem": problem}))
        got = HI.no_fluid_stop([tmp_path])
        assert got["kind"] == "no_fluid" and got["stopped_by"] == why and SAID in got["why"]
        assert not CW.ways(got)["script"].cannot and CW.own({"how": "script", "code": "x"}, got)["how"] == CW.SCRIPT_FLUID.HOW


def test_a_staging_that_left_no_record_is_a_stop_too(tmp_path):
    (tmp_path / "port_declaration.json").write_text(json.dumps([
        {"name": "inlet", "type": "inlet", "near_mm": [1, 2, 3]}, {"name": "wall", "type": "wall", "near_mm": [0, 0, 0]}]))
    got = HI.no_fluid_stop([tmp_path / "none", tmp_path], "OSError: the disk was full")
    assert "the disk was full" in got["why"] and got["places"] == [{"at_mm": [1.0, 2.0, 3.0], "opening": "inlet"}]


def _leaky(path: Path, base: Path | None = None) -> None:
    """The bored block in two halves that stand 4 mm apart: the fluid gets out between them, at z 30. `base`: a run's own
    folder, with the CAD, its record and the part's surface in metres as a run stages them."""
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        for z in (0, 32):
            occ.cut([(3, occ.addBox(-10, -10, z, 20, 20, 28))], [(3, occ.addCylinder(0, 0, z - 1, 0, 0, 30, 5))])
        occ.synchronize()
        gmsh.write(str(path))
        if base is not None:
            gmsh.option.setNumber("Mesh.MeshSizeMax", 4.0)
            gmsh.model.mesh.generate(2)
            _tags, xyz, _ = gmsh.model.mesh.getNodes()
            at = dict(zip(_tags.tolist(), xyz.reshape(-1, 3) * 1e-3, strict=True))
            tris = gmsh.model.mesh.getElementsByType(2)[1].reshape(-1, 3)
            base.mkdir()
            HI._stage_cad(path, base, 1.0)
            write_stl_binary(base / "input.stl", np.array([[at[n] for n in t] for t in tris.tolist()]))
    finally:
        gmsh.finalize()


@jailed
def test_a_leak_stops_at_its_hole_and_opus_makes_the_fluid(tmp_path, monkeypatch):
    """The staging itself runs. Opus was told of the hole, no build stopped for it, and its script was read as one for the
    wall layers and never ran (22 Dec)."""
    _leaky(tmp_path / "bored.step")
    mesher = Mesher(monkeypatch, None)
    run = tmp_path / "run"
    o = Opus("bodyfit", _route("bodyfit", True, tmp_path), run)
    assert not o.build("b1").ok and not mesher.handed
    got = o.stop("b1")
    assert got["kind"] == "no_fluid" and got["step"] == "the wall surface", got
    assert got["places"] and abs(got["places"][0]["at_mm"][2] - 30.0) < 4.0, got["places"]
    c = o.script("R = 5.0\n" + FLUID)
    o.build("b2")
    row = next(r for r in json.loads((run / "builds" / "b2" / "result.json").read_text())["applied"] if r.get("id") == c["id"])
    assert row["done"] and "the space your script made" in row["note"], row
    assert len(mesher.handed) == 1, "and the mesher was handed it"


def test_the_ways_to_the_fluid_are_the_ones_the_staging_knows():
    from meshpipeline.engineer import fluid_way as WAY
    from meshpipeline.engines.workspace_facts import FLUID_WAYS
    assert {"wrap", *CW.FLUID_BY} == set(FLUID_WAYS)
    off = {"kind": "no_fluid", "stopped_by": "volume_off"}
    for how, a in [("wrap", {"size_mm": 2.0}), *(("again", {"by": b}) for b in CW.ways(off)["again"].by)]:
        c = CW.own({"how": how, **a}, off)
        assert WAY.of([c]) is c and WAY.way(c)["how"] == a.get("by", "wrap"), c
    assert "kernel_solid" in CW.ways(off)["again"].by and "kernel_solid" not in CW.ways({"kind": "no_fluid"})["again"].by


@pytest.mark.parametrize("answer", [{"how": "again", "by": "part_triangles"}, {"how": "again", "by": "staged_wall"},
                                    {"how": "wrap", "size_mm": 3.0}], ids=["part_triangles", "staged_wall", "wrap"])
def test_another_way_to_the_fluid_is_taken_at_a_leak_or_the_stop_stands_with_why(tmp_path, monkeypatch, answer):
    """The real staging, by the way Opus names and no other, on the block whose halves stand 4 mm apart."""
    _leaky(tmp_path / "bored.step", tmp_path / "base")
    mesher, run = Mesher(monkeypatch, None), tmp_path / "run"
    route = _route("bodyfit", True, tmp_path)
    route.base = str(tmp_path / "base")
    o = Opus("bodyfit", route, run)
    assert not o.build("b1").ok and o.stop("b1")["stopped_by"] == "leak"
    got = o.s._t_fix_spot({**FIX_WORDS, **answer, "why": "tried here"}, None)
    assert "refused" not in got, got
    o.build("b2")
    if not mesher.handed:
        now = o.stop("b2")
        print("NOT TAKEN", answer, now["your_last_fix_stopped"])
        assert now["stopped_by"] == "leak" and now["places"] and now["your_last_fix_stopped"], now
        return
    rows = [r for r in json.loads((run / "builds" / "b2" / "result.json").read_text())["applied"] if r.get("id") == got["set"]]
    print("TAKEN", answer, rows)
    assert len(rows) == 1 and rows[0]["done"] and "cm3" in rows[0]["note"], rows


@jailed
@pytest.mark.parametrize("why", ["staging", "two_fluids", "seed_in_metal"])
def test_the_script_runs_whatever_the_staging_called_it(cads, tmp_path, monkeypatch, why):  # noqa: F811
    async def none(ws, state, **_k):
        (Path(ws) / I.STAGING_STOP).write_text(json.dumps({"why": why, "words": SAID}))
        return {"ok": False, "why": why, "words": SAID}
    monkeypatch.setattr(I, "stage_fluid", none)
    mesher = Mesher(monkeypatch, None)
    o = Opus("bodyfit", _route("bodyfit", True, cads), tmp_path)
    assert not o.build("b1").ok
    assert o.stop("b1")["stopped_by"] == why
    o.script("R = 5.0\n" + FLUID)
    o.build("b2")
    assert len(mesher.handed) == 1, o.s.s["builds"]["b2"]["error"]


def test_a_build_that_failed_before_it_wrote_anything_is_still_a_stop_of_the_wall(cads, tmp_path):  # noqa: F811
    o = Opus("bodyfit", _route("bodyfit", True, cads), tmp_path)
    o.route.unforeseen(tmp_path, "b9", SAID)
    got = CW.read(tmp_path / "builds" / "b9")
    assert got["kind"] == "unforeseen" and got["stage"] == CW.STAGE and SAID in got["why"]


# ------------------------------------------------------------------------------------------------- several separate spaces
class Spaces:
    """run_spaces on two spaces side by side in x, each meshed by a stand-in; the merge and the check answer as told."""

    def __init__(self, ws, monkeypatch):
        from meshpipeline.engines.bodyfit import internal_run as IR
        from meshpipeline.engines.bodyfit import runner as R
        from meshpipeline.engines.bodyfit import spot_fill as SF
        self.ws, self.IR, self.SF, self.made = ws, IR, SF, []
        self.merge, self.fatal, self.at, self.misses, self.stands = 0, [], [], "", {}

        def one(sub, _spec, **_k):
            self.made.append(sub.name)
            x = 100.0 * int(sub.name[1:])
            (sub / "constant" / "polyMesh").mkdir(parents=True, exist_ok=True)
            (sub / "constant" / "polyMesh" / "owner").write_text("x")
            (sub / SF.KEPT).write_text("{}")
            np.savez(sub / SF.COLUMNS, V=np.array([[x, 0, 0], [x + 10, 10, 10]]), T=np.zeros((0, 3), int), s=np.ones(2))
            return {"rc": 0, "bodyfit": {"surface": {"ok": True}, "pick": {"route": "iP"}, "built": {"route": "iP", "cells": 10},
                                        "routes": [{"route": "iP", "mesh_ok": sub.name not in self.stands}],
                                        **({"spot": dict(self.stands[sub.name])} if sub.name in self.stands else {})}}

        def foam(_ws, _cmd, log, **_k):
            if self.merge:
                (ws / log).write_text(f"reading\n--> FOAM FATAL ERROR: {SAID}\n" + "From virtual Foam::some::function() in file some.C\n" * 20)
            return self.merge
        monkeypatch.setattr(IR, "_run_one", one)
        monkeypatch.setattr(R, "_write_system", lambda *a, **k: None)
        monkeypatch.setattr(R, "_foam", foam)
        monkeypatch.setattr(R, "_census", lambda *a, **k: {})
        def check(_ws, **_k):
            """checkMesh's words, and how they are read."""
            (ws / "log.checkMesh").write_text(f" ***{self.misses}\n  <<Writing 1 faces to set skewFaces\n" if self.misses else "Mesh OK.\n")
            return {"cells": 20, "fatal": list(self.fatal), "mesh_ok": not (self.fatal or self.misses)}
        monkeypatch.setattr(R, "_check", check)
        monkeypatch.setattr("meshpipeline.engines.bodyfit.bad_cells.missed", lambda *a, **k: [
            {"set": "skewFaces", "at_m": np.array(self.at, dtype=float).reshape(-1, 3)}] if self.at else [])

    def run(self, fixes=(), resume=False):
        self.made.clear()
        spec = {"wall_name": "wall", "layers": 5, "first_m": 1e-5, "wall_m": 1e-3, self.SF.FIXES: list(fixes),
                self.SF.RESUME: resume}
        spaces = [{"volume_m3": 1, "openings": [f"in_{k}", f"out_{k}"]} for k in "ab"]
        return self.IR.run_spaces(self.ws, spec, spaces, bashrc="")


def test_spaces_that_cannot_be_put_side_by_side_are_a_stop_of_that_step_and_all_kept(tmp_path, monkeypatch):
    """It was read as a wall that failed, with no word of the merge (22 Dec)."""
    from meshpipeline.engineer.routes import hexcore_spot as SC
    s = Spaces(tmp_path, monkeypatch)
    s.merge = 1
    got = s.run()["bodyfit"]
    assert got["spot"]["kind"] == "spaces" and SAID in got["spot"]["why"] and not got.get("built") and "surface" not in got
    assert SC.step(got["spot"]) == "putting the separate spaces side by side" and "the mesh of every space" in got["spot"]["kept"]
    s.merge = 0
    assert s.run(resume=True)["bodyfit"]["built"] and not s.made, "a space already meshed was made again"


def test_broken_cells_of_the_merged_mesh_stop_at_their_places_and_a_fix_there_is_made(tmp_path, monkeypatch):
    s = Spaces(tmp_path, monkeypatch)
    s.fatal, s.at = ["2 negative volumes"], [[0.205, 0.005, 0.005]]
    out = s.run()
    assert out["rc"] == 1 and "quality" not in out and not out["bodyfit"].get("built")
    assert out["bodyfit"]["spot"]["kind"] == "cells" and out["bodyfit"]["spot"]["at_mm"] == [[205.0, 5.0, 5.0]]
    # the space the fix lies in is made again, the other one stays
    s.fatal = []
    fix = {"id": "C1", "how": "finer_cells", "balls": [[205.0, 5.0, 5.0, 2.0]], "boxes": []}
    assert s.run([fix], resume=True)["bodyfit"]["built"] and s.made == ["s2"]


def test_a_check_the_merged_mesh_misses_is_told_beside_it_with_every_space_made(tmp_path, monkeypatch):
    s = Spaces(tmp_path, monkeypatch)
    s.misses, s.at = "Max skewness = 9", [[0.205, 0.005, 0.005]]
    out = s.run()
    got = out["bodyfit"]
    assert out["rc"] == 0 and out["quality"]["cells"] == 20 and got["built"] and FX.stands(got["spot"]), got.get("spot")
    assert got["spot"]["at_mm"] == [[205.0, 5.0, 5.0]] and "the mesh of every space" in got["spot"]["kept"]
    # a fix there is made in its space alone, the other one's mesh is on hand
    fix = {"id": "C1", "how": "finer_cells", "balls": [[205.0, 5.0, 5.0, 2.0]], "boxes": []}
    s.misses, s.at = "", []
    again = s.run([fix], resume=True)["bodyfit"]
    assert again["built"] and not again.get("spot") and s.made == ["s2"]


def test_a_space_whose_mesh_misses_a_check_keeps_no_other_space_from_being_made(tmp_path, monkeypatch):
    s = Spaces(tmp_path, monkeypatch)
    s.misses, s.at = "Max skewness = 9", [[0.105, 0.005, 0.005]]
    s.stands = {"s1": {"kind": "cells", "why": "it misses a check", "count": 1, "at_mm": [[105.0, 5.0, 5.0]], "layer_share": [0.5], FX.STANDS: True}}
    out = s.run()
    spot = out["bodyfit"]["spot"]
    assert out["rc"] == 0 and s.made == ["s1", "s2"] and out["bodyfit"]["built"]
    assert spot["space"] == 1 and spot["layer_share"] == [0.5] and spot["openings"] == ["in_a", "out_a"], spot
    # two of them: every place of the mesh, as its own check names them
    both = Spaces(tmp_path / "both", monkeypatch)
    (tmp_path / "both").mkdir()
    both.misses, both.at, both.stands = s.misses, [*s.at, [0.205, 0.005, 0.005]], {**s.stands, "s2": s.stands["s1"]}
    assert both.run()["bodyfit"]["spot"]["count"] == 2


def test_a_check_nobody_knows_to_be_harmless_stops_the_spaces_put_side_by_side(tmp_path, monkeypatch):
    s = Spaces(tmp_path, monkeypatch)
    s.misses, s.at = "Boundary openness (1e-3 0 0) possible hole in boundary description.", [[0.105, 0.005, 0.005]]
    got = s.run()
    assert got["rc"] != 0 and not got["bodyfit"].get("built") and not FX.stands(got["bodyfit"]["spot"])
    assert "Boundary openness (1e-3 0 0) possible hole" in got["bodyfit"]["spot"]["why"]


def test_a_fix_with_no_place_after_every_space_was_meshed_is_made_in_all_of_them(tmp_path, monkeypatch):
    s = Spaces(tmp_path, monkeypatch)
    s.fatal, s.at = ["2 negative volumes"], []
    s.run()
    s.fatal = []
    s.run([{"id": "C1", "how": "fill_with", "fill": "hxt"}], resume=True)
    assert s.made == ["s1", "s2"]


# ------------------------------------------------------------------------------------------------- nothing done untold
def _done_by_code() -> set[str]:
    """What the wall stage and the run inside a part write down as done or left undone, read from their own source."""
    from meshpipeline.engines.bodyfit import internal_mesh, internal_run
    names: set[str] = set()
    for m in (internal_mesh, internal_run):
        names |= set(re.findall(r'(?:rec|record|again)\["(\w+)"\] = ', Path(m.__file__).read_text(encoding="utf-8")))
    return {n for n in names if re.search(r"dropped|skipped|undone|refused|_cut_|refits|graft|_said|_error|_split|sealed|coarser", n)}


def test_whatever_the_code_does_to_a_wall_inside_is_told(tmp_path):
    """Some of these were written down and never read: spaces dropped, a refinement left out (22 Dec)."""
    from meshpipeline.engines.bodyfit import wall_told as WT
    done = _done_by_code()
    assert {"gate_skipped_at_limit", "volumes_beyond_openings_dropped"} <= done, done
    assert not done - set(WT.TOLD) - set(WT.NOT_TOLD), "say it in wall_told.TOLD, or why it changes nothing in NOT_TOLD"
    src = "".join(p.read_text(encoding="utf-8") for p in Path(I.__file__).parents[2].rglob("*.py") if p.name != "wall_told.py")
    assert not [k for k in (*WT.TOLD, *WT.NOT_TOLD) if f'"{k}"' not in src and f"{k}=" not in src], "words for what nothing does any more"
    rec = {k: ({"words": f"{k} was done."} if k in ("pieces_dropped", "graft") else 3)
           for k in WT.TOLD}
    assert len(WT.lines(rec)) == len(WT.TOLD) and all(x.endswith(".") for x in WT.lines(rec))
    # one wall, and each wall of several spaces
    for rep in ({"surface": rec}, {"spaces": [{"space": 1, "surface": WT.kept(rec)}, {"space": 2}]}):
        (tmp_path / "native.json").write_text(json.dumps({"bodyfit": rep}))
        assert HI.local_fixes(tmp_path) == WT.lines(rec)
    assert WT.lines({"ok": True, "triangles": 5}) == WT.lines(None) == []


def _bored(case: Path, skin: Path) -> None:
    """The flow in a bore of 5 mm radius, 60 long: the part's own triangles (long strips) and the wall made from them."""
    import gmsh

    from meshpipeline.cad.stl_io import write_stl_binary
    from meshpipeline.engines.bodyfit import internal_mesh as IM
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addCylinder(0, 0, 0, 0, 0, 60, 5)
        gmsh.model.occ.synchronize()
        a = 2 * np.pi * np.arange(24) / 24
        r = np.column_stack([5 * np.cos(a), 5 * np.sin(a), 0 * a])
        s, up, o = np.roll(r, -1, axis=0), np.array([0, 0, 60.0]), np.zeros_like(r)
        write_stl_binary(skin, np.concatenate([np.stack(c, axis=1) for c in (
            (r, s, s + up), (r, s + up, r + up), (o, s, r), (o + up, r + up, s + up))]) * 1e-3)
        gmsh.option.setNumber("Mesh.MeshSizeMax", 1.5)
        gmsh.model.mesh.generate(2)
        for dim, tag in gmsh.model.getEntities(2):
            gmsh.model.addPhysicalGroup(2, [tag], name=f"face{tag}")
        gmsh.write(str(case / IM.SURFACE_MSH))
    finally:
        gmsh.finalize()


@jailed
def test_a_script_after_the_fill_stopped_gets_the_wall_that_was_made_and_is_told_which_is_which(tmp_path):
    from meshpipeline.engineer.routes import hexcore_spot as SC
    b1, b2 = (tmp_path / "builds" / b for b in ("b1", "b2"))
    (b1 / "case").mkdir(parents=True)
    b2.mkdir()
    skin = b2 / "fluid_boundary.stl"
    _bored(b1 / "case", skin)
    stop = {"kind": "fill", "why": "PLC Error", "at_mm": [[5, 0, 30]], "all_mm": [[5, 0, 30]], "wall_cell_there_mm": 1.5}
    (b1 / "spot.json").write_text(json.dumps(stop))
    ((_, wall),) = SC.earlier(stop).values()
    assert "NODES and TRIANGLES are the part's own surface" in CW.ways(wall)["script"].says and "WALL_NODES" in CW.ways(wall)["script"].says
    job = {"out": str(b2), "cad": ""}

    def script(code: str) -> list:
        rows: list = []
        CW.on_triangles(job, [{"id": "C1", "op": CW.OP, "how": "triangles", "base": "b1", "code": code, "reach_mm": 6}], skin, rows)
        return rows
    before = skin.read_bytes()
    with pytest.raises(picture_jail.Looked) as told:
        script("r = np.linalg.norm(WALL_NODES[WALL_TRIANGLES[:, 0], :2], axis=1)\n"
               "print(len(TRIANGLES), len(WALL_TRIANGLES), len(WALL_NODES), round(float(r.max()), 6), round(float(np.ptp(WALL_NODES[:, 2])), 6))\n"
               "WALL_NODES += 1")
    said = str(told.value)
    own, made, nodes, r, long = re.search(r"it printed:\n(\d+) (\d+) (\d+) (\S+) (\S+)", said).groups()
    assert int(own) == 96 and int(made) > 1000 and int(nodes) == int(made) / 2 + 2 and float(r) == 5 and float(long) == 60, said
    assert "0 whole triangles of the part's own surface (NODES, TRIANGLES), not of the wall made from it" in said, said
    assert skin.read_bytes() == before
    # (and what it does to the part's own surface is what the wall is made from: each strip cut in three across the place)
    rows = script("side = np.ptp(NODES[TRIANGLES][:, :, 2], axis=1) > 1\nP, T = list(map(tuple, NODES)), []\n"
                  "for a, b, c in TRIANGLES[side]:\n"
                  "    for x, y, z in ((a, b, c), (b, c, a), (c, a, b)):\n"
                  "        if NODES[x][2] == NODES[y][2]:\n"
                  "            break\n"
                  "    q, w = ((NODES[x] + NODES[z]) / 2).round(5), ((NODES[y] + NODES[z]) / 2).round(5)\n"
                  "    k = len(P)\n    P += [tuple(q), tuple(w)]\n    T += [(x, y, k + 1), (x, k + 1, k), (k, k + 1, z)]\n"
                  "P, i = np.unique(np.array(P), axis=0, return_inverse=True)\n"
                  "NODES, TRIANGLES = P, i.ravel()[np.concatenate([TRIANGLES[~side], np.array(T)])]\n"
                  "PATCH = np.zeros(len(TRIANGLES), int)")
    assert "the wall is made from these triangles" in rows[0]["note"] and skin.read_bytes() != before


def test_a_build_that_made_no_wall_has_none_to_give(tmp_path):
    (tmp_path / "builds" / "b1" / "case" / "_spaces" / "s2").mkdir(parents=True)
    assert CW._made(tmp_path, {"base": "b1"}) is None and CW._made(tmp_path, {}) is None
    f = tmp_path / "builds" / "b1" / "case" / "_spaces" / "s2" / "bodyfit_isurface.msh"
    f.write_text("")
    assert CW._made(tmp_path, {"base": "b1", "space": 2}).samefile(f)
