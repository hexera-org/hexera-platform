# Responsibility: Verify that Opus's own hand-off wins the one ownership check (wave 6 J, item 1) at the stage before the
#   plan step: a part Opus's set_route said it does not mesh (opus_meshes false: purpose_map.OPUS_NOT) stays the kept
#   route's even once the kept route wrote a structural / 3D or a CFD purpose on it - engineer_chat.owns no longer falls
#   through to solid_path / cfd_path, and applies says the same at the kept route's plan step. A 2D hand-off, a route
#   taken back in words, a solid the stage settled and Opus's own FEA / CFD routes are unchanged.
# Boundaries: unit-level, in-memory object store; no model is asked.
from __future__ import annotations

import json

import pytest
from tests.unit.agents.intake import kept_part as K

from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import purpose_map as pm
from meshpipeline.application import shell_check as sc
from meshpipeline.contracts import object_storage


class _Store:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def get_bytes(self, *, object_key):
        if object_key not in self.objects:
            raise object_storage.ObjectNotFound(object_key)
        return self.objects[object_key]

    def upload_file(self, *, local_path, object_key, **_):
        self.objects[object_key] = open(local_path, "rb").read()


@pytest.fixture
def store(monkeypatch):
    s = _Store()
    monkeypatch.setattr(object_storage, "get_object_store", lambda: s)
    return s


def _said(text: str) -> list:
    return [{"role": "user", "content": text}]


def test_a_shell_opus_handed_off_stays_kept_with_a_structural_3d_purpose(store):
    # before the plan step: no approval, no job; the kept route wrote structural / 3D, the stage has not settled yet
    s = K.session(messages=K.opus_off(_said("Static stress on the bracket as a shell model."), "fea"),
                  purpose="structural", dimensionality="3D")
    assert EC.solid_path(s)  # what used to make it Opus's
    assert EC.handed_off(s)
    assert EC.early_route(s) is None
    assert not EC.owns(s)
    K.assert_kept(s)


def test_the_kept_routes_plan_step_is_not_opuss_either(store):
    s = K.session(messages=K.opus_off(_said("Shell + solid for the frame, static stress."), "fea"),
                  purpose="structural", dimensionality="3D", intake_gate={"approval": {"payload": {"purpose": "structural"}}})
    assert not EC.applies(s)
    assert not EC.owns(s)


def test_a_cfd_purpose_after_opus_handed_off_stays_kept(store):
    s = K.session(messages=K.opus_off(_said("Only a drawing of the duct, airflow round it."), "external_cfd"),
                  purpose="external_cfd", dimensionality="3D")
    assert EC.cfd_path(s)
    assert not EC.owns(s)


def test_a_2d_hand_off_stays_kept(store):
    s = K.session(messages=K.opus_off_2d(_said("A 2D section of the flow through the channel.")),
                  purpose="internal_cfd", dimensionality="2D")
    assert not EC.owns(s)


def test_a_route_taken_back_in_words_is_opuss_again(store):
    msgs = K.opus_off(_said("Mesh the bracket as a shell for stress."), "fea")
    msgs.append({"role": "user", "content": "Actually make it a solid instead."})
    s = K.session(messages=msgs, purpose="structural", dimensionality="3D")
    assert not EC.handed_off(s)
    assert EC.owns(s)


def test_a_solid_the_stage_settled_is_opuss(store):
    # the shell could not be made: the stage settled a solid, which Opus's FEA meshes
    s = K.session(messages=K.opus_off(_said("Mesh the bracket as a shell for stress."), "fea"),
                  purpose="structural", dimensionality="3D")
    store.objects[sc.key(str(s.id), "confirmed.json")] = json.dumps(
        {"fea_mesh_as": "solid", "fea_mesh_as_picked": "shell (could not be made)"}).encode()
    assert not EC.handed_off(s)
    assert EC.owns(s)


def test_opuss_own_routes_are_unchanged(store):
    fea = K.session(messages=pm.with_route_set(_said("Stress in the bracket."), "fea"),
                    purpose="structural", dimensionality="3D")
    cfd = K.session(messages=pm.with_route_set(_said("Airflow round the car."), "external_cfd"),
                    purpose="external_cfd", dimensionality="3D")
    assert EC.owns(fea) and EC.owns(cfd)
    assert not EC.handed_off(fea) and not EC.handed_off(cfd)
