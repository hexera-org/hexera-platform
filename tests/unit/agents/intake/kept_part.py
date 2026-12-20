# Responsibility: Build the real states the older intake still serves (re-audit 3 tests ROUTE 2-8; wave 3 decision 10),
# so a test of the intake's word rules reaches them through the one ownership check (engineer_chat.owns) and not by a
# fixture that leaves something out. Every session here has its upload (sessions are created only by one:
# api/v1/upload.py), and is a kept route's because Opus or the stage said so:
# - before the stage, Opus's set_route with opus_meshes false (purpose_map.with_route_set(..., opus=False): a shell,
#   shell + solid or 2D plane stress Opus does not mesh);
# - after the stage, a shell the stage settled (shell_check.stage_choice), as wave 3 L's suites do;
# - a 2D flow (cfd_engineer.applies is False on 2D), until Opus's 2D hand-off lands (wave 4 group I).
# Boundaries: builds rows and conversations only; each test still stubs its own stores.
from __future__ import annotations

import uuid
from types import SimpleNamespace

from meshpipeline.application import purpose_map as pm

#: the part's upload as a session row carries it (persistence/models: geometry_source, loaded with the session)
UPLOAD_ID = "aaaa1111-2222-4333-8444-555555555555"


def step_upload(filename: str = "part.step", *, owner_id: str = "alice") -> SimpleNamespace:
    """A CAD upload the generic part check reads (engineer_chat._generic_upload)."""
    return SimpleNamespace(id=UPLOAD_ID, owner_id=owner_id, object_key=f"uploads/{filename}", sha256="0" * 64,
                           size_bytes=1000, original_filename=filename, suffix_hint="." + filename.rsplit(".", 1)[-1])


def upload_ref(filename: str = "part.step", *, owner_id: str = "alice") -> dict:
    """The same upload as a run's state carries it (pipeline/geometry_state.geometry_ref)."""
    row = step_upload(filename, owner_id=owner_id)
    return {"source_id": row.id, "owner_id": row.owner_id, "object_key": row.object_key, "sha256": row.sha256,
            "size_bytes": row.size_bytes, "original_filename": row.original_filename, "suffix_hint": row.suffix_hint}


def opus_off(messages, analysis: str = "fea") -> list:
    """The conversation with Opus's set_route kept on the user's latest message, opus_meshes false: the part is a kept
    route's (purpose_map.OPUS_NOT) and the older intake reads its words."""
    return pm.with_route_set(messages, analysis, opus=False)


def opus_off_2d(messages, analysis: str = "cfd") -> list:
    """The same with the 2D case Opus read (set_route two_d): a 2D flow or a 2D plane-stress model, the kept 2D
    route's (Opus makes no 2D mesh)."""
    return pm.with_route_set(messages, analysis, opus=False, dimensionality=pm.TWO_D)


def settle_a_shell(monkeypatch, choice: str = "shell") -> None:
    """The part check's stage settled a shell (or shell + solid): the kept FEA shell route."""
    from meshpipeline.application import shell_check
    monkeypatch.setattr(shell_check, "stage_choice", lambda sid: choice)


def session(*, messages=(), purpose: str = "", dimensionality: str = "", sid=None, **over) -> SimpleNamespace:
    """A session row with its upload, before a run."""
    row = {"id": sid or uuid.uuid4(), "owner_id": "alice", "organization_id": "", "job_id": None,
           "geometry_source_id": UPLOAD_ID, "geometry_source": step_upload(), "geometry_interpretation_id": "i1",
           "purpose": purpose, "dimensionality": dimensionality, "intake_gate": {}, "intake_patches": [],
           "user_notes": [], "request_txt": "", "messages": list(messages), "input_kind": ""}
    row.update(over)
    return SimpleNamespace(**row)


def assert_kept(locked) -> None:
    """The real check says the part is not Opus's: the older intake answers it."""
    from meshpipeline.application import engineer_chat as EC
    assert not EC.owns(locked), "the fixture is a part Opus owns: the older intake never reads its words"


__all__ = ["UPLOAD_ID", "assert_kept", "opus_off", "opus_off_2d", "session", "settle_a_shell", "step_upload", "upload_ref"]
