# Responsibility: follow a wall edge through its pieces until it turns a corner (a ring comes back to itself). Used
# by the FEA size field (engines/fea_size_field) and gmsh region tools (engines/gmsh/fea_region_tools) to take a whole
# edge from a seed. The CFD edge_band tool that also lived here (AIVOL-10, over the gone volume_ai_mesh /
# cfd_local_refine) had no caller and was deleted in the 20 Dec clean-out.
# Boundaries: pure numpy; never raises on well-formed arrays.
from __future__ import annotations

import numpy as np

#: an edge is followed on through a point where it turns by less than this (degrees); a sharper turn is a corner
TURN = 45.0
#: an edge is followed for at most this many pieces
MAX_FOLLOW = 200_000


def follow(P: np.ndarray, pairs: np.ndarray, seed: np.ndarray, turn: float = TURN) -> np.ndarray:
    """The pieces of the seed's edge: from the seed pieces on through every shared point where the next piece turns
    by less than `turn` degrees (a ring comes back to itself; a corner stops it). Returns a mask over `pairs`."""
    took = np.zeros(len(pairs), bool)
    took[seed] = True
    at: dict[int, list[int]] = {}
    for i, (p, q) in enumerate(pairs.tolist()):
        at.setdefault(p, []).append(i)
        at.setdefault(q, []).append(i)
    cos_turn = np.cos(np.radians(turn))
    D = P[pairs[:, 1]] - P[pairs[:, 0]]
    D = D / np.maximum(np.linalg.norm(D, axis=1), 1e-300)[:, None]
    front = list(np.flatnonzero(took))
    n = len(front)
    while front and n < MAX_FOLLOW:
        i = front.pop()
        for end in (0, 1):
            p = int(pairs[i, end])
            out = D[i] if end == 1 else -D[i]                      # the way piece i leaves through p
            for j in at[p]:
                if took[j]:
                    continue
                on = D[j] if int(pairs[j, 0]) == p else -D[j]      # the way piece j goes on from p
                if float(out @ on) >= cos_turn:
                    took[j] = True
                    front.append(j)
                    n += 1
    return took


__all__ = ["MAX_FOLLOW", "TURN", "follow"]
