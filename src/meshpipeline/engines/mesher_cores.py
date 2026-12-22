# Responsibility: RUN-21, THE ONE TABLE OF HOW MANY CORES EACH MESHER RUNS ON (Areen, 22 Dec: "benchmark all of them and use the
#   fastest one"): per mesher the vCPUs that finished soonest at the same quality, with the timings that say so.
# Boundaries: measured numbers and one lookup; no other place names a count. A run never uses more than its machine has.
# Collaborates with: engineer/routes/gmsh_fea.py (HXT), engines/bodyfit/bodyfit_mesh.py (hex core), engines/snappy/native.py,
#   engines/gmsh/shell_by_part.py and cad/fork_map.py (thin sheet), contracts/mesh_machine.py (the machine that holds the most).
from __future__ import annotations

#: RUN-21: mesher -> the most vCPUs it runs on (a machine with fewer: all of them).
#: MEASURED 22 Dec on one quiet machine (n2-standard-64, one run at a time, each count half as many real cores), a build in
#: seconds at 4 / 8 / 16 / 32 vCPUs, the quality alike at each:
#:   hxt, elbow 49 k elements 13 / 10 / 9 / 9; fan 36 k 120 / 68 / 43 / 29; stamped flange 777 k 136 / 90 / 98 / 60; C3
#:   903 k 385 / 235 / 161 / 126; heat sink 2.95 M 298 / 197 / 150 / 129. The most is the quickest at every size, so there is
#:   one count and no curve by size
#:   snappy, spray can 630 / 414 / 302 / 246; Onera wing at 8 / 16 / 32: 589 / 441 / 377. Still gaining at 32
#: NOT YET MEASURED, each as it ran before: snappy past 32, sheet; hexcore past the ranks it was planned with
CORES: dict[str, int] = {
    "hxt": 32,
    "snappy": 64,
    "hexcore": 32,
    "hexcore_fill": 32,
    "sheet": 16,
}


#: the ones quicker with one thread on each real core than with one on each vCPU (a vCPU is half a core on every machine
#: used here: contracts/mesh_machine.Machine.cores)
ONE_A_CORE = frozenset({"hexcore_fill"})


def cores(mesher: str, have: int) -> int:
    """The threads (or ranks) `mesher` runs on, on a machine with `have` vCPUs."""
    n = max(1, min(CORES[mesher], int(have)))
    return max(1, n // 2) if mesher in ONE_A_CORE else n


__all__ = ["CORES", "ONE_A_CORE", "cores"]
