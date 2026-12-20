# Responsibility: Prove the snappy driver declares its remote case - dicts, staged STLs and its own contact line - and nothing a prior pass wrote back.
# Boundaries: the driver's member computation; the fact's effect on tar and digest is proven in tests/unit/platform.
from __future__ import annotations


def test_the_remote_reads_the_fact_without_raising_when_it_is_absent(tmp_path):
    from meshpipeline.engines.workspace_facts import read_flow_topology
    assert read_flow_topology(tmp_path) == ""
    (tmp_path / "flow_topology").write_text("Internal\n")
    assert read_flow_topology(tmp_path) == "internal"
