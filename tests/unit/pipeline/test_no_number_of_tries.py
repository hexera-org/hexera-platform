# Responsibility: Verify that Opus's run has no number of tries: a mesh a check refuses goes back to Opus as often as Opus delivers another one, a run ends with the first good mesh, and only the very mesh a check already refused ends it, on the best mesh there is; that a kept route's ceiling stays; and that the meshes of the run's earlier attempts are at hand in the next one.
# Boundaries: the graph and its routes as built, with the nodes that need a mesher, a model or a store stood in for; no mesher, no model.
from __future__ import annotations

import asyncio
import json
import os

import pytest
from tests.unit.agents.intake import kept_part as KP

import meshpipeline.agents.builder.settings as bcfg
from meshpipeline.contracts.failure_cause import FailureCause
from meshpipeline.engineer import record as REC
from meshpipeline.pipeline import graph as G
from meshpipeline.pipeline import opus_run as OR


def _run(**over) -> dict:
    return {"job_id": "j-tries", "purpose": "external_cfd", "flow_topology": "external", "engine": "bodyfit",
            "dimensionality": "3D", "retry_count": 0, "geometry": {"ref": KP.upload_ref("hull.step")}, **over}


def _delivered(ws, commands) -> str:
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "mesh_quality.json").write_text(json.dumps(
        {"cells": 1000, "engineer": {"made_by": "engineer", "engine": "bodyfit", "controls": commands}}))
    (ws / "mesh_manifest.json").write_text(json.dumps({"quality": {"cells": 1000}}))
    return str(ws)


class _Walk:
    """The graph as pipeline/graph.py builds it - its nodes, its edges, its own routes - walked one node after the other
    (the unit tier has no LangGraph of its own)."""

    def __init__(self, *_a):
        self.nodes, self.after = {}, {}

    def add_node(self, name, fn):
        self.nodes[name] = fn

    def add_edge(self, a, b):
        self.after[a] = lambda _s: b

    def add_conditional_edges(self, a, route, to):
        self.after[a] = lambda s: to[route(s)]

    def compile(self, **_k):
        return self

    async def run(self, state: dict) -> dict:
        at = self.after[G.START](state)
        while at != G.END:
            state = {**state, **(await self.nodes[at](state) or {})}
            at = self.after[at](state)
        return state


async def _owner(state):
    return {OR.RUN_OWNER: OR.owner_of(state)}


def _through_the_graph(monkeypatch, tmp_path, meshes: list[dict], good_from: int) -> tuple[dict, list[str]]:
    """The run's end and what each of Opus's turns read, when it delivers `meshes` one after the other and the checks
    refuse every one before attempt `good_from`."""
    read: list[str] = []

    async def nothing(state):
        return {}

    async def builder(state):
        n = int(state.get("retry_count", 0) or 0) + 1
        read.append(OR.handback_words(state))
        return {"retry_count": n, "openfoam_workspace": _delivered(
            tmp_path / f"attempt_{n}", [{"id": f"C{n}", "op": "size", "where": ["all"], **meshes[n - 1]}])}

    async def executor(state):
        n, ws = int(state["retry_count"]), state["openfoam_workspace"]
        if n >= good_from:
            return {"executor_success": True, "executor_failed_gate": "", "executor_failure_cause": ""}
        kept = [*(state.get("sound_attempts") or []),
                {"attempt": n, "workspace": ws, "refused": "port_areas", "requirement_caveats": [], "engine": "bodyfit"}]
        return {"executor_success": False, "executor_failed_gate": "port_areas", "sound_attempts": kept,
                "executor_failure_cause": FailureCause.MESH_QUALITY.value, "executor_failure_facts": {"attempt": n}}

    for name, fn in {"node_intake": nothing, "node_repair_inspect": nothing, "node_repair_attempt": nothing,
                     "node_geometry_admission": nothing, "node_engine_select_owned": _owner,
                     "node_builder": builder, "node_executor": executor, "node_reviewer": nothing}.items():
        monkeypatch.setattr(G, name, fn)
    monkeypatch.setattr(G, "StateGraph", _Walk)
    return asyncio.run(G.build_graph(object()).run(_run())), read


def test_a_run_whose_first_four_meshes_are_refused_ends_with_the_fifth(monkeypatch, tmp_path):
    end, read = _through_the_graph(monkeypatch, tmp_path, [{"size_mm": k} for k in (5, 4, 3, 2, 1)], good_from=5)
    assert end["executor_success"] is True and end["retry_count"] == 5
    assert end["openfoam_workspace"].endswith("attempt_5")
    # every turn after the first read what the check before it measured
    assert read[0] == "" and all(f'"attempt": {n}' in words for n, words in enumerate(read[1:], start=1))


def test_the_mesh_a_check_already_refused_ends_the_run_on_the_best_there_is(monkeypatch, tmp_path):
    # Opus reads the refusal, builds another, then stands by the first: the same commands, whatever their ids
    end, read = _through_the_graph(monkeypatch, tmp_path, [{"size_mm": 5}, {"size_mm": 4}, {"size_mm": 5}, {"size_mm": 1}],
                                   good_from=99)
    assert len(read) == 3 and end["retry_count"] == 3
    assert end["executor_success"] is True                      # delivered with what the check found said
    assert end["engine_ladder"]["delivered_from"]["refused"] == "port_areas"


@pytest.mark.parametrize("tries", [1, 2, 7, 40])
def test_no_count_ever_ends_opus_s_run(tmp_path, tries):
    st = _run(retry_count=tries, openfoam_workspace=_delivered(tmp_path, [{"op": "size", "size_mm": 1}]),
              executor_failed_gate="port_areas", executor_failure_cause=FailureCause.MESH_QUALITY.value,
              engineer_refusal={"gate": "port_areas", "attempt": tries - 1, "refused_meshes": ["another"]})
    assert G.route_after_executor(st) == "node_engineer_refused"
    assert asyncio.run(G.node_engineer_refused(st))[OR.REFUSAL_KEY]["refused_meshes"] == [
        "another", OR.built_with(st["openfoam_workspace"])]


def test_a_refusal_before_a_build_keeps_what_was_refused_before_it():
    st = {OR.REFUSAL_KEY: {"refused_meshes": ["a"]}}
    assert OR.refused_meshes(st) == {"refused_meshes": ["a"]} and OR.refused_meshes(st, also="a") == {"refused_meshes": ["a"]}
    assert OR.refused_meshes({}) == {}


def test_only_a_kept_route_has_a_most(tmp_path):
    assert OR.most_attempts(_run()) == 0
    kept = _run(purpose="conjugate_heat_transfer", flow_topology="multi-region", engine="snapgrid")
    assert OR.most_attempts(kept) == bcfg.BUILDER_MAX_TOTAL_ATTEMPTS == 3


# the meshes of the run's earlier attempts

def _attempt(job, n: int, builds: dict[str, bool]):
    here = job / f"attempt_{n}" / "engineer"
    rows = {}
    for bid, made in builds.items():
        d = here / "builds" / bid
        d.mkdir(parents=True)
        (d / "mesh_facts.json").write_text("{}")
        if made:
            (d / "mesh.msh").write_text(f"mesh of {bid}")
        rows[bid] = {"ok": made, "mesh_path": str(d / "mesh.msh") if made else "", "facts_path": str(d / "mesh_facts.json")}
    here.mkdir(parents=True, exist_ok=True)
    (here / "session.json").write_text(json.dumps({"builds": rows}))
    return here


def test_the_next_attempt_has_the_meshes_of_the_one_before(tmp_path):
    first = _attempt(tmp_path, 1, {"b1": True, "b2": False, "b3": True})
    # the record as it comes back for the next attempt: every build's numbers, no mesh
    here = _attempt(tmp_path, 2, {"b1": False, "b2": False, "b3": False})
    assert REC.meshes_of_before(here) == ["b1", "b3"]
    builds = json.loads((here / "session.json").read_text())["builds"]
    assert builds["b3"]["mesh_path"] == str(here / "builds" / "b3" / "mesh.msh").replace("\\", "/")
    assert (here / "builds" / "b3" / "mesh.msh").read_text() == "mesh of b3" and not builds["b2"]["mesh_path"]
    # one file on the disk, not two
    assert os.path.samefile(first / "builds" / "b3" / "mesh.msh", here / "builds" / "b3" / "mesh.msh")
    assert REC.meshes_of_before(here) == []                     # nothing left to bring


def test_a_first_attempt_and_a_folder_of_no_attempt_bring_nothing(tmp_path):
    assert REC.meshes_of_before(_attempt(tmp_path, 1, {"b1": True})) == []
    assert REC.meshes_of_before(tmp_path / "talk" / "engineer") == []
