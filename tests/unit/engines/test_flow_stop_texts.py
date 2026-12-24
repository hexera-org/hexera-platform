"""What stops a cfMesh, Netgen or Snappy build is told in facts, never with what to do about it (the pipeline's step 6): read from
every sentence these meshers' code can write."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import meshpipeline
from meshpipeline.engines.count_aim import CLASH

SRC = Path(meshpipeline.__file__).parent
#: words that name an answer
ANSWER = re.compile(r"\b(ask for|allow more cells|widen|drop that|use the hex|use an engine|brings it under|keeps it\b|coarser size|fewer layers|"
                    r"set the size on|instead\b|try \w+ing|may help|should)", re.I)
#: sentences no stop carries: the user's own result of a run (contracts/failure_cause.describe), and the old builder's rules
NOT_A_STOP = {"NECK_WAYS_OUT", "LOST_OPENING_WAYS_OUT"}
FILES = sorted(p for d in ("engines/cfmesh", "engines/netgen", "engines/snappy") for p in (SRC / d).glob("*.py")
               if p.name not in ("pack.py", "spec.py", "builder_guidance.py", "criteria.py"))


def _words(node: ast.AST) -> str:
    return " ".join(n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str))


def _errors(tree: ast.AST):
    """Every text that leaves as an error: {"error": ...}, `return "", ...`-like reasons of a raise, and what a plan stop says."""
    for n in ast.walk(tree):
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values, strict=True):
                if isinstance(k, ast.Constant) and k.value in ("error", "why", "reason"):
                    yield v
        elif isinstance(n, ast.Raise) and n.exc is not None:
            yield n.exc
        elif isinstance(n, ast.Return) and n.value is not None and not isinstance(n.value, ast.Dict):
            yield n.value


@pytest.mark.parametrize("path", FILES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_no_error_of_a_mesher_names_the_answer(path):
    bad = [f"{path.name}:{v.lineno}: {m.group(0)!r} in {_words(v)[:160]!r}" for v in _errors(ast.parse(path.read_text(encoding="utf-8")))
           if (m := ANSWER.search(_words(v)))]
    assert not bad, "\n".join(bad)


def test_a_count_that_clashes_is_told_with_its_numbers(tmp_path, monkeypatch):
    from meshpipeline.engines.cfmesh import count_drive as CD
    region = {"name": "r", "type": "box", "cellSize": 1e-3, "lengthX": 0.1, "lengthY": 0.1, "lengthZ": 0.1}
    said = CD.count_set(tmp_path, 1000, regions=[region])
    assert "1,000 cells were asked" in said and "1,000,000" in said and not ANSWER.search(said) and CLASH
