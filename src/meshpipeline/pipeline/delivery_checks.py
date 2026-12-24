# Responsibility: THE CHECKS A FINISHED MESH IS HELD TO, written once (Areen's pipeline, step 8): the engine's declared gates,
#   the part's true size and the trial solve. Opus reads every miss with the build that has it, while it can still fix it
#   (DeliveryChecks); pipeline/executor runs the same functions once more on what is delivered, as the last rail.
# Owns: the gates' context, every gate's answer (not only the first refusal), the trial solve, a build laid out as its
#   delivery leaves it, and the row a miss is told with.
# Boundaries: no bar of its own (each gate's, contracts/true_size's, the engine's solvability stage's) and no way out: a row
#   is what was measured and where, never what to do about it.
# Collaborates with: pipeline/executor.py, engines/fea_engineer.drive_with and application/study_workers (a run's, a study's
#   and a family's builds), engineer/session.py (_final_misses, _checked_for_delivery).
from __future__ import annotations

import copy
import hashlib
import importlib
import importlib.util
import json
import logging
import shutil
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from meshpipeline.engineer.ready_mesh import SAID_ONLY

logger = logging.getLogger(__name__)

#: the folder a build is laid out in while it is checked, beside the build; gone afterwards
CHECKED_IN = "_checked"
#: a row's own mark: the check it comes from (a route's own rows carry none)
CHECK = "check"
#: a build's checks that measure nothing on a mesh of its kind, with why (its record's key)
UNJUDGED = "checks_not_judged"
#: on a build whose delivery checks wait for Opus's decision to deliver it (DeliveryChecks.waits)
WAITING = "checks_wait_for_delivery"
#: the trial solve and the part's size, by the names pipeline/executor refuses a mesh with
SOLVE, TRUE_SIZE, FINALIZE = "solvability", "true_size", "finalize"
#: what the checks that are no gate of an engine prove, in the user's words
PROVES = {SOLVE: "A solver run on this mesh converges", TRUE_SIZE: "The mesh is the size of your part",
          FINALIZE: "The mesh's files are complete and its numbers were measured"}
#: the engine an FEA mesh is finalized and checked as
FEA_ENGINE = "gmsh"
#: (measured, bar, how they compare) as the gates name them in their facts
_NUMBERS = (("cells_across", "needed", ">="), ("cells", "limit", "<="), ("coverage_pct", "needed_pct", ">="))


# ---------------------------------------------------------------------------------------- one implementation of each check
def openings_of(state: Mapping[str, Any], workspace: Any) -> dict[str, Any]:
    """The run's state with the openings Opus put it on, when it changed them (engines/openings_set)."""
    from meshpipeline.engines import openings_set
    opened = openings_set.read(str(workspace or ""))
    return dict(state) if opened is None else {**state, "intake_patches": opened}


def gate_ctx(state: Mapping[str, Any], workspace: Any, engine: str = "") -> Any:
    """What an engine's gates read of a run."""
    from meshpipeline.cad.fluid_passages import openings_not_meshed
    from meshpipeline.engines.gates import GateCtx
    # INS-40: the openings the staging left unmeshed (a cavity no inlet opens into) were told before meshing;
    # the gates hold the mesh to the openings it was built for, and the verdict tells the rest (VER-13)
    told = openings_not_meshed(workspace)
    return GateCtx(workspace=Path(workspace), engine=engine or str(state.get("engine") or ""),
                   domain=str(state.get("domain") or ""),
                   intake_patches=[p for p in state.get("intake_patches") or []
                                   if not (isinstance(p, dict) and str(p.get("name")) in told)],
                   engine_params=state.get("engine_params") or {})


@dataclass
class Solve:
    """What the trial solve said: ok None where the engine has no such stage or nothing could be solved."""

    ok: bool | None
    said: str = ""
    facts: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    #: only the count of connected regions was made (a mesh over one job's cell limit)
    regions_only: bool = False


def kept_solves(workspace: Any) -> Path | None:
    """Where the trial solves of a run's builds are kept, by the run's workspace: Opus's session folder, or None."""
    from meshpipeline.engines.fea_engineer import ENGINEER_DIR
    here = Path(str(workspace or "")) / ENGINEER_DIR
    return here if workspace and here.is_dir() else None


def has_trial_solve(engine: str) -> bool:
    """Whether this mesher's meshes are tried in a solve of the flow's pressure at all. An FEA solid is not: every element
    valid and above the floor is what its solve needs, and that is measured on its own."""
    return bool(engine) and importlib.util.find_spec(f"meshpipeline.engines.{engine}.solvability") is not None


def solved_on(workspace: Any, engine: str, over_limit: bool = False) -> str:
    """WHAT A TRIAL SOLVE IS MADE ON, by content: the mesh's own files, the case's settings, how many passages it was meshed
    as, and the solve's own numbers (its tolerance, its most steps). "" when it cannot be read: the solve is then made."""
    from meshpipeline.cad.fluid_passages import passages_side_by_side
    ws, h = Path(workspace), hashlib.blake2b(digest_size=16)
    try:
        solver = vars(importlib.import_module(f"meshpipeline.engines.{engine}.solvability"))
        settings = {k: v for k, v in solver.items() if k.isupper() and isinstance(v, int | float | str)}
        h.update(json.dumps([engine, bool(over_limit), passages_side_by_side(ws), settings], sort_keys=True).encode())
        mesh = ws / "constant" / "polyMesh"
        for f in sorted(p for d in (mesh, ws / "system") if d.is_dir() for p in d.iterdir() if p.is_file()):
            h.update(f"\n{f.relative_to(ws).as_posix()} {f.stat().st_size}\n".encode())
            with open(f, "rb") as fh:
                while block := fh.read(1 << 24):
                    h.update(block)
        return h.hexdigest() if (mesh / "owner").is_file() else ""
    except (ImportError, OSError, TypeError, ValueError):
        logger.warning("the trial solve's mesh could not be named - it is solved", exc_info=True)
        return ""


def _solve_kept(path: Path, on: str) -> Solve | None:
    """The answer kept for this very mesh; None when there is none, or it is not whole: the solve is then made."""
    try:
        was = json.loads(path.read_text(encoding="utf-8"))
        if was["on"] == on and isinstance(was["ok"], bool):
            return Solve(was["ok"], str(was["said"]), dict(was["facts"]), dict(was["metrics"]), bool(was["regions_only"]))
    except FileNotFoundError:
        return None
    except (OSError, KeyError, TypeError, ValueError):
        logger.warning("a kept trial solve could not be read - it is made again", exc_info=True)
    return None


def trial_solve(workspace: Any, stage: Callable[..., Any], *, over_limit: bool = False,
                metrics: dict[str, Any] | None = None, engine: str = "", kept_in: Path | None = None) -> Solve:
    """THE TRIAL SOLVE, made once on one mesh (it takes minutes on a large one): `kept_in` is where its answer is kept, with
    what it was made on (solved_on). The same mesh with the same settings takes that answer; anything else is solved. Only an
    answer the solver itself gave is kept, never a solve that could not run."""
    on = solved_on(workspace, engine, over_limit) if kept_in is not None and has_trial_solve(engine) else ""
    path = Path(kept_in or "") / f"trial_solve_{on}.json"
    if on and (was := _solve_kept(path, on)) is not None:
        logger.info("the trial solve of this very mesh is kept (%s) - not made again", path.name)
        (metrics if metrics is not None else {}).update(was.metrics)
        return was
    got = _solve_now(workspace, stage, over_limit=over_limit, metrics=metrics)
    if on and got.ok is not None and (got.regions_only or got.metrics.get("residual") is not None):
        try:
            path.write_text(json.dumps({"on": on, "ok": got.ok, "said": got.said, "facts": got.facts, "metrics": got.metrics,
                                        "regions_only": got.regions_only}, default=float), encoding="utf-8")
        except (OSError, TypeError, ValueError):
            logger.warning("the trial solve's answer was not kept", exc_info=True)
    return got


def _solve_now(workspace: Any, stage: Callable[..., Any], *, over_limit: bool, metrics: dict[str, Any] | None) -> Solve:
    """The pressure equation solved on a flow mesh (`stage`: the engine's own check_solvability). OVER ONE JOB'S CELL LIMIT
    (LAD-cfd-4) its matrix would outgrow the worker, so the mesh's connected regions are counted instead: a pocket no flow
    reaches is what the solve would catch that checkMesh does not. Raises what the stage raises."""
    ws, kept = Path(workspace), metrics if metrics is not None else {}
    if over_limit:
        if not (ws / "constant" / "polyMesh" / "owner").exists():
            return Solve(None, metrics=kept, regions_only=True)
        from meshpipeline.engines.snappy.solvability import check_connected
        try:
            ok, said = check_connected(ws)
        except MemoryError:
            logger.warning("the region count ran out of memory - passing on checkMesh's fatal list")
            return Solve(None, metrics=kept, regions_only=True)
        return Solve(ok, str(said), {} if ok else {"disconnected": str(said)[:400]}, kept, True)
    got = stage(ws, kept)
    if got is None:
        return Solve(None, metrics=kept)
    said = str(got[1] or "")
    # (its first sentence is what it found; the rest is an older builder's advice)
    return Solve(bool(got[0]), said, {} if got[0] else {**kept, "said": said.split("] ", 1)[-1].split(". ")[0][:400]}, kept)


def finalized(workspace: Any, state: Mapping[str, Any], engine: str) -> dict[str, Any]:
    """The engine's own finalize on a workspace a mesh was delivered to (its manifest: what the gates read), asked as
    pipeline/executor asks it."""
    from meshpipeline.engines.runtime import get_engine
    flow = str(state.get("flow_topology") or "")
    return dict(get_engine(engine).finalize(
        str(workspace), list(state.get("intake_patches") or []), engine,
        str(state.get("domain") or "") or ("internal flow" if flow == "internal" else ""), flow == "internal",
        dict(state.get("engine_params") or {}), flow) or {})


# ------------------------------------------------------------------------------------------------- a miss as Opus reads it
def _numbers(facts: Mapping[str, Any]) -> dict[str, Any]:
    """The refusal's own number and its bar, when its facts carry them ({} else)."""
    first = next((c for c in facts.get("checks") or () if isinstance(c, Mapping)), None)
    if first is not None:
        return {"measured": first.get("measured"), "floor": first.get("threshold"), "op": first.get("op")}
    for got, bar, op in _NUMBERS:
        if isinstance(facts.get(got), (int, float)) and isinstance(facts.get(bar), (int, float)):
            return {"measured": facts[got], "floor": facts[bar], "op": op}
    ports = [m for m in facts.get("misses") or () if isinstance(m, Mapping) and isinstance(m.get("ratio"), (int, float))]
    if ports:
        worst = max(ports, key=lambda m: abs(float(m["ratio"]) - 1.0))
        return {"measured": worst["ratio"], "floor": 1.0, "op": "~"}
    return {}


def _plain(facts: Mapping[str, Any]) -> dict[str, Any]:
    """The facts as they can be kept in the record."""
    return json.loads(json.dumps(dict(facts), default=str))


def row(key: str, feedback: Any, *, proves: str = "", quality: Mapping[str, Any] | None = None,
        note: bool = False) -> dict[str, Any]:
    """One miss: the check, what was measured, and whether a valid mesh may still go out with it said (the same reading the
    executor delivers by: engine_fallback.deliverable_refusal). A gate's own text is written for an older builder and tells
    it what to do, so it is told only where the check gave no facts."""
    from meshpipeline.engines.gates import facts_of
    from meshpipeline.pipeline import engine_fallback as EF
    facts = facts_of(feedback)
    concern = None if note else EF.deliverable_refusal(key, quality, facts, proves=proves)
    c = concern or {}
    # (a concern of the check's own names the numbers; the plain one names only the check, so what the facts say goes first)
    own = c.get(EF.MEASURED_WORDS) or (c.get("words") if c.get("kind") != EF.GATE_CONCERN or facts.get("checks")
                                       or facts.get("unmeasured") else "")
    text = "" if facts or not str(feedback).strip() else str(feedback).strip().splitlines()[0].split("] ", 1)[-1]
    what = f"the check \"{proves or PROVES.get(key) or key}\" did not hold"
    # (a check that words nothing itself: its facts as they are, never only that it did not hold)
    plain = "; ".join(f"{k.replace('_', ' ')}: {json.dumps(v, default=str)}" for k, v in facts.items() if v)[:600]
    said = str(own or facts.get("detail") or facts.get("reason") or facts.get("said") or text
               or (f"{what[:1].upper()}{what[1:]} ({plain})" if plain else c.get("words") or f"{what[:1].upper()}{what[1:]}"))
    return {CHECK: key, "what": what, "words": said.rstrip(". "), **(_numbers(facts) or {"measured": None}),
            "facts": _plain(facts), "where": {}, **({SAID_ONLY: True} if note or concern is not None else {})}


def not_judged(key: str, why: str, proves: str = "") -> dict[str, Any]:
    """A check that could not be made on this mesh: said as that, never as passed and never as a fault of the mesh."""
    proves = proves or PROVES.get(key) or key
    return {CHECK: key, "what": f"the check \"{proves}\" could not be made", "words": f"Not judged - {proves}: {why}",
            "measured": None, "where": {}, "not_judged": True, SAID_ONLY: True}


def _why(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}"[:300].rstrip(": ")


def gate_rows(gates: tuple, ctx: Any, unjudged: list[dict[str, str]] | None = None) -> list[dict[str, Any]]:
    """Every gate's miss on one mesh - not only the first, as a run that stops at it would tell - the notes among them, and
    what a gate that passes says beside the mesh (engines/gates.said_beside). `unjudged` takes the checks that measure
    nothing on a mesh of this kind, with why: no miss, and never told as passed."""
    from meshpipeline.engines.gates import beside, run_gates, was_judged
    out: list[dict[str, Any]] = []
    for g in gates:
        seen: list[tuple[bool, Any]] = []
        proves = g.proves or g.key
        try:
            run_gates((g,), ctx, on_result=lambda _k, ok, fb, _to=seen: _to.append((ok, fb)))
        except Exception as exc:  # noqa: BLE001 - one check that broke is said, and the others are still made
            logger.warning("delivery checks: %s could not be made", g.key, exc_info=True)
            out.append(not_judged(g.key, _why(exc), proves))
            continue
        quality = ctx.manifest_or_load().get("quality")
        for ok, fb in seen:
            if not ok:
                out.append(row(g.key, fb, proves=proves, quality=quality, note=not g.blocking))
            elif not was_judged(fb):
                if unjudged is not None:
                    unjudged.append({CHECK: g.key, "proves": proves, "why": str(fb)})
            elif words := beside(fb):
                out.append({CHECK: g.key, "what": f"the check \"{proves}\" holds, with this said", "words": words.rstrip(". "),
                            "measured": None, "where": {}, "holds": True, SAID_ONLY: True})
        if not ctx.manifest_or_load():
            break           # (no manifest: the first gate has said so, and the others read nothing else)
    return out


def size_row(state: Mapping[str, Any], workspace: Any, manifest: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The part's true size (UNIT-7: pipeline/true_size_gate), as a row when the mesh is of another size."""
    from meshpipeline.engines.gates import refuse
    from meshpipeline.pipeline import true_size_gate as TS
    v = TS.check(state, workspace, manifest)
    return [row(TRUE_SIZE, refuse("", "", true_size=v.as_dict(), reason=v.words()))] if v.wrong else []


# --------------------------------------------------------------------------------------------- a build, checked as delivered
def engine_of(rec: Mapping[str, Any]) -> str:
    """The engine a build is finalized and checked as: a flow mesh's own mesher, gmsh for FEA."""
    from meshpipeline.engines.cfd_engineer import ROUTE_ENGINE
    return str(rec.get("engine") or ROUTE_ENGINE) if Path(str(rec.get("mesh_path") or "")).name == "polyMesh" else FEA_ENGINE


def beside_the_run(run: Path, leave: tuple[str, ...] = ()) -> Callable[[Path], None]:
    """How a run's build is laid out: what the run's own workspace holds beside the mesh (the staged part, its openings,
    the measured sizes), which the finalize and the gates read. The builds' own folder and an earlier mesh's manifest stay."""
    def lay(ws: Path) -> None:
        for item in Path(run).iterdir():
            if item.name in (*leave, "mesh_manifest.json", CHECKED_IN) or (ws / item.name).exists():
                continue
            if item.is_dir():
                shutil.copytree(item, ws / item.name)
            else:
                shutil.copy2(item, ws / item.name)
    return lay


class DeliveryChecks:
    """A session's final check with the delivery's own checks in it, so Opus reads all of them with the build (the route's
    own check first). `job(engine)`: the job kind that writes the build's files; `lay(ws)`: puts beside them what a run's
    workspace holds; `state()`: the run as it is now; `root`: where the build is laid out while it is checked."""

    def __init__(self, check: Callable[..., list[dict]] | None, *, job: Callable[[str], Any], state: Callable[[], Mapping],
                 lay: Callable[[Path], None], root: Path) -> None:
        self.check, self.job, self.state, self.lay, self.root = check, job, state, lay, Path(root)
        #: what the checks took on this session's builds, in seconds an element (the largest)
        self.seconds_each = 0.0

    def waits(self, rec: Mapping[str, Any]) -> float:
        """The seconds a build's delivery checks would take when that is longer than the build itself took, by what they took
        on this session's builds: they are then made once, on the mesh Opus decides to deliver. 0 when they are made now."""
        expected = self.seconds_each * float(rec.get("elements") or 0)
        built = rec.get("seconds")
        return expected if isinstance(built, int | float) and expected > float(built) else 0.0

    def __call__(self, rec: Mapping[str, Any], facts: Mapping[str, Any]) -> list[dict[str, Any]]:
        own = list(self.check(rec, facts)) if self.check is not None else []
        if not rec.get("mesh_path") or not Path(str(rec["mesh_path"])).exists():
            return own
        later = self.waits(rec)
        if later and isinstance(rec, dict):
            rec[WAITING] = True
            rec[UNJUDGED] = [{CHECK: FINALIZE, "proves": "The checks a delivered mesh is held to", "why":
                              f"they would take about {later:.0f} s here, longer than the build did, so they are made once, on the "
                              "mesh you decide to deliver, before your report"}]
            return own
        return own + self._delivery(rec, own)

    def _delivery(self, rec: Mapping[str, Any], own: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The delivery's rows on a build whose route's own rows are `own`; what they do not judge here goes on the record."""
        started = time.monotonic()
        unjudged: list[dict[str, str]] = []
        rows = self._rows(rec, unjudged)
        if rec.get("elements"):
            self.seconds_each = max(self.seconds_each, (time.monotonic() - started) / float(rec["elements"]))
        if isinstance(rec, dict):
            rec.pop(UNJUDGED, None)
            if unjudged:
                rec[UNJUDGED] = unjudged        # (told with the build: session._t_build)
        # (broken cells are the route's own row, with their place; the same cells again under a gate's name say nothing more)
        broken = any(not m.get(SAID_ONLY) for m in own)
        return [m for m in rows if not (broken and (m.get("facts") or {}).get("fatal"))]

    def _rows(self, rec: Mapping[str, Any], unjudged: list[dict[str, str]] | None = None) -> list[dict[str, Any]]:
        from meshpipeline.engines import determinism as det
        from meshpipeline.engines.registry import get_spec
        ws, engine = self.root / CHECKED_IN, engine_of(rec)
        shutil.rmtree(ws, ignore_errors=True)
        try:
            ws.mkdir(parents=True)
            state = {**self.state(), "engine": engine}
            with det.recording():       # (a measure that ran long here is this check's, never the run's)
                job = copy.copy(self.job(engine))
                job.solver_files = False        # (Nastran's and Ansys's files: no check reads them, and they take minutes)
                job.deliver(ws, Path(str(rec["mesh_path"])), build=rec, report="", floor={},
                            delivered=str(rec.get("build_id") or ""))
                self.lay(ws)
                done = finalized(ws, state, engine)
            if not (ws / "mesh_manifest.json").exists():
                return [row(FINALIZE, str(done.get("output") or "nothing was written"))]
            ctx = gate_ctx(state, ws, engine)
            # (a flow-only check is not listed on a structural run: engines/gates.GateSpec.flow_only)
            unsaid = {g.key for g in get_spec(engine).gates or () if g.flow_only} if engine == FEA_ENGINE \
                and str(state.get("purpose") or "").strip() == "structural" else set()
            nothing: list[dict[str, str]] = []
            rows = gate_rows(tuple(get_spec(engine).gates or ()), ctx, nothing)
            if unjudged is not None:
                unjudged += [u for u in nothing if u[CHECK] not in unsaid]
            try:
                rows += size_row(state, ws, ctx.manifest_or_load())
            except Exception as exc:  # noqa: BLE001 - said, and the gates' answers stand
                logger.warning("delivery checks: the size was not judged", exc_info=True)
                rows.append(not_judged(TRUE_SIZE, _why(exc)))
            return rows
        except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the build stands, and Opus is told
            logger.warning("delivery checks: %s was not checked as it would be delivered", rec.get("build_id"), exc_info=True)
            return [not_judged(FINALIZE, _why(exc))]
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def before_delivery(self, rec: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Once, on the mesh Opus decided to deliver: the delivery checks that waited for it (waits), and on a flow mesh the
        trial solve. What they found; [] when all hold."""
        mesh = Path(str(rec.get("mesh_path") or ""))
        if not rec.get("mesh_path") or not mesh.exists():
            return []
        waited = self._delivery(rec, list(rec.get("final_check") or [])) if rec.get(WAITING) else []
        return waited + (self._solved({**rec, "final_check": [*(rec.get("final_check") or []), *waited]}, mesh)
                         if mesh.name == "polyMesh" else [])

    def _solved(self, rec: Mapping[str, Any], mesh: Path) -> list[dict[str, Any]]:
        from meshpipeline.engines.gates import refuse
        from meshpipeline.engines.runtime import get_engine
        over = any(m.get(CHECK) == "cell_limit" for m in rec.get("final_check") or [])
        try:
            engine = engine_of(rec)
            got = trial_solve(mesh.parent.parent, get_engine(engine).check_solvability, over_limit=over, engine=engine,
                              kept_in=self.root)
        except Exception as exc:  # noqa: BLE001 - said; the executor's own run of it still stands behind
            logger.warning("delivery checks: the trial solve could not run", exc_info=True)
            return [not_judged(SOLVE, _why(exc))]
        if got.ok is not False:
            return []
        quality = dict((rec.get("numbers") or {}).get("quality") or {})
        return [row(SOLVE, refuse(got.said, "", **{k: v for k, v in got.facts.items() if v is not None}), quality=quality)]


__all__ = ["CHECK", "CHECKED_IN", "DeliveryChecks", "FINALIZE", "PROVES", "SOLVE", "Solve", "TRUE_SIZE", "UNJUDGED", "WAITING", "beside_the_run",
           "engine_of", "finalized", "gate_ctx", "gate_rows", "kept_solves", "not_judged", "openings_of", "row", "size_row",
           "solved_on", "trial_solve"]
