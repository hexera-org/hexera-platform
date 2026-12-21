# Responsibility: Verify the plan card says the mesh in plain words before Proceed (live walk 3 Dec, A6 / A8 / A2): the
#   elements, the base and finest sizes and the planned count when the brief carries them (a shell, the kept route), no
#   elements read from an element order, a redraw when an ask changes the plan, and no plumbing checks on the card.
# Boundaries: the console's own modules in the page (render/plan_card.js through Stage.brief); no network.
from __future__ import annotations

import json

import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

# the older plan card is a kept route's: a shell part (no Opus path owns a shell; Opus's own plan carries
# mesh_plan.engineer and draws no such card). An FEA solid is Opus's, so its element-order row is never drawn here.
BRIEF = {"purpose": "structural", "mesh_as": "shell", "purpose_label": "Structural (FEA)", "engine": "gmsh",
         "engine_label": "Gmsh",
         "label": "Bracket static stress", "user_notes": [],
         "checks": [{"id": "requirements_captured", "label": "Requirements captured and acceptance criteria written",
                     "status": "pass"},
                    {"id": "engine_compatible", "label": "Gmsh can mesh this part for Structural (FEA)", "status": "pass"},
                    {"id": "dimensionality_known", "label": "Dimensionality 3D is supported", "status": "pass"},
                    {"id": "submission_authorized", "label": "Submission authorized for dispatch", "status": "unknown"}]}
PLANNED = {**BRIEF, "mesh_plan": {"elements": "4-node quadrilaterals", "base_size_mm": 18, "base_size_why": "a tenth of the part",
                                  "finest_size_mm": 1.25, "planned": 213000, "noun": "elements"}}


def test_the_plan_card_says_the_mesh_in_plain_words_and_follows_the_plan(live):
    out = live.evaluate("""(async () => {
      const { Stage } = await import('/static/js/render/stage.js');
      Stage.mount();
      const card = () => { const c = document.querySelector('.req-card');
        return {rows: [...c.querySelectorAll('.rc-row')].map(r => [r.querySelector('.rc-k').textContent, r.querySelector('.rc-v').textContent]),
                checks: [...c.querySelectorAll('.rc-ck')].map(k => k.textContent)}; };
      Stage.brief(__B__);
      const first = card();
      Stage.brief(__P__);              // a typed ask changed the plan: the same card, redrawn
      return {first, planned: card(), cards: document.querySelectorAll('.req-card').length};
    })()""".replace("__B__", json.dumps(BRIEF)).replace("__P__", json.dumps(PLANNED)))
    first = dict(out["first"]["rows"])
    # a shell's plan that does not name its elements says none - never solid tetrahedra
    assert "Elements" not in first and "Engine settings" not in first, out
    planned = dict(out["planned"]["rows"])
    assert planned["Elements"] == "4-node quadrilaterals" and planned["Base size"] == "18 mm: a tenth of the part", out
    assert planned["Finest size"] == "1.25 mm" and planned["Planned"] == "about 213k elements", out
    assert out["cards"] == 1, out
    # the plumbing's own checks are not lines of the plan (A2 / R-17)
    checks = " ".join(out["planned"]["checks"])
    assert "Gmsh can mesh" in checks
    for gone in ("Requirements captured", "Dimensionality", "Submission authorized"):
        assert gone not in checks, (gone, checks)
    assert_clean(live, "the plan card in words")
