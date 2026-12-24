# Responsibility: Pin that the unjailed parent never writes through a link the jailed child can plant.
import os
import sys

import pytest

from meshpipeline.agents.builder.tools import research
from meshpipeline.agents.builder.tools.workspace import _restore_protected


@pytest.fixture
def no_sandbox_requirement(monkeypatch):
    # These tests pin the parent's file handling, not the jail itself (covered elsewhere), so they
    # run the child un-jailed wherever the host lacks Landlock/seccomp.
    monkeypatch.setattr(research.polcfg, "RUN_PYTHON_REQUIRE_SANDBOX", False)
    monkeypatch.setattr(research.polcfg, "MESH_SCRIPT_SCAN_ENABLED", False)


@pytest.mark.skipif(sys.platform != "linux", reason="run_python's jail targets Linux")
def test_run_python_stages_no_file_and_ignores_a_planted_link(tmp_path, no_sandbox_requirement):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("untouched")
    # A link left by an earlier call at the old fixed staging name.
    (ws / ".builder_calc.py").symlink_to(outside)

    out = research.run_python(ws, "print(6 * 7)")

    assert out.get("exit_code") == 0, out
    assert out["stdout"].strip() == "42"
    assert outside.read_text() == "untouched"
    assert sorted(p.name for p in ws.iterdir()) == [".builder_calc.py"]


@pytest.mark.skipif(sys.platform != "linux", reason="run_python's jail targets Linux")
def test_run_python_kills_what_the_snippet_forked(tmp_path, no_sandbox_requirement):
    ws = tmp_path / "ws"
    ws.mkdir()
    marker = ws / "late.txt"
    code = (
        "import os, time\n"
        "if os.fork() == 0:\n"
        # detach from the output pipes so run_python's read returns while this child lives on
        "    for fd in (0, 1, 2):\n"
        "        os.close(fd)\n"
        "    time.sleep(2)\n"
        f"    open({str(marker)!r}, 'w').write('late')\n"
        "    os._exit(0)\n"
        "print('parent done')\n"
    )
    out = research.run_python(ws, code)
    assert out.get("exit_code") == 0, out
    import time
    time.sleep(3)
    assert not marker.exists(), "a forked child outlived run_python"


def test_restore_does_not_follow_a_linked_parent_directory(tmp_path):
    ws = tmp_path / "ws"
    (ws / "system").mkdir(parents=True)
    (ws / "system" / "controlDict").write_bytes(b"original")
    snap = {"system/controlDict": b"original"}
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    # The child swaps the whole directory for a link pointing outside the workspace.
    (ws / "system" / "controlDict").unlink()
    (ws / "system").rmdir()
    os.symlink(elsewhere, ws / "system")

    reverted = _restore_protected(ws, snap)

    assert reverted == {"system/controlDict"}
    assert list(elsewhere.iterdir()) == []
    assert not (ws / "system").is_symlink()
    assert (ws / "system" / "controlDict").read_bytes() == b"original"


def test_restore_does_not_follow_a_linked_file(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    target = tmp_path / "target.txt"
    target.write_bytes(b"keep")
    os.symlink(target, ws / "input.stl")

    _restore_protected(ws, {"input.stl": b"stl-bytes"})

    assert target.read_bytes() == b"keep"
    assert not (ws / "input.stl").is_symlink()
    assert (ws / "input.stl").read_bytes() == b"stl-bytes"


def test_restore_rewrites_a_deleted_file(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    assert _restore_protected(ws, {"system/fvSchemes": b"s"}) == {"system/fvSchemes"}
    assert (ws / "system" / "fvSchemes").read_bytes() == b"s"



def test_retry_carry_forward_skips_links_and_writes_inside(tmp_path, monkeypatch):
    from meshpipeline.agents.builder import attempt
    from meshpipeline.agents.builder import tools as builder_tools

    monkeypatch.setattr(builder_tools, "get_spec_run_files", lambda engine: ["system/meshDict"])
    secret = tmp_path / "secret.env"
    secret.write_text("TOKEN=shh")
    prev, new = tmp_path / "prev", tmp_path / "new"
    (prev / "system").mkdir(parents=True)
    new.mkdir()
    (prev / "system" / "meshDict").write_text("real dict")
    os.symlink(secret, prev / "attempt_log.txt")          # a link must not pull an outside file in
    (prev / "geom.stl").write_text("solid x")
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, new / "system")                    # nor push a file out of the new workspace

    attempt._carry_forward(prev, new, "cfmesh", "job-1")

    assert not (new / "attempt_log.txt").exists()
    assert (new / "geom.stl").read_text() == "solid x"
    assert not (new / "system").is_symlink()
    assert (new / "system" / "meshDict").read_text() == "real dict"
    assert list(outside.iterdir()) == []
