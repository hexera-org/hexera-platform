# Responsibility: gmsh's fewest points round a circle, made to give way where a size was asked by name: gmsh puts Mesh.MinimumCirclePoints round every circle whatever size is asked there, so a hole asked coarser came out finer than asked.
# Boundaries: gmsh handed in with the model's sizes already set; it changes that one option and holds every other circle at the points it had. It meshes the curves only when the caller has no mesh yet, and leaves none.
# Collaborates with: engineer/routes/gmsh_fea.py (a solid's named faces and edges), engines/bodyfit/mark_sizing.py (the flow walls').
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping

OPTION = "Mesh.MinimumCirclePoints"
#: the fewest points that still close a loop
LOOP = 3


def _turns(gmsh, curves: Iterable[int] | None = None) -> dict[int, tuple[float, float]]:
    """{circle or ellipse: (its share of a full turn, its length)}, of `curves` (None: every one)."""
    out = {}
    for c in [c for _d, c in gmsh.model.getEntities(1)] if curves is None else curves:
        if gmsh.model.getType(1, c) in ("Circle", "Ellipse"):
            lo, hi = gmsh.model.getParametrizationBounds(1, c)
            turn = abs(float(hi[0]) - float(lo[0])) / (2.0 * math.pi)
            if turn > 0.0:
                out[int(c)] = (turn, float(gmsh.model.occ.getMass(1, c)))
    return out


def give_way(gmsh, sized: Mapping[int, float], *, meshed: bool = False, finer: Callable[[int, float], bool] | None = None) -> int | None:
    """The minimum lowered to what the circles among `sized` ({curve: the size asked on it}) need, or None when none of them
    needs fewer than it gives. Every other circle it held keeps the points it has (`meshed`: the curves are meshed already),
    but one where `finer(curve, its segment)` says a size asked nearby is finer still."""
    least = int(gmsh.option.getNumber(OPTION))
    if not any(gmsh.model.getType(1, int(c)) in ("Circle", "Ellipse") for c in sized):
        return None
    round_ = _turns(gmsh)
    need = [max(LOOP, math.ceil(round_[int(c)][1] / float(mm) / round_[int(c)][0] - 1e-6)) for c, mm in sized.items() if int(c) in round_]
    fewest = min(need, default=least)
    if fewest >= least:
        return None
    if not meshed:
        gmsh.model.mesh.generate(1)
    for c, (turn, length) in round_.items():
        n = 0 if c in sized else len(gmsh.model.mesh.getElementsByType(1, c)[0])
        if n and n <= math.ceil(least * turn) and not (finer and finer(c, length / n)):
            gmsh.model.mesh.setTransfiniteCurve(c, n + 1)
    if not meshed:
        gmsh.model.mesh.clear()
    gmsh.option.setNumber(OPTION, fewest)
    return fewest


__all__ = ["OPTION", "give_way"]
