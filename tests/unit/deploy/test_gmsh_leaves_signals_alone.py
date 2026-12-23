# Responsibility: Verify that a process of the image that has run gmsh still survives a write to a closed connection:
# gmsh starts PETSc, which puts SIGPIPE back to "kill the process" unless the image tells it to leave signals alone.
# Boundaries: gmsh started and ended once in a fresh process with the environment the Dockerfile gives; no image is built.
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

DOCKERFILE = Path(__file__).resolve().parents[3] / "Dockerfile"

PROGRAM = """
import os
import gmsh
gmsh.initialize(["-noenv"], readConfigFiles=False, interruptible=False)
gmsh.finalize()
r, w = os.pipe()
os.close(r)
try:
    os.write(w, b"x")
except BrokenPipeError:
    print("the write is an error, the process goes on")
"""


def _stages() -> dict[str, tuple[str, dict[str, str]]]:
    """Each stage of the Dockerfile: the stage it starts from and what its own ENV lines set."""
    out: dict[str, tuple[str, dict[str, str]]] = {}
    name = ""
    for line in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        if m := re.match(r"FROM\s+(\S+)\s+AS\s+(\S+)", line):
            name = m[2]
            out[name] = (m[1], {})
        elif (m := re.match(r"ENV\s+(\w+)=(\S+)$", line)) and name:
            out[name][1][m[1]] = m[2]
    return out


def _env_of(stage: str) -> dict[str, str]:
    stages = _stages()
    env: dict[str, str] = {}
    while stage in stages:
        stage, own = stages[stage]
        env = {**own, **env}
    return env


@pytest.mark.parametrize("stage", ["api", "pipeline", "mesh"])
def test_a_closed_connection_does_not_kill_a_process_of_the_image_that_ran_gmsh(stage):
    env = {**{k: v for k, v in os.environ.items() if k != "PETSC_OPTIONS"},
           **{k: v for k, v in _env_of(stage).items() if k == "PETSC_OPTIONS"}}
    got = subprocess.run([sys.executable, "-c", PROGRAM], env=env, capture_output=True, text=True, timeout=120)
    assert got.returncode == 0, f"the process ended with {got.returncode}: {got.stderr[-400:]}"
    assert "the process goes on" in got.stdout
