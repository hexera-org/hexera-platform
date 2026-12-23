# Responsibility: Build the real states the older intake still serves (re-audit 3 tests ROUTE 2-8; wave 3 decision 10),
# so a test of the intake's word rules reaches them through the one ownership check (engineer_chat.owns) and not by a
# fixture that leaves something out. Every session here has its upload (sessions are created only by one:
# api/v1/upload.py), and is a kept route's because the file is one Opus has no path for: a whole thermal model
# (engineer_chat._generic_upload). Every CAD and triangle file is Opus's, whatever it is meshed as.
# Boundaries: builds rows, run states and conversations only; each test still stubs its own stores.
from __future__ import annotations

import uuid
from types import SimpleNamespace

#: the part's upload as a session row carries it (persistence/models: geometry_source, loaded with the session)
UPLOAD_ID = "aaaa1111-2222-4333-8444-555555555555"


def step_upload(filename: str = "part.ecxml", *, owner_id: str = "alice") -> SimpleNamespace:
    """A whole thermal model's upload: the older route's (engineer_chat._generic_upload)."""
    return SimpleNamespace(id=UPLOAD_ID, owner_id=owner_id, object_key=f"uploads/{filename}", sha256="0" * 64,
                           size_bytes=1000, original_filename=filename, suffix_hint="." + filename.rsplit(".", 1)[-1])


def upload_ref(filename: str = "part.ecxml", *, owner_id: str = "alice") -> dict:
    """The same upload as a run's state carries it (pipeline/geometry_state.geometry_ref)."""
    row = step_upload(filename, owner_id=owner_id)
    return {"source_id": row.id, "owner_id": row.owner_id, "object_key": row.object_key, "sha256": row.sha256,
            "size_bytes": row.size_bytes, "original_filename": row.original_filename, "suffix_hint": row.suffix_hint}


#: what makes a run's state a kept route's (opus_run.owner_of): the coupled thermal run of a whole thermal model
KEPT_UPLOAD = {"purpose": "conjugate_heat_transfer", "geometry": {"ref": upload_ref()}}


def opus_off(messages, analysis: str = "fea") -> list:
    """The conversation as it stands: the upload alone makes the part a kept route's."""
    return [dict(m) if isinstance(m, dict) else m for m in messages]


def session(*, messages=(), purpose: str = "", dimensionality: str = "", sid=None, **over) -> SimpleNamespace:
    """A session row with its upload, before a run."""
    row = {"id": sid or uuid.uuid4(), "owner_id": "alice", "organization_id": "", "job_id": None,
           "geometry_source_id": UPLOAD_ID, "geometry_source": step_upload(), "geometry_interpretation_id": "i1",
           "purpose": purpose, "dimensionality": dimensionality, "intake_gate": {}, "intake_patches": [],
           "user_notes": [], "request_txt": "", "messages": list(messages), "input_kind": ""}
    row.update(over)
    return SimpleNamespace(**row)


def opus_session(**over) -> SimpleNamespace:
    """The same row for a CAD file: Opus's part from its upload on, whatever it is meshed as."""
    return session(**{"geometry_source": step_upload("part.step"), **over})


def older_run(state) -> dict:
    """A run the older path started before Opus took every FEA and CFD run: its owner is recorded at its start and
    stands for the whole run (opus_run.RUN_OWNER)."""
    from meshpipeline.pipeline import opus_run
    out = {**state, opus_run.RUN_OWNER: opus_run.OWNER_KEPT}
    assert not opus_run.owns(out)
    return out


def turn_state(messages, *, analysis: str = "cfd", filename: str = "section.ecxml", **over) -> dict:
    """An older-intake turn's state on a kept route's part: the part's upload as a run's state carries it, and the real
    check the turn reads (agent._opus_part: engineer_chat.owns on reply_writer.card_session_of) says it is not Opus's."""
    state = {"job_id": "j", "session_id": "s", "user_id": "u", "geometry": {"ref": upload_ref(filename)},
             "messages": list(messages), **over}
    assert_kept_turn(state)
    return state


def kept_run(engine: str = "cfmesh", **over) -> dict:
    """A kept route's run state as its payload reaches the graph: the multi-region thermal run. The real check
    (opus_run.owner_of) says kept."""
    from meshpipeline.pipeline import opus_run
    state = {"purpose": "conjugate_heat_transfer", "flow_topology": "multi-region", "dimensionality": "3D", "engine": engine,
             "geometry": {"ref": upload_ref("section.ecxml")}}
    state.update(over)
    assert opus_run.owner_of(state) == opus_run.OWNER_KEPT, "the fixture is a run Opus owns"
    return state


def assert_kept_turn(state) -> None:
    """The real check an intake turn reads (agent._opus_part, with the turn's own upload) says not Opus's."""
    from meshpipeline.agents.intake import agent
    from meshpipeline.pipeline.geometry_state import geometry_ref
    ref = geometry_ref(state)
    assert ref is not None, "the fixture has no upload: sessions are created only by one"
    assert not agent._opus_part(state, ref), "the fixture is a part Opus owns: the older intake never reads its words"


def assert_kept(locked) -> None:
    """The real check says the part is not Opus's: the older intake answers it."""
    from meshpipeline.application import engineer_chat as EC
    assert not EC.owns(locked), "the fixture is a part Opus owns: the older intake never reads its words"


__all__ = ["KEPT_UPLOAD", "UPLOAD_ID", "assert_kept", "assert_kept_turn", "kept_run", "older_run", "opus_off", "opus_session", "session", "step_upload", "turn_state", "upload_ref"]
