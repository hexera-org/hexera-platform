# Responsibility: One run of our own, recorded and replayed: the real driver (engines/fea_engineer.drive_with) builds a
#   synthetic part twice with recorded model replies, its log written by the real publisher's own events, its record and its
#   trace kept in an object store in memory; then the product's checks and review speak on the same log, and the job ends in
#   each way a job can. Each moment is kept, so a chat message can be answered at any of them.
# Boundaries: test helpers only. gmsh builds for real; the CFD run is the real driver and the real CFD job with gmsh standing in
#   for its mesher (no OpenFOAM here). The job's row is the ledger's own reading (build_ledger_db.job_fields, to_build) of a
#   job made by hand. No model is asked: what Opus is given is read from the recorded request.
# Collaborates with: tests/unit/engineer/recorded.py, test_engineer_live.py (_stage, _Run), test_engineer_review_3.py (_Store).
from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from tests.unit.engineer import synthetic_parts as SP
from tests.unit.engineer.recorded import Recorded, checker_passes, decide, derived, reply
from tests.unit.engineer.test_engineer_live import _Run, _stage
from tests.unit.engineer.test_engineer_review_3 import _Store

SID = "00000000-0000-0000-0000-0000000000aa"
JOB = "00000000-0000-0000-0000-0000000000bb"
FIRST = "Mesh it at about 6 mm."
LINE = {"id": "A1", "says": "about 6 mm", "kind": "asked", "quote": "about 6 mm", "measure": {"what": "element_size", "where": ["all"]},
        "target": 6.0, "tolerance_pct": 60}


class Store(_Store):
    def get_bytes(self, *, object_key):
        with self._lock:
            return self.objects[object_key]


def _publisher(log: list[str], agent: str):
    """The run's publisher: the real one's own events (adapters/event_stream), written to `log` as the run's log keeps them."""
    from meshpipeline.adapters.event_stream.redis import JobPublisher

    class Kept(JobPublisher):
        keys: set[str] = set()

        def _emit_once(self, event, op_key=""):
            if op_key and op_key in self.keys:
                return
            self.keys.add(op_key)
            log.append(json.dumps(event.wire()))

        def emit(self, event):
            self._emit_once(event)
    inner = Kept(JOB, agent)

    class Async:
        agent, job_id = inner.agent, inner.job_id

        def __getattr__(self, name):
            fn = getattr(inner, name[1:], None) if name.startswith("a") else None
            if fn is None:
                raise AttributeError(name)

            async def call(*a, **k):
                fn(*a, **k)
            return call
    return Async()


def _size(mm):
    return ("set_size", {"where": ["all"], "size_mm": mm, "sources": {"size_mm": derived(f"try {mm} mm")}})


def _replies(flow: str = ""):
    # (a flow mesh is a wall and the fluid inside it: its size line says which one it means)
    line = {**LINE, "measure": {"what": "element_size", "where": ["fluid"]}} if flow else LINE
    return [reply(_size(6.0), ("state_plan", {"message": "The part at about 6 mm.", "acceptance": [line]}), ("build", {})),
            reply(("look_views", {"show": ["iso"]}), decide("rebuild", "finer everywhere"), _size(5.0), ("build", {})),
            reply(("look_views", {"show": ["iso"]}), decide("deliver"))]


class Run:
    """The recorded run: `at[moment]` is what the store, the log and the job's row held then."""

    def __init__(self, tmp_path, flow: str):
        self.tmp, self.flow = tmp_path, flow
        self.store, self.log = Store(), []
        self.job = SimpleNamespace(id=uuid.UUID(JOB), status="running", final_result=None, started_at=None, ended_at=None,
                                   created_at=datetime.now(UTC) - timedelta(minutes=27), pipeline_dispatch_state="",
                                   dispatch_payload={"session_id": SID, "purpose": "external_cfd" if flow else "structural",
                                                     "mesh_engine": "bodyfit" if flow else "gmsh"})
        self.at: dict[str, dict] = {}
        self.chats = 0

    def keep(self, moment: str, **job) -> None:
        self.at[moment] = {"objects": dict(self.store.objects), "log": list(self.log),
                           "job": SimpleNamespace(**{**vars(self.job), **job})}

    def go(self, moment: str) -> None:
        was = self.at[moment]
        self.store.objects, self.log[:], self.job = dict(was["objects"]), was["log"], was["job"]

    # the part's build ledger, as the page reads it
    def list_builds(self, session_id, *, study_id=None):
        from meshpipeline.application.build_ledger_db import job_fields, to_build
        fields = {k: v for k, v in job_fields(self.job).items() if k != "build"}
        return [to_build(SimpleNamespace(id=uuid.UUID(int=4), number=4, job_id=self.job.id, **fields), numbers={})]

    def part_checks(self, session_id):
        return []

    # --------------------------------------------------------------------------------------------- the run itself
    def wire(self, mp) -> None:
        """The store, the run's log and the job's row, as every reader of this process finds them."""
        from meshpipeline.application import run_state as RS
        from meshpipeline.contracts import event_stream as ES
        from meshpipeline.contracts import object_storage as OS
        run = self

        class Log:
            async def backlog(self):
                return list(run.log)

            async def close(self):
                return None

        async def status(job_id):
            return run.job.status
        mp.setattr(OS, "get_object_store", lambda: self.store)
        mp.setattr(ES, "subscription", lambda job_id: Log())
        mp.setattr(RS, "_job_status", status)
        # (the part has no study and no part check: the facts hook reads both, and neither is what is replayed here)
        from meshpipeline.application import study_lead as LEAD
        mp.setattr(LEAD, "engine", lambda: SimpleNamespace(list_studies=lambda sid: []))
        # (the step pictures ask a real model for their views, the part's checks read the job's files from the database:
        # neither is what is replayed)
        from meshpipeline.engineer import ws_registry as R
        R.load_all()
        mp.setattr(R, "_hooks", {p: [h for h in hs if not h[0].endswith(("stage_views_hook", "checks_compare"))] for p, hs in R._hooks.items()})

    def route(self, cad, k=1.0):
        from meshpipeline.engineer.routes.gmsh_fea import GmshFea
        run = self

        class Watched(GmshFea):
            def build(self, run_dir, bid, controls, **kw):
                run.keep({"b1": "first build", "b2": "rebuild"}[bid])
                return super().build(run_dir, bid, controls, **kw)
        return Watched(cad, k)

    def record(self, mp) -> None:
        import meshpipeline.settings.runtime as rtcfg
        from meshpipeline.application import execution_publisher as EP
        from meshpipeline.engineer import ports
        from meshpipeline.engines import fea_engineer as FE
        self.wire(mp)
        mp.setattr(rtcfg, "WORKSPACE_BASE", str(self.tmp / "base"))
        mp.setattr(EP, "execution_publisher", lambda job_id, agent="": _publisher(self.log, agent))
        eng = Recorded(_replies(self.flow), when_empty=reply(("report", {"message": "The mesh is ready at about 6 mm."})))
        mp.setattr(ports, "router_engineer", lambda job_id="", user_id="": eng)
        mp.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())
        ws = self.tmp / "base" / JOB / "generation_0" / "attempt_0"
        self.cad = SP.two_blocks(self.tmp)
        _stage(self.cad, ws)
        kind = self.kind(mp)
        state = {"purpose": self.job.dispatch_payload["purpose"], "session_id": SID,
                 "user_notes": [{"text": FIRST, "source": "chat", "turn": 1}]}
        say = _publisher(self.log, "builder")

        async def attempt():
            await _publisher(self.log, "geometry_admission").astage(op_id="verdict")
            if kind.picks_engine:
                await _publisher(self.log, "engine_select").astage(op_id="choosing")
            else:
                await _publisher(self.log, "engine_select").anote("Mesh engine: Hex mesh", op_id="pinned")
            await say.aattempt(1)
            await say.anote("Designing the mesh", op_id="designing:1")
            return await FE.drive_with(ws, state, job_id=JOB, publish=say, run=_Run(), kind=kind)
        with self.ledger():
            assert asyncio.run(attempt())[0]
        assert {"first build", "rebuild"} <= set(self.at), "a recorded reply was refused: the run did not build twice"
        self.keep("chosen")
        # THE CHECKS AND THE REVIEW, on the same log as pipeline/executor and agents/reviewer say them
        checks, review = _publisher(self.log, "executor"), _publisher(self.log, "reviewer")

        async def after():
            await checks.astage(op_id="check:1")
            await checks.anote("Checking the mesh", op_id="check:1")
            self.keep("checks")
            await checks.acheck("Every element is valid", ok=True)
            await review.astage(op_id="inspect:1")
            await review.anarrate("check", "Looking at the mesh from every side", op_id="look:1")
            self.keep("review")
        asyncio.run(after())
        ended = {"ended_at": datetime.now(UTC)}
        self.keep("handed over", status="succeeded", final_result=self.passed(), **ended)
        self.keep("failed", status="failed", final_result={"failure_detail": "The files could not be stored."}, **ended)
        self.keep("stopped", status="cancelled", **ended)
        # A CHECK REFUSED IT: the graph gives Opus another attempt
        self.go("checks")

        async def refused():
            await checks.acheck("Every element is valid", ok=False, detail="3 elements are inside out")
            await say.aattempt(2)
            await say.anote("Designing the mesh", op_id="designing:2")
        asyncio.run(refused())
        self.keep("refused")
        # ITS MACHINE IS LOST during the review: the reaper runs the job once more, then no more
        from meshpipeline.application.maintenance.cleanup import LOST_BUILD_LINE, RERUN_MARK
        lost = {"status": "pending", "pipeline_dispatch_state": RERUN_MARK}
        # ... while a build runs, with a mesh ready beside it
        self.go("rebuild")
        asyncio.run(_publisher(self.log, "").anote(LOST_BUILD_LINE, op_id="rerun:0"))
        self.keep("machine lost in a build", **lost)
        self.go("review")
        asyncio.run(_publisher(self.log, "").anote(LOST_BUILD_LINE, op_id="rerun:1"))
        self.keep("machine lost", **lost)
        # ... and the next machine takes the run up: it begins with the part again
        asyncio.run(_publisher(self.log, "geometry_admission").astage(op_id="verdict:2"))
        self.keep("started over", status="running", pipeline_dispatch_state=RERUN_MARK)
        self.go("machine lost")
        self.keep("lost for good", status="failed", pipeline_dispatch_state=RERUN_MARK,
                  final_result={"failure_detail": "The machine running it was lost twice."}, **ended)

    def passed(self) -> dict:
        from meshpipeline.application import final_result as FR
        got = {"status": "succeeded", "reviewer_verdict": FR.ReviewVerdict.passed.value,
               "engine": self.job.dispatch_payload["mesh_engine"]}
        assert FR.review_outcome_of(got) == "passed"
        return got

    def kind(self, mp):
        from meshpipeline.engines import cfd_engineer as CE
        from meshpipeline.engines import fea_engineer as FE
        run = self
        if self.flow:
            # (its delivery writes no files, so the checks of a delivery have nothing to read here)
            from meshpipeline.pipeline import delivery_checks as DC
            mp.setattr(DC.DeliveryChecks, "_rows", lambda *_a, **_k: [])
        if not self.flow:
            class Fea(FE.EngineerJob):
                def route(self, cad, k, **kw):
                    return run.route(cad, k)
            return Fea()

        class Cfd(CE.CfdJob):
            # (gmsh stands in for the hex core: its build, its scene and its files; everything else is the CFD job's own)
            stage = FE.EngineerJob.stage
            prepare = FE.EngineerJob.prepare
            staged = FE.EngineerJob.staged
            to_metres = FE.EngineerJob.to_metres

            def route(self, cad, k, **kw):
                return run.route(cad, k)

            def deliver(self, *a, **k):
                return None
        return Cfd()

    # ------------------------------------------------------------------------------------------ a message at a moment
    @contextlib.contextmanager
    def ledger(self):
        from meshpipeline.application import build_ledger as BL
        was = BL.use(self)
        try:
            yield
        finally:
            BL.use(was)

    def ask(self, moment: str, words: str, *calls, running: bool = True, into: str = "next", record=None,
            first=None):
        """The chat's answer to `words` at `moment`, as application/engineer_chat._talk sets it up on another machine: the
        record from the store, the run's job when one was going. (the turn's own text, the whole conversation sent, the
        model double, the session). `record`: changes the stored record first (a part with an earlier mesh). `first`: the
        reply itself, made from the conversation it is given."""
        from meshpipeline.contracts.model_inference import is_effort_mark
        from meshpipeline.engineer import record as REC
        from meshpipeline.engineer.session import EngineerSession
        self.go(moment)
        self.chats += 1
        here = self.tmp / f"chat{self.chats}"
        REC.restore(SID, here)
        if record is not None:
            s = json.loads((here / "session.json").read_text())
            record(s)
            (here / "session.json").write_text(json.dumps(s))
        eng = Recorded([*([first] if first else []), *(reply(c) for c in calls), reply(("reply", {"message": "It is being gone over now.",
                                                                     "about_run": "question"}))])
        s = EngineerSession(here, purpose="cfd" if self.flow else "fea",
                            routes={"bodyfit" if self.flow else "gmsh": self.route(self.cad)}, engineer=eng,
                            checker=checker_passes(), session_id=SID)
        s.run_job = JOB if running else ""
        with self.ledger():
            out = asyncio.run(s.talk(words, running=running, into=into if running else ""))
        sent = [m for m in eng.requests[0][0] if not is_effort_mark(m)]
        said = sent[-1]["content"]
        text = said if isinstance(said, str) else said[0]["text"]
        return SimpleNamespace(text=text, sent=sent, eng=eng, session=s, out=out)

    def again(self, moment: str, words: str):
        """The same run's next turn, on the record its first one left (the graph gave it another attempt)."""
        from meshpipeline.contracts.model_inference import is_effort_mark
        from meshpipeline.engineer import record as REC
        from meshpipeline.engineer.session import EngineerSession
        self.go(moment)
        self.chats += 1
        here = self.tmp / f"again{self.chats}"
        REC.restore(SID, here)
        eng = Recorded([reply(("ask_user", {"question": "Which of the two do you mean?"}))])
        s = EngineerSession(here, purpose="cfd" if self.flow else "fea",
                            routes={"bodyfit" if self.flow else "gmsh": self.route(self.cad)}, engineer=eng,
                            checker=checker_passes(), session_id=SID)
        s.job_id = JOB
        with self.ledger():
            asyncio.run(s.turn(words))
        said = [m for m in eng.requests[0][0] if not is_effort_mark(m)][-1]["content"]
        return SimpleNamespace(text=said if isinstance(said, str) else said[0]["text"], session=s, eng=eng)
