# Responsibility: Verify "Mesh as" (solid, thin sheet, a mix) is a setting of the one FEA route: the command, its checks,
#   what it changes and what it leaves alone, and a whole run of Opus's on a sheet-metal part with the real builder, looks,
#   checks and delivery.
# Boundaries: a real staged part and the real FE.drive; the models are recorded; no graph, no object store.
from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.engineer import mesh_as as MA


def _c(where, kind, i="C1", **more):
    return {"id": i, "op": "mesh_as", "where": where, "as": kind, **more}


def test_a_part_nobody_named_is_a_solid_and_the_last_word_on_a_part_wins():
    got = MA.of([_c(["all"], "thin_sheet", thickness_mm=2), _c(["P2"], "solid", "C2")], ["P1", "P2"])
    assert (got["P1"]["as"], got["P1"]["thickness_mm"], got["P2"]["as"]) == ("thin_sheet", 2, "solid")
    assert MA.of([], ["P1"])["P1"]["as"] == "solid"
    assert MA.thin([_c(["all"], "thin_sheet")], ["P1"]) and not MA.thin([_c(["P1"], "solid")], ["P1"])
    # a file with no solid has no parts: its surface is the sheet
    assert MA.thin([_c(["all"], "thin_sheet")], [])


def test_it_is_a_setting_not_an_engine():
    from meshpipeline.engineer import catalog, tools
    names = {t["function"]["name"] for t in tools.ACT}
    assert "set_mesh_as" in names and "shell" not in catalog.ENGINES
    assert "shell" not in catalog.connected({"gmsh": object()})


@pytest.mark.parametrize(("command", "problem"), [
    (_c(["all"], "thin_sheet"), ""), (_c(["P1"], "mix"), ""), (_c(["F1"], "thin_sheet"), "parts"),
    (_c(["P9"], "solid"), "P9"), (_c(["all"], "shell"), "one of"), (_c([], "solid"), "parts")])
def test_what_cannot_be_meant_is_refused_before_a_build(tmp_path, command, problem):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import Recorded, session
    s = session(tmp_path, SP.plate_with_holes(tmp_path), Recorded([]), Recorded([]))
    s._ensure_scene()
    problems, _w = s._checker().review(command)
    assert (problem in " ".join(problems)) if problem else not problems, problems


def _bracket(folder):
    """A 2 mm sheet bent once, with a hole: one solid."""
    import gmsh
    path = folder / "bent.step"
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("bent")
        occ = gmsh.model.occ
        a = occ.addBox(0, 0, 0, 60, 40, 2)
        b = occ.addBox(0, 0, 0, 2, 40, 40)
        occ.fuse([(3, a)], [(3, b)])
        occ.synchronize()
        occ.cut(occ.getEntities(3), [(3, occ.addCylinder(40, 20, -1, 0, 0, 4, 5))])
        occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return path


def sheet_run(folder, part, monkeypatch):
    """A part meshed as a thin sheet at 4 mm by the real run and Opus's recorded turns: (the run's folder, what it told)."""
    from tests.unit.engineer.recorded import Recorded, checker_passes, decide, reply, user
    from tests.unit.engineer.test_engineer_live import _Run, _stage

    from meshpipeline.contracts import narration
    from meshpipeline.engineer import ports
    from meshpipeline.engines import fea_engineer as FE
    from meshpipeline.pipeline import opus_run as OR
    said = "Mesh it as a shell, 4 mm elements."
    lines = [{"id": "A1", "says": "about 4 mm", "kind": "asked", "tolerance_pct": 60, "target": 4.0,
              "measure": {"what": "element_size", "where": ["all"]}}]
    engineer = Recorded([
        reply(("set_mesh_as", {"where": ["all"], "as": "thin_sheet"}),
              ("set_size", {"where": ["all"], "size_mm": 4, "sources": {"size_mm": user(said)}}),
              ("state_plan", {"message": "A thin-sheet mesh at 4 mm on the middle of the 2 mm walls.",
                              "acceptance": lines}), ("build", {})),
        reply(("look_views", {"show": ["iso"]}), decide("deliver")),
        reply(("report", {"message": "Done: a thin-sheet mesh at about 4 mm."}))])
    told: list[str] = []

    async def asay(publish, text, *, op_id="", quoted=()):
        told.append(text)
        return True
    monkeypatch.setattr(narration, "asay", asay)
    monkeypatch.setattr(ports, "router_engineer", lambda job_id="", user_id="": engineer)
    monkeypatch.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())
    ws = folder / "ws"
    _stage(part, ws)
    state = {"purpose": "structural", OR.RUN_OWNER: OR.OWNER_OPUS, "job_id": "j1",
             "user_notes": [{"text": said, "source": "chat", "turn": 1}]}
    ok, _marker, _outcome = asyncio.run(FE.drive(ws, state, job_id="j1", publish=SimpleNamespace(), run=_Run()))
    assert ok, told
    return ws, told


def test_a_sheet_run_is_built_looked_at_and_delivered_by_opus(tmp_path, monkeypatch):
    from meshpipeline.engines import fea_engineer as FE
    ws, _told = sheet_run(tmp_path, _bracket(tmp_path), monkeypatch)
    rec = json.loads((ws / "engineer" / "session.json").read_text())
    build = rec["builds"][rec["delivered"]]
    assert build["engine"] == "gmsh" and set(build["numbers"]["kinds"]) <= {"quads", "triangles"}
    assert build["numbers"]["sheet"]["thickness_mm"] == [2.0] and "gap_to_cad" not in build["numbers"]
    assert build["applied"][0]["done"] and "thin sheet" in build["applied"][0]["note"]
    # the run's files, and one result block under Opus's marks
    assert "TYPE=S4" in (ws / "mesh.inp").read_text() and (ws / "mesh.msh").exists()
    q = json.loads((ws / "quality.json").read_text())
    assert q["fea"]["shell"] and q["fea"]["made_by"] == "engineer" and FE.is_engineer_workspace(ws)
    block = FE.engineer_results(ws)
    assert block["made_by"] == "engineer" and block["elements"] == build["elements"]


def test_a_finer_size_on_one_wall_of_a_sheet_sizes_that_wall_and_leaves_the_others(tmp_path):
    """A T of two plates as a thin sheet: the size on the standing plate's own face reaches its mid-surface, read off the
    mesh; the base away from the line they share keeps the size of the whole part, and the one conforming mesh stays one."""
    from tests import shell_fixtures as sf

    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    route = GmshFea(str(sf.write_step(sf.t_joint(), tmp_path / "t.step")), 1.0)
    scene = json.loads(route.scene(tmp_path / "run").read_text())
    # (the T: a base 5 mm thick, and a plate 4 mm thick standing on it from x = 98 to 102)
    box = {f["id"]: [*f["box_mm"]] for f in scene["faces"]}
    side = next(f for f, b in box.items() if abs(b[0] - 98) < 0.1 and abs(b[3] - 98) < 0.1)
    top = next(f for f, b in box.items() if abs(b[2] - 5) < 0.1 and abs(b[5] - 5) < 0.1)
    whole = [_c(["all"], "thin_sheet"), {"id": "C2", "op": "size", "where": ["all"], "size_mm": 8.0}]
    facts = []
    for name, more in (("b1", []), ("b2", [{"id": "C3", "op": "size", "where": [side], "size_mm": 2.0}])):
        built = route.build(tmp_path / "run", name, [*whole, *more])
        assert built.ok, built.to_dict()
        facts.append(json.loads(open(built.facts_path).read()))
    plain, finer = facts
    assert 0.7 * 8 <= plain["faces"][side]["median"] <= 1.3 * 8 and 0.7 * 2 <= finer["faces"][side]["median"] <= 1.3 * 2
    assert finer["faces"][top]["median"] > 2.5 * finer["faces"][side]["median"]
    assert finer["elements"] > 2 * plain["elements"]


def test_a_rework_on_a_finished_sheet_changes_its_place_and_keeps_every_other_element(tmp_path):
    """The user's mark on a thin sheet: the base stands everywhere else, element by element, and what cannot be changed at
    one place alone is refused with why - never the whole sheet made again unasked."""
    from meshpipeline.engineer.routes import sheet_fea as SF
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    route = GmshFea(str(_bracket(tmp_path)), 1.0)
    run = tmp_path / "run"
    route.scene(run)
    whole = [_c(["all"], "thin_sheet"), {"id": "C2", "op": "size", "where": ["all"], "size_mm": 5.0}]
    base = route.build(run, "b1", whole)
    assert base.ok, base.to_dict()

    def rework(name, **c):
        return route.build(run, name, [*whole, {"id": "C3", "op": "rework", "base": "b1", **c}])
    spot, r = [45.5, 20.0, 2.0], 2.0           # (the edge of the bracket's hole)
    got = rework("b2", tool="remesh_size", where={"point": spot, "radius_mm": r}, args={"size_mm": 2.0})
    assert got.ok, got.to_dict()
    row = next(a for a in got.applied if a["id"] == "C3")
    assert row["done"] and "b1's, untouched" in row["note"], row
    assert [a for a in got.applied if a["id"] != "C3"] == base.applied

    def middles(b):
        X, quads, _q, trias, _t = SF.read_msh(run / "builds" / b / SF.WORK / "shell.msh")
        return np.vstack([X[quads].mean(axis=1), X[trias].mean(axis=1)] if len(trias) else [X[quads].mean(axis=1)])
    was, now = middles("b1"), middles("b2")
    kept = {tuple(p) for p in np.round(was, 3)} & {tuple(p) for p in np.round(now, 3)}
    moved = np.array([p for p in was if tuple(np.round(p, 3)) not in kept])
    assert len(now) > len(was) > len(moved) > 0 and f"the other {len(was) - len(moved)} elements" in row["note"], row
    # (the rows between the finer rim and the mesh that stays, and no further: 25 mm of a 100 mm sheet)
    assert np.linalg.norm(moved[:, :2] - spot[:2], axis=1).max() < 32.0
    assert moved[:, 2].max() < 10            # (the standing wall of the bracket is the base's own)
    # the finer hole is rounder: its new points lie on the CAD's circle, not on the straight sides of the coarser one
    def rim(b):
        X, quads, _q, trias, _t = SF.read_msh(run / "builds" / b / SF.WORK / "shell.msh")
        P = X[np.unique(np.r_[quads.ravel(), trias.ravel()])]
        r = np.linalg.norm(P[P[:, 2] < 1.5][:, :2] - [40.0, 20.0], axis=1)
        return r[r < 5.5]
    assert len(rim("b2")) > len(rim("b1")) and np.allclose(rim("b2"), 5.0, atol=1e-3), rim("b2")
    assert abs(2 * np.pi * 5.0 / len(rim("b2")) - 2.0) <= 0.2                # (the 2 mm asked, round the hole)
    def near(M):
        return int((np.linalg.norm(M - [*spot[:2], M[:, 2].min()], axis=1) < 8.0).sum())
    assert near(now) > 1.3 * near(was), (near(was), near(now))
    # no clean rows fit beside the hole and the bend: the elements that stand there are cut in place, no triangle more
    cut = rework("b5", tool="remesh_size", where={"point": [60.0, 12.0, 2.0], "radius_mm": 4.0}, args={"size_mm": 3.0})
    row = next(a for a in cut.applied if a["id"] == "C3")
    assert cut.ok and cut.elements > base.elements and cut.surface["triangles"] <= base.surface["triangles"], cut.to_dict()
    assert row["done"] is True and "cut in place" in row["note"] and "b1's, untouched" in row["note"], row
    # better shapes asked of the clean rows of the standing wall: done only when what was measured there is better, and said with
    # it (22 Dec: "better shapes there", done, at the same angle); else the base as it was, said with why - and no failure
    same = rework("b6", tool="improve_quality", where={"point": [1.0, 20.0, 20.0], "radius_mm": 4.0})
    row = next(a for a in same.applied if a["id"] == "C3")
    assert same.ok and same.elements == base.elements and "worst corner angle" in row["note"] and "better shapes" not in row["note"], row
    if row["done"]:
        w0, w1, m0, m1 = map(float, re.search(r"there ([\d.]+) -> ([\d.]+) degrees .*, ([\d.]+) -> ([\d.]+) on average", row["note"]).groups())
        assert (w1, m1) < (w0, m0), row
    else:
        assert "Nothing was changed" in row["note"] and "were as good already" in row["note"], row
    # what it cannot do at one place: said, and nothing built
    no = rework("b3", tool="edge_band", where={"point": spot, "radius_mm": r}, args={"n": 2})
    assert not no.ok and "remesh_size or improve_quality" in no.error and "Nothing was built" in no.error
    other = route.build(run, "b4", [whole[0], {**whole[1], "size_mm": 4.0}, {"id": "C3", "op": "rework", "base": "b1",
                        "tool": "improve_quality", "where": {"point": spot, "radius_mm": r}}])
    assert not other.ok and "the commands changed since b1" in other.error


def test_gaps_our_code_closed_in_a_surface_file_are_told_with_the_mesh_and_with_a_place_changed_on_it(tmp_path):
    """A plate a little off its two neighbours: the mesh is one sheet, and Opus reads how many gaps were closed, the widest and
    where - also after a place of that mesh was changed, where nothing is closed again."""
    from tests import surface_fixtures as sx

    from meshpipeline.cad import surface_model as sm
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea

    off = 12.0 * sm.read(sx.strip_of_plates(), mm_per_unit=1.0)[0]["sew_tolerance_mm"]
    route = GmshFea(str(sx.write_step(sx.strip_of_plates(move={1: (0, 0, off)}), tmp_path / "panel.step")), 1.0)
    run, sheet = tmp_path / "run", _c(["all"], "thin_sheet", thickness_mm=1.0)
    route.scene(run)
    built = route.build(run, "b1", [sheet])
    assert built.ok, built.to_dict()
    facts = json.loads((run / "builds" / "b1" / "mesh_facts.json").read_text())
    told = facts["sheet"]["changed"]
    assert told[0] == "Closed both places where the surfaces did not meet." and told[1].startswith("The widest gap closed was ")
    assert sum(t.startswith("At (") for t in told) == 2 and set(told) <= set(built.notes) and not facts["sheet"]["open_edges"]
    there = route.build(run, "b2", [sheet, {"id": "C3", "op": "rework", "base": "b1", "tool": "remesh_size",
                                            "where": {"point": [50.0, 40.0, 0.0], "radius_mm": 6.0}, "args": {"size_mm": 2.0}}])
    assert there.ok, there.to_dict()
    again = json.loads((run / "builds" / "b2" / "mesh_facts.json").read_text())["sheet"]
    assert again["changed"] == told and not again["open_edges"]


def test_thick_regions_asked_solid_that_are_not_are_no_command_carried_out():
    from meshpipeline.engineer.routes import sheet_fea as SF
    p = SF.Plan([_c(["P1"], "mix")], {"parts": [{"id": "P1", "faces": []}], "faces": [], "edges": []}, {"P1": "1"}, {}, lambda _f: None)
    row, why = p.rows["C1"], "The thick regions could not be kept as solid and joined to the shell (the join failed), so they are left out."
    p._as_row(p.controls[0], row, {"made": True, "walls_mm": [2.0], "kept_solid_why": why})
    assert row["done"] is False and why.rstrip(".") in row["note"], row
    assert SF._changed({"made": True, "kept_solid_why": why}) == [why]
