# Responsibility: Verify the voice rule (lead decision 1, wave 10) on the CFD lines the user or Opus reads: "we / our /
# us" only in support or infrastructure lines (the machine we run), never as the product's own sizing or layers - on
# Opus's hex core and cfMesh lines and on the kept flow route's requirement rows alike.
# Collaborates with: engines/cfd_requirements.py, engines/bodyfit/{deliverable,internal_plan,bodyfit_mesh,runner}.py,
# engines/cfmesh/cfmesh_runner.py.
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src" / "meshpipeline" / "engines"
FILES = ("cfd_requirements.py", "bodyfit/deliverable.py", "bodyfit/internal_plan.py", "bodyfit/bodyfit_mesh.py",
         "bodyfit/runner.py", "cfmesh/cfmesh_runner.py")
VOICE = re.compile(r"\b(?:we|our|ours|us)\b", re.I)
#: infrastructure lines, allowed by the rule
INFRA = re.compile(r"machine we run|our standard machine", re.I)


def _strings(path: Path) -> list[str]:
    tree = ast.parse(path.read_text())
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docs.add(id(body[0].value))
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


@pytest.mark.parametrize("name", FILES)
def test_no_product_we_or_our_in_a_said_line(name):
    bad = [s for s in _strings(SRC / name) if VOICE.search(INFRA.sub("", s))]
    assert bad == [], f"{name}: {bad[:5]}"


def test_the_internal_plan_says_the_floor_it_measures():
    from meshpipeline.engines.bodyfit import internal_plan as IP
    src = (SRC / "bodyfit" / "internal_plan.py").read_text()
    assert "under the floor of {FLOOR_CELLS:g}" in src and IP.FLOOR_CELLS < IP.CELLS_ACROSS
