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
    assert native.RANKS_MAX == MC.CORES["snappy"]
    assert shell_by_part.MAX_WORKERS == fork_map.MAX_WORKERS == MC.CORES["sheet"]


def test_the_ready_machine_holds_what_an_fea_build_uses():
    assert MM.SPEED_MACHINE.name == MM.READY_MACHINE_NAME and MM.SPEED_MACHINE.cpus == MC.CORES["hxt"]


def test_never_more_than_the_machine_has():
    assert MC.cores("hxt", 4) == 4 and MC.cores("hxt", 512) == MC.CORES["hxt"] and MC.cores("snappy", 0) == 1
