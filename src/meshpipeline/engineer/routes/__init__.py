# Responsibility: The meshers the engineer can drive, each behind the same small interface (scene facts, build from commands, measured facts), and the registry of the typed CFD routes by engine name.
# Boundaries: a route carries commands out and measures; it never decides what the user meant. The registry names the routes; which run takes which is engines/cfd_engineer's.
# Collaborates with: engineer/session.py (calls them), engineer/catalog.py (describes them to the model), engines/cfd_engineer.py (route_name / job_for read the registry).
from __future__ import annotations

from collections.abc import Callable
from typing import Any


def _vmtk() -> type:
    from meshpipeline.engineer.routes.vmtk_cfd import VmtkCfd
    return VmtkCfd


def _netgen() -> type:
    from meshpipeline.engineer.routes.netgen_cfd import NetgenCfd
    return NetgenCfd


#: THE PASSAGE MESHERS OPUS BUILDS FLOW THROUGH A PART WITH when the user names one (a typed engine wins): engine name ->
#: the loader of its route (engineer/routes/passage_cfd). Flow through a part only: neither builds a far field.
PASSAGE_ROUTES: dict[str, Callable[[], type]] = {"vmtk": _vmtk, "netgen": _netgen}


def _hexcore() -> type:
    from meshpipeline.engineer.routes.hexcore import HexCore
    return HexCore


def _snappy() -> type:
    from meshpipeline.engineer.routes.foam_cfd import SnappyCfd
    return SnappyCfd


def _cfmesh() -> type:
    from meshpipeline.engineer.routes.foam_cfd import CfMeshCfd
    return CfMeshCfd


#: EVERY CFD MESHER OPUS BUILDS ON: engine name -> the loader of its route's class. What only one mesher does is said
#: there (its own wall layers, its log's words), never asked by its name.
CFD_ROUTES: dict[str, Callable[[], type]] = {"bodyfit": _hexcore, "snappy": _snappy, "cfmesh": _cfmesh, **PASSAGE_ROUTES}


def cfd_route(engine: object) -> Any:
    """The class of this engine's CFD route; the base every one shares for a name that has none."""
    load = CFD_ROUTES.get(str(engine or ""))
    if load is not None:
        return load()
    from meshpipeline.engineer.routes.gmsh_cfd import GmshCfd
    return GmshCfd


def passage_job(route_name: str | None) -> Any:
    """The CFD job of a typed passage mesher (engineer/routes/passage_cfd.PassageCfdJob), or None for any other."""
    if str(route_name or "") not in PASSAGE_ROUTES:
        return None
    from meshpipeline.engineer.routes.passage_cfd import PassageCfdJob
    return PassageCfdJob(str(route_name))


__all__ = ["CFD_ROUTES", "PASSAGE_ROUTES", "cfd_route", "passage_job"]
