# Responsibility: Verify the hex core uses the job's cores (the founder, 1 Dec): the volume fills on determinism.fill_threads (MESH_GMSH_THREADS=1 for one, at most 32; one for a small fill and for the internal routes' Python-sized fills), the wall on one thread, the cubes' castellation on snappy's ranks through decomposePar / mpirun / reconstructParMesh with a serial run when the parallel one stops.
from __future__ import annotations

from meshpipeline.engines import determinism as det
from meshpipeline.engines.bodyfit import bodyfit_mesh as BM


def test_the_volume_fill_takes_one_thread_a_core(monkeypatch):
    # (Areen, 21 Dec: speed over the same mesh to the element; two vCPUs share a core, and a small fill gains nothing)
    monkeypatch.setattr(det, "_GMSH_THREADS", None)
    monkeypatch.setattr(det, "job_cpus", lambda: 8)
    assert BM._volume_threads() == BM._volume_threads({"estimated_cells": 2_000_000}) == 4
    assert BM._volume_threads({"estimated_cells": det.SMALL_FILL_CELLS - 1}) == 1
    monkeypatch.setattr(det, "_GMSH_THREADS", 1)
    assert BM._volume_threads() == 1


def test_the_fills_take_the_jobs_cores_and_one_thread_when_pinned(monkeypatch):
    monkeypatch.setattr(det, "_GMSH_THREADS", None)
    monkeypatch.setattr(det, "job_cpus", lambda: 8)
    assert det.fill_threads() == 8
    monkeypatch.setattr(det, "job_cpus", lambda: 64)
    assert det.fill_threads() == det.MAX_GMSH_THREADS          # past 32 threads the fill was slower (MESH-25)
    monkeypatch.setattr(det, "_GMSH_THREADS", 1)
    assert det.fill_threads() == 1                             # MESH_GMSH_THREADS=1: tests, the same mesh to the byte
    assert BM._wall_threads() == det.GMSH_THREADS == 1         # the wall stays on one thread whatever the cores


def test_a_small_fill_and_a_python_sized_fill_run_on_one_thread(monkeypatch):
    from meshpipeline.engines.bodyfit import internal_mesh as IM
    monkeypatch.setattr(det, "_GMSH_THREADS", None)
    monkeypatch.setattr(det, "job_cpus", lambda: 8)
    # under SMALL_FILL_CELLS planned cells the threads cost more than they save (fillbench, 2 Dec)
    assert det.fill_threads(det.SMALL_FILL_CELLS - 1) == 1
    assert det.fill_threads(det.SMALL_FILL_CELLS) == 8
    assert det.fill_threads(None) == det.fill_threads(0) == 8     # not planned: the cores
    # the internal routes size their fill by a Python callback: gmsh's threads queue on Python's lock at every size
    assert det.fill_threads(5_000_000, python_sizes=True) == 1
    seen: dict = {}

    class _G:
        class option:
            @staticmethod
            def setNumber(k, v):
                seen[k] = v

        @staticmethod
        def initialize(**_k):
            pass
    IM._start(_G, volume=True)
    assert seen["General.NumThreads"] == seen["Mesh.MaxNumThreads3D"] == 1
    # a count the setting names is used as named, small fill or not
    monkeypatch.setattr(det, "_GMSH_THREADS", 4)
    assert det.fill_threads(10, python_sizes=True) == 4


def test_threads_and_ranks_are_the_machines_up_to_the_measured_best(monkeypatch):
    from meshpipeline.engines.mesher_cores import CORES
    monkeypatch.setattr(det, "_SNAPPY_RANKS", None)
    for box in (4, 8, 64):
        monkeypatch.setattr(det, "job_cpus", lambda b=box: b)
        want = min(box, CORES["hexcore"])
        for cells in (500_000, 3_000_000):          # (the machine decides, not the plan)
            assert BM.tier_cpus({"estimated_cells": cells}) == want
