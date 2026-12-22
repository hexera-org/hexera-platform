# Responsibility: Pin the one table of cores (engines/mesher_cores): every mesher reads it, and the machine made ready
# holds the count FEA runs quickest on.
# Boundaries: no timing here; the numbers come from the benchmark the table cites.
from __future__ import annotations

from meshpipeline.cad import fork_map
from meshpipeline.contracts import mesh_machine as MM
from meshpipeline.engines import mesher_cores as MC
from meshpipeline.engines.gmsh import shell_by_part
from meshpipeline.engines.snappy import native


def test_every_mesher_reads_the_table():
    assert native.cores is MC.cores
    assert shell_by_part.MAX_WORKERS == fork_map.MAX_WORKERS == MC.CORES["sheet"]


def test_the_ready_machine_holds_what_an_fea_build_uses():
    assert {MM._by_name(n).cpus for n in MM.READY_MACHINES} == {MC.CORES["hxt"]}


def test_never_more_than_the_machine_has():
    assert MC.cores("hxt", 4) == 4 and MC.cores("hxt", 512) == MC.CORES["hxt"] and MC.cores("snappy", 0) == 1


def test_a_rank_for_each_real_core_as_the_machine_itself_says(monkeypatch, tmp_path):
    smt = tmp_path / "active"
    monkeypatch.setattr(MC, "SMT_FILE", smt)
    assert MC.cores("snappy", 64) == 32                     # (not shown: a cloud vCPU is half a core)
    smt.write_text("1\n")
    assert MC.cores("snappy", 64) == 32 and MC.cores("snappy", 32) == 16 and MC.cores("hxt", 32) == 32
    smt.write_text("0\n")
    assert MC.cores("snappy", 32) == 32                     # each vCPU is a whole core there


def test_an_idle_mesher_thread_sleeps_in_every_fea_build(monkeypatch):
    """The large assembly's fill on 32 threads: 34.8 s with the idle ones spinning, 21.6 s with them asleep."""
    from meshpipeline.engineer.routes import base
    from meshpipeline.engines import build_machine, fea_driver
    monkeypatch.delenv("OMP_WAIT_POLICY", raising=False)
    assert base._child_env()["OMP_WAIT_POLICY"] == "PASSIVE"                    # beside the worker
    assert "env=shell_env()" in __import__("inspect").getsource(build_machine)  # on the mesh machine
    assert fea_driver.shell_env()["OMP_WAIT_POLICY"] == "PASSIVE"
