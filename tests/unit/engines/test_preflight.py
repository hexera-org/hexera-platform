# Responsibility: Verify a doomed run is stopped before the mesher starts, and reported as what stopped it.
# Boundaries: the domain pre-flight, the zero-face split, the refusal record, the snappy driver's re-plan, and the executor's report.
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from meshpipeline.contracts.failure_cause import FailureCause
from meshpipeline.engines.preflight import (
    PREFLIGHT_RECORD,
    PreflightRefusal,
    check_domain,
    read_refusal,
    zero_face_feedback,
)

#: what recommend_refinement hands the renderer, cut to the keys it reads
REC = {"base_cell": 0.1, "surface_level": [2, 3], "afford_level": 3, "feature_level": 3,
       "distance_bands": [(0.05, 3), (0.3, 2)], "resolve_feature_angle": 30}
CAR = [("car", "wall"), ("farfield", "farfield")]


def _patches(pairs) -> list[dict]:
    return [{"name": n, "type": t} for n, t in pairs]


# the domain check

class TestTheDomainBeforeMeshing:
    BODY = ([0.0, 0.0, 0.0], [1.0, 0.4, 0.3])

    def _check(self, dmin, dmax, *, strict=False, grounded=False):
        return check_domain(requested={"upstream": 2.0, "downstream": 5.0},
                            reference_length_m=1.0, strict=strict, flow_axis="+x",
                            body_min=self.BODY[0], body_max=self.BODY[1],
                            domain_min=dmin, domain_max=dmax, grounded=grounded)

    def test_a_box_the_gate_would_block_is_refused_with_its_numbers(self):
        r = self._check([-2.0, -2.0, -2.0], [2.0, 2.0, 2.0])      # 1 L downstream of 5 asked
        assert r is not None and r.gate == "domain_extent"
        assert r.cause == FailureCause.DOMAIN_EXTENT
        assert r.facts["before_meshing"] is True
        assert {"direction": "downstream", "requested": 5.0, "measured": 1.0} in r.facts["misses"]

    def test_a_right_sized_box_passes(self):
        assert self._check([-2.0, -2.0, -2.0], [6.0, 2.0, 2.0]) is None

    def test_a_near_miss_is_meshed_when_lenient_and_refused_when_strict(self):
        near = ([-2.0, -2.0, -2.0], [4.6, 2.0, 2.0])               # 3.6 L of 5: a near miss
        assert self._check(*near) is None
        assert self._check(*near, strict=True) is not None

    def test_a_grounded_body_is_judged_on_the_room_above(self):
        # the floor sits on the body by design; only the room above counts as vertical
        assert check_domain(requested={"vertical": 2.0}, reference_length_m=1.0, strict=True,
                            flow_axis="+x", body_min=[0.0, 0.0, 0.0], body_max=[1.0, 0.4, 0.3],
                            domain_min=[-2.0, -2.0, 0.0], domain_max=[6.0, 2.4, 2.5],
                            grounded=True) is None

    def test_no_request_or_no_ruler_is_never_refused(self):
        assert check_domain(requested=None, reference_length_m=1.0, strict=True, flow_axis=None,
                            body_min=[0] * 3, body_max=[1] * 3, domain_min=[0] * 3,
                            domain_max=[1] * 3, grounded=False) is None
        assert check_domain(requested={"upstream": 5.0}, reference_length_m=None, strict=True,
                            flow_axis=None, body_min=[0] * 3, body_max=[1] * 3,
                            domain_min=[0] * 3, domain_max=[1] * 3, grounded=False) is None


class TestTheZeroFaceGateTellsItsTwoCausesApart:
    def _boundary(self, ws: Path, counts: dict) -> None:
        pm = ws / "constant" / "polyMesh"
        pm.mkdir(parents=True, exist_ok=True)
        body = "".join(f"    {n}\n    {{\n        type wall;\n        nFaces {c};\n"
                       f"        startFace 0;\n    }}\n" for n, c in counts.items())
        (pm / "boundary").write_text(f"FoamFile {{}}\n{len(counts)}\n(\n{body})\n")

    def test_a_patch_not_in_the_mesh_is_a_contract_mismatch(self, tmp_path):
        # job ac1daa3e: 'car wall' approved, 'car_wall' written, zero faces on both attempts
        self._boundary(tmp_path, {"car_wall": 5000, "ground": 900, "farfield": 300})
        fb = zero_face_feedback("zero faces: ['car wall']", ["car wall"], tmp_path)
        assert fb.cause == FailureCause.CONTRACT_MISMATCH
        assert fb.facts["renamed"] == {"car wall": "car_wall"}
        assert fb.facts["present"] == ["car_wall", "farfield", "ground"]

    def test_a_patch_in_the_mesh_with_no_faces_was_lost_by_the_mesher(self, tmp_path):
        self._boundary(tmp_path, {"wall": 5000, "inlet": 200, "outlet_2": 0})
        fb = zero_face_feedback("zero faces: ['outlet_2']", ["outlet_2"], tmp_path)
        assert fb.cause == FailureCause.PATCH_NOT_CAPTURED
        assert fb.facts["patches"] == ["outlet_2"]

    def test_a_dropped_patch_with_no_other_spelling_keeps_its_retries(self, tmp_path):
        # cfMesh and createPatch can drop an empty patch from the boundary altogether: an
        # absence alone proves nothing about naming, so the retry-ending cause is not claimed
        self._boundary(tmp_path, {"wall": 5000, "inlet": 200})
        fb = zero_face_feedback("zero faces: ['outlet']", ["outlet"], tmp_path)
        assert fb.cause == FailureCause.PATCH_NOT_CAPTURED
        assert fb.facts["patches"] == ["outlet"]

    def test_a_renamed_patch_beside_a_lost_one_is_still_the_mismatch(self, tmp_path):
        self._boundary(tmp_path, {"car_wall": 5000, "farfield": 300})
        fb = zero_face_feedback("zero faces", ["car wall", "outlet"], tmp_path)
        assert fb.cause == FailureCause.CONTRACT_MISMATCH
        assert fb.facts["missing"] == ["car wall"]

    def test_no_boundary_to_read_is_an_incomplete_mesh_not_a_naming_verdict(self, tmp_path):
        fb = zero_face_feedback("zero faces: ['inlet']", ["inlet"], tmp_path)
        assert fb.cause == FailureCause.ENGINE_CRASHED


def test_the_record_round_trips(tmp_path):
    PreflightRefusal(gate="patch_contract", cause=FailureCause.CONTRACT_MISMATCH,
                     builder_text="x", facts={"missing": ["a"]}).write(tmp_path)
    r = read_refusal(tmp_path)
    assert r is not None and r.gate == "patch_contract" and r.facts == {"missing": ["a"]}
    (tmp_path / PREFLIGHT_RECORD).write_text("not json")
    assert read_refusal(tmp_path) is None


# the snappy driver re-plans a doomed box instead of meshing it


SHORT_BOX = ([-0.5, -5.0, -5.0], [1.5, 5.0, 5.0])         # 0.5 L downstream: under half of 5
GOOD_BOX = ([-3.0, -5.0, -5.0], [7.0, 5.0, 5.0])
ASKED = {"requested_extents": {"upstream": 2.0, "downstream": 5.0}, "reference_length_m": 1.0}


# the executor reports a recorded refusal instead of a mesher that "did not finish"

@pytest.fixture
def quiet_executor(monkeypatch):
    from tests.execution_publisher_double import install

    import meshpipeline.application.execution_publisher as _ep
    import meshpipeline.pipeline.executor as ex

    class _TL:
        def __init__(self, job_id): pass
        def log(self, *a, **k): pass
    monkeypatch.setattr(ex, "TrainingLogger", _TL)
    # the gate sequence is under test, not Redis or PostgreSQL: the port is stood in for
    install(monkeypatch, _ep)
    monkeypatch.setattr(ex, "execution_publisher", _ep.execution_publisher)
    return ex


@pytest.mark.parametrize(("gate", "cause", "facts"), [
    ("domain_extent", "domain_extent",
     {"misses": [{"direction": "downstream", "requested": 5.0, "measured": 0.5}],
      "before_meshing": True}),
    # the shape a patch-contract launch check records (engines/case_contract.py on
    # fix/approved-equals-delivered is meant to write this record)
    ("patch_contract", "contract_mismatch",
     {"missing": ["car wall"], "renamed": {"car wall": "car_wall"}, "before_meshing": True}),
])
def test_the_executor_reports_the_refusal_as_its_gate_and_cause(quiet_executor, monkeypatch,
                                                                tmp_path, gate, cause, facts):
    ex = quiet_executor

    class _NeverFinalize:
        name = "snappy"

        def finalize(self, *a, **k):
            raise AssertionError("an empty workspace must not be finalized")
    monkeypatch.setattr(ex, "get_engine", lambda n="": _NeverFinalize())
    PreflightRefusal(gate=gate, cause=cause, builder_text="[PREFLIGHT] refused",
                     facts=facts).write(tmp_path)
    out = asyncio.run(ex.node_executor({"openfoam_workspace": str(tmp_path), "job_id": "t",
                                        "engine": "snappy", "intake_patches": _patches(CAR)}))
    assert out["executor_success"] is False
    assert out["executor_failed_gate"] == gate
    assert out["executor_failure_cause"] == cause
    assert out["executor_failure_facts"] == facts
    assert "[PREFLIGHT] refused" in out["executor_output"]


def test_a_mesh_on_disk_outranks_a_stale_refusal(quiet_executor, monkeypatch, tmp_path):
    ex = quiet_executor
    calls = []

    class _Finalize:
        name = "snappy"

        def finalize(self, *a, **k):
            calls.append(1)
            return {"success": False, "output": "[SNAPPY] incomplete"}
    monkeypatch.setattr(ex, "get_engine", lambda n="": _Finalize())
    PreflightRefusal(gate="domain_extent", cause="domain_extent", builder_text="x",
                     facts={}).write(tmp_path)
    (tmp_path / "constant" / "polyMesh").mkdir(parents=True)
    (tmp_path / "constant" / "polyMesh" / "owner").write_text("x")
    out = asyncio.run(ex.node_executor({"openfoam_workspace": str(tmp_path), "job_id": "t",
                                        "engine": "snappy", "intake_patches": []}))
    assert calls == [1]
    assert out["executor_failed_gate"] == "finalize"
    assert out["executor_failure_cause"] == "engine_crashed"


def test_a_deck_kept_in_the_bucket_outranks_a_stale_refusal_too(quiet_executor, monkeypatch, tmp_path):
    """RUN-7: a big FEA deck stays in the exchange bucket and only the record of it comes home. That record is
    the mesh this run left, as much as a deck on the worker's disk is."""
    from meshpipeline.engines import bucket_files as BF

    ex = quiet_executor
    calls = []

    class _Finalize:
        name = "gmsh"

        def finalize(self, *a, **k):
            calls.append(1)
            return {"success": False, "output": "[GMSH] incomplete"}
    monkeypatch.setattr(ex, "get_engine", lambda n="": _Finalize())
    PreflightRefusal(gate="domain_extent", cause="domain_extent", builder_text="x",
                     facts={}).write(tmp_path)
    assert not ex._mesh_on_disk("gmsh", tmp_path)
    BF.write_record(tmp_path, [BF.Kept(rel="mesh.inp", bucket="ex", key="o.kept/run/mesh.inp.gz", bytes=9,
                                       gz_bytes=5, gz_md5="0" * 32, mode=0o644, crc32=1)])
    assert ex._mesh_on_disk("gmsh", tmp_path) and not (tmp_path / "mesh.inp").exists()
    out = asyncio.run(ex.node_executor({"openfoam_workspace": str(tmp_path), "job_id": "t",
                                        "engine": "gmsh", "intake_patches": []}))
    assert calls == [1]
    assert out["executor_failed_gate"] == "finalize"


def test_the_run_mesh_name_check_leaves_its_refusal_for_the_executor(tmp_path):
    """#86's pre-run name check refuses back to the builder; the same refusal is recorded, so a
    loop that ends there is reported as the contract mismatch (with the spelling to use) and is
    not retried, instead of as a mesher that "did not finish"."""
    import json
    from types import SimpleNamespace

    from meshpipeline.agents.builder.tools.meshing import prepare_mesh_run

    (tmp_path / "system").mkdir()
    (tmp_path / "system" / "meshDict").write_text("x")
    (tmp_path / "port_declaration.json").write_text(json.dumps([
        {"name": "car wall", "type": "wall"}, {"name": "farfield", "type": "farfield"}]))
    ctx = SimpleNamespace(workspace=tmp_path, engine="cfmesh", loop_deadline=None, geometry=None,
                          require_geometry=lambda: None)
    prepared = prepare_mesh_run(ctx)
    assert prepared.refusal is not None and prepared.refusal["contract_unbuildable"] is True
    rec = read_refusal(tmp_path)
    assert rec is not None and rec.gate == "patch_contract"
    assert rec.cause == FailureCause.CONTRACT_MISMATCH
    assert rec.facts["renamed"] == {"car wall": "car_wall"}


def test_a_deterministic_ladder_that_ran_out_travels_with_the_failure_of_its_mesh(quiet_executor, monkeypatch,
                                                                                    tmp_path):
    """The FEA driver left a mesh and its own verdict that every pass was tried: the mesh is judged
    as usual, and the verdict's facts ride along so the retry policy sees that another attempt
    builds the same mesh (job ab20566f) and the user's sentence is the FEA one."""
    from meshpipeline.contracts.failure_cause import retry_can_help

    ex = quiet_executor
    calls = []

    class _Finalize:
        name = "snappy"

        def finalize(self, *a, **k):
            calls.append(1)
            return {"success": False, "output": "[QUALITY] min_sicn 0"}
    monkeypatch.setattr(ex, "get_engine", lambda n="": _Finalize())
    facts = {"engine": "gmsh", "deterministic": True, "fea": True, "ladder_exhausted": True, "passes": 2}
    PreflightRefusal(gate="fea_quality", cause="mesh_quality", builder_text="x", facts=facts).write(tmp_path)
    (tmp_path / "constant" / "polyMesh").mkdir(parents=True)
    (tmp_path / "constant" / "polyMesh" / "owner").write_text("x")
    out = asyncio.run(ex.node_executor({"openfoam_workspace": str(tmp_path), "job_id": "t",
                                        "engine": "snappy", "intake_patches": []}))
    assert calls == [1]                                   # the mesh on disk was judged
    assert out["executor_failed_gate"] == "finalize"
    assert out["executor_failure_facts"]["ladder_exhausted"] is True
    assert retry_can_help(out["executor_failure_cause"], out["executor_failure_facts"]) is False
