# Responsibility: WHAT EACH MESHER CARRIES OUT OF THE CARD'S SETTINGS, one table: the rows its route's command code acts
#   on, where a size can go, which commands it makes on the whole wall whatever place they name, the limits it keeps or
#   measures.
# Owns: the table alone. Boundaries: it changes no command and builds nothing; the routes carry the commands out
#   (engineer/routes), and tests/unit/engineer/test_settable_is_what_the_routes_do.py runs their own command code on every
#   row, both ways: a row here changes the plan, a row not here is one the route says it has no setting for.
# Collaborates with: application/card_form.py (the card shows only these rows).
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

WALL, FACES, REGION = "wall", "faces", "region"
EXTERNAL, INTERNAL = "external", "internal"

_REFINE = ("refinement", "refinement.points_per_circle")
_LAYERS = ("layers.count", "layers.first", "layers.growth", "layers.total")
_BOX = ("flow.direction", "domain.upstream", "domain.downstream", "domain.sides", "domain.top")


@dataclass(frozen=True)
class Settable:
    """One mesher's part of the card."""
    rows: frozenset[str]
    #: where a size is carried out
    sizes: frozenset[str] = frozenset({WALL})
    #: the commands made on the whole wall whatever place they name
    whole: frozenset[str] = frozenset()
    #: limit -> the range it is kept in, where that is narrower than the limit's own
    limits: Mapping[str, Mapping[str, Any]] = field(default_factory=lambda: MappingProxyType({}))
    #: what else of a plan it carries out, by the command ("joints") or its field ("layers.builder"): the card's closed
    #: lines (application/card_details)
    details: frozenset[str] = frozenset()
    #: rows and lines that stay on the card though this mesher cannot make them: Proceed is refused, with why and what to do instead
    #: (application/card_part.run_of), so what was asked is never built without it in silence
    stays: frozenset[str] = frozenset()
    #: a cell count can be aimed at
    count: bool = True
    #: of a first layer and a total height set together, the one built
    stack: str = "layers.first"

    def takes_place(self, op: str, kind: str) -> bool:
        """Whether a command of kind `op` on this kind of place (WALL, FACES, REGION) is carried out."""
        if kind == WALL or op in self.whole:
            return True
        return (op == "size" and kind in self.sizes) or (kind == FACES and f"{op}@faces" in self.rows)


def _of(*rows: str, limits: Mapping[str, Mapping[str, Any]] | None = None, **kw: Any) -> Settable:
    return Settable(frozenset(("mesher", "size.base", *rows)), limits=MappingProxyType(dict(limits or {})), **kw)


def _gmsh() -> Settable:
    from meshpipeline.engineer.routes.gmsh_fea import MEASURED_LIMITS
    return _of("volume_mesher", "elements.kind", "elements.order", "size.local", "growth", *_REFINE,
               "refinement.through_thickness", "auto_refinement@faces", limits={k: {} for k, _w, _m in MEASURED_LIMITS},
               sizes=frozenset({WALL, FACES, REGION}), details=frozenset({
                   "graded_size", "expression_size", "small_features", "structured", "group", "joints",
                   "mesh_faces_as_one", "optimise"}))


def _strict_skewness() -> dict[str, dict[str, Any]]:
    from meshpipeline.engines.snappy.snappy_runner import MAX_INTERNAL_SKEWNESS
    return {"max_skewness": {"max": MAX_INTERNAL_SKEWNESS}}


#: limits the hex core keeps (growth, non-orthogonality) or holds the built mesh against (hexcore._limits_built)
_HEX_LIMITS: dict[str, dict[str, Any]] = {k: {} for k in ("max_growth", "max_non_ortho", "max_skewness",
                                                          "max_aspect_ratio")}


_ANYWHERE = frozenset({WALL, FACES, REGION})
#: every mesher the card sets anything on, as (engine, flow) -> what it carries out
_TABLE: Mapping[tuple[str, str], Callable[[], Settable]] = MappingProxyType({
    ("gmsh", ""): _gmsh,
    ("bodyfit", EXTERNAL): lambda: _of(
        "size.local", "growth", *_REFINE, *_LAYERS, "layers@faces", *_BOX, "ground", limits=_HEX_LIMITS,
        sizes=_ANYWHERE, whole=frozenset({"auto_refinement"}), details=frozenset({
            "graded_size", "expression_size", "mesh_faces_as_one", "layers.builder", "auto_refinement.what", "ground.up",
            "domain.far_cell_mm", "domain.split_box"})),
    ("bodyfit", INTERNAL): lambda: _of(
        "elements.kind", "size.local", "growth", *_REFINE, *_LAYERS, limits=_HEX_LIMITS, sizes=_ANYWHERE,
        whole=frozenset({"auto_refinement"}), details=frozenset({"graded_size", "layers.builder", "auto_refinement.what"})),
    ("snappy", EXTERNAL): lambda: _of(*_LAYERS, *_BOX, "ground", limits=_strict_skewness(), whole=frozenset({"layers"}),
                                      details=frozenset({"ground.up"})),
    ("snappy", INTERNAL): lambda: _of("size.local", *_LAYERS, limits=_strict_skewness(), sizes=frozenset({WALL, REGION})),
    ("cfmesh", EXTERNAL): lambda: _of("size.local", *_LAYERS, *_BOX, limits={"max_non_ortho": {}},
                                      sizes=frozenset({WALL, REGION}), whole=frozenset({"layers"}),
                                      stays=frozenset({"ground", "ground.up"})),
    ("cfmesh", INTERNAL): lambda: _of("size.local", *_LAYERS, limits={"max_non_ortho": {}},
                                      sizes=frozenset({WALL, REGION})),
    ("netgen", INTERNAL): lambda: _of(*_LAYERS, whole=frozenset({"layers"})),
    ("vmtk", INTERNAL): lambda: _of("layers.count", "layers.first", "layers.total", whole=frozenset({"layers"}),
                                    stack="layers.total"),
})
MESHERS = tuple(_TABLE)


def of(engine: str, flow: str = "") -> Settable | None:
    """The mesher's row of the table; None for one the card sets nothing on (the shell route takes words). `flow`:
    EXTERNAL or INTERNAL on a flow mesh; a mesher that has no row for it is read by the one it has (round the body first)."""
    made = next((_TABLE[engine, f] for f in (flow, EXTERNAL, "", INTERNAL) if (engine, f) in _TABLE), None)
    return made() if made else None


__all__ = ["EXTERNAL", "FACES", "INTERNAL", "MESHERS", "REGION", "Settable", "WALL", "of"]
