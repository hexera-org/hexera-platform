# Responsibility: Verify that no code decides how a flow meets a part - which way is up, which way the flow runs, whether it
#   stands on a ground, how far the far field reaches - whatever its shape, its size, how it lies in the file, what a picture
#   model answers or what the user typed (Areen, 23 Dec: Opus sets it, from the pictures and the words); and that what was
#   set is carried: into the words the intake reads, onto the stored pictures' cameras, and back out for the views.
# Boundaries: pure functions and a stood-in object store; no CAD, no rendering, no provider.
from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from meshpipeline.api.v1.geometry import ConfirmIn, confirmation_message
from meshpipeline.application import geometry_check as gc
from meshpipeline.application.geometry_confirmation import body_of
from meshpipeline.contracts import geometry_fields as gf
from meshpipeline.contracts import object_storage

#: bodies of every shape a rule once took a direction from, in mm
SIZES = {"a car": [4600.0, 1900.0, 1400.0], "a wing": [250.0, 1500.0, 30.0], "a hull": [300.0, 280.0, 2400.0], "a rotor disc": [110.0, 1400.0, 1400.0],
         "a tower": [40.0, 40.0, 4000.0], "a ball": [100.0, 100.0, 100.0]}
WORDS = ("", "a car on the road, nose towards -x, z up", "flow along +y, in free air", "it stands on the ground, 10 degrees of yaw")
HOW_IT_MEETS_THE_FLOW = ("up_axis", "flow_axis", "grounded", "reference_length_mm", "extents", "flow_axis_guessed", "yaw_deg")


def _facts(size, **over) -> dict:
    return {"body_kind": "single_solid", "input_kind": "solid-body", "flow": "external", "size_mm": list(size),
            "confidence": {"input_kind": 0.6, "openings": 0.0}, "notes": [], "openings": [], **over}


def _set(p: dict) -> dict:
    return {k: p[k] for k in HOW_IT_MEETS_THE_FLOW if p.get(k) not in (None, "")}


# ------------------------------------------------------------------------ nothing is decided ----
@pytest.mark.parametrize("name", sorted(SIZES))
def test_no_shape_words_or_picture_answer_make_code_set_how_the_flow_meets_the_part(name):
    seen = {"part": name, "flow": "external", "input_kind": "solid-body", "openings": [], "confidence": 0.9,
            "nose_axis": "+x", "flow_axis": "+y", "up_axis": "-z", "up_confidence": 1.0, "notes": "it looks upside down"}
    # (what an older check's facts still hold of the shape rules' readings)
    old = {"grounded": True, "flow_axis_guess": "+x", "up_evidence": {"axis": "-y", "confidence": 0.9, "reason": "feet"},
           "flow_axis_reading": [{"rule": "along", "axes": ["x"], "confidence": 0.9, "reason": "blades"}]}
    for size, more, vision, words, opus in itertools.product(set(itertools.permutations(SIZES[name])), ({}, old), (None, seen, {"error": "x"}),
                                                             WORDS, (None, {})):
        p = gc._proposal(_facts(size, **more), vision, words=words, opus=opus)
        assert _set(p) == {}, (size, words, opus, _set(p))


def test_what_was_set_is_carried_and_a_length_only_with_a_direction():
    p = gc._proposal(_facts(SIZES["a car"]), None, opus={"flow_axis": "-x", "up_axis": "+z", "grounded": True})
    assert _set(p) == {"up_axis": "+z", "flow_axis": "-x", "grounded": True, "reference_length_mm": 4600.0}


def test_the_naming_model_is_asked_nothing_of_a_nose_an_up_or_a_direction():
    asked = json.dumps(gc.NAME_TOOL) + gc._SYSTEM + gc._facts_text(_facts(SIZES["a car"]), [], "")
    for word in ("nose", "flow_axis", "which way is up", "travels"):
        assert word not in asked, word


# ------------------------------------------------------------ the words the intake reads ----
def test_a_grounded_part_drawn_another_way_up_stands_on_the_ground_under_its_own_up():
    # INS-9: the floor follows the confirmed up axis - a Y-up or -z-up file is not meshed free
    for up, along in (("-z", "z"), ("+y", "y")):
        body = ConfirmIn(input_kind="solid-body", flow="external", part="a car", flow_axis="+x",
                         reference_length_mm=840.0, grounded=True, up_axis=up)
        m = confirmation_message(body)
        assert "wall patch named ground" in m and f"Up in this file is {up}" in m
        assert f"never along the {along} axis" in m and "free in the flow" not in m


def test_a_grounded_upright_part_still_stands_on_the_ground():
    m = confirmation_message(ConfirmIn(input_kind="solid-body", flow="external", flow_axis="+x", grounded=True, up_axis="+z"))
    assert "wall patch named ground" in m and "free in the flow" not in m
    # which way is up not said: no floor is put under any end of it, and it is said to be open
    m = confirmation_message(ConfirmIn(input_kind="solid-body", flow="external", flow_axis="+x", grounded=True))
    assert "wall patch named ground" not in m and "was not settled" in m and "+z" not in m


def test_the_confirm_model_and_the_registry_carry_up():
    assert "up_axis" in {f.key for f in gf.FIELDS}
    spec = next(s for s in gf.form_spec() if s["key"] == "up_axis")
    assert [o[0] for o in spec["options"]] == list(gf.UP_AXES) and spec["applies"] == "both"
    assert ConfirmIn(input_kind="solid-body", flow="external", up_axis="-y").up_axis == "-y"
    with pytest.raises(ValueError):
        ConfirmIn(input_kind="solid-body", flow="external", up_axis="down")
    assert body_of({"input_kind": "solid-body", "flow": "external"}).up_axis is None


# -------------------------------------------------------------------- the pictures' cameras ----
def test_a_stored_picture_keeps_its_camera_and_an_old_one_gets_its_named_views():
    """The naming model is told where each picture's camera looks: the worker once stored only the picture's name."""
    new = gc._shot_of({"name": "front", "object_key": "k", "facing": [1], "direction": [0, 1, 0], "up": [0, 0, 1]},
                      Path("front.png"))
    assert new.direction == (0, 1, 0) and new.up == (0, 0, 1) and new.facing == [1]
    old = gc._shot_of({"name": "top", "object_key": "k", "facing": []}, Path("top.png"))
    assert old.direction == (0.0, 0.0, -1.0) and old.up == (0.0, 1.0, 0.0)
    closeup = gc._shot_of({"name": "opening-3", "object_key": "k", "facing": [3]}, Path("o.png"))
    assert closeup.direction is None and closeup.up is None
    text = gc._facts_text(_facts(SIZES["a car"]), [old], "")
    assert "top (stickers facing the camera: none), camera looks along -Z (from above)" in text


# --------------------------------------------------------------------- back out for the views ----
class _Store:
    def __init__(self, objects: dict):
        self.objects = objects

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]


def _stored(monkeypatch, **objects) -> None:
    store = _Store({gc.check_object_key("s1", name): json.dumps(v).encode() for name, v in objects.items()})
    monkeypatch.setattr(object_storage, "get_object_store", lambda: store)


def test_the_views_open_with_what_the_user_confirmed_else_what_the_check_proposed(monkeypatch):
    _stored(monkeypatch, **{"scout.json": {"proposal": {"up_axis": "-z"}}, "confirmed.json": {"up_axis": "+y"}})
    assert gc.stored_up_axis("s1") == "+y"
    assert gc.stored_up_axis("s1", confirmed=False) == "-z"
    _stored(monkeypatch, **{"scout.json": {"proposal": {"up_axis": "-z"}}, "confirmed.json": {"up_axis": None}})
    assert gc.stored_up_axis("s1") == "-z"
    _stored(monkeypatch, **{"scout.json": {"status": "pending"}})
    assert gc.stored_up_axis("s1") is None
    _stored(monkeypatch)
    assert gc.stored_up_axis("s1") is None
