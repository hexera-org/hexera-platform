# Responsibility: Pin lead decision 1 of wave 5 (voice) on the words the upload read, the admission and the staging
# say before any plan exists: no "I" / "me" / "my" (it reads as Opus or an assistant), no typed command ('Say "..."',
# 'Reply "..."', "say so", "in your notes", "tell me") and no "then run again" - the way on is GO_AGAIN.
# Boundaries: the modules' own string literals (docstrings and comments aside) and their pure word builders; no CAD
# kernel, no model, no mesh.
from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import meshpipeline

SRC = Path(meshpipeline.__file__).parent

#: the modules whose words reach the user at the upload read, the admission or the staging (before the plan step)
BEFORE_THE_PLAN = (
    "cad/air_region.py", "cad/triangle_solid.py", "cad/scout_mesh.py", "cad/flow_reading.py",
    "cad/fluid_passages.py", "cad/internal_surface.py", "cad/cad_tessellate.py", "cad/alpha_wrap/direct.py",
    "cad/alpha_wrap/words.py", "engines/capability.py", "engines/cell_need.py",
    "engines/resolution_policy.py",
)
FIRST_PERSON = re.compile(r"\b(I|I'll|I've|I'm|I'd|me|my)\b")
TYPED = re.compile(r"(Say|Reply|reply) \\?\"|\bsay so\b|\bsay if\b|in your notes|tell me|then run again", re.I)


def _said(path: Path) -> list[tuple[int, str]]:
    """Every string literal of the module that is not a docstring, with its line."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            out.append((node.lineno, node.value))
    return out


@pytest.mark.parametrize("rel", BEFORE_THE_PLAN)
def test_the_words_said_before_the_plan_speak_for_no_one_and_name_nothing_to_type(rel: str) -> None:
    bad = [(n, s) for n, s in _said(SRC / rel)
           if FIRST_PERSON.search(s) and not s.startswith(("<", "(", "\\"))  # struct formats, regexes
           or TYPED.search(s)]
    # struct's "<I" (an unsigned int) is no pronoun
    bad = [(n, s) for n, s in bad if not re.fullmatch(r"[<>=!@]?[0-9]*[A-Za-z]", s)]
    assert not bad, f"{rel}: {bad}"


def test_the_air_region_line_at_the_upload_is_a_plain_notice() -> None:
    from meshpipeline.cad import air_region as A
    reading = SimpleNamespace(found=True, body_size=(100.0, 50.0, 20.0), enclosure_size=(5000.0, 3000.0, 2000.0),
                              kind="solid_box", roles=lambda role: [])
    line = A.user_line({"reading": reading, "mirrored": False})
    assert line.startswith("Your file was read as the air around the part")
    assert "far field of its own" in line and not FIRST_PERSON.search(line)
    sheets = SimpleNamespace(found=True, body_size=(100.0, 50.0, 20.0), enclosure_size=(5000.0, 3000.0, 2000.0),
                             kind="sheets_open", roles=lambda role: [object()] if role == "reference" else [])
    line = A.user_line({"reading": sheets, "mirrored": False})
    assert "the sheets were left out" in line and not FIRST_PERSON.search(line)


def test_the_admissions_way_on_names_an_engine_never_a_typed_command() -> None:
    from meshpipeline.contracts.failure_cause import GO_AGAIN
    from meshpipeline.engines import capability as CAP
    got = CAP.way_on("external", "mesh-surface", able=["snappy"], takers={})
    assert GO_AGAIN in got and "Say" not in got and not FIRST_PERSON.search(got)
    assert CAP.way_on("external", "mesh-surface", able=[], takers={}) == GO_AGAIN


def test_a_skipped_retry_is_said_without_a_we() -> None:
    from meshpipeline.contracts.failure_cause import RETRY_SKIPPED_NOTE
    assert RETRY_SKIPPED_NOTE == "Not tried again: another attempt would hit the same problem."
