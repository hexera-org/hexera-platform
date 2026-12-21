# Responsibility: Verify each CFD route's child program answers only its own verbs: the part's scene and the fine
#   tessellation are gmsh_fea's own (GmshFea.scene, cad_gap), so a CFD route main refuses them (clean-out re-audit 8,
#   end_to_end D4-D6: dead "scene" / "fine" verbs, a dead module cut() and a never-read `ops` field).
from __future__ import annotations

import json

import pytest

from meshpipeline.engineer import cfd_cut
from meshpipeline.engineer.routes import foam_cfd, hexcore, hexcore_internal, passage_cfd


@pytest.mark.parametrize("mod", [foam_cfd, hexcore, hexcore_internal, passage_cfd], ids=lambda m: m.__name__)
@pytest.mark.parametrize("verb", ["scene", "fine", "nothing"])
def test_a_cfd_route_child_refuses_a_verb_it_does_not_own(tmp_path, mod, verb, monkeypatch):
    import meshpipeline.engineer.routes.gmsh_fea as GF

    def never(_job):
        raise AssertionError("a CFD route ran gmsh_fea's child")
    monkeypatch.setattr(GF, "_scene", never)
    monkeypatch.setattr(GF, "_fine", never)
    job = tmp_path / "job.json"
    job.write_text(json.dumps({"out": str(tmp_path / "out")}))
    assert mod.main([mod.__name__, verb, str(job)]) == 2


def test_the_dead_cut_helper_and_ops_field_are_gone():
    assert not hasattr(cfd_cut, "cut") and hasattr(cfd_cut, "Cutter")
    assert "ops" not in vars(passage_cfd.PassageCfd)
