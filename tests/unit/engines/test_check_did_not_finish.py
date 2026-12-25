# Responsibility: Verify that half a checkMesh never judges a mesh: a check that crashed, was killed, hung or never started is
#   told as that, on every OpenFOAM mesher, and no clock stops one that is working.
# Boundaries: checkMesh is a stand-in on PATH; no OpenFOAM.
# Collaborates with: engines/checkmesh_validity.py, engines/{snappy,cfmesh,netgen,bodyfit}/foam_exec.py.
from __future__ import annotations

import ast
import importlib
import inspect
from pathlib import Path

import pytest

from meshpipeline.engines import checkmesh_validity as V

STATS = 'echo "    cells:            1000"; echo "Checking geometry..."\n'


def _case(tmp_path: Path, body: str) -> tuple[Path, str]:
    ws, tools = tmp_path / "ws", tmp_path / "bin"
    (ws / "constant" / "polyMesh").mkdir(parents=True)
    (ws / "system").mkdir()
    tools.mkdir()
    (tools / "checkMesh").write_text("#!/bin/bash\n" + body)
    (tools / "checkMesh").chmod(0o755)
    rc = tmp_path / "bashrc"
    rc.write_text(f'export PATH="{tools}:$PATH"\n')
    return ws, str(rc)


@pytest.mark.parametrize("body, how", [
    (STATS + "kill -SEGV $$\n", "it was killed (SIGSEGV); the last it wrote: Checking geometry..."),
    (STATS + "exit 3\n", "it ended with exit code 3; the last it wrote: Checking geometry..."),
    ("exit 0\n", "it ended with exit code 0; it wrote nothing")])
def test_a_check_that_died_is_told_and_judges_nothing(tmp_path, body, how):
    from meshpipeline.engines.bodyfit import foam_exec as hexcore
    from meshpipeline.engines.snappy import foam_exec as snappy
    ws, rc = _case(tmp_path, body)
    with pytest.raises(V.CheckUnfinished) as told:
        snappy.check_mesh(ws, bashrc=rc)
    assert str(told.value) == f"checkMesh did not finish: {how}"
    q = hexcore.check_mesh(ws, bashrc=rc)
    assert q["mesh_ok"] is False and q["check_unmeasured"] and q["fatal"] == [f"checkMesh did not finish: {how}"]


@pytest.mark.parametrize("last, ok", [("Mesh OK.", True), ("Failed 2 mesh checks.", False)])
def test_a_check_that_came_to_its_end_is_read(tmp_path, last, ok):
    from meshpipeline.engines.snappy import foam_exec as snappy
    ws, rc = _case(tmp_path, STATS + f'echo "{last}"; echo; echo End\n')
    q = snappy.check_mesh(ws, bashrc=rc)
    assert q["mesh_ok"] is ok and q["cells"] == 1000


def test_a_check_with_no_sign_of_life_is_told(tmp_path, monkeypatch):
    from meshpipeline.engines.snappy import foam_exec as snappy
    from meshpipeline.sandbox import safe_exec as SE

    def silent(args, **kw):
        assert kw.get("stall_s") and not kw.get("timeout")
        exc = SE.StalledExpired(args, None, silence_s=900.0, ran_s=4000.0)
        exc.output = "Checking geometry...\n"
        raise exc
    monkeypatch.setattr(snappy, "run_guarded", silent)
    ws, rc = _case(tmp_path, "")
    with pytest.raises(V.CheckUnfinished, match="no sign of life for 15 min, so it was stopped; the last it wrote: Checking geometry"):
        snappy.check_mesh(ws, bashrc=rc)


@pytest.mark.parametrize("engine", ["snappy", "bodyfit"])
def test_no_check_runs_against_a_clock_and_every_one_is_read_whole(engine):
    fn = importlib.import_module(f"meshpipeline.engines.{engine}.foam_exec").check_mesh
    tree = ast.parse(inspect.getsource(fn))
    calls = [c for c in ast.walk(tree) if isinstance(c, ast.Call)]
    assert not [k.arg for c in calls for k in c.keywords if k.arg == "timeout"]
    assert any(getattr(c.func, "id", "") == "read_whole" for c in calls)


@pytest.mark.parametrize("rc,wrote,ours", [(137, "Checking geometry...", True), (-9, "", True), (134, "terminate called after throwing an instance of 'std::bad_alloc'", True),
                                           (1, "--> FOAM FATAL ERROR: cannot find file", False), (139, "Checking geometry...", False)])
def test_a_check_the_system_ended_for_memory_is_told_as_that_and_no_other_end_is(rc, wrote, ours):
    from types import SimpleNamespace
    with pytest.raises(V.CheckUnfinished) as told:
        V.read_whole(SimpleNamespace(returncode=rc, stdout=wrote, stderr=""))
    assert told.value.out_of_memory is ours and (told.value.used_gib > 0) is ours


def test_a_finished_mesh_whose_check_the_system_ended_is_checked_one_machine_up(tmp_path, monkeypatch):
    """The hex core's own way there: the mesh stays, and only its check goes on."""
    from types import SimpleNamespace

    from meshpipeline.engines.bodyfit import foam_exec as F
    from meshpipeline.engines.bodyfit import hexcore_block as HB
    monkeypatch.setattr(F, "scan_case_dicts", lambda _ws: "")
    monkeypatch.setattr("meshpipeline.engines.watched_step.run_captured", lambda *_a, **_k: SimpleNamespace(returncode=137, stdout="Time = 0", stderr=""))
    q = F.check_mesh(tmp_path)
    assert q["check_ran_out"]["used_gib"] > 0
    with pytest.raises(HB.OutOfMemoryStop):
        HB.raise_if_check_ran_out(tmp_path, q)
