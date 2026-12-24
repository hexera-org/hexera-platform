# Responsibility: A SIZE ASKED FAR OFF THE PART IS READ AT THE NEAREST PLACE BESIDE IT (22 Dec). gmsh asks its size field at every
#   point it tries. On a face made from triangles some of those are no point at all (it gives 1e22), and there the search for the
#   nearest of a Distance field's millions of samples finds them all as near as each other and looks at every one: 0.9 s for one
#   size, 92 s for a face of 445 triangles, 600 s for a part's faces (b006_078; 20 to 40 times less with this).
# Owns: the field that does it. Within a diagonal of the part every size is the one it was.
# Collaborates with: engineer/gmsh_sizes.py (the sizes a part is meshed with).
from __future__ import annotations

import math


def near(gmsh, field: int) -> int:
    """`field`, asked no further from the part than its own diagonal; `field` itself when no size is a distance."""
    f = gmsh.model.mesh.field
    if "Distance" not in {f.getType(t) for t in f.list()}:
        return field
    box = gmsh.model.getBoundingBox(-1, -1)
    far = math.dist(box[:3], box[3:])
    if not 0.0 < far < float("inf"):
        return field
    out = f.add("Param")
    f.setNumber(out, "InField", field)
    for name, x, lo, hi in zip(("FX", "FY", "FZ"), "xyz", box[:3], box[3:], strict=True):
        lo, hi = lo - far, hi + far
        # (between lo and hi this is x, past one of them that one. Never with gmsh's own min( and max(: a Param field reads them
        # outside the lock its MathEval fields share, so with many threads the bound of one stood in the formula of another -
        # a size of -1e11, and gmsh stopped at "Wrong mesh element size lc = 0" on every face of a part)
        f.setString(out, name, f"(({lo + hi:.17g})+abs({x}-({lo:.17g}))-abs({x}-({hi:.17g})))/2")
    return out
