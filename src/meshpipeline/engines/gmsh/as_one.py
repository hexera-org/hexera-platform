# Responsibility: Faces meshed as one (gmsh's compound surfaces): which they are, and the surface step that makes them after every
#                 other face, one group after the other, on one thread.
#                 gmsh 4.15.2 hands their faces to its threads with all the others. The thread that lays the one mesh takes the triangles
#                 of the group's faces away and swaps the size field every face is meshed with, while faces beside it are being made:
#                 on 8 threads the mesher was ended by a signal in 3 of 10 runs of a small plate. (gmsh's own later code makes them the
#                 way it is done here.)
# Boundaries: which faces are made when. A group gmsh cannot make stops the step with its faces named; nothing is made another way here.
# Collaborates with: engines/gmsh/flat_face.py (generate: every surface mesh of the FEA route), engines/gmsh/gmsh_log.py (a log that ends in a group).
from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from meshpipeline.engines.gmsh.gmsh_log import AS_ONE_SAID
from meshpipeline.engines.mesher_log import AT_ONCE_SAID

#: on the model: the faces meshed as one, a line of their numbers for each group
AS_ONE = "meshpipeline.as_one"
#: on the model: the curves meshed as one, a line of their numbers for each chain
CURVES = "meshpipeline.curves_as_one"
#: ...and the surfaces gmsh added to the model for the groups, "the group's first face=the surface": they hold no triangles
#: once the group is made, and are no faces of the part
ADDED = "meshpipeline.as_one_added"
#: ...and the faces of a made group no triangle of the one mesh lies on (a strip far narrower than the elements)
COVERED = "meshpipeline.as_one_covered"
#: gmsh numbers the surface it adds for a group this far above the group's first face, and the curve for a chain above its first curve
ABOVE = 100_000
#: the size fields that hold for a list of entities; every other one is a number at a place, whatever surface it is asked on
_BY_NAME = ("Constant", "Restrict")
_LISTS = ("PointsList", "CurvesList", "SurfacesList", "VolumesList")
_WITH = ("IncludeBoundary", "IncludeEmbedded")


def _lines(gmsh, name: str) -> list[str]:
    # (asked for the value of a name it does not have, gmsh would write that name into every mesh)
    return list(gmsh.model.getAttribute(name)) if name in gmsh.model.getAttributeNames() else []


def groups(gmsh) -> list[list[int]]:
    return [[int(f) for f in one.split()] for one in _lines(gmsh, AS_ONE)]


def added(gmsh) -> dict[int, int]:
    own = {int(a): int(b) for a, b in (one.split("=") for one in _lines(gmsh, ADDED))}
    here = {t for _d, t in gmsh.model.getEntities(2)} if own else set()     # (fea_tiny.settle_nodes takes the empty ones out)
    return {a: b for a, b in own.items() if b in here}


def join(gmsh, faces: Iterable[int]) -> list[int]:
    """These faces are one to the mesher from now on, with those they were joined to before. All of them."""
    group, rest = {int(f) for f in faces}, []
    for g in groups(gmsh):
        if group.isdisjoint(g):
            rest.append(g)
        else:
            group |= set(g)
    gmsh.model.mesh.setCompound(2, sorted(group))
    gmsh.model.setAttribute(AS_ONE, [" ".join(map(str, g)) for g in (*rest, sorted(group))])
    return sorted(group)


def join_curves(gmsh, curves: Iterable[int]) -> None:
    """These curves are one to the mesher from now on. gmsh adds a curve to the model for them while its other threads read the curves
    (2 of 30 runs on 8 threads were ended by a signal), so the curves are made on one thread, which takes no time beside the faces."""
    chain = sorted(int(c) for c in curves)
    gmsh.model.mesh.setCompound(1, chain)
    gmsh.option.setNumber("Mesh.MaxNumThreads1D", 1)
    gmsh.model.setAttribute(CURVES, [*_lines(gmsh, CURVES), " ".join(map(str, chain))])


def all_of(gmsh) -> list[tuple[int, list[int]]]:
    """Every chain and every group: (1 or 2, its curves or faces)."""
    return [(1, [int(c) for c in one.split()]) for one in _lines(gmsh, CURVES)] + [(2, g) for g in groups(gmsh)]


def any_joined(gmsh) -> bool:
    return bool(all_of(gmsh))


def _covered(gmsh) -> set[int]:
    return {int(f) for one in _lines(gmsh, COVERED) for f in one.split()}


def empty(gmsh) -> list[int]:
    """The faces of the part that have no mesh yet."""
    own = set(added(gmsh).values()) | _covered(gmsh)
    return [t for _d, t in gmsh.model.getEntities(2) if t not in own and not len(gmsh.model.mesh.getElementTypes(2, t))]


@contextmanager
def lent(gmsh) -> Iterator[None]:
    """While a volume is filled, every face the one mesh covers without a triangle of its own holds one of its group's: gmsh knows a
    volume by the faces its triangles are on, and does not find one with a bare face ("some volumes of the BRep were not found")."""
    mesh, bare = gmsh.model.mesh, _covered(gmsh)
    beside = lambda f: gmsh.model.getAdjacencies(2, f)[0].tolist()  # noqa: E731
    lends: dict[int, list[int]] = {}
    for g in groups(gmsh) if bare else ():
        for f in bare.intersection(g):
            if (m := next((m for m in g if m not in bare and beside(m) == beside(f)), None)) is not None:
                lends.setdefault(m, []).append(f)
    for m, faces in lends.items():
        tags, nodes = mesh.getElementsByType(2, m)
        for f, tag, nd in zip(faces, tags[1:].tolist(), nodes.reshape(-1, 3)[1:].tolist(), strict=False):
            mesh.removeElements(2, m, [tag])
            mesh.addElementsByType(f, 2, [tag], nd)
    try:
        yield
    finally:
        for m, faces in lends.items():
            for f in faces:
                for kind, tags, nodes in zip(*mesh.getElements(2, f), strict=True):
                    mesh.removeElements(2, f, tags)
                    mesh.addElementsByType(m, kind, tags, nodes)


def _holds_on(gmsh, field: int) -> list[set[int]]:
    """The points, curves, faces and parts a size given by name holds on, as gmsh reads it: with what bounds and what is inside them."""
    f = gmsh.model.mesh.field
    on = [{int(t) for t in f.getNumbers(field, name)} for name in _LISTS]
    rims, embedded = (f.getNumber(field, name) for name in _WITH)
    for d in (3, 2, 1):
        if embedded and d > 1:
            for t in on[d]:
                for k, e in gmsh.model.mesh.getEmbedded(d, t):
                    on[k].add(int(e))
        if rims and on[d]:
            on[d - 1] |= {abs(int(t)) for _k, t in gmsh.model.getBoundary([(d, t) for t in on[d]], combined=False, oriented=False)}
    return on


@contextmanager
def sized(gmsh) -> Iterator[None]:
    """The sizes in force hold on the surface gmsh makes each group on, and on the curve of each chain. They are gmsh's own and on no
    part, so a size given to a part or a face by name was not asked for there, and the one mesh had no size at all (3 mm asked, edges
    of 50 mm). A size holds there when it holds on one of the faces. One that keeps a face coarser than its part does when all of them
    have such a size: the finest of those."""
    f, had = gmsh.model.mesh.field, []
    ones = all_of(gmsh)
    fields = [x for x in f.list() if f.getType(x) in _BY_NAME] if ones else []
    on = {x: _holds_on(gmsh, x) for x in fields}
    coarser = {x: f.getNumber(x, "VIn") for x in fields if f.getType(x) == "Constant" and f.getNumber(x, "VIn") > f.getNumber(x, "VOut")}
    more: dict[int, list[tuple[int, int]]] = {x: [(d, min(g) + ABOVE) for d, g in ones if not on[x][d].isdisjoint(g)]
                                              for x in fields if x not in coarser}
    for d, g in ones:
        own = [max((x for x in coarser if t in on[x][d]), key=lambda x: coarser[x], default=None) for t in g]
        if None not in own:
            more.setdefault(min(own, key=lambda x: coarser[x]), []).append((d, min(g) + ABOVE))  # type: ignore[arg-type]
    try:
        for x, new in more.items():
            if not new:
                continue
            had.append((x, [f.getNumbers(x, name) for name in _LISTS], [f.getNumber(x, name) for name in _WITH]))
            for d, t in new:
                on[x][d].add(t)
            for name, tags in zip(_LISTS, on[x], strict=True):
                f.setNumbers(x, name, sorted(tags))
            for name in _WITH:              # (all of them are listed: gmsh would look the new ones up in the model, where they are not yet)
                f.setNumber(x, name, 0)
        yield
    finally:
        for x, lists, flags in had:
            for name, tags in zip(_LISTS, lists, strict=True):
                f.setNumbers(x, name, tags)
            for name, flag in zip(_WITH, flags, strict=True):
                f.setNumber(x, name, flag)


def curves(gmsh) -> None:
    """gmsh.model.mesh.generate(1), at the sizes in force on the curves meshed as one too."""
    with sized(gmsh):
        gmsh.model.mesh.generate(1)


def generate(gmsh) -> None:
    """gmsh.model.mesh.generate(2) of the faces that are to be made, those meshed as one after the others, at the sizes in force."""
    with sized(gmsh):
        _generate(gmsh)


def _generate(gmsh) -> None:
    names = ("Mesh.MeshOnlyVisible", "Mesh.MeshOnlyEmpty", "Mesh.MaxNumThreads2D", "Mesh.Renumber")
    was = {name: gmsh.option.getNumber(name) for name in names}
    mesh, bare = gmsh.model.mesh, set(empty(gmsh))
    todo = [g for g in groups(gmsh) if any((not was["Mesh.MeshOnlyVisible"] or gmsh.model.getVisibility(2, f))
                                           and (not was["Mesh.MeshOnlyEmpty"] or f in bare) for f in g)]
    if not todo and not added(gmsh):
        mesh.generate(2)
        return
    apart = [(2, f) for f in {*(f for g in todo for f in g), *added(gmsh).values()}]
    hidden = [e for e in gmsh.model.getEntities() if not gmsh.model.getVisibility(*e)]
    failed: list[tuple[list[int], Exception]] = []
    try:
        gmsh.option.setNumber("Mesh.Renumber", 0)                       # (once, at the end)
        gmsh.option.setNumber("Mesh.MeshOnlyVisible", 1)
        if not was["Mesh.MeshOnlyVisible"]:
            gmsh.model.setVisibility(hidden, 1)
        gmsh.model.setVisibility(apart, 0)
        mesh.generate(2)
        if todo:
            print(AT_ONCE_SAID.format(1), flush=True)
            gmsh.option.setNumber("Mesh.MaxNumThreads2D", 1)
            failed = _made(gmsh, todo)
            _on_the_cad(gmsh, (f for g in groups(gmsh) for f in g))
    finally:
        gmsh.model.setVisibility(gmsh.model.getEntities(), 1)
        gmsh.model.setVisibility(hidden, 0)
        for name, value in was.items():
            gmsh.option.setNumber(name, value)
        if todo:
            print(AT_ONCE_SAID.format(int(was["Mesh.MaxNumThreads2D"] or gmsh.option.getNumber("General.NumThreads"))), flush=True)
    if failed:
        exc = RuntimeError("; ".join(f"{', '.join(f'F{f}' for f in g)} could not be meshed as one: {why}" for g, why in failed))
        exc.faces = sorted({f for g, _why in failed for f in g})  # type: ignore[attr-defined]
        raise exc from failed[0][1]
    if was["Mesh.Renumber"]:
        mesh.renumberNodes()
        mesh.renumberElements()


def _on_the_cad(gmsh, faces: Iterable[int]) -> None:
    """The points of the one mesh put exactly on the face each is on, with their parameters there. gmsh lays it on facets of the faces and
    leaves the parameters it had on those: points stood 0.2 mm off a round wall of 20 mm, and curving asked the CAD at the wrong places."""
    model = gmsh.model
    for f in faces:
        tags, xyz, _uv = model.mesh.getNodes(2, f)
        if not len(tags) or model.getType(2, f).startswith("Discrete"):     # (read from triangles: its facets are the face)
            continue
        uv = model.getParametrization(2, f, xyz)
        for tag, at, par in zip(tags.tolist(), model.getValue(2, f, uv).reshape(-1, 3).tolist(), uv.reshape(-1, 2).tolist(), strict=True):
            model.mesh.setNode(tag, at, par)


def _made(gmsh, todo: list[list[int]]) -> list[tuple[list[int], Exception]]:
    """Each group on its own, while every other face stands: the ones gmsh could not make, and why. gmsh cuts the edges round a face it
    cannot mesh finer and empties every face on them: those are made with it, a group whole, each once."""
    mesh, failed = gmsh.model.mesh, []
    seen = [(2, t) for _d, t in gmsh.model.getEntities(2) if gmsh.model.getVisibility(2, t)]
    whole = {f: g for g in groups(gmsh) for f in g}
    left = list(todo)
    again: set[int] = set()

    def shown(faces: Iterable[int], only_empty: int) -> None:
        gmsh.model.setVisibility(gmsh.model.getEntities(2), 0)
        gmsh.model.setVisibility([(2, f) for f in faces], 1)
        gmsh.option.setNumber("Mesh.MeshOnlyEmpty", only_empty)
        mesh.generate(2)
    while left:
        g, bare, had = left.pop(0), set(empty(gmsh)), {t for _d, t in gmsh.model.getEntities(2)}
        print(AS_ONE_SAID.format(" ".join(f"F{f}" for f in g)), flush=True)
        own = added(gmsh)
        gmsh.model.setAttribute(COVERED, [" ".join(map(str, sorted(_covered(gmsh) - set(g))))])
        try:
            shown([*g, *(own[f] for f in g if f in own)], 0)            # (its surface holds the group's triangles when it is meshed: none is empty)
        except Exception as exc:  # noqa: BLE001 - told by generate, with every other group's
            failed.append((g, exc))
        if new := [t for _d, t in gmsh.model.getEntities(2) if t not in had]:
            gmsh.model.setAttribute(ADDED, [f"{a}={b}" for a, b in ({**own, g[0]: new[0]}).items()])
        if failed and failed[-1][0] is g:
            if its := [(2, t) for t in added(gmsh).values()]:       # (none yet: gmsh clears the whole part for an empty list, edges too)
                mesh.clear(its)
        elif len(none := set(empty(gmsh)) & set(g)) < len(g):
            gmsh.model.setAttribute(COVERED, [" ".join(map(str, sorted(_covered(gmsh) | none)))])
        while gone := set(empty(gmsh)) - bare - set(g) - again:
            again |= gone
            ones = {tuple(whole[f]) for f in gone if f in whole}
            left += [list(o) for o in ones if list(o) not in left]
            again |= {f for o in ones for f in o}
            if rest := gone - set(whole):
                shown(rest, 1)
    gmsh.model.setVisibility(gmsh.model.getEntities(2), 0)
    gmsh.model.setVisibility(seen, 1)
    return failed
