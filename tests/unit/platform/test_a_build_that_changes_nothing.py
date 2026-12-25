# Responsibility: Verify that a build of Opus's that ends without a new mesh - a fix that found nothing better, one a tool refused,
#   one that was stopped - comes home from the mesh machine as that answer: it is never built a second time on the worker.
# Boundaries: the real sending, the real entry point of the mesh image, the real build child and the real way home, over a bucket in
#   memory. What each tool finds is test_fast_rework's and test_fea_region_tools'.
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from tests.unit.platform.test_a_case_with_its_mesh_reaches_the_machine import Bucket

from meshpipeline.adapters.mesh_execution import cloud_run_client as C
from meshpipeline.adapters.mesh_execution import gcs_exchange
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts import mesh_progress
from meshpipeline.engineer.routes import base
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.engines import build_machine as BM
from meshpipeline.runtime import mesh_runner


class Machine:
    """The executor of builds with a machine that is always up: the image's own entry point on what was sent."""

    def __init__(self, monkeypatch):
        self.bucket, self.lines, self.came = Bucket(), [], []
        monkeypatch.setattr(gcs_exchange, "storage_client", lambda: SimpleNamespace(bucket=lambda _name: self.bucket))
        monkeypatch.setattr(C, "require_cloudrun_config", lambda: None)
        monkeypatch.setattr(C, "worker_room", lambda *a, **k: None)
        monkeypatch.setattr(C, "_stop", lambda *a, **k: None)
        monkeypatch.setattr(C.provcfg, "GCP_MESH_BUCKET", "b", raising=False)
        monkeypatch.setattr(C, "_start_or_fall_back", self.start)
        monkeypatch.setattr(mesh_runner, "_beacon", lambda *a, **k: None)
        monkeypatch.setattr(ME, "_executor", self)
        monkeypatch.setattr(mesh_progress, "report", self.lines.append)
        monkeypatch.setattr(base, "_here", lambda *a, **k: pytest.fail(f"built again on the worker: {self.came[-1]}"))

    def machine_up_now(self):
        return "c2d-standard-32"

    def start(self, _on_vm, bucket, in_key, out_key, *, engine, timeout, **_kw):
        mesh_runner.run(f"gs://{bucket}/{in_key}", f"gs://{bucket}/{out_key}", engine, timeout)
        return SimpleNamespace(operation_name="op"), None, timeout

    def run(self, ws, *, engine, timeout):
        got = C.run_mesh_remote(ws, engine=engine, timeout=timeout, operation_key=f"{len(self.came):064x}")
        self.came.append(got.get("log_tail") or got)
        return got


@pytest.fixture
def machine(monkeypatch):
    return Machine(monkeypatch)


PLAIN = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 2},
         {"id": "C2", "op": "size", "where": ["all"], "size_mm": 8.0}]
#: ways a fix leaves the mesh as it was: (the fix, what its row says)
ENDS = {
    "nothing to change": ({"tool": "n_through_wall", "where": {"point": [20, 10, 5], "radius_mm": 8}, "args": {"n": 1}},
                          "nothing changed"),
    "nothing to make better": ({"tool": "improve_quality", "where": {"point": [900, 900, 900], "radius_mm": 1}}, "the region is empty"),
    "the tool could not": ({"tool": "improve_quality", "where": {"faces": ["F99"]}}, "as it was in b1"),
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """A mesh made on the worker: (the part's route, the run's folder)."""
    from tests.unit.engineer import synthetic_parts as SP
    tmp = tmp_path_factory.mktemp("part")
    route = GmshFea(SP.two_blocks(tmp))
    route.scene(tmp / "run")
    got = route.build(tmp / "run", "b1", PLAIN)
    assert got.ok, got.error
    return route, tmp / "run"


@pytest.mark.parametrize("how", list(ENDS))
def test_a_fix_that_leaves_the_mesh_as_it_was_is_built_once(how, built, machine):
    """24 Dec: a shape fix that found nothing better was the mesh before it under a second name; the archive carried that name as
    a link, the worker's extractor refused the archive, and the same fix ran again on the worker."""
    (route, run), (fix, said) = built, ENDS[how]
    out = run / "builds" / f"r{list(ENDS).index(how)}"
    got = route.build(run, out.name, [*PLAIN, {"id": "R1", "op": "rework", "base": "b1", **fix}])
    assert got.ok, got.error
    row = next(r for r in got.applied if r["id"] == "R1")
    assert not row["done"] and said in row["note"]
    assert json.loads((out / "result.json").read_text())["same_as"] == "b1"
    assert len(machine.came) == 1 and not [x for x in machine.lines if x.get("key") == "shell_local"]
    assert (out / "mesh.msh").read_bytes() == (run / "builds" / "b1" / "mesh.msh").read_bytes()


def test_a_child_that_was_ended_with_a_way_to_another_folder_left_behind_comes_home_too(tmp_path, machine, monkeypatch):
    """A thin part's fix has the way to its base's folder in its own while it runs; one that is ended there leaves it."""
    (tmp_path / "ended_child.py").write_text(
        "import json, os, pathlib, sys\nout = pathlib.Path(json.load(open(sys.argv[2]))['out'])\n"
        "(out / 'to_the_base').symlink_to(out.parent)\nos.mkfifo(out / 'a_pipe')\n(out / 'left.txt').write_text('as far as it got')\n"
        "print('ended', flush=True)\nos._exit(7)\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setitem(BM.PROGRAMS, "ended_child", ("build",))
    out = tmp_path / "run" / "builds" / "b1"
    (tmp_path / "run" / "scene").mkdir(parents=True)
    base.write_json(out / "job.json", {"out": str(out)})
    code, _s, tail = base.run_child("ended_child", ["build", str(out / "job.json")], log=out / "build.log", poll_s=0.1)
    assert code == 7 and "ended" in tail and (out / "left.txt").read_text() == "as far as it got"
    assert not {"to_the_base", "a_pipe"} & {p.name for p in out.iterdir()} and len(machine.came) == 1
