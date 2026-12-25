# Responsibility: One engineer run in a process of its own that can be killed at a named point: the real driver
#   (engines/fea_engineer.drive_with), the real mesher and checks, with a scripted engineer that answers from the conversation
#   it is given - a second process that takes the run up has nothing else to go by.
# Boundaries: a test helper, run as `python -m tests.unit.engineer.going_run <root> <die at> <route>` (gmsh, sheet, bodyfit or
#   snappy); what ran is written to <root>/ran.jsonl, one line at a time, as it happens. The object store is a folder, so it outlives a process.
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from tests.unit.engineer import synthetic_parts as SP
from tests.unit.engineer.recorded import QUALITY, checker_passes, decide, derived, reply, result
from tests.unit.engineer.test_engineer_live import _Run, _stage
from tests.unit.engineer.test_mesh_as import _bracket

JOB = "00000000-0000-0000-0000-0000000000bb"
SID = "00000000-0000-0000-0000-0000000000aa"
#: where a worker can be lost in a build and round it, in the order a run comes to them
POINTS = ["planning", "meshing", "made", "measuring", "deciding", "reporting", "handing over"]
#: and on a flow mesh, whose measuring is a program of its own and which a solver tries before it goes out
FLOW_POINTS = [*POINTS[:-2], "solving", *POINTS[-2:]]


class Folder:
    """The object store, as files."""

    def __init__(self, root: Path):
        self.root = root

    def _at(self, key: str) -> Path:
        return self.root / key.replace("/", "~")

    def upload_file(self, *, local_path, object_key, content_type=None, metadata=None):
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / f".{os.getpid()}"
        tmp.write_bytes(Path(local_path).read_bytes())
        tmp.replace(self._at(object_key))

    def create_object_if_absent(self, *, local_path, object_key, content_type=None):
        if self.exists(object_key=object_key):
            return False
        self.upload_file(local_path=local_path, object_key=object_key)
        return True

    def download_file(self, *, object_key, destination):
        Path(destination).write_bytes(self.get_bytes(object_key=object_key))

    def get_bytes(self, *, object_key):
        from meshpipeline.contracts.object_storage import ObjectNotFound
        try:
            return self._at(object_key).read_bytes()
        except FileNotFoundError as exc:
            raise ObjectNotFound(object_key) from exc

    def exists(self, *, object_key):
        return self._at(object_key).is_file()

    def delete_object(self, *, object_key):
        self._at(object_key).unlink(missing_ok=True)


def _flow_part(ws: Path) -> None:
    """A small block as the product stages a body for a flow mesher: the CAD, its record, its triangles in metres, a small box."""
    import gmsh
    from tests.unit.engineer.test_engineer_cfd import _surface_in_metres

    from meshpipeline.engines.bodyfit.staging import CAD_RECORD
    ws.mkdir(parents=True)
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.occ.addBox(0, 0, 0, 40, 30, 20)
    gmsh.model.occ.synchronize()
    gmsh.write(str(ws / "bodyfit_input.brep"))
    gmsh.finalize()
    (ws / CAD_RECORD).write_text(json.dumps({"file": "bodyfit_input.brep", "to_metres": 0.001}))
    _surface_in_metres(ws / "bodyfit_input.brep", ws / "input.stl")
    (ws / "far_field_request.json").write_text(json.dumps({"upstream_lengths": 10}))

#: what the user asks the run after it for
AGAIN = "Write the Nastran and Ansys files again."


def main(root: Path, die_at: str, route: str = "gmsh") -> int:
    import meshpipeline.settings.runtime as rtcfg
    from meshpipeline.application import run_folder as RF
    from meshpipeline.contracts import object_storage as OS
    from meshpipeline.engineer import ports
    from meshpipeline.engineer import session as S
    from meshpipeline.engineer.routes import base as BASE
    from meshpipeline.engineer.routes import gmsh_fea as GF
    from meshpipeline.engineer.routes import hexcore as HC
    from meshpipeline.engines import cfd_engineer as CE
    from meshpipeline.engines import fea_engineer as FE
    from meshpipeline.pipeline import delivery_checks as DC

    flow = route in ("bodyfit", "snappy")

    ledger = root / "ran.jsonl"
    again = bool(os.environ.get("NEXT_RUN"))      # (the run after it, asked for what its mesh went out without)
    job_id = JOB[:-2] + "cc" if again else JOB

    def ran(what: str, **more) -> None:
        with ledger.open("a") as fh:
            fh.write(json.dumps({"ran": what, **more}) + "\n")

    def dies(point: str) -> None:
        if point == die_at:
            if os.environ.get("DISK_GOES"):
                time.sleep(2.5 * RF.BEAT_S)      # (the folder is copied as it changes, never waited for by the run)
            os._exit(9)

    def before(owner, name: str, point: str, what: str = "") -> None:
        old = getattr(owner, name)

        def new(*a, **k):
            if what:
                ran(what)
            dies(point)
            return old(*a, **k)
        setattr(owner, name, new)

    OS.set_object_store(Folder(root / "store"))
    if again:                                     # (as the end of the run before leaves its mesh: application/pipeline_run)
        from meshpipeline.engineer import finished_mesh as FM
        FM.keep(JOB, root / "job" / "generation_1" / "attempt_1" / "engineer")
    if os.environ.get("DISK_GOES"):
        # the run's folder kept in the store as a worker keeps it (application/pipeline_run)
        rtcfg.WORKSPACE_BASE, claim = root, 1 + len(list(root.glob("worker_*.log")))
        _stands, brought = RF.stands("job", claim - 1)
        folder = RF.RunFolder("job", claim)
        folder.goes_on_from(brought or {})
        folder.begins()
        folder.asks()                            # (the step saved before the build: a list covers it from the first copy on)
    ws = root / ("next_job" if again else "job") / "generation_1" / "attempt_1"
    if not ws.exists() and flow:
        _flow_part(ws)
    elif not ws.exists():
        _stage(_bracket(root) if route == "sheet" else SP.two_blocks(root), ws)

    def dies_during(point: str) -> None:
        """While it runs; `dies` after it takes the worker of a step that was through sooner, before its answer is written down."""
        if point == die_at:
            threading.Timer(1.0, os._exit, (9,)).start()

    child = GF.run_child

    def run_child(module, args, **kw):
        does, at = ("build", args[0]) if len(args) == 1 else args[:2]       # (the thin part's mesher has one thing to do)
        ran("program", does=str(does), build=Path(str(at)).parent.name)
        if does == "build":
            dies("meshing")
        if does == "measure":
            dies("made")
            dies_during("measuring")
        got = child(module, args, **kw)
        if does == "measure":
            dies("measuring")
        return got
    GF.run_child = HC.run_child = BASE.run_child = run_child
    if flow:
        meshes, solves = HC.run_case, DC.trial_solve

        def run_case(case, **kw):
            from meshpipeline.application.native_submission import workspace_digest
            ran("program", does="build", build=Path(case).parent.name, asked=workspace_digest(case))
            if keep := os.environ.get("KEEP_CASES"):
                shutil.copytree(case, Path(keep) / str(os.getpid()))
            dies("meshing")
            return meshes(case, **kw)

        def trial_solve(*a, **k):
            ran("solved")
            dies_during("solving")
            got = solves(*a, **k)
            dies("solving")
            return got
        HC.run_case, DC.trial_solve = run_case, trial_solve
    else:
        before(S.EngineerSession, "_reaches_opus", "made")
        before(S.EngineerSession, "_shape_vs_cad", "measuring", "measured")

    class Engineer:
        """Sets a size and builds; decides on what it is told of the mesh; reports."""

        async def __call__(self, messages, tools, effort: str = ""):
            if again:                              # (only what this run was answered: the run before is in the conversation too)
                own = max((i for i, m in enumerate(messages) if m.get("role") == "user" and AGAIN in str(m.get("content"))), default=0)
                messages = messages[:2] + messages[own:]
            said = [m.get("name") for m in messages if m.get("role") == "tool"]
            ran("asked", messages=len(messages), after=said[-1] if said else "", first=str(messages[1].get("content"))[:80],
                sent=[m["content"] for m in messages if m.get("role") == "user" and "DURING THIS RUN" in str(m.get("content"))])
            if again and "build" in said:          # (the same commands: told that the mesh they have is this one)
                return reply(("report", {"message": "Both files are there now, with the same mesh."})) if "look_views" in said else \
                    reply(("look_views", {"build": "delivered", "show": ["iso"]}))
            for tool in ("build", "decide"):
                if tool in said and ((got := result(messages, tool)).get("refused") or got.get("ok") is False):
                    ran("refused", tool=tool, why=json.dumps(got, default=str)[:3000])
                    os._exit(5)          # (this engineer has one way: refused, it is a run that lost its place)
            if "decide" in said:
                if str(result(messages, "decide").get("next") or "").startswith("decide again"):
                    return reply(decide("deliver"))        # (asked whether it goes out with what is not met: it does)
                dies("reporting")
                return reply(("report", {"message": "The mesh is ready at about 6 mm."}))
            if "build" in said:
                dies("deciding")
                return reply(("look_views", {"show": ["iso"]})) if "look_views" not in said else reply(decide("deliver"))
            dies("planning")
            if flow:
                sees = derived("a block in free air, flow along its length")
                sides = {"upstream": 10, "downstream": 20, "sides": 12, "top": 12}
                line = {"id": "A1", "says": "about 6 mm", "kind": "asked", "quote": "about 6 mm",
                        "measure": {"what": "element_size", "where": ["wall"]}, "target": 6.0, "tolerance_pct": 60}
                return reply(("set_flow", {"direction": "+x", "sources": {"direction": sees}}),
                             ("set_ground", {"up": "+z", "on": False, "sources": {"up": sees, "on": sees}}),
                             ("set_domain", {"unit": "lengths", **sides, "sources": dict.fromkeys(sides, sees)}),
                             ("set_size", {"where": ["all"], "size_mm": 6.0, "sources": {"size_mm": derived("their 6 mm")}}),
                             ("set_layers", {"where": ["all"], "count": 2, "first_mm": 1.4, "growth": 1.3,
                                             "sources": dict.fromkeys(("count", "first_mm", "growth"), sees)}),
                             ("state_plan", {"message": "The air round the block at about 6 mm.", "acceptance": [line, *QUALITY]}), ("build", {}))
            line = {"id": "A1", "says": "about 6 mm", "kind": "asked", "quote": "about 6 mm",
                    "measure": {"what": "element_size", "where": ["all"]}, "target": 6.0, "tolerance_pct": 60}
            thin = [("set_mesh_as", {"where": ["all"], "as": "thin_sheet"})] if route == "sheet" else []
            return reply(*thin, ("set_size", {"where": ["all"], "size_mm": 6.0, "sources": {"size_mm": derived("their 6 mm")}}),
                         ("state_plan", {"message": "The part at about 6 mm.", "acceptance": [line, *([] if thin else QUALITY)]}),
                         ("build", {}))

    ports.router_engineer = lambda job_id="", user_id="": Engineer()
    ports.router_checker = lambda job_id="", user_id="": checker_passes()

    class Job(CE.CfdJob if flow else FE.EngineerJob):
        def deliver(self, to, *a, **k):
            if Path(to) == ws:           # (a build's own check writes the files too, beside the run)
                ran("handed over", build=str(k.get("delivered")))
                dies("handing over")
            return super().deliver(to, *a, **k)

    class Said:
        """The run's own lines, as the page gets them."""
        agent, job_id = "builder", JOB

        def __getattr__(self, name):
            async def call(*a, **k):
                if name != "job_id":
                    ran("said", how=name, words=" ".join(str(x) for x in a)[:400], op=str(k.get("op_id") or ""))
            return call
    state = {**({"purpose": "external_cfd", "flow_topology": "external", "engine": route} if flow else {"purpose": "structural"}),
             "session_id": SID, "job_id": job_id, "user_notes": [
                 {"text": AGAIN if again else "Mesh it at about 6 mm.", "source": "chat", "turn": 1 + again}]}
    done, marker, _out = asyncio.run(FE.drive_with(ws, state, job_id=job_id, publish=Said(), run=_Run(),
                                                 kind=Job(route) if flow else Job()))
    ran("ended", done=bool(done), marker=str(marker))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), *sys.argv[2:4]))
