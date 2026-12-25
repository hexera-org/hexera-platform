# Responsibility: The CRS v5 PRODUCT entry point - STEP in, STEP out - for `cad/repair/conservative.repair_step_file`.
# Owns: `repair_file`, `V5Run`, `V5Unavailable`.
# Boundaries: no OCCT here: every kernel call goes through `WorkerPool.call`. It composes the shipped pieces in the
#             order the evaluation's v5 arm does (devtools/validation/v4_eval/arms.py `_v5_arm`, the reference): read,
#             size the part, judge the input, staged healer + confirmation, `loop.repair_v5` with the v4 AI search as
#             its broader repair, the delivery gate and catastrophic-loss guard, then write. It never decides whether a
#             job should be repaired, never uploads, never records an attempt.
# Collaborates with: repair_v5/result.py (the contract), repair_v5/events.py (progress), settings/cad_repair.py.
"""CRS v5 on the product path."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field, is_dataclass, replace
from pathlib import Path
from typing import Any

from meshpipeline.cad.repair import gap_close as GC
from meshpipeline.cad.repair.result import CrsResult, ProgressMapper, from_crs

#: the AI proposer's model rounds per file in the broader repair (as measured: run_arm.py `--max-turns` default)
#: raised 3x by owner rule 2026-12-02 (was 12)
MAX_TURNS = 36
#: the broader repair's applied-op budget (evalspec.Budget.ops, as measured)
#: raised 3x by owner rule 2026-12-02 (was 60)
SEARCH_OPS = 180
#: raised 3x by owner rule 2026-12-02 (was 300.0)
READ_TIMEOUT_S = 900.0
WRITE_TIMEOUT_S = 120.0
#: seconds of the file wall kept back for the STEP write and the teardown
WRITE_RESERVE_S = 30.0


class CrsUnavailable(RuntimeError):
    """CRS could not run or could not measure this file (pool, reader, checker, forced failure)."""


#: Legacy boundary alias.
V5Unavailable = CrsUnavailable


@dataclass
class CrsRun:
    """One CRS file run. `delivered`: the repaired STEP is at `dest`; otherwise the upload's bytes are."""

    delivered: bool
    result: CrsResult
    #: the full technical trace for admin views: the readable lines, match counts, per-phase numbers, spend split
    trace: dict[str, Any] = field(default_factory=dict)
    #: every plain progress event the run produced, in order
    progress: list[dict[str, Any]] = field(default_factory=list)


#: Legacy boundary alias.
V5Run = CrsRun


def _workers() -> int:
    return max(1, min(4, os.cpu_count() or 1))


def _route() -> str:
    from meshpipeline.contracts.model_inference import REPAIR_V4_PROPOSE_ROUTES

    return REPAIR_V4_PROPOSE_ROUTES[0]


def _preflight() -> float:
    """The run's model cap, or `CrsUnavailable` (the verification hook, or a cap above the hard ceiling)."""
    import meshpipeline.settings.cad_repair as rcfg
    from meshpipeline.cad.repair.proposer import FILE_USD_CEILING

    if rcfg.crs_force_fail():
        raise CrsUnavailable("CRS_FORCE_FAIL is set: CRS refused this run on purpose (verification hook)")
    cap = float(rcfg.CRS_FILE_USD_CAP)
    if not (0 < cap <= FILE_USD_CEILING):
        raise CrsUnavailable(f"CRS_FILE_USD_CAP={cap!r} is outside (0, {FILE_USD_CEILING}]")
    return cap


def _daemonic() -> bool:
    import multiprocessing

    return bool(multiprocessing.current_process().daemon)


def repair_file(source: str | Path, dest: str | Path, *, deadline_s: float, choice: str = "meshing",
                auto_accept_mm: float | None = None, on_progress: Callable[[dict[str, Any]], None] | None = None,
                clock: Callable[[], float] = time.monotonic) -> CrsRun:
    """Repair the STEP at `source` into `dest` with CRS before the monotonic `deadline_s`. Raises `CrsUnavailable`
    when it could not measure the file. On a return, `dest` holds either the repaired STEP or the upload's bytes.

    From a daemonic process (Celery prefork child), the run executes in `runtime/crs_child.py`; otherwise in-process."""
    _preflight()
    if _daemonic():
        return _repair_in_child(source, dest, deadline_s=deadline_s, choice=choice, auto_accept_mm=auto_accept_mm,
                                on_progress=on_progress, clock=clock)
    return repair_in_process(source, dest, deadline_s=deadline_s, choice=choice, auto_accept_mm=auto_accept_mm,
                             on_progress=on_progress, clock=clock)


#: seconds past the run's own deadline before the child is killed (it stops itself at the deadline; this is the net)
CHILD_GRACE_S = 120.0


def _repair_in_child(source: str | Path, dest: str | Path, *, deadline_s: float, choice: str,
                     auto_accept_mm: float | None, on_progress: Callable[[dict[str, Any]], None] | None,
                     clock: Callable[[], float]) -> CrsRun:
    import json
    import os
    import signal
    import subprocess
    import sys

    from meshpipeline.cad.repair import events as EV
    from meshpipeline.settings.env import child_environment

    mapper = ProgressMapper()
    with tempfile.TemporaryDirectory(prefix="crs-child-") as work:
        result_path = os.path.join(work, "result.json")
        events_path = EV.log_path() or os.path.join(work, "events.jsonl")
        offset = os.path.getsize(events_path) if os.path.exists(events_path) else 0
        env = child_environment(CRS_EVENT_LOG=events_path, CRS_V5_EVENT_LOG=events_path)
        env.setdefault("CRS_EVENT_STDOUT", "0")
        env.setdefault("CRS_V5_EVENT_STDOUT", "0")
        left = max(1.0, deadline_s - clock())
        cmd = [sys.executable, "-m", "meshpipeline.runtime.crs_child", str(source), str(dest), result_path,
               f"{left:.1f}", choice, "none" if auto_accept_mm is None else str(auto_accept_mm)]
        proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                start_new_session=True)

        def drain() -> None:
            nonlocal offset
            if not os.path.exists(events_path):
                return
            with open(events_path, "rb") as fh:
                fh.seek(offset)
                chunk = fh.read()
            cut = chunk.rfind(b"\n") + 1
            offset += cut
            for line in chunk[:cut].splitlines():
                try:
                    rec = json.loads(line)
                    got = mapper(rec)
                except ValueError:
                    continue
                EV.forward(rec)
                if got is not None and on_progress is not None:
                    try:
                        on_progress(got)
                    except Exception:  # noqa: BLE001 - a progress line never breaks the run
                        pass

        killed = False
        while proc.poll() is None:
            drain()
            if clock() > deadline_s + CHILD_GRACE_S:
                os.killpg(proc.pid, signal.SIGKILL)
                killed = True
                break
            time.sleep(1.0)
        proc.wait()
        drain()
        stderr = (proc.stderr.read() if proc.stderr is not None else b"").decode("utf-8", "replace")[-1500:]
        if killed:
            raise CrsUnavailable(f"the CRS run outlived its deadline by {CHILD_GRACE_S:.0f} s and was stopped")
        try:
            with open(result_path, encoding="utf-8") as fh:
                out = json.load(fh)
        except (OSError, ValueError) as exc:
            raise CrsUnavailable(f"the CRS child left no result (exit {proc.returncode}): {stderr.strip()[-500:]}") \
                from exc
    if "error" in out:
        raise CrsUnavailable(f"the CRS child failed: {out['error']}")
    return CrsRun(delivered=bool(out["delivered"]), result=CrsResult.from_dict(out["result"]),
                  trace=dict(out.get("trace") or {}), progress=list(out.get("progress") or mapper.seen))


def repair_in_process(source: str | Path, dest: str | Path, *, deadline_s: float, choice: str = "meshing",
                      auto_accept_mm: float | None = None,
                      on_progress: Callable[[dict[str, Any]], None] | None = None,
                      clock: Callable[[], float] = time.monotonic) -> CrsRun:
    """`repair_file` in THIS process (it must be allowed to start the kernel pool's worker processes)."""
    from meshpipeline.cad.repair import events as EV
    from meshpipeline.cad.repair.verdict import wall
    from meshpipeline.cad.repair.worker_pool import WorkerPool

    cap = _preflight()
    source, dest = str(source), str(dest)
    digest = hashlib.sha256(Path(source).read_bytes()).hexdigest()
    mapper = ProgressMapper()

    def listen(rec: dict[str, Any]) -> None:
        got = mapper(rec)
        if got is not None and on_progress is not None:
            on_progress(got)

    EV.add_listener(listen)
    EV.file_start(digest, Path(source).name, arm="crs_product")
    wall.set_file_deadline(deadline_s - WRITE_RESERVE_S)
    t0 = clock()
    try:
        try:
            pool = WorkerPool(_workers())
        except Exception as exc:  # noqa: BLE001 - no pool is our failure, whatever its type
            raise CrsUnavailable(f"the worker pool could not start: {type(exc).__name__}: {exc}") from exc
        try:
            with tempfile.TemporaryDirectory(prefix="crs-run-") as work:
                run = _run(pool, source, dest, work, digest=digest, deadline_s=deadline_s, cap=cap, choice=choice,
                           auto_accept_mm=auto_accept_mm, clock=clock, t0=t0)
        finally:
            pool.close()
        EV.emit("crs_done", fixed=run.result.fixed, total=len(run.result.problems), outcome=run.result.outcome)
        EV.file_end("delivered" if run.delivered else "passthrough", outcome=run.result.outcome)
        run.progress = list(mapper.seen)
        return run
    except BaseException as exc:
        EV.failure("crs_failed", exc)
        EV.file_end("error", reason=f"{type(exc).__name__}", severity="ERROR")
        raise
    finally:
        wall.set_file_deadline(None)
        EV.remove_listener(listen)


def _run(pool: Any, source: str, dest: str, work: str, *, digest: str, deadline_s: float, cap: float, choice: str,
         auto_accept_mm: float | None, clock: Callable[[], float], t0: float) -> CrsRun:
    from types import SimpleNamespace

    import meshpipeline.settings.cad_repair as rcfg
    from meshpipeline.cad.repair import events as EV
    from meshpipeline.cad.repair import search as S
    from meshpipeline.cad.repair import tournament as T
    from meshpipeline.cad.repair import verifier as V
    from meshpipeline.cad.repair.agent_entrants import AgentSource
    from meshpipeline.cad.repair.describe_ai import FileDescriber
    from meshpipeline.cad.repair.limits import PRODUCT_DELIVER_TIMEOUT_S, budget_scale
    from meshpipeline.cad.repair.loop import HEAL_SHARE, deliver_reserve_s, repair_loop
    from meshpipeline.cad.repair.loss import check_loss
    from meshpipeline.cad.repair.model_ledger import WaveLedger
    from meshpipeline.cad.repair.stages import confirm_staged, run_staged
    from meshpipeline.cad.repair.trace import Trace
    from meshpipeline.cad.repair.verdict import wall
    from meshpipeline.cad.repair.verdict.assemble import (
        InconclusiveVerdict,
        adaptive_cheap_members,
        bound_score,
        set_evidence_order,
    )
    from meshpipeline.cad.repair.verdict.same_part import same_part
    from meshpipeline.cad.repair.verdict.valid import CheckerUnavailable
    from meshpipeline.cad.repair.workspace import Workspace

    EV.emit("crs_start")
    EV.enter("read")
    read = pool.call("read_step_xcaf", {"path": source, "brep_out": str(Path(work) / "input.brep")},
                     timeout_s=max(1.0, min(READ_TIMEOUT_S, deadline_s - clock())))
    if not read.ok or read.value is None:
        raise CrsUnavailable(f"the STEP reader could not read the file ({read.status}: {read.error})")
    doc = read.value
    try:
        ws = Workspace.from_brep(pool, doc["brep"], doc.get("labels") or {})
    except RuntimeError as exc:
        raise CrsUnavailable(f"the part could not be indexed: {exc}") from exc
    names = [str(sid) for sid in (getattr(ws, "ids", None) or ())]
    faces, solids = sum(n.startswith("F") for n in names), sum(n.startswith("B") for n in names)
    scale = budget_scale(faces or None, solids or None)
    wall.set_member_scale(scale)
    EV.set_context(part_faces=faces, part_solids=solids, budget_scale=scale)
    try:
        h_mm = S.h_mm_for(pool, ws)
        judge = S.default_judge(h_mm=h_mm)
        EV.enter("input_verdict")
        t_in = clock()
        # the FINAL verdict (`search.final_of`): in `product` mode Hexera's own mesh pass decides whether the input is
        # already fine (then it passes through untouched); the search later ranks with the cheap proxy only
        v_in = S.final_of(judge)(pool, ws, source)
        took_in = clock() - t_in
        if getattr(v_in, "inconclusive", False):
            raise InconclusiveVerdict("the input could not be measured")
    except (CheckerUnavailable, InconclusiveVerdict) as exc:
        raise CrsUnavailable(f"the checker could not measure the input ({type(exc).__name__}: {exc})") from exc
    set_evidence_order(v_in)
    trace = Trace()
    trace.record("start", arm="crs_product")
    base_trace: dict[str, Any] = {"engine": "crs", "h_mm": h_mm, "part_faces": faces, "part_solids": solids,
                                  "budget_scale": scale, "input_clean": bool(v_in.clean)}

    def passthrough(why: str) -> CrsRun:
        shutil.copyfile(source, dest)
        result = from_crs(choice=choice, input_verdict=v_in, final_verdict=v_in, delivered=False, history=(),
                          matches=(), seconds=clock() - t0, spend_usd=0.0, auto_accept_mm=auto_accept_mm)
        return CrsRun(delivered=False, result=result, trace={**base_trace, "why": why})

    try:
        if v_in.clean:
            return passthrough("the input is already clean: nothing to repair")
        blind = target_blind(v_in)
        if blind and not target_bridgeable(v_in, solids=solids):
            return passthrough("Hexera's mesh pass refuses the input but the cheap checks the repair ranks with pass "
                               "it and layer 1 finds nothing: nothing to aim a repair at")
        file_wall = max(0.0, deadline_s - t0)
        proxy_in = _proxy_full_verdict(v_in)
        start_verdict: Any = proxy_in
        if getattr(v_in, "out_of_scope", False):
            start = ws                    # an unbounded input skips the staged healer (repair_v4 lane C9)
        else:
            EV.enter("heal")
            staged = run_staged(pool, ws, cheap_members=adaptive_cheap_members(v_in), budget_s=HEAL_SHARE * file_wall,
                                baseline_verdict=proxy_in)
            EV.enter("heal_confirm")
            conf = confirm_staged(pool, ws, staged, full=lambda w: judge.full(pool, w, source), input_verdict=v_in)
            start = staged.ws
            if conf.verdict is not None:
                start_verdict = conf.verdict
            elif start.brep_path == ws.brep_path:
                start_verdict = proxy_in
            else:
                start_verdict = None
        if blind and start_verdict is not None and is_dataclass(start_verdict) and not isinstance(start_verdict, type):
            # Carry `v_in.target` into the class loop's start verdict with `clean=False` so round 1 runs the conformal
            # pass and aims at any failure coordinates `product_fea` reported rather than exiting immediately on proxy pass.
            start_verdict = replace(start_verdict, target=v_in.target, clean=False)
        route = _route()
        # THE FILE'S MODEL BUDGET (owner, 2026-12-02): $2-5 by part complexity, never above the run's cap; the search
        # spends all of it but the verifier's reserve, so the verifier always has room for its one call
        budget = V.file_budget_usd(bodies=solids or None, faces=faces or None, defects=V.defect_count(v_in),
                                   ceiling_usd=cap)
        search_cap = V.search_cap_usd(budget)
        ledger = WaveLedger.for_file(budget)
        job_id = f"crs:{digest[:12]}"
        searches: list[dict[str, Any]] = []

        def fallback(best: Any, start_verdict: Any, left_s: float) -> Any:
            # A PROCESS WITHOUT A MODEL ROUTER STILL REPAIRS. model_inference.router_installed() is the
            # contract's own answer to "may this process ask a model" - "a run's own process may have none:
            # it then asks no model" - and the search_ai arm asks for the route's prices while it is being
            # built, so on a routerless process it raised ModelInferenceError from inside repair_loop's
            # fallback and took the whole repair down with it. The deterministic sweep needs no model, so
            # that is the arm to take: the file is still repaired, with the AI arm simply absent. Found by
            # release validation, which runs the native tier with no router configured.
            from meshpipeline.contracts.model_inference import router_installed

            arm = "search_ai" if router_installed() else "search_det"
            generators, proposer = S.arm_generators(
                arm, route=route, ledger=ledger, max_turns=MAX_TURNS, usd_ceiling=search_cap, file_id=digest,
                job_id=job_id)
            sbudget = S.Budget(wall_s=left_s, ops=SEARCH_OPS, model_calls=MAX_TURNS, model_usd=search_cap)
            # lane F: the start's verdict the loop already has, so the search does not mesh it again (later, and
            # clipped harder: measured, an inconclusive re-judge there lost 5 of 7 files to `checker_failed`)
            result = S.search(pool, best, source, generators, sbudget, workers=_workers(), judge=judge, h_mm=h_mm,
                              clock=clock, start_verdict=start_verdict)
            searches.append({"reason": getattr(result, "reason", None), "clean": bool(getattr(result, "clean", False)),
                             "model_unavailable": bool(proposer is not None and proposer.model_unavailable)})
            return result

        agent = (AgentSource(pool=pool, ledger=ledger, file_id=digest, route=route, job_id=job_id,
                             file_cap_usd=search_cap, trace=trace) if rcfg.CRS_AGENT else None)
        describe = FileDescriber(ledger, digest, route, search_cap)
        # the reserve has to hold the HANDOFF pass itself (`limits.deliver_reserve_s`), not just the delivery's
        # bookkeeping: in `product` mode the delivered output is judged by Hexera's own pass on its own budget
        # (`target_mode` is always product, and even a target-blind file runs the pass at the safety gate below)
        reserve = deliver_reserve_s(took_in, scale, file_wall_s=file_wall,
                                    target_pass_s=PRODUCT_DELIVER_TIMEOUT_S * scale)
        wall.set_file_reserve(reserve)   # lane F: a full-limit re-run of a clipped member never takes the delivery's
        outcome = repair_loop(pool, start, source, judge=judge, sites_of=judge.sites, h_mm=h_mm,
                              wall_s=float(rcfg.CRS_SEARCH_WALL_S) * scale,
                              fallback=fallback if (rcfg.CRS_FALLBACK and not blind) else None,
                              clock=clock, trace=trace,
                              sources=(*T.DEFAULT_SOURCES, *((agent,) if agent is not None else ())),
                              ai_describe=describe, reserve_s=reserve, start_verdict=start_verdict)
        changed = outcome.best.brep_path != ws.brep_path
        EV.enter("deliver", changed=changed, **EV.NO_DEFECT)
        loss = check_loss(pool, ws.brep_path, outcome.best.brep_path, union=True) if changed else None
        stand_in: Any = SimpleNamespace(changed=changed, best=outcome.best, best_verdict=outcome.verdict)
        # lane F: the class loop may keep a state whose last verdict was inconclusive but strictly better on the
        # members that finished; the gate ranks it by what it measured (`bound_score`), and the delivery re-judges it
        delivered = S.deliverable(stand_in, v_in, loss=loss, score_fn=bound_score)
        # THE HANDOFF: the delivered output's pass is the one whose answer the customer gets, so it runs on
        # `limits.PRODUCT_DELIVER_TIMEOUT_S` rather than the input's short budget (`product_member.product_timeout_s`)
        with wall.delivering_pass():
            out_v = v_in if delivered is None else S.final_of(judge)(pool, delivered, source)
            if blind and delivered is not None and not getattr(out_v, "clean", False):
                # Target-blind safety gate: never deliver an edit unless `product_fea` itself confirms it now meshes.
                delivered, out_v = None, v_in
        # CRS rule 3: the metric half of "still the same part" on what is delivered (the verifier decides on top of
        # it); the destroyed-part signal is one of its metrics and no longer refuses the delivery
        sp = (same_part(getattr(out_v, "faithful", None), loss, delivered.history,
                        part_diag_mm=getattr(delivered, "part_diag_mm", None))
              if delivered is not None else None)
        judgment = None
        if delivered is not None:
            staging = str(Path(work) / "out.step")
            written = pool.call("write_step_xcaf",
                                {"brep": delivered.brep_path, "labels": delivered.labels,
                                 "units": doc.get("units", "mm"), "assembly_ids": doc.get("assembly_ids", []),
                                 "path": staging},
                                timeout_s=max(1.0, min(WRITE_TIMEOUT_S, deadline_s - clock())))
            if not written.ok:
                raise CrsUnavailable(f"the repaired STEP could not be written ({written.status}: {written.error})")
            # THE VERIFIER, once, on the final output only (plan 2026-12-02 section 4): it wins over the metrics
            judgment = _verify(source, delivered, out_v, loss, sp, staging, outcome=outcome, ledger=ledger,
                               digest=digest, budget=budget, route=route, job_id=job_id,
                               time_left_s=deadline_s - clock() - WRITE_RESERVE_S)
            shutil.move(staging, dest)
        else:
            shutil.copyfile(source, dest)
        spend = float(ledger.file_spent_usd(digest))
        # CHANGE AND REPORT (owner, 2026-12-04): what the delivered output changed and whether it is still the same
        # part, for the admin run log (`v5_change_report`) and the customer's report (`RepairResultV5.changes`)
        changes = _change_report(delivered, out_v, sp, judgment)
        result = from_crs(choice=choice, input_verdict=v_in, final_verdict=out_v, delivered=delivered is not None,
                         history=outcome.seq.counters.history, matches=outcome.matches.records,
                         seconds=clock() - t0, spend_usd=spend, auto_accept_mm=auto_accept_mm,
                         gap_closed=delivered is not None and GC.closed_any(delivered.history),
                         gap_opened=delivered is not None and GC.opened_any(delivered.history),
                         wall_thickened=delivered is not None and GC.thickened_any(delivered.history), same_part=sp,
                         summary=judgment.customer_summary if judgment is not None else "",
                         changes_significant=bool(judgment is not None and judgment.changes_significant),
                         verifier_decided=bool(judgment is not None and judgment.decided_by == "verifier"),
                         change_report=changes)
        admin = {**base_trace,
                 "lines": outcome.lines()[:400],
                 "matches": outcome.matches.counts(),
                 "counters": outcome.seq.counters.row(),
                 "fallback": {"ran": outcome.fallback is not None, "why": outcome.fallback_why,
                              "improved": bool(outcome.fallback_improved), "searches": searches},
                 "loss": loss.row() if loss is not None else None,
                 "same_part": sp.row() if sp is not None else None,
                 "verifier": judgment.row() if judgment is not None else None,
                 "change_report": changes,
                 "spend_usd": {"file": round(spend, 5), "cap": cap, "budget": budget, "search_cap": search_cap,
                               "verifier": (round(judgment.verdict.cost_usd, 5)
                                            if judgment is not None and judgment.verdict is not None
                                            and not judgment.cached else 0.0),
                               "agent": round(agent.spent_usd, 5) if agent is not None else None,
                               "describe": round(describe.spent_usd, 5)},
                 "output_clean": bool(getattr(out_v, "clean", False)),
                 # THE KEPT EDITS: how many operations the delivered state holds (0 when nothing was delivered). The
                 # seam reports it as the `operations_kept` measurement that the hand-back summary, the attempt log
                 # and review minting read; until it was carried here every CRS repair read as 0 kept.
                 "operations_kept": len(getattr(delivered, "history", None) or ()) if delivered is not None else 0}
        return CrsRun(delivered=delivered is not None, result=result, trace=admin)
    except (CheckerUnavailable, InconclusiveVerdict) as exc:
        raise CrsUnavailable(f"the checker could not run ({type(exc).__name__}: {exc})") from exc
    finally:
        set_evidence_order(None)
        wall.set_file_reserve(None)


def _proxy_full_verdict(v_in: Any) -> Any:
    """Turn the input's FINAL verdict (`v_in`) into a proxy-only FULL verdict for `run_staged` and `repair_v5` so the
    unchanged input is not re-meshed by `gmsh_prod` and layer 1 after `judge.final` already measured it. Returns None
    when `v_in` has no usable proxy panel or any proxy member failed for infrastructure reasons."""
    from meshpipeline.cad.repair.verdict.assemble import clean_of, is_infrastructure_failure

    panel = list(getattr(v_in, "panel", None) or ())
    valid = getattr(v_in, "valid", None)
    if not panel or valid is None or any(is_infrastructure_failure(r) for r in panel):
        return None
    if not is_dataclass(v_in) or isinstance(v_in, type):
        return None
    faithful = getattr(v_in, "faithful", None)
    return replace(
        v_in,
        tier="full",
        inconclusive=False,
        target=None,
        diagnostics=[],
        clean=clean_of(tier="full", inconclusive=False, valid=valid, panel=panel, faithful=faithful),
    )


def target_blind(v_in: Any) -> bool:
    """`product` mode: the input's FINAL verdict says Hexera's mesh pass refuses it (`Verdict.target` did not pass),
    while layer 1 finds it valid and every member the search ranks with (`Verdict.panel`, the proxy) passes. Pure."""
    target = getattr(v_in, "target", None)
    panel = list(getattr(v_in, "panel", None) or ())
    return (target is not None and str(getattr(target, "status", "")) != "pass"
            and bool(getattr(getattr(v_in, "valid", None), "ok", False))
            and bool(panel) and all(str(getattr(m, "status", "")) == "pass" for m in panel))


def target_bridgeable(v_in: Any, *, solids: int = 1) -> bool:
    """Whether a `target_blind` input still has actionable geometric signal for a targeted bridge attempt (validated by
    `product_fea` before delivery): located failure points from `product_fea`, a multi-body assembly (where
    `product_fea` runs bonded assembly prep that `ConformalPass` + `run_staged` can repair), or layer-1 soft findings."""
    from meshpipeline.cad.repair.verdict.product_member import PLAN_FAILED_KIND

    if not target_blind(v_in):
        return False
    target = getattr(v_in, "target", None)
    if str(getattr(target, "status", "")) != "fail" or getattr(target, "error_kind", None) == PLAN_FAILED_KIND:
        return False
    has_located = bool(getattr(target, "located", None))
    has_soft = bool(getattr(getattr(v_in, "valid", None), "soft", None))
    return has_located or solids > 1 or has_soft


def _change_report(delivered: Any, out_v: Any, sp: Any, judgment: Any) -> dict[str, Any] | None:
    """`change_report.build` on the delivered output, logged as the `v5_change_report` event the run log relays to
    the admin view (WARNING when a clean output is delivered that is not the same part). None when nothing was
    delivered. Never raises: a report that cannot be built costs the customer nothing but the report."""
    from meshpipeline.cad.repair import change_report as CR
    from meshpipeline.cad.repair import events as EV

    if delivered is None:
        return None
    try:
        faithful = getattr(out_v, "faithful", None)
        report = CR.build(same_part_row=sp.row() if sp is not None else None,
                          verifier_row=judgment.row() if judgment is not None else None, delivered=True,
                          clean=bool(getattr(out_v, "clean", False)),
                          ops=[str(getattr(d, "op", "") or "") for d in getattr(delivered, "history", None) or ()],
                          max_change_mm=getattr(faithful, "max_dev_mm", None),
                          volume_ratio=getattr(faithful, "volume_ratio", None),
                          bbox_ratio=getattr(faithful, "bbox_ratio", None),
                          bodies_before=getattr(faithful, "bodies_before", None),
                          bodies_after=getattr(faithful, "bodies_after", None))
    except Exception as exc:  # noqa: BLE001
        EV.failure("v5_change_report_failed", exc, severity="WARNING")
        return None
    EV.emit("v5_change_report", severity="WARNING" if report["outcome"] == CR.DELIVERED_WITH_CHANGE else "INFO",
            **report)
    return report


def _verify(source: str, delivered: Any, out_v: Any, loss: Any, sp: Any, step_path: str, *, outcome: Any, ledger: Any,
            digest: str, budget: float, route: str, job_id: str, time_left_s: float) -> Any:
    """The verifier's `Judgment` of the delivered output written at `step_path` (`verifier.judge_delivery`, which
    logs it as the `v5_verifier` event the job's run log relays to the admin view). Never raises."""
    from meshpipeline.cad.repair import verifier as V

    return V.judge_delivery(input_path=source, output_path=step_path, delivered=delivered, out_v=out_v, loss=loss,
                            same_part_result=sp,
                            matches=outcome.matches.records, history=outcome.seq.counters.history, ledger=ledger,
                            file_id=digest, budget_usd=budget, route=route, job_id=job_id, time_left_s=time_left_s)


__all__ = ["CrsRun", "CrsUnavailable", "V5Run", "V5Unavailable", "repair_file", "repair_in_process"]
