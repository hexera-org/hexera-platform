# Responsibility: Guard that an FEA build says it made a mesh only after its files were read back (engineer/mesh_back): a file that is
#                 empty, cut short or without a body is a stop like any other (the_pipeline.md, step 6: "nothing written").
# Boundaries: reads the source, runs nothing. It follows the calls from the FEA route's build() to every place a child's answer
#             becomes a build. What mesh_back itself sees is tested in test_mesh_back.py.
# Collaborates with: tests/unit/engineer/pipeline_source.py, meshpipeline.engineer.routes.gmsh_fea, meshpipeline.engineer.mesh_back.
from __future__ import annotations

import ast

import pytest
from tests.unit.engineer import pipeline_source as PS

BUILD = "meshpipeline.engineer.routes.gmsh_fea.GmshFea.build"
READ = "meshpipeline.engineer.mesh_back.missing"
#: OPEN: a build that is not read back yet, and who closes it. Must be empty in the end.
KNOWN_OPEN: dict[str, tuple[str, str]] = {
    "meshpipeline.engineer.routes.sheet_fea.build": (
        "a thin sheet and a mix: an empty or cut mesh file is told as made, and is found at the delivery at the earliest", "ab11bd4a864d4897d"),
}


@pytest.fixture(scope="module")
def ways() -> dict[str, str]:
    """Each function that turns a child's answer into a build -> the functions on the way to it that read its files, "" for none."""
    calls: dict[str, set[str]] = {}
    answers = set()
    for s in PS.sources("engineer"):
        for node in s.calls:
            here = f"meshpipeline.{s.module}.{s.name_of(node)}"
            calls.setdefault(here, set()).update(PS.called(s, node))
            if isinstance(node.func, ast.Attribute) and node.func.attr == "from_dict" and s.full(node.func.value).endswith("BuildResult"):
                answers.add(here)
    # (a function's own inner functions are part of it)
    inside = {f: {g for g in calls if g.startswith(f + ".")} for f in calls}
    found: dict[str, str] = {}

    def walk(f: str, read_by: str, seen: tuple[str, ...]) -> None:
        if f in seen or f not in calls:
            return
        read_by = read_by or (f if READ in calls[f] else "")
        if f in answers:
            found[f] = read_by if found.get(f, read_by) else ""        # (one way to it that reads nothing is enough)
        for g in sorted(calls[f] | inside[f]):
            walk(g, read_by, (*seen, f))
    walk(BUILD, "", ())
    return found


def test_a_build_says_it_made_a_mesh_only_after_its_files_were_read_back(ways):
    assert ways, f"no child's answer was found from {BUILD}: this guard has lost its way"
    bare = sorted(f for f, read in ways.items() if not read and f not in KNOWN_OPEN)
    assert not bare, (f"a build says it made a mesh, and nobody read its files back: {bare}\n"
                      "Ask engineer/mesh_back.missing(folder, result) before it says ok, and make what is wrong with the file the build's error.\n"
                      "The rule: the_pipeline.md, step 6: a step that writes nothing stops the build there and Opus is asked.")
    closed = sorted(f for f in KNOWN_OPEN if ways.get(f, "gone"))
    assert not closed, f"these are read back now (or are gone): take their rows out of KNOWN_OPEN: {closed}"


@pytest.mark.xfail(bool(KNOWN_OPEN), reason="open today, each with its owner; the row goes with the fix", strict=True)
def test_nothing_is_open():
    assert not KNOWN_OPEN, "\n" + "\n".join(f"  {f}: {why} -> {owner}" for f, (why, owner) in KNOWN_OPEN.items())
