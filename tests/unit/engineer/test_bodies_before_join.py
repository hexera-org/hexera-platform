"""An assembly's card before its join: the bodies as the file draws them, by names of their own, and what is set on one lands on
every part it became (engineer/bodies, engineer/routes/gmsh_fea._bodies_beside)."""
from __future__ import annotations

import copy
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.cad import fork_map as FORK  # noqa: E402
from meshpipeline.contracts.user_notes import where_clicked  # noqa: E402
from meshpipeline.engineer import bodies as B  # noqa: E402
from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer import gmsh_prep as PREP  # noqa: E402
from meshpipeline.engineer import record as REC  # noqa: E402
from meshpipeline.engineer.routes import gmsh_fea as R  # noqa: E402
from meshpipeline.engineer.scene import Scene  # noqa: E402

#: a bar through a plate (the join cuts both), a block on the plate, three pins of one name in the block's top, one alone
BODIES = [("plate", (0, 0, 0), (60, 40, 4)), ("bar", (25, 10, -10), (6, 6, 40)), ("block", (0, 0, 4), (15, 40, 12)),
          ("pin", (2, 5, 14), (3, 3, 8)), ("pin", (2, 18, 14), (3, 3, 8)), ("pin", (2, 31, 14), (3, 3, 8)), ("", (80, 0, 0), (5, 6, 7))]
#: ... and a body drawn wholly inside another
INSIDE = [("tank", (-40, 0, 0), (20, 20, 20)), ("core", (-35, 5, 5), (6, 7, 8))]


@pytest.fixture()
def step(tmp_path) -> Path:
    return _file(tmp_path, BODIES)


def _file(tmp_path: Path, bodies: list) -> Path:
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        for _name, at, size in bodies:
            gmsh.model.occ.addBox(*at, *size)
        gmsh.model.occ.synchronize()
        gmsh.write(str(tmp_path / "parts.step"))
    finally:
        gmsh.finalize()
    path = tmp_path / "parts.step"
    # (the writer calls each solid after itself and its number: a name nobody gave)
    path.write_text(re.sub(r"'Open CASCADE STEP translator [\d.]+ \d+\.(\d+)'",
                           lambda m: f"'{bodies[int(m[1]) - 1][0]}'" if bodies[int(m[1]) - 1][0] else m[0], path.read_text()))
    return path


def _read(step: Path, out: Path, monkeypatch, *, wait: float | None, hold: bool = False) -> tuple[Scene | None, Scene]:
    """(the scene given before the join, the whole one). `hold`: the join waits until the first is there, as a long one would."""
    seen: list[Scene] = []
    real = PREP.bond

    def bond(*a, **k):
        folder = out / GF.BASICS
        for _ in range(600 if hold else 0):
            if (folder / "scene.json").exists():
                seen.append(Scene(folder / "scene.json"))
                break
            time.sleep(0.05)
        return real(*a, **k)
    monkeypatch.setattr(PREP, "bond", bond)
    if wait is not None:
        monkeypatch.setattr(GF, "FIRST_CARD_S", wait)
    out.mkdir()
    R._scene({"cad": str(step), "unit_to_mm": 1.0, "out": str(out), "part": {"read_as": "cad", "reading": "exact"}})
    return seen[0] if seen else None, Scene(out / "scene.json")


def test_a_stop_on_a_body_the_join_cut_is_told_by_the_body_the_user_drew(step, tmp_path, monkeypatch):
    """The bar goes through the plate, so its pieces have numbers the file never gave; the block only touches the plate."""
    from meshpipeline.engineer import session as ES
    from meshpipeline.engineer import spot as SPOT
    _none, whole = _read(step, tmp_path / "scene", monkeypatch, wait=None)
    facts, now = whole.facts, B.became(whole.facts)
    alone = {b: [p for p in parts if B.of_part(p, facts) == [b]] for b, parts in now.items()}
    bar, block = alone["body2"][0], alone["body3"][0]
    face = {p: next(f["id"] for f in facts["faces"] if f["parts"] == [p]) for p in (bar, block)}
    stop = SPOT.Stopped(f"the surface mesh crosses itself at 1 pair(s) of faces: {face[bar]} and {face[block]}",
                        [int(f[1:]) for f in face.values()], [int(p[1:]) for p in face], [], True)
    SPOT.say(tmp_path, stop, facts)
    told = json.loads((tmp_path / SPOT.FILE).read_text())
    assert set(told["parts"]) == {bar, block} <= {p["id"] for p in facts["parts"]}           # (Opus's commands take these)
    assert told["bodies_of_the_file"] == {bar: "body2", block: "body3"}
    said = ES.no_mesh_words({"builds": {"b1": {"engine": "gmsh"}}}, {"builds": ["b1"]},
                            [{"try": 1, "stopped": {"step": "the surface mesh", "place": "", "reason": str(stop)}}], facts)
    rows = facts["parts"]
    assert "the bar of" in B.said(bar, rows) and B.said(block, rows) == "block"               # (the bar is in two pieces beside the plate)
    assert f"a face of {B.said(bar, rows)} and a face of block" in said
    assert not any(ref in said for ref in (bar, block, *face.values()))
    assert "a face and a face" in ES._without_ids("F1 and F2", {"parts": rows[:1]})           # (one body: nothing to tell apart)


@pytest.mark.parametrize("kept", [False, True])
@pytest.mark.parametrize("bodies", [[*INSIDE, *BODIES], [*INSIDE, *BODIES[:-1]]], ids=["one body stands alone", "the join cuts every body"])
def test_the_names_of_the_file_are_on_the_joined_parts(tmp_path, monkeypatch, kept, bodies):
    """A join gives every body it touches a new number, and the CAD kernel no name with it - or, where it takes the numbers from the
    start again, the name of the body that had the number before."""
    step = _file(tmp_path, bodies)
    if kept:                            # (a join worth keeping: its parts are taken from the kept file, which has no names)
        real = PREP.bond
        monkeypatch.setattr(PREP, "bond", lambda *a, **k: (time.sleep(1.5), real(*a, **k))[1])
    else:
        monkeypatch.setattr(PREP.Joined, "put", lambda *a, **k: 1 / 0)
    _none, whole = _read(step, tmp_path / "scene", monkeypatch, wait=None)
    loaded, name = whole.facts["loaded"], {p["id"]: p["name"].rsplit("/", 1)[-1] for p in whole.facts["parts"]}
    assert loaded.get("join_kept", False) is kept
    file = {f"body{i}": drawn for i, (drawn, _at, _size) in enumerate(bodies, 1)}
    for p, its in name.items():
        assert its == " where it overlaps ".join(file[b] for b in B.of_part(p, whole.facts))
    # a body is found by its name with all it became, and one that lies wholly inside another too
    assert "tank where it overlaps core" in name.values() and "core" not in name.values()
    for called in {"plate", "bar", "pin", "tank", "core"}:
        assert set(B.called(called, whole.facts["parts"])) == {p for b, n in file.items() if n == called for p in loaded["bodies"][b]}
    if kept:                            # ... and a build that takes the kept join up has them too
        gmsh.initialize(["-noenv"])
        try:
            GF.load(gmsh, str(step), 1.0, None, kept=tmp_path / "scene", scene=whole.facts)
            assert {f"P{v}": gmsh.model.getEntityName(3, v).rsplit("/", 1)[-1] for _d, v in gmsh.model.getEntities(3)} == name
        finally:
            gmsh.finalize()


def test_the_bodies_come_before_a_long_join_by_names_no_part_ever_has(step, tmp_path, monkeypatch):
    first, whole = _read(step, tmp_path / "scene", monkeypatch, wait=0.0, hold=True)
    rows = {p["id"]: p for p in first.facts["parts"]}
    assert set(rows) == {f"body{i}" for i in range(1, 8)} and not first.facts["faces"] and not first.facts["edges"]
    for p, (name, _at, size) in zip(first.facts["parts"], BODIES, strict=True):
        assert p["name"].endswith(name) and p["volume_mm3"] == pytest.approx(size[0] * size[1] * size[2], rel=1e-6)
    listed = first.parts(None)[0]
    assert (listed["face_count"], listed["wall_mm"]) == (6, pytest.approx(2 * 9600 / 5600, rel=1e-3)) and "faces" not in listed
    said = first.summary()
    assert (said["bodies"], said["faces"]) == (7, 42) and not {"parts", "edges", "bonded"} & set(said)
    assert said["not_measured_yet"] == [B.JOINED_LATER, *GF.MEASURED_LATER]
    assert "body" in json.dumps(said["finest_in_the_cad"]) and '"P1"' not in json.dumps(said) and '"F' not in json.dumps(said)
    # THE WHOLE PART: its own ids, the file's numbers beside its own with the reason
    after = whole.summary()
    assert after["parts"] == len(whole.facts["parts"]) > 7 and after["in_the_file"]["bodies"] == 7 and after["in_the_file"]["faces"] == 42
    assert "cut into pieces" in after["in_the_file"]["why"] and not any(B.is_body(p["id"]) for p in whole.facts["parts"])


def test_what_is_set_on_a_body_stands_on_all_it_became_and_on_nothing_else(step, tmp_path, monkeypatch):
    first, whole = _read(step, tmp_path / "scene", monkeypatch, wait=0.0, hold=True)
    parts = {p["id"]: p for p in whole.facts["parts"]}
    of = B.became(whole.facts)
    assert set(of) == {p["id"] for p in first.facts["parts"]} and {p for now in of.values() for p in now} == set(parts)
    cut = 0
    for body in first.facts["parts"]:
        [size] = REC.rename([{"op": "size", "where": [body["id"]], "size_mm": 1.0}], of)
        own = [parts[p] for p in size["where"]]
        volume = sum(p["volume_mm3"] for p in own)
        assert volume == pytest.approx(body["volume_mm3"], rel=1e-5)
        for i in range(3):
            assert sum(p["volume_mm3"] * p["centre_mm"][i] for p in own) / volume == pytest.approx(body["centre_mm"][i], abs=0.01)
        cut += len(own) > 1
    assert cut >= 2                                             # (the plate and the bar through it)


def test_a_join_that_is_soon_done_gives_no_card_of_its_own(step, tmp_path, monkeypatch):
    """What goes on beside the join is ended with it, and leaves nothing on the machine."""
    began: list = []
    real = FORK._stop
    monkeypatch.setattr(FORK, "_stop", lambda p: (began.append(p), real(p)))
    room = tmp_path / "machine"
    room.mkdir()
    monkeypatch.setattr(FORK.tempfile, "tempdir", str(room))
    given: list = []
    monkeypatch.setattr(R._Giving, "basics", lambda self, facts, arrays, waiting: given.append((facts, waiting)))
    _first, whole = _read(step, tmp_path / "scene", monkeypatch, wait=None)
    assert [w for _f, w in given] == [GF.MEASURED_LATER] and whole.facts["loaded"]["bodies"]["body7"]
    assert len(began) == 1 and not began[0].is_alive() and not list(room.glob("beside_*"))


def test_what_goes_on_beside_has_the_kernels_threads_of_its_own(tmp_path):
    """OpenCASCADE's worker threads do not come along in a fork, and a drawing that waits for them waits for ever."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeTorus
    from OCP.OSD import OSD_ThreadPool

    from meshpipeline.cad.occ_box import incremental_mesh
    pool = OSD_ThreadPool.DefaultPool_s()
    was = pool.NbThreads()
    pool.Init(4)
    try:
        def draw() -> None:
            incremental_mesh(BRepPrimAPI_MakeTorus(10.0, 3.0).Shape(), 0.01, 0.1)
        draw()
        with FORK.beside(lambda: (draw(), (tmp_path / "drawn").write_text("yes")), "torus"):
            draw()                      # (and the one it was forked from still has its own)
            until = time.monotonic() + 30
            while not (tmp_path / "drawn").exists() and time.monotonic() < until:
                time.sleep(0.02)
        assert (tmp_path / "drawn").exists() and pool.NbThreads() == 4
    finally:
        pool.Init(was)


def test_one_body_and_a_part_nobody_joins_have_nothing_beside_them(step, tmp_path):
    from contextlib import nullcontext
    asked: list = []
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 1, 2, 3)
        gmsh.model.occ.synchronize()
        gmsh.write(str(tmp_path / "one.step"))
        for file, how in ((step, {"bond": False}), (tmp_path / "one.step", {}), (step, {})):
            gmsh.clear()
            GF.load(gmsh, str(file), reading=how, beside=lambda f=file: asked.append(f) or nullcontext())
    finally:
        gmsh.finalize()
    assert asked == [step]


# ------------------------------------------------------------------------------------------------------ the record
OF = {"body1": ["P1", "P9"], "body2": ["P2", "P9"], "body3": ["P7"]}


def test_a_command_goes_from_bodies_to_parts_wherever_a_place_stands():
    was = {"id": "C1", "op": "joint", "where": ["body1", "body2", "F4"], "pairs": [["body1", "body2"], ["body3", "P5"]],
           "within": ["body3"], "note": "body1", "sources": {"size_mm": {"from": "user", "quote": "body1"}}, "of": {"parts": ["body3"]}}
    kept = copy.deepcopy(was)
    now = REC.rename(was, OF)
    assert was == kept and now["where"] == ["P1", "P9", "P2", "F4"] and now["within"] == ["P7"] and now["of"] == {"parts": ["P7"]}
    assert now["pairs"] == [["P1", "P2"], ["P1", "P9"], ["P9", "P2"], ["P7", "P5"]]
    assert (now["note"], now["sources"]) == (was["note"], was["sources"])
    assert REC.rename({"where": ["F1", {"box": [0, 1]}], "op": "size"}, {"F1": "F8"}) == {"where": ["F8", {"box": [0, 1]}], "op": "size"}


def test_the_whole_record_moves_once_and_says_what_the_bodies_named_are_now():
    size = {"id": "C1", "op": "size", "where": ["body1"], "size_mm": 2.0}
    s = {"controls": [size], "approved": {"job": "j", "commands": [dict(size)]}, "card_plan_controls": [dict(size)], "card_plan": "2 mm on the frame",
         "turns": [{"lines": [{"id": "l1", "measure": {"where": ["body3"]}}]}], "builds": {}}
    assert REC.bodies_joined(s, OF) == {"body1": ["P1", "P9"], "body3": ["P7"]}
    assert s["controls"][0]["where"] == s["approved"]["commands"][0]["where"] == s["card_plan_controls"][0]["where"] == ["P1", "P9"]
    assert s["turns"][0]["lines"][0]["measure"]["where"] == ["P7"] and not B.names_bodies(s)
    assert REC.bodies_joined(s, OF) == {}


def _scene(bodies: dict[str, tuple[float, list[float]]], parts: dict[str, tuple[float, list[float]]] | None = None, of=None) -> dict:
    rows = [{"id": i, "volume_mm3": v, "centre_mm": c} for i, (v, c) in (parts or bodies).items()]
    return {"diag_mm": 100.0, "parts": rows, "faces": [], "edges": [], "loaded": {"bodies": of} if of else {}}


def test_a_run_finds_the_bodies_by_place_where_its_copy_numbers_them_otherwise():
    old = _scene({"body1": (10.0, [0, 0, 0]), "body2": (20.0, [5, 0, 0]), "body3": (7.0, [9, 9, 9])})
    new = _scene({}, {"P1": (20.0, [5, 0, 0]), "P2": (4.0, [-3, 0, 0]), "P5": (6.0, [2, 0, 0])}, {"body1": ["P1"], "body2": ["P2", "P5"]})
    ids = REC.match_ids(old, new)
    assert ids == {"body1": ["P2", "P5"], "body2": ["P1"]}
    size = [{"id": "C1", "op": "size", "where": ["body1"], "size_mm": 1.0}, {"id": "C2", "op": "size", "where": ["body3"], "size_mm": 2.0}]
    kept, waits, lost = REC.placed(size, old, ids)
    assert [c["where"] for c in kept] == [["P2", "P5"]] and [c["id"] for c in waits] == ["C2"] and lost[0]["id"] == "body3"


def test_all_bodies_of_one_name_are_one_place():
    rows = [{"id": "body1", "name": "Frame"}, {"id": "body2", "name": "kit/M4x12 screw"}, {"id": "body3", "name": "kit/M4x12  Screw"}]
    where = B.by_name({"op": "size", "where": [{"called": "m4x12 screw"}, "body1"]}, rows)["where"]
    assert where == ["body2", "body3", "body1"]
    from meshpipeline.engineer.controls import Checker
    check = Checker(lambda r: r.startswith("body"), 100.0, [], set(), {})
    assert check.places(where, "where") == ""
    assert "no part of this file is called 'bolt'" in check.places(B.by_name([{"called": "bolt"}], rows), "where")


def test_a_body_is_said_by_its_name_or_by_what_tells_it_apart():
    rows = [{"id": "body1", "name": "a/Frame", "box_mm": [0, 0, 0, 9, 9, 9]}, {"id": "body2", "name": "Screw", "box_mm": [0, 0, 0, 4, 4, 12]},
            {"id": "body3", "name": "Screw", "box_mm": [20, 0, 0, 24, 4, 12]}, {"id": "body4", "name": "", "box_mm": [0, 0, 0, 1, 20, 3]}]
    assert [B.said(r["id"], rows) for r in rows] == ["Frame", "the Screw of 12 x 4 x 4 mm near (2, 2, 6)", "the Screw of 12 x 4 x 4 mm near (22, 2, 6)",
                                                     "the part of 20 x 3 x 1 mm near (0.5, 10, 1.5)"]
    assert B.said_all(rows) == {r["id"]: B.said(r["id"], rows) for r in rows}
    made_up = [{"id": "body1", "name": "Shapes/Open CASCADE STEP translator 7.8 6.1", "box_mm": [0, 0, 0, 2, 2, 2]}]
    assert B.said("body1", made_up) == "the part of 2 x 2 x 2 mm near (1, 1, 1)"


def test_opus_is_told_what_can_be_named_before_the_join_and_what_became_of_it():
    from meshpipeline.engineer.session import EngineerSession
    turn = SimpleNamespace(s={}, part_reading={"state": "running", "basics": True, "waiting": [B.JOINED_LATER, "wall thickness"]})
    scene = SimpleNamespace(facts={"parts": [{"id": "body1"}], "loaded": {}}, summary=lambda: {"bodies": 1})
    said = EngineerSession._reading_said(turn, scene)
    assert "being joined where they touch" in said and '{"called": its name}' in said and "never an id" in said and "Make the plan now" in said
    turn.part_reading, turn.s["bodies_now"] = {"state": "done"}, {"body1": ["P1", "P9"]}
    scene.facts = {"parts": [{"id": "P1"}], "loaded": {}}
    said = EngineerSession._reading_said(turn, scene)
    assert "body1 is P1 and P9" in said and "bodies_now" not in turn.s


def test_a_click_before_the_faces_are_numbered_keeps_its_place(step, tmp_path, monkeypatch):
    first, whole = _read(step, tmp_path / "scene", monkeypatch, wait=0.0, hold=True)
    pick = {"label": "F3", "face": "F3", "sig": {"area": 1.0, "c": [0, 0, 0]}, "point_m": [0.082, 0.003, 0.007]}
    got = first.describe_pick(dict(pick))
    assert "face" not in got and got["point_mm"] == [82.0, 3.0, 7.0] and "still being found" in got["not_found"]
    assert (got["body"], got["body_gap_mm"]) == ("body7", 0.0) and "label" not in got and "body7" in where_clicked(got)
    mark = first.describe_pick({"point": [2.0, 10.0, 30.0], "mark": "ring"})
    assert mark["body"] in ("body4", "body5") and "edge" not in mark and mark["mark"] == "ring"
    assert first.faces_edges(["body7"], None, None) == first.faces_edges(None, {"point": [0, 0, 0]}, None) == {"not_known_yet": mark["not_found"]}
    near = whole.nearest(got["point_mm"])
    assert whole.by_id[near["face"]]["centre_mm"] == pytest.approx([82.5, 3.0, 7.0])
