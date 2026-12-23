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
