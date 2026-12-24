# Responsibility: The size rows after a build: each size command's words say the size measured where it was asked (a region, a part, the whole model, a face, an edge) against the size asked - "measured 4.98 mm against the 5 mm asked", or how much coarser or finer with the number - never only the size that was asked.
# Boundaries: reads the built mesh's measures (the facts and their arrays); meshes nothing. The sizer (engineer/gmsh_sizes.py) writes each size row before any element exists; this rewrites the words it wrote for each place, in order.
# Collaborates with: engineer/routes/gmsh_fea.py (calls it), engineer/asked_places.py (the size where it was asked), engineer/gmsh_sizes.py (the words it replaces).
from __future__ import annotations

from typing import Any

from meshpipeline.engineer import asked_places as AP
from meshpipeline.engineer.asked_built import Miss
from meshpipeline.engines import cell_ways
from meshpipeline.engines.bodyfit.size_rules import SIZE_TOLERANCE

#: a place whose measured size is within this share of the asked size is said to have landed on it
LAND_TOL = AP.SAME
#: a place measured coarser than asked by more than this share leaves its command not done (sizes are approximate,
#: +-10%: a near miss is said with its number, and is not a failed command)
NOT_DONE_TOL = 0.10
REGION_KINDS = ("box", "sphere", "point", "cylinder", "cone")


def region_kind(ref: Any) -> str | None:
    return next((k for k in REGION_KINDS if isinstance(ref, dict) and k in ref), None)


def label(ref: Any) -> str:
    """The words the sizer starts a place's piece with ("the box region", "every part", "P2", "F7")."""
    k = region_kind(ref)
    return f"the {k} region" if k else ("every part" if str(ref) == "all" else str(ref))


def words(name: str, got: float, asked: float, why_off: str = "", *, by: str = "volume", where: str = "",
          one_by_one: float | None = None) -> tuple[str, bool]:
    """(words, done): the measured size against the asked one - "measured X against Y" only within LAND_TOL, else how much
    coarser or finer, with the number and why (`why_off`: the mesher's own spread). `by`: what the middle size is taken
    over; `where`: what was left out of it. Done is False only past NOT_DONE_TOL coarser (finer still carries the command
    out), by that and by its elements counted `one_by_one`: on an even mesh the larger of its usual spread weigh more, which
    alone puts the middle by volume some 3% over (measured on cubes and a plate, 22 Dec)."""
    off = got / asked - 1.0
    how = f"the middle size by {by}"
    if abs(off) <= LAND_TOL:
        return (f"{name} measured {got:.3g} mm against the {asked:g} mm asked ({how}" + (f"; {where}" if where else "") + ")"), True
    tail = "".join(f"; {w}" for w in (why_off, where) if w)
    return (f"{name} measured {got:.3g} mm, {abs(off) * 100:.0f}% {'coarser' if off > 0 else 'finer'} than the "
            f"{asked:g} mm asked ({how}{tail})"), min(got, one_by_one or got) <= (1.0 + NOT_DONE_TOL) * asked


def words_two(name: str, two: dict[str, Any], asked: float, *, by: str = "area", where: str = "") -> tuple[str, bool]:
    """The same for a place whose quadrangles have two sizes (engines/cell_ways): both are said, and held to the ask as they are there."""
    got = cell_ways.held(two)
    if all(abs(v / asked - 1.0) <= LAND_TOL for v in got):
        said = f"against the {asked:g} mm asked"
    else:
        said = f"where {asked:g} mm was asked"
    return (f"{name} measured {cell_ways.words(two)}, {said} (the middle sizes by {by}" + (f"; {where}" if where else "") + ")",
            cell_ways.met(two, asked, lambda v: v <= (1.0 + NOT_DONE_TOL) * asked))


def rewrite(applied: list[dict[str, Any]], said: list[tuple[Any, Any, float, str, bool]]) -> None:
    """Each (command id, place, asked size, words, landed): the sizer's piece for that place in the command's row
    ("<place> at <size> mm ...") becomes the measured words, in the order the places were named; a piece the sizer
    left to a ramp ("... left to ...") is not this command's size there and stays. A row with no such piece gets the
    words added. A place that came out coarser than asked makes its command not done."""
    used: dict[int, set[int]] = {}
    for cid, ref, asked, new, landed in said:
        row = next((a for a in applied if a.get("id") == cid and a.get("op") == "size"), None)
        if row is None:
            continue
        pieces = [p for p in str(row.get("note") or "").split("; ") if p]
        taken = used.setdefault(id(row), set())
        start = f"{label(ref)} at {asked:g} mm"
        hit = next((i for i, p in enumerate(pieces) if i not in taken and p.startswith(start)
                    and not p[len(start):].startswith(" left to")), None)
        if hit is None:
            pieces.append(new)
            taken.add(len(pieces) - 1)
        else:
            pieces[hit] = new
            taken.add(hit)
        row["note"] = "; ".join(pieces)
        row["done"] = bool(row.get("done")) and landed


def coarser_faces(mesh, ref: Any, asked: float, controls: list[dict[str, Any]], but: list[str]) -> list[tuple[str, float]]:
    """The faces of a part, or of the whole model (`ref`: "all", without the parts `but`), whose elements came out coarser than the size
    asked there, the worst first, each with its middle size by area: the middle of a whole body says nothing of one face (three faces of a
    plate had edges of 50 mm where 10 mm were asked, and the plate measured 11.5 mm). A face with a size of its own, one made coarser at
    a word, or one that a coarser place in space reaches is left to that command's row."""
    from meshpipeline.engines.region_size import outside

    faces, parts = mesh.facts.get("faces") or {}, mesh.facts.get("part_faces") or {}
    whole = str(ref) == "all"
    mine = {str(f) for p, on in parts.items() if (str(p) not in but if whole else str(p) == str(ref)) for f in on} if parts or not whole else set(faces)
    left: list[Any] = []
    for c in controls:
        if c.get("op") in ("size", "fix_spot", "fix_wall", "rework"):
            refs, size, factor = AP.places_changed(c)
            coarser = (size is not None and float(size) > asked) or (factor is not None and float(factor) > 1.0)
            left += refs if coarser else [r for r in refs if c["op"] == "size" and not isinstance(r, dict)]
    named, wide = {str(r) for r in left if not isinstance(r, dict)}, [r for r in left if isinstance(r, dict)]
    out = []
    for f in mine - named:
        middle = (faces.get(f) or {}).get("median")
        if not isinstance(middle, int | float) or middle <= (1.0 + SIZE_TOLERANCE) * asked:
            continue
        got = mesh.size_where_asked([f], asked)
        if got and got["mm"] > (1.0 + SIZE_TOLERANCE) * asked and not any(
                (outside(r, pool.C[on]) <= 0).any() for r in wide for pool, on in mesh.pools(f)):
            out.append((f, float(got["mm"])))
    return sorted(out, key=lambda x: (-x[1], x[0]))


def _coarser_words(off: list[tuple[str, float]]) -> str:
    from meshpipeline.contracts import stop_places as PLACES
    least, most = f"{off[-1][1]:.3g}", f"{off[0][1]:.3g}"
    return f"{least if least == most else f'{least} to {most}'} mm on {PLACES.words([f for f, _mm in off])}"


def solid_rows(controls: list[dict[str, Any]], applied: list[dict[str, Any]], mesh, scale: float = 1.0,
               why_off: str = "") -> None:
    """Every place of every size command on a built solid mesh, measured where it was asked (engineer/asked_places): a
    part's or the whole model's size by volume, a face's by area, an edge's by length, without the places other commands or
    the part's own curves and thin walls size finer. With every size scaled for an element count asked, each is held to the
    scaled size and says so. `why_off`: why this mesher lands only near the size (said on a place that misses it)."""
    sizes = [c for c in controls if c.get("op") == "size" and isinstance(c.get("size_mm"), int | float)]
    own_parts = [str(r) for c in sizes for r in c.get("where") or [] if str(r) in mesh.facts.get("parts", {})]
    scaled = f" (every size scaled by {scale:.3g} for the element count asked)" if abs(scale - 1.0) > 1e-6 else ""
    said: list[tuple[Any, Any, float, str, bool]] = []
    off: dict[Any, list[dict[str, Any]]] = {}
    #: (parts a grading runs through have its sizes in place of their own)
    graded = {str(p) for c in controls if c.get("op") in ("graded_size", "expression_size") for p in c.get("within") or []}
    for c in sizes:
        size = float(c["size_mm"])
        for r in c.get("where") or []:
            got = mesh.size_where_asked([r], size * scale, but=own_parts)
            if got is None:
                if region_kind(r):
                    said.append((c.get("id"), r, size, f"{label(r)} holds no element of the part (it lies outside "
                                                       f"it), so its {size:g} mm sizes nothing", False))
                continue
            two = got.get("two_ways")
            if two:
                more = "; ".join(x for x in (cell_ways.rows_said(two), AP.words({**got, "two_ways": None})) if x)
                w, landed = words_two(label(r), two, size * scale, by=got["by"], where=more)
            else:
                w, landed = words(label(r), got["mm"], size * scale, why_off, by=got["by"], where=AP.words(got), one_by_one=got["one_by_one"])
            said.append((c.get("id"), r, size, w + scaled, landed or bool(scaled)))
            if not landed or got["mm"] < (1.0 - SIZE_TOLERANCE) * size * scale:
                off.setdefault(c.get("id"), []).append(Miss(
                    "size_mm", "size on the part" if str(r) == "all" else f"size on {label(r)}", f"{size:g} mm", AP.both(got) or f"{got['mm']:.3g} mm",
                    f"every size was scaled by {scale:.3g} for the number of elements asked" if scaled else "", at=(r,)).row())
            if (str(r) == "all" or str(r) in (mesh.facts.get("parts") or {})) and str(r) not in graded:
                if coarse := coarser_faces(mesh, r, size * scale, controls, [*own_parts, *graded]):
                    said.append((c.get("id"), r, size, f"but {_coarser_words(coarse)} (the middle size by area on each)", bool(scaled)))
                    off.setdefault(c.get("id"), []).append(Miss("size_mm", "size on faces of the part", f"{size:g} mm", _coarser_words(coarse),
                                                                at=tuple(f for f, _mm in coarse)).row())
    rewrite(applied, said)
    for row in applied:
        if row.get("op") == "size" and off.get(row.get("id")):
            row["missed"] = off[row["id"]]
