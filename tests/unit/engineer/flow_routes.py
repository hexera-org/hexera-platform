# Responsibility: Every flow route there is, read from the code, for the tests that hold all of them to one rule: a new mesher is held to
#   it the day it is written.
# Boundaries: finds and names the classes; what a test does with them is its own.
# Collaborates with: meshpipeline.engineer.routes (all its modules), engines/cfd_engineer.ROUTE_OF.
from __future__ import annotations

import importlib
import pkgutil


def flow_routes() -> dict[str, type]:
    """{class name: route class} of every flow mesher, outside and inside a part."""
    from meshpipeline.engineer import routes
    from meshpipeline.engineer.routes.gmsh_cfd import GmshCfd
    from meshpipeline.engines.cfd_engineer import ROUTE_OF
    for m in pkgutil.iter_modules(routes.__path__):
        importlib.import_module(f"{routes.__name__}.{m.name}")

    def under(c: type) -> set[type]:
        return {c}.union(*(under(s) for s in c.__subclasses__()))
    got = {c.__name__: c for c in under(GmshCfd) if getattr(c, "name", "") in set(ROUTE_OF.values())}
    assert {c.name for c in got.values()} == set(ROUTE_OF.values())      # type: ignore[attr-defined]
    return dict(sorted(got.items()))
