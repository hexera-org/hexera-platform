"""ANY FIX OF OPUS'S CAN FOLLOW ANY OTHER, WHATEVER WAY EACH NAMES ITS PLACE (23 Dec: a size given at points, then the surface made
anew, stopped with the one word 'faces': our own code read a name that fix never had).

Every way comes from the step's own code (spot.ways, spot.own), so a new one, or a new way to name a place, is walked here unasked. The
part is two small blocks side by side at a coarse size: what is asked is only that nothing of ours breaks, and that a size stays."""
from __future__ import annotations

import functools
import itertools
import json

import numpy as np
import pytest

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import asked_places
from meshpipeline.engineer import fix_args as FA
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes import gmsh_fea

#: (a fill that crashed would take the test with it, and gmsh's serial one is the steadier: the filler is not what is walked)
SIZE = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 1}, {"id": "C2", "op": "size", "where": ["all"], "size_mm": 10.0},
        {"id": "C0", "op": "volume_mesher", "algorithm": "delaunay"}]
AT, REACH = [5.0, 5.0, 10.0], 3.0
#: a stop that knows its place and how far round it goes
STOP = {"kind": "crossing", "faces": ["F6"], "parts": ["P1"], "at_mm": [AT], "all_mm": [AT], "surface_kept": True, "parts_in_all": 2, "count": 1,
        "places": [{"at_mm": AT, "faces": ["F6"], "radius_mm": REACH}]}
#: ... and as the other steps of it leave one
STOPS = (STOP, {**STOP, "kind": "surface"}, {**STOP, "kind": "volume", "surface_made": "remeshed"})
BOX = {"box": [2.0, 2.0, 7.0, 8.0, 8.0, 13.0]}
#: every way fix_spot has to say where
PLACES = {"points": {"at_mm": [AT], "reach_mm": REACH}, "points with the stop's reach": {"at_mm": [AT]}, "the stop's places": {"reach_mm": REACH},
          "a box": {"where": [BOX]}, "a ball": {"where": [{"point": AT, "radius_mm": REACH}]},
          "points and a box": {"at_mm": [AT], "reach_mm": REACH, "where": [BOX]}}
NAMED = {"faces": {"faces": ["F6"]}, **PLACES, **{f"{k} on a face": {**v, "faces": ["F6"]} for k, v in PLACES.items()}}
GIVEN = {"size_mm": 2.0, "faces": ["F6"], "parts": ["P2"], "code": "pass", **PLACES["points"], "where": [BOX]}


def _answers(code, stops) -> dict[str, dict]:
    """{what Opus answers, in words: the step's command for it}: every way, every `by`, and every way to name its place."""
    out: dict[str, dict] = {}
    seen = []
    for raw in stops:
        for how, way in code.ways(raw).items():
            if way.cannot or how == "repair":
                continue
            uses = set(way.uses())
            places = {"": {}, **{k: v for k, v in NAMED.items() if set(v) <= uses}}
            sizes = ({}, {"size_mm": GIVEN["size_mm"]}) if "size_mm" in uses and "size_mm" not in way.needs else ({},)
            for by, (name, place), size in itertools.product(way.by or ("",), places.items(), sizes):
                a = {"how": how, "why": "the test", **({"by": by} if by else {}), **place, **size}
                a.update({(k := need.split("|")[0]): GIVEN[k] for need in way.needs
                          if not any(FX.given(a.get(k)) for k in need.split("|")) and need.split("|")[0] in GIVEN})
                assert not FX.wrong(a, code.ways(raw)), FX.wrong(a, code.ways(raw))
                try:
                    c = code.own(a, raw)
                except ValueError:          # (refused in words before anything is built)
                    continue
                same = {k: "one of them" if k in ("mesher", "volume_mesher") else v for k, v in c.items()}
                if c["op"] == SPOT.OP and same not in seen:
                    seen.append(same)
                    out[" ".join(x for x in (how, by, "at a size" if size else "", name and f"by {name}") if x)] = c
    return out


ANSWERS = _answers(SPOT, STOPS)


@pytest.fixture(scope="module")
def blocks(tmp_path_factory):
    """Two blocks side by side, as the route reads them, and the run's first build, whose surface is kept."""
    import gmsh
    d = tmp_path_factory.mktemp("blocks")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
        gmsh.model.occ.addBox(10, 0, 0, 10, 10, 10)
        gmsh.model.occ.synchronize()
        gmsh.write(str(d / "blocks.step"))
    finally:
        gmsh.finalize()
    route = gmsh_fea.GmshFea(str(d / "blocks.step"), threads=1)
    route.scene(d)
    return d, route


#: what an error of ours is, whatever words it brings
BARE = (LookupError, TypeError, AttributeError, NameError, ArithmeticError, AssertionError)


@pytest.fixture
def here(monkeypatch):
    """The builds in this process, a script as the mesher itself, and every error a build ended in, with those it came from."""
    from meshpipeline.engineer import surface_cross
    ended: list[BaseException] = []

    def child(_module, args, **_kw):
        return gmsh_fea.main(["", *args]), 0.1, ""

    def failed(was, gmsh, exc):
        ended.append(exc)
        return was(gmsh, exc)

    def scripted(gmsh, faces, *_a, **_k):
        surface_cross.again(gmsh, [(2, f) for f in faces])
        return "scripted"
    say = SPOT.say

    def told(folder, stop, *a, **k):
        ended.append(stop)
        return say(folder, stop, *a, **k)
    monkeypatch.setattr(gmsh_fea, "run_child", child)
    monkeypatch.setattr("meshpipeline.engines.mesher_cores.cores", lambda *_a, **_k: 1)
    monkeypatch.setattr(SPOT, "failed", functools.partial(failed, SPOT.failed))
    monkeypatch.setattr(SPOT, "say", told)
    monkeypatch.setattr(SPOT, "scripted", scripted)
    return ended


def _bare(ended: list[BaseException]) -> str:
    """The errors of ours among what ended a build and what those came from."""
    out = []
    for e in ended:
        while e is not None:
            if isinstance(e, BARE):
                out.append(f"{type(e).__name__}: {e}")
            e = e.__cause__ or e.__context__
    ended.clear()
    return "; ".join(dict.fromkeys(out))


def _stopped(run, bid):
    """The build as one that stopped there with its surface kept (these blocks fill)."""
    d = run / "builds" / bid
    if not (d / SPOT.FILE).exists():
        (d / SPOT.FILE).write_text(json.dumps(STOP))


@pytest.mark.parametrize("first", ANSWERS)
def test_every_fix_after_every_other_one_is_carried_out_or_stops_with_words(blocks, tmp_path, here, first):
    cad, route = blocks
    (tmp_path / "scene").symlink_to(cad / "scene")
    one, bad = {"id": "C3", "base": "b0", **ANSWERS[first]}, {}
    if one["how"] in ("resurface", "fill_with", "fill_apart"):      # (what the first one leaves is more than a mesh of its faces)
        route.build(tmp_path, "b0", SIZE)
        _stopped(tmp_path, "b0")
        route.build(tmp_path, "b1", [*SIZE, one])
        _stopped(tmp_path, "b1")
    for i, (name, second) in enumerate(ANSWERS.items()):
        # (on the surface the first one left, and on one made afresh with both)
        for base in ("b1", "gone") if (tmp_path / "builds" / "b1").exists() else ("gone",):
            route.build(tmp_path, f"c{i}{base}", [*SIZE, one, {"id": "C4", "base": base, **second}])
            if said := _bare(here):
                bad[f"{first}, then {name} ({base})"] = said
    assert not bad, "our own code broke on fixes it had itself taken:\n" + "\n".join(f"  {k}: {v}" for k, v in bad.items())


@pytest.mark.parametrize("surface", ["remeshed", "as_drawn"])
@pytest.mark.parametrize("named", NAMED)
def test_a_size_given_at_a_spot_is_in_the_surface_made_anew(blocks, tmp_path, here, named, surface):
    from meshpipeline.cad.alpha_wrap import remesh as MMG
    if not MMG.mmgs_binary():
        pytest.skip("the surface remesher is not on this machine")
    cad, route = blocks
    (tmp_path / "scene").symlink_to(cad / "scene")
    size = {"id": "C3", "base": "b0", **SPOT.own({"how": "size", "why": "the test", "size_mm": 1.0, **NAMED[named]}, STOP)}
    r = route.build(tmp_path, "b1", [*SIZE, size, {"id": "C4", "op": SPOT.OP, "how": "resurface", "surface": surface, "base": "b0"}])
    assert r.ok, r.error
    said = next(a["note"] for a in r.applied if a["id"] == "C3" and a["op"] == SPOT.OP)
    if surface == "as_drawn":               # (the CAD kernel's own triangles have no size but theirs: said, never as done)
        assert "its size is not in this surface" in said
        return
    near, far = _edges(tmp_path / "builds" / "b1" / "mesh.msh", AT, 2.0)
    assert near < 1.5 and far > 2 * near and "its size is in" in said, (near, far, said)


@pytest.mark.parametrize("named", NAMED)
def test_the_place_of_a_fix_is_read_whatever_way_it_was_named(named):
    c = SPOT.own({"how": "size", "why": "the test", "size_mm": 1.0, **NAMED[named]}, STOP)
    refs = FA.refs(c)
    assert refs and refs == asked_places.places_changed(c)[0]
    assert refs == ["F6"] if named == "faces" else all("box" in r or r.get("radius_mm") == REACH for r in refs)
    if "points" in named or "places" in named:
        assert {"point": AT, "radius_mm": REACH} in refs
    # (read twice is read the same: what one step hands on the next can take)
    assert FA.refs({"where": refs}) == refs


def test_a_fix_on_a_named_wall_keeps_its_words():
    assert FA.refs({"where": ["all"], "size_mm": 1.0}) == ["all"] and FA.refs({"faces": ["F2"], "reach_mm": 3.0}) == ["F2"]


def _edges(mesh, at, r):
    """The mean edge of the surface triangles within `r` of `at`, and of those more than 8 mm away."""
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.open(str(mesh))
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        row = np.zeros(int(tags.max()) + 1, dtype=int)
        row[tags.astype(int)] = np.arange(len(tags))
        p = xyz.reshape(-1, 3)[row[gmsh.model.mesh.getElementsByType(2)[1].astype(int)]].reshape(-1, 3, 3)
    finally:
        gmsh.finalize()
    long, off = np.linalg.norm(p - np.roll(p, 1, axis=1), axis=2).mean(axis=1), np.linalg.norm(p.mean(axis=1) - at, axis=1)
    return float(long[off < r].mean()), float(long[off > 8.0].mean())
