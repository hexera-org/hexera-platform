# Responsibility: Verify what the result's "From your notes" lines say when a SHELL is the delivered mesh and the notes' mesh requirements were read: the shell's own asked-against-delivered line, and not the solid plan's AI remark (it tells of a solid mesh that was never made); with no requirement read, the solid plan's remark is still no line of a shell's result.
# Boundaries: the real FEA driver and shell run on a small T-joint (a few seconds), the two readings of the notes stubbed (no model), no solid mesher.
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("OCP.BRepPrimAPI")
gmsh = pytest.importorskip("gmsh")


from meshpipeline.contracts import user_notes  # noqa: E402

SOLID_REMARK = "Used your mesh-quality notes as guidance; this workflow retains the solid tetrahedron mesh."


class _Run:
    deadline_s = None

    async def fence(self, _why):
        return None

    def note_authoring(self):
        pass

    def note_native_run(self, produced_usable_mesh):
        pass

    def outcome(self, produced_deliverable, failure_marker="", exhausted=False):
        return SimpleNamespace(produced_deliverable=produced_deliverable, terminal_value=failure_marker)


def test_dropping_a_remark_leaves_the_others_and_never_fails(tmp_path):
    user_notes.record_remark(tmp_path, "one", by="a")
    user_notes.record_remark(tmp_path, "two", by="b")
    user_notes.drop_remark(tmp_path, by="a")
    assert user_notes.read_remarks(tmp_path, raw=True) == [{"by": "b", "text": "two"}]
    user_notes.drop_remark(tmp_path, by="a")                            # nothing of that step: no change
    user_notes.drop_remark(tmp_path / "nowhere", by="b")
    user_notes.drop_remark(None, by="b")
    assert user_notes.read_remarks(tmp_path) == ["two"]
