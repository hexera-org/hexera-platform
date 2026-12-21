# Responsibility: Build an attempt on a model-led engine (cfMesh 2D, gmsh 2D and gmsh CFD, snappy multi-region) by the rules alone, with the same tools and gates the model uses, so a busy, failed or wandering builder model never fails a run - and build a typed engine Opus has no route for yet on a run Opus owns (agents/builder/invoke), with no model and no reading of the user's words.
# Owns: the rules plan's tool sequence per engine (AIG-1), the BUILDER_AI switch, when an attempt falls back to it, and the rules plan's configure_mesh arguments an AI plan is compared with (AIG-2).
# Boundaries: answers builder rounds in place of the model; every tool call still goes through the builder's executor, its validation and every gate. It invents no size: each engine's own defaults and staged reading decide them.
# Collaborates with: agents/builder/invoke.py (runs it when the model gave no mesh, and on an Opus-owned run whose typed engine has no Opus route), agents/builder/loop.py (the loop it drives), engines/<engine>/authoring.py (the defaults it leaves in force).
"""THE RULES BUILD WHEN THE AI DOES NOT (docs/RULES.md AIG-1).

On cfMesh, gmsh and snappy multi-region the builder is a model that calls tools. When
that model is down, busy, answers nothing usable, or ends its rounds without a mesh, the attempt is
not failed and not retried: the same attempt is built by this rules plan instead - the same tools,
the same validation, the same gates - and the run says so.

The rules plan per engine (the tool calls a careful builder makes, no model judgement):
  cfmesh             configure_mesh({}: the engine's standard layers and sizes) -> run_mesh ->
                     submit_mesh. The far field comes from the approved extents.
  gmsh               geometry_report -> write_file gmsh_spec.json (first order, the engine's own size,
                     no groups: the engine binds each declared port to its face) -> run_mesh ->
                     submit_mesh.
  snappy_multiregion geometry_report -> configure_mesh(regions = the report's suggested regions)
                     -> run_mesh -> submit_mesh.

BUILDER_AI=off builds every such attempt this way (the rules-only baseline). VMTK and Netgen are
Opus's (engineer/routes/vmtk_cfd, netgen_cfd): no rules plan builds them.
"""
from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Mapping
from typing import Any

from meshpipeline.contracts.model_inference import ModelRoundResult, ToolCallRequest
from meshpipeline.settings.env import optional_env

logger = logging.getLogger(__name__)

#: BUILDER_AI=off: model-led engines are built by the rules plan, no model asked (AIG-1).
BUILDER_AI: bool = (optional_env("BUILDER_AI", "on") or "on").strip().lower() not in ("off", "false", "0", "no")

#: The engines whose builder is a model calling tools, and so have a rules plan here.
ENGINES = ("cfmesh", "gmsh", "snappy_multiregion")

RULE = "AIG-1"

#: gmsh's plan: first order, optimised, no groups - and no size and no curvature points: the engine's own size from
#: the part (engines/gmsh/driver: its factor of the diagonal, the passage field and the clamps) and its own curvature
#: default stand (reviewer_render D2: the plan invents no number of its own)
GMSH_SPEC = {"element_order": 1, "optimize": True, "groups": []}


def covers(engine: str) -> bool:
    return str(engine or "") in ENGINES


def _tool_results(messages) -> list[tuple[str, dict]]:
    """(tool name, parsed result) for every tool result in the conversation, oldest first."""
    names: dict[str, str] = {}
    out: list[tuple[str, dict]] = []
    for m in messages or ():
        if not isinstance(m, Mapping):
            continue
        if m.get("role") == "assistant":
            for tc in m.get("tool_calls") or []:
                fn = (tc or {}).get("function") or {}
                names[str((tc or {}).get("id", ""))] = str(fn.get("name", ""))
        elif m.get("role") == "tool":
            c = m.get("content")
            try:
                d = json.loads(c) if isinstance(c, str) else (c or {})
            except ValueError:
                d = {"raw": str(c)[:2000]}
            out.append((names.get(str(m.get("tool_call_id", "")), str(m.get("name", ""))),
                        d if isinstance(d, dict) else {"value": d}))
    return out


def configure_args(engine: str, workspace) -> dict | None:
    """The configure_mesh arguments the rules plan sends for `engine` (cfMesh: none, every layer and size the
    engine's own) - what the AI plan is compared with (engines/plan_guard, AIG-2). None when the rules plan needs a
    tool's answer first (snappy multi-region reads the geometry report; gmsh writes a spec file)."""
    return {} if str(engine or "") == "cfmesh" else None


class RulesBuilder:
    """A provider call that answers each builder round with the rules plan's next tool call."""

    def __init__(self, engine: str, state: Mapping[str, Any] | None = None) -> None:
        self.engine = str(engine or "")
        self.state = dict(state or {})
        self.rounds = 0

    @staticmethod
    def _result(calls=(), text: str = "") -> ModelRoundResult:
        tcs = tuple(ToolCallRequest(id=f"call_rules{uuid.uuid4().hex[:10]}", name=n, arguments=json.dumps(a))
                    for n, a in calls)
        return ModelRoundResult(tool_calls=tcs, assistant_text=text,
                                finish_reason="tool_calls" if tcs else "stop")

    def next_round(self, messages) -> ModelRoundResult:
        self.rounds += 1
        done = _tool_results(messages)
        names = [n for n, _ in done]
        last = done[-1] if done else ("", {})
        if "submit_mesh" in names:
            return self._result(text="Submitted by the rules plan." if last[1].get("success", True)
                                else "The rules plan could not submit this mesh.")
        if "run_mesh" in names or last[1].get("mesh_already_production_grade"):
            # a run_mesh ran (or one before this plan already built a production-grade mesh):
            # submit it - submit_mesh and the gates judge it, never this plan
            return self._result([("submit_mesh", self.submit_args())])
        if last[0] in ("configure_mesh", "write_file") and last[1].get("success") is False:
            return self._result(text=f"The rules plan's {last[0]} was refused: "
                                     f"{str(last[1].get('error') or '')[:300]}")
        e = self.engine
        if e == "cfmesh":
            if "configure_mesh" not in names:
                return self._result([("configure_mesh", {})])
            return self._result([("run_mesh", {})])
        if "geometry_report" not in names:
            return self._result([("geometry_report", {})])
        report = dict(done[names.index("geometry_report")][1])
        if report.get("error"):
            return self._result(text=f"The rules plan stops: geometry_report failed ({report['error']}).")
        if e == "gmsh":
            if "write_file" not in names:
                return self._result([("write_file", {"path": "gmsh_spec.json",
                                                     "content": json.dumps(GMSH_SPEC, indent=1)})])
            return self._result([("run_mesh", {})])
        if e == "snappy_multiregion":
            if "configure_mesh" not in names:
                regions = report.get("suggested_regions")
                if not regions:
                    return self._result(text="The rules plan stops: the report suggests no regions.")
                return self._result([("configure_mesh", {"regions": regions})])
            return self._result([("run_mesh", {})])
        return self._result(text=f"There is no rules plan for the {e} engine.")

    def submit_args(self) -> dict:
        """submit_mesh's arguments: none - but on a user's dispute rebuild, the per-flag declaration submit_mesh
        requires (contracts/human_flags.parse_flag_responses), said as what happened: the rules plan made no change
        aimed at any flag and does not claim one addressed (wave 5 B, PROGRESS K4: an empty submit was refused, a dead
        end on the kept route). The dispute's review then judges each flag on the mesh."""
        from meshpipeline.contracts.human_flags import expected_ordinals
        ordinals = expected_ordinals(self.state.get("user_dispute") or None)
        if not ordinals:
            return {}
        return {"flag_responses": [
            {"ordinal": n, "intended_correction": "the region the user flagged",
             "change_made": "nothing aimed at this flag: the rules plan (no model) rebuilt the mesh with the "
                            "engine's standard settings",
             "affected_region": "", "believed_addressed": False}
            for n in ordinals]}

    async def __call__(self, *, messages, tools=None, job_id="", user_id="", tool_choice="auto",
                       on_reasoning=None) -> ModelRoundResult:
        return self.next_round(messages)


__all__ = ["BUILDER_AI", "ENGINES", "GMSH_SPEC", "RULE", "RulesBuilder", "configure_args", "covers"]
