"""Wave 9 (application R9): the closing facts of a family name how many meshes it really holds - a family extended
with a fourth mesh is not "the three meshes"."""


def test_the_family_closing_counts_its_own_meshes(fake_ledger, fake_session, monkeypatch):
    from meshpipeline.application import study_lead as SL
    from meshpipeline.engineer.ws_tools import study_lead as T

    from .test_study_lead_fakes import Lead, says
    from .test_study_lead_flow import _propose
    lead = Lead(fake_ledger, fake_session(), monkeypatch)
    try:
        s = lead.s
        study = _propose(s, n=3)["study"]
        a, b, c = lead.press(study)["builds"]
        for n, cells in ((a, 26_580), (b, 56_674), (c, 176_885)):
            lead.finish(n, status="passed", facts={"cells": cells}, checks=[], summary="ok", pictures=[])
        says(s, "study round")
        lead.engine.studies[study]["kind"] = "family"
        monkeypatch.setattr(SL, "_family_members", lambda sid: [a, b, c, 12])       # extended by a fourth mesh
        got = T.end_study(s, {"why": "the ratio is met"})
        assert got["next"].startswith("The 4 meshes are saved together")
        assert "three meshes" not in got["next"]
    finally:
        lead.close()
