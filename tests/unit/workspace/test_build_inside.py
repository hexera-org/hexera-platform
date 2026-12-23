# Responsibility: Verify that a solid whose build kept no inside for Section has it made from its stored mesh the first
#   time it is asked for (application/build_inside): the same elements, colours and patches as the file made with the
#   build, from a mesh file of either form and a view with all or some of its triangles; asked of a worker once and kept;
#   a mesh with no tetrahedra, no mesh, a queue that is down and a mesh that cannot be read each said in plain words; and
#   a study's or family's build, which never kept one, the same way (22 Dec).
# Boundaries: meshes made here, never a stored project's; what the page says and does is tests/ui/test_section_inside.py's.
from __future__ import annotations

import gzip
import json
import time
import types

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.unit.workspace.test_family_builds_load import SID, STUDY, _family, store  # noqa: F401 - the store fixture

from meshpipeline.application import build_inside as BI
from meshpipeline.application import build_mesh as BM
from meshpipeline.engines.fea_section import FACES, SECTION_FILE
from meshpipeline.render import mesh_wire as MW

JOB = "11111111-1111-4111-8111-111111111111"
gmsh = pytest.importorskip("gmsh")


def _mesh(path, *, order=2, binary=False, bricks=False, version=4.1):
    """A block with a hole (or bricks) in metres, its faces in one group a face as a delivered FEA mesh has them."""
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        if bricks:
            b = gmsh.model.occ.addRectangle(0, 0, 0, 0.02, 0.02)
            gmsh.model.occ.extrude([(2, b)], 0, 0, 0.01, [3], recombine=True)
            gmsh.option.setNumber("Mesh.RecombineAll", 1)
        else:
            gmsh.model.occ.cut([(3, gmsh.model.occ.addBox(0, 0, 0, 0.02, 0.02, 0.01))],
                               [(3, gmsh.model.occ.addCylinder(0.01, 0.01, -0.01, 0, 0, 0.03, 0.004))])
        gmsh.model.occ.synchronize()
        for _d, f in gmsh.model.getEntities(2):
            gmsh.model.addPhysicalGroup(2, [f], name=f"Face_{f}")
        gmsh.model.addPhysicalGroup(3, [v for _d, v in gmsh.model.getEntities(3)], name="solid")
        gmsh.option.setNumber("Mesh.MeshSizeMax", 0.003)
        gmsh.model.mesh.generate(3)
        gmsh.model.mesh.setOrder(order)
        gmsh.option.setNumber("Mesh.Binary", int(binary))
        gmsh.option.setNumber("Mesh.MshFileVersion", version)
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return path


def _delivered(ws) -> tuple[dict, bytes | None]:
    """The view of a delivered FEA workspace and the section file made with it, by the engine's own hook."""
    from meshpipeline.engines.registry import get_spec
    (ws / "fea_plan.json").write_text("{}")
    surface = get_spec("gmsh").viewer_surface(ws, roles={}, units="m")
    f = ws / SECTION_FILE
    return surface, f.read_bytes() if f.exists() else None


def _what(blob: bytes) -> tuple[dict, dict]:
    """(each element by its corners' places -> its figures; each outer face by its corners' places -> its patch)."""
    b, a = MW.read(gzip.decompress(blob))
    p = np.frombuffer(a[("points",)], "<f4").reshape(-1, 3)
    t = np.frombuffer(a[("tets",)], "<u4").reshape(-1, 4)
    v = np.stack([np.frombuffer(a[("values", k)], "<f4") for k in sorted(b["metrics"])], axis=1)
    skin = np.frombuffer(a[("skin",)], "<i4")

    def at(rows):
        return [tuple(sorted(map(tuple, x))) for x in p[rows].tolist()]
    f = t[:, FACES].reshape(-1, 3)
    _u, inv, n = np.unique(np.sort(f, axis=1), axis=0, return_inverse=True, return_counts=True)
    alone = f[n[inv.reshape(-1)] == 1]
    assert len(alone) == len(skin)
    return (dict(zip(at(t), v.tolist(), strict=True)),
            dict(zip(at(alone), [b["patches"][i] if i >= 0 else None for i in skin], strict=True)))


def _keep(store, ws, surface, *, at=f"jobs/{JOB}", mesh="mesh.msh"):  # noqa: F811
    store.objects[f"{at}/{mesh}"] = (ws / "mesh.msh").read_bytes()
    store.put_json(f"{at}/viewer_data.json", {"engine": "gmsh", "surface": surface, "quality": {}})


# =================================================================================================== the same inside
@pytest.mark.parametrize("form", ["text", "binary", "first order", "gmsh's own reading", "some of its triangles"])
def test_it_is_the_inside_made_with_the_build(tmp_path, store, monkeypatch, form):  # noqa: F811
    _mesh(tmp_path / "mesh.msh", order=1 if form == "first order" else 2, binary=form == "binary",
          version=2.2 if form == "gmsh's own reading" else 4.1)
    if form == "some of its triangles":
        from meshpipeline.engines.gmsh import viewer_surface as VS
        monkeypatch.setattr(VS, "VIEW_MAX_TRIANGLES", 150)
    surface, with_build = _delivered(tmp_path)
    if form == "some of its triangles":
        assert surface["downsampled"]
    assert surface.pop("section")["volume"] and len(surface["patches"]) == 7
    _keep(store, tmp_path, surface)
    assert BI.make_inside(job_id=JOB) == {"status": "made"}
    (tets, faces), (tets0, faces0) = _what(store.objects[f"jobs/{JOB}/{BI.MADE_FILE}"]), _what(with_build)
    assert set(faces.values()) == {p["name"] for p in surface["patches"]} and faces == faces0
    assert tets.keys() == tets0.keys() and len(tets) > 300
    np.testing.assert_allclose([tets[k] for k in tets], [tets0[k] for k in tets], rtol=1e-5, atol=1e-5)
    assert BI.make_inside(job_id=JOB) == {"status": "kept already"}


def test_a_view_that_cannot_be_read_costs_only_the_patches(tmp_path, store):  # noqa: F811
    _mesh(tmp_path / "mesh.msh")
    store.objects[f"jobs/{JOB}/mesh.msh"] = (tmp_path / "mesh.msh").read_bytes()
    store.objects[f"jobs/{JOB}/viewer_data.json"] = b"{ half"
    assert BI.make_inside(job_id=JOB)["status"] == "made"
    assert set(_what(store.objects[f"jobs/{JOB}/{BI.MADE_FILE}"])[1].values()) == {None}


# ========================================================================================================= the asking
def _open_pieces(self, *, object_key, start=0, size=None):
    """The store's own read, of the objects in memory."""
    from meshpipeline.contracts.object_storage import ObjectNotFound, OutsideObject
    if object_key not in self.objects:
        raise ObjectNotFound(object_key)
    got = self.objects[object_key][start:None if size is None else start + size]
    if size is not None and len(got) != size:
        raise OutsideObject(object_key)
    return iter([got])


@pytest.fixture
def asked(monkeypatch, store, fake_ledger):  # noqa: F811
    """The two routes over the store in memory; `then` is what the worker does with what it is asked."""
    import contextlib

    import meshpipeline.api.v1.simulation as sim
    import meshpipeline.persistence.repositories.artifact_repository as arepo
    import meshpipeline.persistence.session as session
    from meshpipeline.api.v1.workspace import deps
    from meshpipeline.api.v1.workspace import surface as S
    monkeypatch.setattr(type(store), "open_pieces", _open_pieces, raising=False)

    @contextlib.asynccontextmanager
    async def db():
        yield None

    async def get_job(db, job_id, owner_id, *, organization_id=""):
        return types.SimpleNamespace(id=job_id) if owner_id == "u" else None

    class NoRow:
        async def get_by_logical_key(self, db, job_id, key):
            return None

    async def part_session():
        return deps.Part(session_id=SID, session=None, owner_id="u", organization_id="o")
    monkeypatch.setattr(session, "get_db", db)
    monkeypatch.setattr(sim, "get_db", db)
    monkeypatch.setattr(sim.svc, "get_job", get_job)
    monkeypatch.setattr(sim, "_is_cancelled", lambda job: False)
    monkeypatch.setattr(arepo, "ArtifactRepository", NoRow)
    app = FastAPI()
    app.include_router(sim.router, prefix="/api/v1/simulation")
    app.include_router(S.router, prefix="/api/v1")
    app.dependency_overrides[sim.owner_dep] = lambda: "u"
    app.dependency_overrides[sim.org_dep] = lambda: "o"
    app.dependency_overrides[deps.part_session] = part_session
    box = types.SimpleNamespace(c=TestClient(app), store=store, led=fake_ledger, calls=[], then=None)

    def ask(**kw):
        box.calls.append(kw)
        if box.then is not None:
            box.then(kw)
    old = BI.use_maker(ask)
    yield box
    BI.use_maker(old)


URL = f"/api/v1/simulation/{JOB}/section.bin"


def _said(r) -> str:
    return r.json()["detail"]


def test_a_job_is_asked_for_once_then_has_it(tmp_path, asked):
    _mesh(tmp_path / "mesh.msh")
    surface, _with = _delivered(tmp_path)
    _keep(asked.store, tmp_path, surface)
    for _ in range(3):
        r = asked.c.get(URL)
        assert (r.status_code, _said(r)) == (202, "The view of the inside is being made from the stored mesh.")
    assert asked.calls == [{"job_id": JOB, "study_id": "", "build": 0}]
    BI.make_inside(**asked.calls[0])
    r = asked.c.get(URL)
    assert r.status_code == 200 and r.content[:4] == MW.MAGIC and r.headers["content-encoding"] == "gzip"
    assert len(asked.calls) == 1


def test_a_worker_that_went_away_is_asked_again(asked):
    asked.store.objects[f"jobs/{JOB}/mesh.msh"] = b"x"
    assert asked.c.get(URL).status_code == 202
    asked.store.put_json(f"jobs/{JOB}/{BI.ASKED}", {"at": time.time() - BI.ASK_AGAIN_S - 1})
    assert asked.c.get(URL).status_code == 202 and len(asked.calls) == 2


def test_a_mesh_that_cannot_be_read_is_said_and_can_be_tried_again(asked, monkeypatch):
    asked.store.objects[f"jobs/{JOB}/mesh.msh"] = b"$MeshFormat\n4.1 0 8\n$EndMeshFormat\n$Nodes\n1 5 1 5\n3 1 0 5\n1\n2\n"
    asked.then = lambda kw: BI.make_inside(**kw)
    assert asked.c.get(URL).status_code == 202
    r = asked.c.get(URL)
    assert (r.status_code, _said(r)) == (503, "Its stored mesh could not be read.")
    monkeypatch.setattr(BI, "FAILED_AGAIN_S", 0)
    assert asked.c.get(URL).status_code == 202 and len(asked.calls) == 2


def test_a_mesh_too_large_for_the_memory_there_is_is_said(tmp_path, asked, monkeypatch):
    from meshpipeline.cad import fork_map
    _mesh(tmp_path / "mesh.msh")
    asked.store.objects[f"jobs/{JOB}/mesh.msh"] = (tmp_path / "mesh.msh").read_bytes()
    monkeypatch.setattr(fork_map, "limits", lambda: {"free_mb": 0.01})
    asked.then = lambda kw: BI.make_inside(**kw)
    asked.c.get(URL)
    r = asked.c.get(URL)
    assert (r.status_code, _said(r)) == (503, "The server has no memory free for a mesh of this size right now.")


def test_no_mesh_and_a_mesh_of_other_elements_are_told_once(tmp_path, asked):
    r = asked.c.get(URL)
    assert (r.status_code, _said(r)) == (404, "This build kept no mesh to look inside of.") and not asked.calls
    _mesh(tmp_path / "mesh.msh", order=1, bricks=True)
    surface, none = _delivered(tmp_path)
    assert none is None and surface["section"] == {"volume": False}               # (a new build says so by itself)
    _keep(asked.store, tmp_path, surface)
    asked.then = lambda kw: BI.make_inside(**kw)
    asked.c.get(URL)
    for _ in range(2):
        r = asked.c.get(URL)
        assert (r.status_code, _said(r)) == (404, "Only a mesh of tetrahedra can be shown from the inside so far.")
    assert len(asked.calls) == 1


def test_a_queue_that_is_down_is_said(asked):
    asked.store.objects[f"jobs/{JOB}/mesh.msh"] = b"x"

    def down(kw):
        raise ConnectionError("no broker")
    asked.then = down
    r = asked.c.get(URL)
    assert (r.status_code, _said(r)) == (503, "The server could not be asked to make it.")


def test_another_owners_job_is_neither_shown_nor_made(asked):
    import meshpipeline.api.v1.simulation as sim
    asked.store.objects[f"jobs/{JOB}/mesh.msh"] = b"x"
    asked.c.app.dependency_overrides[sim.owner_dep] = lambda: "someone else"
    assert asked.c.get(URL).status_code == 404 and not asked.calls


# ==================================================================================== a study's and a family's builds
def test_a_study_build_has_it_with_its_view_or_made_from_its_mesh(tmp_path, asked):
    from meshpipeline.application import study_workers as SW
    _family(asked.led)
    _mesh(tmp_path / "mesh.msh")
    surface, with_build = _delivered(tmp_path)
    url = f"/api/v1/parts/{SID}/builds/2/section.bin"
    # one made before: its view says it has an inside, its mesh is among its downloads
    at = f"studies/{STUDY}/b2"
    _keep(asked.store, tmp_path, surface, at=at, mesh="outputs/mesh.msh")
    asked.store.put_json(f"{at}/{SW.OUTPUTS_FILE}", {"engine": "gmsh", "outputs": [
        {"artifact_type": "mesh", "logical_key": "mesh", "storage_key": f"{at}/outputs/mesh.msh", "size_bytes": 1}]})
    assert asked.c.get(url).status_code == 202 and asked.calls == [{"job_id": "", "study_id": STUDY, "build": 2}]
    assert BI.make_inside(**asked.calls[0]) == {"status": "made"}
    assert _what(asked.store.objects[f"{at}/{BI.MADE_FILE}"])[1] == _what(with_build)[1]
    assert asked.c.get(url).status_code == 200
    # one made now: kept as its view is
    SW.put_inside(tmp_path, STUDY, 3)
    assert asked.store.objects[f"studies/{STUDY}/b3/{SECTION_FILE}"] == with_build
    r = asked.c.get(f"/api/v1/parts/{SID}/builds/3/section.bin")
    assert r.status_code == 200 and r.content == gzip.decompress(with_build) and len(asked.calls) == 1


def test_a_worker_takes_it_from_the_geometry_queue(monkeypatch):
    from meshpipeline.adapters.pipeline_execution import celery as C
    from meshpipeline.adapters.pipeline_execution.celery_app import celery_app
    from meshpipeline.runtime import composition
    sent = []
    monkeypatch.setattr(C.build_inside, "apply_async", lambda **kw: sent.append(kw), raising=False)
    composition._enqueue_build_inside(job_id=JOB, study_id="", build=0)
    assert sent == [{"kwargs": {"job_id": JOB, "study_id": "", "build": 0}}]
    assert celery_app.conf.task_routes["worker.tasks.build_inside"] == {"queue": "geometry_checks"}
    monkeypatch.setattr(BI, "make_inside", lambda **kw: kw)
    assert C.build_inside(**sent[0]["kwargs"]) == {"job_id": JOB, "study_id": "", "build": 0}


def test_a_mark_is_beside_the_build(store):  # noqa: F811
    m = BM.BuildMesh(number=2, study_id=STUDY)
    BI._put_mark(m, {"no_tets": True})
    assert json.loads(store.objects[f"studies/{STUDY}/b2/{BI.ASKED}"])["no_tets"] and BM.mark_of(m, BI.ASKED)["no_tets"]
    assert BM.mark_of(m) == {}


# ===================================================================================================== whose it is
@pytest.mark.parametrize("asks, status", [("the owner", 200), ("somebody else", 404)])
def test_only_the_owner_of_the_part_gets_its_inside(monkeypatch, asks, status):
    """Every door to a build's inside asks whose part it is before anything of the build is read."""
    from contextlib import asynccontextmanager

    from meshpipeline.api.v1 import inside_reply as IR
    from meshpipeline.api.v1.workspace import deps, surface
    from meshpipeline.persistence.repositories.session_repository import SessionRepository
    read = []

    @asynccontextmanager
    async def _db():
        yield None

    async def _get(self, db, sid, owner_id, *, organization_id):
        return types.SimpleNamespace(id=sid) if (owner_id, organization_id) == ("the owner", "their firm") else None

    async def _mesh(sid, n):
        read.append((sid, n))
        return types.SimpleNamespace(job_id=JOB)

    async def _reply(m, at, size):
        return {"job": m.job_id}
    monkeypatch.setattr(deps, "get_db", _db)
    monkeypatch.setattr(SessionRepository, "get_for_owner", _get)
    monkeypatch.setattr(surface, "_mesh_of", _mesh)
    monkeypatch.setattr(IR, "inside_reply", _reply)
    app = FastAPI()
    app.include_router(surface.router)
    app.dependency_overrides[deps.owner_dep] = lambda: asks
    app.dependency_overrides[deps.org_dep] = lambda: "their firm"
    r = TestClient(app).get(f"{surface.router.prefix}/parts/{SID}/builds/1/section.bin")
    assert r.status_code == status, r.text
    assert bool(read) is (status == 200)
