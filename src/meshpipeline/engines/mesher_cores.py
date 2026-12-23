# Responsibility: RUN-21, THE ONE TABLE OF HOW MANY CORES EACH MESHER RUNS ON (Areen, 22 Dec: "benchmark all of them and use the
#   fastest one"): per mesher the vCPUs that finished soonest at the same quality, with the timings that say so.
# Boundaries: measured numbers and one lookup; no other place names a count. A run never uses more than its machine has.
# Collaborates with: engineer/routes/gmsh_fea.py (HXT), engines/bodyfit/bodyfit_mesh.py (hex core), engines/snappy/native.py,
#   engines/gmsh/shell_by_part.py and cad/fork_map.py (thin sheet), contracts/mesh_machine.py (the machine that holds the most).
from __future__ import annotations

from pathlib import Path

#: RUN-21: mesher -> the most vCPUs it runs on (a machine with fewer: all of them).
#: MEASURED 22 Dec on one quiet machine (n2-standard-64, one run at a time, each count half as many real cores), a build in
#: seconds at 4 / 8 / 16 / 32 vCPUs, the quality alike at each:
#:   hxt, elbow 49 k elements 13 / 10 / 9 / 9; fan 36 k 120 / 68 / 43 / 29; stamped flange 777 k 136 / 90 / 98 / 60; C3
#:   903 k 385 / 235 / 161 / 126; heat sink 2.95 M 298 / 197 / 150 / 129. The most is the quickest at every size, so there is
#:   one count and no curve by size
#:   hxt on all 64 is 3 to 15 % slower than on 32 (elbow 9, C3 133, heat sink 148); on a 32-vCPU machine 16 threads are
#:   within 5 % of 32 (fan 30 / 29, C3 131 / 126, flange 57 / 60, heat sink 134 / 129)
#:   snappy, one rank on each real core against one on each vCPU: on 64 vCPUs, spray can 181 against 214, Onera wing 281
#:   against 344, blower 9.2 M cells 868 against 1046 (its refinement 329 against 501); on 32, 223 against 243 and 328
#:   against 377; on 8 no difference, 415 against 415 and 602 against 592. Still gaining from 16 real cores to 32
#:   hexcore gains nothing from a bigger machine, most of its steps running on one or two cores: a whole mesh on machines
#:   of 16 / 32 / 64, spray can 0.97 M cells 86 / 85 / 86, Onera wing 0.64 M 45 / 45 / 45, blower 2.9 M 433 / 402 / 433
#:   (and 417 on 8)
#:   sheet: one or two pieces gain nothing; 20 pieces took 1307 on a machine of 16 and 958 on one of 32
CORES: dict[str, int] = {
    "hxt": 32,
    "snappy": 64,
    "hexcore": 32,
    "hexcore_fill": 32,
    "sheet": 16,
}


#: the ones quicker with one thread (or rank) on each real core than with one on each vCPU
ONE_A_CORE = frozenset({"snappy", "hexcore_fill"})
#: 1 where each real core shows as two vCPUs, 0 where it does not (Linux's own word on the machine a run is on)
SMT_FILE = Path("/sys/devices/system/cpu/smt/active")


def threads_a_core() -> int:
    """How many vCPUs one real core of this machine shows as: two unless the machine says it is one."""
    try:
        return 1 if SMT_FILE.read_text().strip() == "0" else 2
    except OSError:                 # (a sandbox that does not show it: a cloud vCPU is half a core)
        return 2


def cores(mesher: str, have: int) -> int:
    """The threads (or ranks) `mesher` runs on, on a machine with `have` vCPUs."""
    n = max(1, min(CORES[mesher], int(have)))
    return max(1, n // threads_a_core()) if mesher in ONE_A_CORE else n


__all__ = ["CORES", "ONE_A_CORE", "cores", "threads_a_core"]
