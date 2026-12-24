# Responsibility: Opus sees, before Proceed, what its plan comes to on this part's narrow places, on every kind of mesh.
# Boundaries: no gmsh, no model, no files: a drawn part of boxes, the text, and the two hooks on a bare session.
from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.engineer import narrow_places as NARROW
from meshpipeline.engineer import plan_facts as PF
from meshpipeline.engineer import ws_registry as REG
from meshpipeline.engineer.session import EngineerSession
from meshpipeline.engineer.ws_tools import plan_check as PC

QUADS = ((0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5))


def _boxes(*boxes, inward=()):
    """Boxes (x0, y0, z0, x1, y1, z1), six faces each numbered on from 1; `inward`: drawn facing into the solid."""
    X, T, F, sides = [], [], [], {}
    for k, b in enumerate(boxes):
        at = len(X)
        X += [[b[0 if i == 0 else 3], b[1 if j == 0 else 4], b[2 if m == 0 else 5]]
              for i in (0, 1) for j in (0, 1) for m in (0, 1)]
        for q, quad in enumerate(QUADS):
            face = 6 * k + q + 1
            a, b_, c, d = (at + v for v in quad)
            tris = [(a, b_, c), (a, c, d)]
            mid = np.mean([X[i] for i in (a, b_, c, d)], axis=0) - (np.array(b[:3]) + np.array(b[3:])) / 2
            n = np.cross(np.subtract(X[b_], X[a]), np.subtract(X[c], X[a]))
            T += tris
            F += [face, face]
            sides[face] = (1.0 if float(n @ mid) > 0 else -1.0, 1)
    return np.array(X, float), np.array(T), np.array(F), sides


def _scene(*boxes, near=True):
    X, T, F, sides = _boxes(*boxes)
    faces = [{"id": f"F{f}", "tag": f, "parts": [f"P{(f - 1) // 6 + 1}"], "width_mm": 5.0, "area_mm2": 100.0, "radius_mm": None}
             for f in sorted(sides)]
    lo, hi = X.min(axis=0), X.max(axis=0)
    facts = {"parts": [{"id": f"P{k + 1}", "volume_mm3": 1000.0} for k in range(len(boxes))], "faces": faces,
             "edges": [{"id": "E1", "length_mm": 4.0}, {"id": "E2", "length_mm": 1e-12}],
             "box_mm": [*lo, *hi], "diag_mm": float(np.linalg.norm(hi - lo)), "loaded": {"read_as": "cad"}}
    return SimpleNamespace(facts=facts, near=NARROW.measure(X, T, F, sides) if near else {})


PLATE = (0, 0, 0, 100, 60, 2)
OVER = (0, 0, 5, 100, 60, 25)


def _c(op, by="derived", **k):
    return {"op": op, "id": op, "where": ["all"], "sources": {f: {"from": by} for f in k}, **k}


def test_the_solid_and_the_space_are_measured_apart_with_their_place():
    X, T, F, sides = _boxes(PLATE, OVER)
    got = NARROW.measure(X, T, F, sides)
    solid, gap, face = got["near_solid"], got["near_gap"], got["near_face"]
    assert solid.min() == pytest.approx(2.0) and gap[np.isfinite(gap)].min() == pytest.approx(3.0)
    assert set(face[np.isfinite(gap)]) == {2 + 0 * 6, 1 + 1 * 6} or len(set(face[np.isfinite(gap)])) == 2
    assert got["near_area"].sum() == pytest.approx(0.5 * np.linalg.norm(np.cross(
        X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]]), axis=1).sum())


def test_every_face_has_points_and_a_face_two_solids_share_has_no_space_over_it():
    X, T, F, sides = _boxes((0, 0, 0, 100, 100, 1), (0, 0, 9, 1, 1, 10))
    got = NARROW.measure(X, T, F, {**sides, 2: (sides[2][0], 2), 1: (sides[1][0], 2)})
    assert set(got["near_face"]) == set(sides)
    assert not np.isfinite(got["near_gap"][np.isin(got["near_face"], (1, 2))]).any()


def test_a_part_with_no_known_side_is_not_measured_and_nothing_is_raised():
    X, T, F, sides = _boxes(PLATE)
    assert NARROW.measure(X, T, F, dict.fromkeys(sides, (0.0, 0))) == {}
    assert NARROW.measure(X, T[:, :2], F, sides) == {}


def test_a_length_is_read_on_the_real_faces():
    X, T, F, sides = _boxes(PLATE)
    got = NARROW.measure(X, T, F, sides, closest=lambda s, p: p * [1, 1, 1.5], slow=[1])
    assert got["near_solid"].min() == pytest.approx(3.0)


def test_the_narrow_places_are_said_with_numbers_and_place():
    said = PF.part_text(_scene(PLATE, OVER))
    assert "the solid: 2 mm at its narrowest, at (" in said and "the space between facing walls: 3 mm at its narrowest" in said
    assert re.search(r"between F\d+ and F\d+", said) and "shortest edge E1, 4 mm" in said
    assert PF.part_text(_scene(PLATE, near=False)) == ""


def test_the_mesher_s_own_stack_stands_beside_the_solid_it_grows_round():
    said = PF.plan_text(_scene(PLATE), mesher="bodyfit", purpose="cfd", inside=False,
                        controls=[_c("layers", "user", count=15, growth=1.25)])
    assert "15 layers on the whole part (the user's), growing 1.25 (the user's), first " in said
    assert "(the mesher's own, nobody set it): " in said and "mm in all" in said and "the solid there down to 2 mm" in said
    assert "under one stack (" in said


def test_two_walls_need_two_stacks_and_inside_only_the_passage_counts():
    layers = _c("layers", count=4, growth=1.2, first_mm=0.5)
    out = PF.plan_text(_scene(PLATE, OVER), mesher="bodyfit", purpose="cfd", inside=False, controls=[layers])
    assert "the space between facing walls there down to 3 mm" in out and "under two such stacks (5.37 mm)" in out
    into = PF.plan_text(_scene(PLATE, OVER), mesher="bodyfit", purpose="cfd", inside=True, controls=[layers])
    assert "the solid there" not in into and "on all of the passage's wall" in into
    fluid = PF.plan_text(_scene(PLATE), mesher="bodyfit", purpose="cfd", inside=True, fluid=True, controls=[layers])
    assert "the passage there down to 2 mm" in fluid and "under two such stacks (5.37 mm)" in fluid


def test_an_element_beside_the_wall_it_goes_through_and_a_count_beside_what_it_fills():
    said = PF.plan_text(_scene(PLATE), mesher="gmsh", purpose="fea", inside=False, controls=[
        _c("size", "user", size_mm=6.0), _c("count_target", elements=50000)])
    assert "count asked 50,000 (yours); for its surface 600 mm2" in said
    said = PF.plan_text(_scene(PLATE), mesher="gmsh", purpose="fea", inside=False, controls=[_c("size", "user", size_mm=6.0)])
    assert "element size 6 mm on the whole part (the user's): the solid there down to 2 mm" in said and "(0.33 across it)" in said
    sheet = PF.plan_text(_scene(PLATE), mesher="gmsh", purpose="fea", inside=False,
                         controls=[_c("size", size_mm=6.0), _c("mesh_as", **{"as": "thin_sheet"})])
    assert "the solid there" not in sheet


def test_nothing_set_on_fea_says_nothing_and_a_part_not_measured_still_has_its_numbers():
    assert PF.plan_text(_scene(PLATE), mesher="gmsh", purpose="fea", inside=False, controls=[]) == ""
    said = PF.plan_text(_scene(PLATE, near=False), mesher="bodyfit", purpose="cfd", inside=False,
                        controls=[_c("layers", count=5, growth=1.2, first_mm=0.1)])
    assert "5 layers on the whole part" in said and "down to" not in said


def _session(controls, **t):
    s = SimpleNamespace(session_id="s", purpose="fea", scene=_scene(PLATE), t={"mode": "talk", **t},
                        s={"engine": "gmsh", "controls": controls, "flow": ""})
    s.fact_is_new = EngineerSession.fact_is_new.__get__(s)
    return s


def _keys(s):
    return {i["key"]: i["text"] for i in asyncio.run(PC.plan_against_part(s))}


def test_the_clean_up_of_tiny_features_says_what_it_joins_on_this_part():
    """A plan said the narrow strips are meshed with their neighbours; the setting joins under 0.5% of the size, and joined none."""
    scene = _scene(PLATE)
    for f, w in zip(scene.facts["faces"], (0.6, 0.7, 3.0, 40.0, 40.0, 40.0), strict=True):
        f["width_mm"] = w
    text = lambda *c: PF.plan_text(scene, mesher="gmsh", purpose="fea", inside=False, controls=list(c))  # noqa: E731
    size, merge = _c("size", "user", size_mm=5.0), {"op": "small_features", "id": "C2", "merge": True}
    said = text(size, merge)
    assert "narrower than 0.025 mm (0.5% of the element size, no width is set): 0 of the part's 6 faces are" in said
    assert "0 of its 1 edges are shorter; the narrowest face, F1, is 0.6 mm wide, and 3 faces are narrower than one 5 mm element" in said
    assert "together 343 mm long and 300 mm2, and an element on one that stays is no larger across than the face is wide" in said
    own = text(size, {**merge, "width_mm": 1.0, "sources": {"width_mm": {"from": "derived"}}})
    assert "narrower than 1 mm (yours): 2 of the part's 6 faces are" in own
    assert "narrower than 0.5% of the element size; the narrowest face, F1, is 0.6 mm wide" in text(merge)
    assert "tiny features" not in text(size) + text(size, {**merge, "merge": False})
    scene.facts["faces"] = [{**f, "width_mm": None} for f in scene.facts["faces"]]
    assert "tiny features" not in text(size, merge)          # (a width not measured is not said)


def test_the_facts_come_before_the_first_plan_and_again_when_a_command_changes():
    s = _session([])
    assert set(_keys(s)) == {PC.PART}
    s.s["controls"] = [_c("size", size_mm=6.0)]
    first = _keys(s)[PC.PLAN]
    s.s["controls"] = [_c("size", size_mm=1.0)]
    assert _keys(s)[PC.PLAN] != first
    assert not _keys(_session([], running=True)) and not _keys(_session([_c("size", size_mm=6.0)], mode="build"))


def test_a_plan_whose_numbers_opus_has_not_seen_goes_back_once():
    s = _session([_c("size", size_mm=6.0)], reply_plan="6 mm")
    got = PC.facts_before_the_card(s, "done")
    assert "element size 6 mm" in got["refused"] and 0.33 in s.s["facts_seen"]["numbers"]
    s.s["controls"] = [_c("size", size_mm=5.0)]
    assert PC.facts_before_the_card(s, "done") is None
    s = _session([_c("size", size_mm=6.0)], reply_plan="6 mm")
    assert s.fact_is_new(PC.PLAN, _keys(s)[PC.PLAN]) and PC.facts_before_the_card(s, "done") is None
    assert PC.facts_before_the_card(_session([_c("size", size_mm=6.0)], reply_plan=""), "an answer") is None


def test_a_fact_that_cannot_be_worked_out_never_costs_the_turn(monkeypatch):
    monkeypatch.setattr(PF, "plan_text", lambda *a, **k: 1 / 0)
    s = _session([_c("size", size_mm=6.0)], reply_plan="6 mm")
    assert set(_keys(s)) == {PC.PART} and PC.facts_before_the_card(s, "done") is None


def test_opus_is_asked_to_compare_and_never_to_change_the_user_s_number():
    REG.load_all()
    said = REG.prompt_text("lead")
    assert "CHECK THE PLAN AGAINST THE PART" in said and "the USER'S number stays as they gave it" in said
