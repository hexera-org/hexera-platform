# Responsibility: Verify what the user reads when a run of Opus ends with no mesh: Opus's own words and that there is none, never
#   the code's guess at a cause over them (a hinge, 22 Dec: "stopped before the mesher started" stood under its five builds).
# Boundaries: the final result's own words; no run is made.
# Collaborates with: application/final_result.py, application/build_ledger_record.py.
from __future__ import annotations

from meshpipeline.application import build_ledger_record as ledger
from meshpipeline.application import final_result as fr

WHY = "I couldn't make a mesh: the bracket touches itself on a 1 x 0.9 mm patch near the hinge axis. I tried three ways there."


def _ended(gate="finalize"):
    return fr.build_final_result(
        job_id="j", owner_id="o", status=fr.TerminalStatus.failed, engine="gmsh", purpose="structural", dimensionality="3D",
        approved_snapshot_id="", api_failure="", executor_success=False, failed_gate=gate, failure_cause="not_built",
        failure_facts={"engine": "gmsh"}, attempts=1, attempts_max=3, required_ready=False, delivered_types=[],
        optional_warnings=[], reviewer_verdict="")


def test_opus_says_why_there_is_no_mesh_and_nothing_is_said_over_it():
    plain = _ended()
    assert "before the mesher" in plain.failure_detail          # (what the code says when nobody else did)
    said = fr.with_lead(plain, [WHY], "mesh_engineer")
    assert fr.render_message(said) == f"{WHY}\nNo mesh was delivered."
    assert ledger.summary_of("not_delivered", {}, said.to_dict()).startswith("Not delivered: I couldn't make a mesh")


def test_a_mesh_a_check_refused_keeps_what_the_check_found():
    said = fr.with_lead(_ended("patch_contract"), ["Here is your mesh."], "mesh_engineer")
    assert said.failure_detail and said.failure_detail in fr.render_message(said)
