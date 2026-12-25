# Responsibility: Verify the picture jail and run_python collect child output through the bounded drain.
from __future__ import annotations

from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "src" / "meshpipeline"


def test_picture_jail_uses_bounded_drain():
    src = (SRC / "sandbox" / "picture_jail.py").read_text()
    assert "communicate_bounded(" in src
    assert ".communicate(" not in src


def test_run_python_uses_bounded_drain():
    src = (SRC / "agents" / "builder" / "tools" / "research.py").read_text()
    assert "communicate_bounded(" in src
    assert ".communicate(" not in src
