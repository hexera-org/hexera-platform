# Responsibility: Verify that a process of the image can fork while another thread is inside a numpy product: OpenBLAS
# ends its own threads before a fork and, with more than one, can wait for them forever with Python's lock held.
# Boundaries: a fresh process with the environment the Dockerfile gives; no image is built, no gmsh is started.
from __future__ import annotations

import os
import subprocess
import sys

import pytest
from tests.unit.deploy.test_gmsh_leaves_signals_alone import _env_of

from meshpipeline.engines import determinism

PROGRAM = """
import os, threading
import numpy as np
points, view = np.random.rand(200_000, 3), np.random.rand(3, 3)
def draw():
    while True:
        points @ view
for _ in range(2):
    threading.Thread(target=draw, daemon=True).start()
for _ in range(1500):
    pid = os.fork()
    if pid == 0:
        os._exit(0)
    os.waitpid(pid, 0)
print("1500 forks", flush=True)
os._exit(0)
"""


@pytest.mark.skipif(not hasattr(os, "fork"), reason="no fork on this system")
@pytest.mark.parametrize("stage", ["api", "pipeline", "mesh"])
def test_a_process_of_the_image_forks_while_a_picture_is_drawn(stage):
    env = {k: v for k, v in os.environ.items() if k not in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS")}
    env |= {k: v for k, v in _env_of(stage).items() if k == "OPENBLAS_NUM_THREADS"}
    got = subprocess.run([sys.executable, "-c", PROGRAM], env=env, capture_output=True, text=True, timeout=60)
    assert got.stdout.strip() == "1500 forks", got.stderr[-400:]


def test_a_run_pinned_to_many_threads_still_gives_its_programs_one_for_numpy(monkeypatch):
    monkeypatch.setattr(determinism, "MESH_DETERMINISTIC", True)
    monkeypatch.setattr(determinism, "threads_for", lambda engine: 8)
    pinned = determinism.native_environment("gmsh")
    assert (pinned["OMP_NUM_THREADS"], pinned["OPENBLAS_NUM_THREADS"]) == ("8", "1")
