"""WHAT A STOP SAYS OF A SURFACE IS OF THE ONE THE FILLER WAS GIVEN, never of what it left behind (23 Dec: a closed surface was told as
open at 27 edges, far from the fault, and the next fix was made there)."""
from __future__ import annotations

import pytest

from meshpipeline.engineer import gmsh_prep
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes import gmsh_fea

SIZE = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 1}, {"id": "C2", "op": "size", "where": ["all"], "size_mm": 5.0}]
SAID = "a filler that gave up"


@pytest.fixture(scope="module", params=["step", "stl"])
def blocks(request, tmp_path_factory):
    """Two blocks beside each other, as CAD and as triangles."""
    import gmsh
    d = tmp_path_factory.mktemp("blocks")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
        if request.param == "step":
            gmsh.model.occ.addBox(10, 0, 0, 10, 10, 10)
        gmsh.model.occ.synchronize()
        if request.param == "stl":
            gmsh.model.mesh.generate(2)
        gmsh.write(str(d / f"blocks.{request.param}"))
    finally:
        gmsh.finalize()
    route = gmsh_fea.GmshFea(str(d / f"blocks.{request.param}"), threads=1)
    route.scene(d)
    return d, route


def _broken(gmsh) -> int:
    """The mesh of one face taken apart, as a filler leaves it; the face."""
    face = gmsh.model.getEntities(2)[0][1]
    kinds, els, _nodes = gmsh.model.mesh.getElements(2, face)
    gmsh.model.mesh.removeElements(2, face, els[0][:len(els[0]) // 2])
    return face


@pytest.mark.parametrize("leaves", ["an error", "a part empty"])
def test_a_filler_that_breaks_the_surface_does_not_make_it_open(blocks, tmp_path, monkeypatch, leaves):
    cad, route = blocks
    (tmp_path / "scene").symlink_to(cad / "scene")
    monkeypatch.setattr(gmsh_fea, "run_child", lambda _m, args, **_k: (gmsh_fea.main(["", *args]), 0.1, ""))

    def fill(gmsh) -> None:
        _broken(gmsh)
        assert SPOT.left_open(gmsh, [1]) is not None            # (what was told before)
        if leaves == "an error":
            exc = RuntimeError(SAID)
            exc.parts = [1]
            raise exc
    monkeypatch.setattr(gmsh_prep, "generate_volumes", fill)
    r = route.build(tmp_path, "b1", SIZE)
    stop = SPOT.read(tmp_path / "builds" / "b1")
    assert not r.ok and stop["kind"] == "volume" and "open" not in stop["why"], stop
    assert (SAID if leaves == "an error" else "left empty") in stop["why"]


def test_a_surface_that_was_open_when_the_filler_got_it_is_still_told(blocks, tmp_path, monkeypatch):
    cad, route = blocks
    (tmp_path / "scene").symlink_to(cad / "scene")
    monkeypatch.setattr(gmsh_fea, "run_child", lambda _m, args, **_k: (gmsh_fea.main(["", *args]), 0.1, ""))
    keep, face = SPOT.keep, []

    def kept(gmsh, folder, name=SPOT.SURFACE):
        if name == SPOT.SURFACE:
            face.append(_broken(gmsh))
        keep(gmsh, folder, name)

    def fill(_gmsh) -> None:
        exc = RuntimeError(SAID)
        exc.parts = [1]
        raise exc
    monkeypatch.setattr(SPOT, "keep", kept)
    monkeypatch.setattr(SPOT, "check", lambda _g: None)
    monkeypatch.setattr(gmsh_prep, "generate_volumes", fill)
    route.build(tmp_path, "b1", SIZE)
    stop = SPOT.read(tmp_path / "builds" / "b1")
    assert stop["kind"] == "open" and f"F{face[0]}" in stop["faces"] and SAID in stop["why"], stop


def test_a_filler_that_fails_on_a_surface_that_crosses_itself_tells_the_crossing_and_where(blocks, tmp_path, monkeypatch):
    """(Opus asked for that surface to be filled as it stands: what is wrong is still the crossing, at its own places.)"""
    cad, route = blocks
    (tmp_path / "scene").symlink_to(cad / "scene")
    monkeypatch.setattr(gmsh_fea, "run_child", lambda _m, args, **_k: (gmsh_fea.main(["", *args]), 0.1, ""))
    at = [3.0, 4.0, 5.0]

    def crossing(_gmsh) -> None:
        raise SPOT.Stopped("the surface mesh crosses itself at 1 pair(s) of faces: F1 and F2", [1, 2], [1], [], kind="crossing",
                           places=[{"at_mm": at, "faces": ["F1", "F2"]}])

    def fill(gmsh) -> None:
        _broken(gmsh)
        exc = RuntimeError(SAID)
        exc.parts = [1]
        raise exc
    monkeypatch.setattr(SPOT, "check", crossing)
    monkeypatch.setattr(gmsh_prep, "generate_volumes", fill)
    route.build(tmp_path, "b1", SIZE)
    route.build(tmp_path, "b2", [*SIZE, {"id": "C3", "base": "b1", "op": SPOT.OP, "how": "fill_with", "volume_mesher": "delaunay"}])
    stop = SPOT.read(tmp_path / "builds" / "b2")
    assert stop["kind"] == "crossing" and [p["at_mm"] for p in stop["places"]] == [at], stop
    assert SAID in stop["why"] and "crosses itself" in stop["why"] and "open" not in stop["why"]


def test_a_part_keeps_its_own_faces_when_the_filler_fails():
    """gmsh's Delaunay filler puts every face of the parts it fills together on the first part, and leaves them there when it fails."""
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ, model = gmsh.model.occ, gmsh.model
        occ.fragment([(3, occ.addBox(0, 0, 0, 10, 10, 10))], [(3, occ.addBox(10, 0, 0, 10, 10, 10))])
        occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 4.0)
        gmsh.option.setNumber("Mesh.Algorithm3D", 1)
        gmsh_prep.make_surface(gmsh)
        first, second = (t for _d, t in model.getEntities(3))
        was = {v: sorted(SPOT._skin(gmsh, v)) for v in (first, second)}
        # (a point of the top pulled out through the bottom: the surface closes, and crosses itself)
        top = next(f for f in was[first] if abs(occ.getCenterOfMass(2, f)[2] - 10) < 1e-6)
        tags, xyz, _ = model.mesh.getNodes(2, top)
        model.mesh.setNode(int(tags[0]), [xyz[0], xyz[1], -5.0], [])
        with pytest.raises(Exception) as said:                                                    # noqa: PT011 - whatever gmsh says of it
            gmsh_prep.generate_volumes(gmsh)
        left = {v: sorted({abs(t) for _d, t in model.getBoundary([(3, v)], combined=False)}) for v in was}
        assert left[first] != was[first], "gmsh puts them back now: SPOT._skin can be the plain list again"
        assert {v: sorted(SPOT._skin(gmsh, v)) for v in was} == was
        assert SPOT.left_open(gmsh, [first, second]) is None and SPOT.failed(gmsh, said.value).kind != "open"
    finally:
        gmsh.finalize()
