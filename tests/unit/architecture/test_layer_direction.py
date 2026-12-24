# Responsibility: Verify each layer imports only downwards, with no deferred import hiding the edge.
from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src" / "meshpipeline"

#: layer -> layers it may NOT import
FORBIDDEN = {
    "engines": ("application",),
    # The CAD core sits under the agents and the pipeline that use it: a model call from cad/ goes
    # through contracts/ (cad/repair/model_author.py), never up into agents/.
    "cad": ("agents", "pipeline"),
    "contracts": ("application", "agents", "api", "engines", "persistence", "pipeline", "runtime"),
}


_WISHES = "what a marked region's words ask for (plain functions without state), read inside a function"
_CARD = "the card's plain word helpers, read inside a function"
_SENTENCE = "one sentence for the page (asks_missed_words), so that the headline and the review say the same words"
#: the crossings that stand today, by file and module. They work (every image holds the whole source); the helpers belong
#: lower down, and the list only gets shorter.
KNOWN = {
    ("engines/cfd_requirements.py", "meshpipeline.application"): _WISHES,
    ("engines/fea_driver.py", "meshpipeline.application"): _WISHES,
    ("engines/fea_engineer.py", "meshpipeline.application"): _CARD,
    ("engines/gmsh/fea_mark_quality.py", "meshpipeline.application.mark_asks"): _WISHES,
    ("engines/mark_rework.py", "meshpipeline.application.mark_asks"): _WISHES,
    ("engines/mesh_requirements.py", "meshpipeline.application.mark_asks"): _WISHES,
    ("engines/shell_mark.py", "meshpipeline.application"): _WISHES,
    ("engines/shell_mark.py", "meshpipeline.application.mark_asks"): _WISHES,
    ("contracts/narration.py", "meshpipeline.engines.mesh_requirements"): _SENTENCE,
    ("contracts/rationale.py", "meshpipeline.engines.mesh_requirements"): _SENTENCE,
}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
        elif isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
    return out


def _modules(layer: str):
    return sorted((SRC / layer).rglob("*.py"))


@pytest.mark.parametrize("layer", sorted(FORBIDDEN))
def test_a_layer_never_imports_the_layers_above_it(layer):
    found = {(path.relative_to(SRC).as_posix(), mod) for path in _modules(layer) for mod in _imports(path)
             for banned in FORBIDDEN[layer]
             if mod == f"meshpipeline.{banned}" or mod.startswith(f"meshpipeline.{banned}.")}
    known = {k for k in KNOWN if k[0].startswith(f"{layer}/")}
    new, gone = sorted(found - known), sorted(known - found)
    assert not new, f"{layer}/ imports a layer it must not depend on:\n  " + "\n  ".join(f"{f} -> {m}" for f, m in new)
    assert not gone, f"no longer there, take it out of KNOWN: {gone}"


def test_the_registry_direction_still_runs_application_to_engine():
    registry = _imports(SRC / "engines" / "registry.py")
    assert not any(m.startswith("meshpipeline.application") for m in registry)
    app_side = _imports(SRC / "application" / "pipeline_run.py")
    assert any(m.startswith("meshpipeline.engines") for m in app_side), (
        "the application no longer selects engines - the dependency was inverted the other way")


def test_a_known_crossing_is_made_inside_a_function_only():
    """At the top of a module it would be a circle when the two are loaded."""
    for file, mod in KNOWN:
        tree = ast.parse((SRC / file).read_text(encoding="utf-8"))
        top = {n.module for n in tree.body if isinstance(n, ast.ImportFrom)}
        top |= {a.name for n in tree.body if isinstance(n, ast.Import) for a in n.names}
        assert mod not in top, f"{file} -> {mod} at the top of the module"


def test_the_fencing_contract_is_usable_without_the_application():
    from meshpipeline.contracts import execution_guard

    assert hasattr(execution_guard, "StaleWorkerFenced")
    assert hasattr(execution_guard, "assert_still_owner")
    src = (SRC / "contracts" / "execution_guard.py").read_text()
    assert "meshpipeline.application" not in src
    assert "meshpipeline.persistence" not in src


def test_the_application_and_the_contract_share_one_fenced_exception():
    from meshpipeline.application import execution_fence
    from meshpipeline.contracts import execution_guard

    assert execution_fence.StaleWorkerFenced is execution_guard.StaleWorkerFenced


async def test_an_unfenced_run_is_a_no_op_not_a_refusal():
    from meshpipeline.contracts import execution_guard

    assert await execution_guard.still_owner() is True
    await execution_guard.assert_still_owner("nothing is fencing this")


async def test_an_installed_checker_fences_the_worker():
    from meshpipeline.contracts import execution_guard

    async def _lost():
        return False

    with execution_guard.owner_checker(_lost):
        assert await execution_guard.still_owner() is False
        with pytest.raises(execution_guard.StaleWorkerFenced):
            await execution_guard.assert_still_owner("native mesh step")
    # ...and the installation is scoped
    assert await execution_guard.still_owner() is True
