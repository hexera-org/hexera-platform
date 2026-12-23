# Responsibility: Name what a file holds beside the bodies a shell is made of: a body drawn a second time, a surface no body owns.
# Owns: when two bodies are one, which faces no body holds, and the words for both.
# Boundaries: reads the shape. It leaves nothing out and changes nothing.
# Collaborates with: cad/midsurface.py (puts it in the shell record), engines/shell_run.py (says it with the mesh).
"""A shell mesh said nothing of either (mesh hunt, 22 Dec): a bracket written twice in its file was meshed twice, twice as
stiff, and a sheet drawn as a bare surface beside a solid was not in the mesh at all."""
from __future__ import annotations

import math

#: two bodies are one when their volumes agree within this share and their boxes within this share of the part
TWICE = 1e-6


def _row(s) -> tuple:
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    g, b = GProp_GProps(), Bnd_Box()
    BRepGProp.VolumeProperties_s(s, g)
    BRepBndLib.AddOptimal_s(s, b, False, False)
    return abs(g.Mass()), b.Get()


def aside(shape, *, mm_per_unit: float) -> dict:
    """{} or {"twice": [[the body, the one it repeats]], "loose": {"faces", "area_mm2", "near_mm"}}. Bodies are named as
    the shell record names them: Part_k, the k-th solid of the shape."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
    from OCP.TopExp import TopExp
    from OCP.TopTools import TopTools_IndexedMapOfShape

    solids, faces = TopTools_IndexedMapOfShape(), TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_SOLID, solids)
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    if solids.Extent() < 1:
        return {}
    out: dict = {}
    owned = TopTools_IndexedMapOfShape()
    rows: list[tuple] = []
    twice: list[list[str]] = []
    for k in range(1, solids.Extent() + 1):
        s = solids.FindKey(k)
        TopExp.MapShapes_s(s, TopAbs_FACE, owned)
        v, box = _row(s)
        size = math.dist(box[:3], box[3:])
        first = next((n for n, w, b in rows if abs(v - w) <= TWICE * v
                      and max(abs(p - q) for p, q in zip(box, b)) <= TWICE * size), None)
        if first is None:
            rows.append((k, v, box))
        else:
            twice.append([f"Part_{k}", f"Part_{first}"])
    if twice:
        out["twice"] = twice
    area, at, n = 0.0, [0.0, 0.0, 0.0], 0
    for k in range(1, faces.Extent() + 1):
        if owned.FindIndex(faces.FindKey(k)):
            continue
        g = GProp_GProps()
        BRepGProp.SurfaceProperties_s(faces.FindKey(k), g)
        a, c = abs(g.Mass()), g.CentreOfMass()
        area, n, at = area + a, n + 1, [p + a * q for p, q in zip(at, (c.X(), c.Y(), c.Z()))]
    if n and area > 0.0:
        out["loose"] = {"faces": n, "area_mm2": area * mm_per_unit ** 2, "near_mm": [p / area * mm_per_unit for p in at]}
    return out


def words(got: dict | None) -> str:
    """What the user is told with the mesh ("" when there is nothing)."""
    said = []
    twice = (got or {}).get("twice") or []
    if twice:
        a, b = twice[0]
        said.append(f"{a} is {b} drawn a second time in the same place" + (f" (and {len(twice) - 1} more like it)"
                    if len(twice) > 1 else "") + ": both are in this mesh, so that wall counts twice. Leave one out unless "
                    "that is meant.")
    if loose := (got or {}).get("loose"):
        one = loose["faces"] == 1
        said.append(f"The file also holds {loose['faces']} surface{'' if one else 's'} no body owns "
                    f"({loose['area_mm2']:.4g} mm² near ({', '.join(f'{v + 0.0:.4g}' for v in loose['near_mm'])}) mm): "
                    f"{'it is' if one else 'they are'} not in this mesh.")
    return " ".join(said)
