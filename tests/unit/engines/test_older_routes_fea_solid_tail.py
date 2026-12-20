# Responsibility: Verify R1 of the clean-out: every solid mesh the FEA shell / shell + solid route would have planned and laddered itself is Opus's - a hex model that could not be built, a shell or a mixed mesh that was not made, and the solid beside a mixed mesh - and the rules solid tail (its plan, ladder and last rung) is gone.
# Boundaries: the driver's own code only; Opus (engines/fea_engineer.drive) and the shell / mixed runs are stand-ins.
# Collaborates with: engines/fea_driver.py, engines/fea_engineer.py, engines/model_route.py.
"""R1 (clean-out, 20 Dec): no solid mesh of the FEA driver is a rules plan nobody reviews."""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture()
def FD():
    # (imported at call time: importing the engineer at collection changes the tool registry other tests read)
    from meshpipeline.engines import fea_driver
    return fea_driver


class _Run:
    async def fence(self, _why):
        return None

    def outcome(self, produced_deliverable, failure_marker="", exhausted=False):
        return SimpleNamespace(produced_deliverable=produced_deliverable, terminal_value=failure_marker)


def _wire(FD, monkeypatch, tmp_path: Path, *, staged: bool = True) -> dict:
    """Opus and the user-facing lines captured; the staged solid there (or not)."""
    from meshpipeline.engines import fea_engineer as FE
    seen: dict = {"cites": [], "remarks": [], "said": [], "dropped": [], "opus": []}
    monkeypatch.setattr(FD, "staged_solid", lambda ws: (tmp_path / "geometry.step") if staged else None)
    monkeypatch.setattr(FD, "_cite", lambda job_id, entries: seen["cites"].extend(entries))

    async def opus(ws, state, **kw):
        seen["opus"].append(state)
        return True, "", "opus"
    monkeypatch.setattr(FE, "drive", opus)
    import meshpipeline.contracts.narration as N
    import meshpipeline.contracts.user_notes as UN

    async def asay(publish, words, **kw):
        seen["said"].append(words)
    monkeypatch.setattr(N, "asay", asay)
    monkeypatch.setattr(UN, "record_remark", lambda ws, words, **kw: seen["remarks"].append(words))
    monkeypatch.setattr(UN, "drop_remark", lambda ws, by=None, **kw: seen["dropped"].append(by))
    return seen


def _tail(FD, tmp_path, state, shelled):
    return asyncio.run(FD._solid_by_opus(tmp_path, state, shelled, {"status": "none"}, job_id="j-r1", publish=None,
                                         run=_Run()))


def test_a_hex_model_that_could_not_be_built_is_meshed_by_opus(FD, monkeypatch, tmp_path):
    from meshpipeline.engines import model_route as MRT
    seen = _wire(FD, monkeypatch, tmp_path)
    monkeypatch.setattr(MRT, "raw_detail", lambda ws: {})
    state = {"purpose": "structural", "fea_mesh_as": "solid",
             "model_spec": {"bodies": {"Part_1": {"treatment": "shell"}}, "constraints": [{"at": "Face_1"}]}}
    got = _tail(FD, tmp_path, state, {"made": False, MRT.TO_SOLID_KEY: True, "why": "no sweep through it"})
    assert got == (True, "", "opus")
    handed = seen["opus"][0]
    assert handed["fea_mesh_as"] == "solid" and handed[FD.SOLID_INSTEAD] and handed[MRT.TO_SOLID_KEY]
    assert {c["rule"] for c in seen["cites"]} >= {MRT.RULE_TO_SOLID, "NODE-2"}
    assert "hex model could not be built: no sweep through it" in seen["said"][0]
    assert "Opus meshes the part as a solid" in seen["said"][0]


@pytest.mark.parametrize("kind", ["shell", "mixed"])
def test_a_shell_or_mixed_mesh_that_was_not_made_is_meshed_by_opus(FD, monkeypatch, tmp_path, kind):
    seen = _wire(FD, monkeypatch, tmp_path)
    got = _tail(FD, tmp_path, {"purpose": "structural", "fea_mesh_as": kind},
                {"made": False, "why": "the mid-surface ran out of time"})
    assert got == (True, "", "opus")
    assert seen["opus"][0]["fea_mesh_as"] == "solid" and seen["opus"][0][FD.SOLID_INSTEAD]
    # said once: the shell's own line is taken back, the hand-over's says why and what happens next
    assert FD.SHELL_GATE in seen["dropped"]
    assert len(seen["said"]) == 1 and "the mid-surface ran out of time" in seen["said"][0]


def test_the_solid_beside_a_mixed_mesh_is_opus_s(FD, monkeypatch, tmp_path):
    seen = _wire(FD, monkeypatch, tmp_path)
    got = _tail(FD, tmp_path, {"purpose": "structural", "fea_mesh_as": "mixed"}, {"made": True, "counts": {}})
    assert got == (True, "", "opus")
    assert seen["said"] == [FD.SOLID_BESIDE_WORDS] and not seen["dropped"]


def test_handed_once_already_stops_with_the_reason_not_a_rules_mesh(FD, monkeypatch, tmp_path):
    seen = _wire(FD, monkeypatch, tmp_path)
    refused: list = []
    monkeypatch.setattr(FD, "_refuse", lambda ws, **kw: refused.append(kw))
    ok, marker, _o = _tail(FD, tmp_path, {"fea_mesh_as": "shell", FD.SOLID_INSTEAD: "before"},
                           {"made": False, "why": "no mid-surface"})
    assert not ok and marker == FD.BUILD_FAILED and not seen["opus"]
    assert refused and refused[0]["text"] == "no mid-surface"


def test_a_solid_handed_to_this_driver_goes_to_opus_once_it_is_no_surface_file(FD, monkeypatch, tmp_path):
    """Past the surface runs (a file that is a surface keeps its own run), a solid is Opus's - never measured or
    planned here."""
    seen = _wire(FD, monkeypatch, tmp_path)
    from meshpipeline.application import mark_intent as MI
    monkeypatch.setattr(MI, "resolve", lambda *a, **k: None)
    monkeypatch.setattr(FD, "keep_spec", lambda *a, **k: False)
    monkeypatch.setattr(FD, "staged_solid", lambda ws: ws / "geometry.step")
    monkeypatch.setattr(FD, "solids_from_shells", lambda ws, seen=None: 0)

    def no_measure(*a, **k):
        raise AssertionError("a solid was measured by the rules driver")
    monkeypatch.setattr(FD, "measure_staged", no_measure)
    got = asyncio.run(FD.drive(tmp_path, {"purpose": "structural"}, job_id="j-solid", publish=None, run=_Run()))
    assert got == (True, "", "opus") and seen["opus"][0] == {"purpose": "structural"}


def test_a_shell_not_made_in_a_whole_drive_ends_at_opus(FD, monkeypatch, tmp_path):
    """The drive itself, up to the shell run, with the part measured and the shell run stubbed: a shell that is not
    made is handed to Opus - no plan, no pass, no ladder."""
    seen = _wire(FD, monkeypatch, tmp_path)
    from contextlib import asynccontextmanager

    from meshpipeline.application import mark_intent as MI
    from meshpipeline.engines import fea_ai as FA
    from meshpipeline.engines import shell_mark as SM
    from meshpipeline.engines import shell_progress as PROG
    monkeypatch.setattr(MI, "resolve", lambda *a, **k: None)
    monkeypatch.setattr(FD, "keep_spec", lambda *a, **k: False)
    monkeypatch.setattr(FD, "solids_from_shells", lambda ws, seen=None: 0)
    monkeypatch.setattr(FD, "open_single_skins", lambda ws: None)
    record = {"bodies": 1, "suspects": [], "faces": {"Face_1": {"thickness_min_mm": 2.0}}}
    monkeypatch.setattr(FD, "measure_staged", lambda ws, suspects=True: (record, None, 0.1))

    async def requirements(*a, **k):
        return {"status": "none"}
    monkeypatch.setattr(FD, "read_requirements", requirements)

    async def decide(*a, **k):
        return {"status": "none"}
    monkeypatch.setattr(FA, "decide", decide)
    monkeypatch.setattr(FD, "element_limit", lambda record, ceiling_s=None: (1_000_000, "test"))
    monkeypatch.setattr(SM, "write_marks", lambda *a, **k: None)

    @asynccontextmanager
    async def watched(*a, **k):
        yield

    monkeypatch.setattr(PROG, "watched", watched)

    async def shell_pass(ws, state, **k):
        return {"made": False, "why": "the plates could not be found"}
    monkeypatch.setattr(FD, "shell_pass", shell_pass)
    got = asyncio.run(FD.drive(tmp_path, {"purpose": "structural", "fea_mesh_as": "shell"}, job_id="j-drive",
                               publish=None, run=_Run()))
    assert got == (True, "", "opus")
    assert seen["opus"][0]["fea_mesh_as"] == "solid"
    assert not (tmp_path / "fea_passes.json").exists() and not (tmp_path / "fea_plan.json").exists()


def test_the_rules_solid_tail_is_gone(FD):
    assert importlib.util.find_spec("meshpipeline.engines.fea_ladder") is None
    for gone in ("_last_rung", "_rung_refine", "_deliver_pass", "ladder_words", "ladder_facts", "plan_cap_of",
                 "shell_fallback_floor", "not_run"):
        assert not hasattr(FD, gone), gone
    from meshpipeline.engines import fea_tetwild as TW
    from meshpipeline.engines import promises as PK
    from meshpipeline.engines.gmsh import fea_adapter as A
    assert not hasattr(PK, "keep_solid")
    assert not hasattr(TW, "mesh_into") and not hasattr(TW, "rung_parts")
    assert not hasattr(A, "last_rung") and not hasattr(A, "kept_for")
