# Responsibility: THE STUDY ENGINE'S PURE PARTS (text moved out of application/study_service.py, which imports them back):
#   the contract's Worker and Study shapes from the rows, a round's briefs read and held to the cell ceiling, each
#   worker's row, the pool's fair share, a worker marked as sent, and which start of its build a worker is on.
# Boundaries: no store, ledger, queue, clock or push: the stamp and the build number are handed in.
# Collaborates with: application/study_service.py (the only caller), settings/study.py (the worker modes).
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from meshpipeline.settings import study as cfg


def public_worker(w: Mapping[str, Any]) -> dict[str, Any]:
    """The contract's Worker (8.4) from the round's row: no brief, no internal marks."""
    out: dict[str, Any] = {"build": w.get("build"), "state": w.get("state") or "waiting", "doing": w.get("doing") or "",
                           "step": w.get("step"), "of": w.get("of"), "status": w.get("status"),
                           "numbers": dict(w.get("numbers") or {}), "since": w.get("since")}
    return out


def _study_dict(st: Mapping[str, Any], rounds: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    est = st.get("estimate")
    out = {"id": st["id"], "kind": st["kind"], "name": st.get("name") or "", "status": st["status"],
           "aim": st.get("aim"), "limits": list(st.get("limits") or []), "vary": list(st.get("vary") or []),
           "worker_mode": st["worker_mode"], "plan": st.get("plan") or "",
           "budget": {"builds": int(st["budget_builds"]), "used": int(st.get("used_builds") or 0)},
           "estimate": ({"seconds": est["seconds"], "at_once": est["at_once"]}
                        if isinstance(est, Mapping) and est.get("seconds") is not None else None),
           "card_numbers": list(st.get("card_numbers") or []), "best": st.get("best"),
           "rounds": [{"n": r["n"], "why": r.get("why") or "", "workers": [public_worker(w) for w in r["workers"]]}
                      for r in rounds],
           "started_at": st.get("started_at"), "ended_at": st.get("ended_at")}
    return out


def _held(commands: list[Any], ceiling: int) -> tuple[list[dict[str, Any]], list[str]]:
    """The brief's commands with every element count held to the ceiling, and a line for each one held."""
    out, said = [], []
    for c in commands or []:
        if not isinstance(c, Mapping):
            continue
        c = dict(c)
        if c.get("op") == "count_target" and isinstance(c.get("elements"), int | float) and c["elements"] > ceiling:
            said.append(f"count target {int(c['elements']):,} held to {ceiling:,} cells (no count was typed past it)")
            c["elements"] = int(ceiling)
        out.append(c)
    return out, said


def _engine_of(commands: list[dict[str, Any]]) -> str | None:
    for c in commands:
        if c.get("op") == "engine" and c.get("engine"):
            return str(c["engine"])
    return None


# ================================================================================================== the pool
def pick(active: list[dict[str, Any]], rounds: list[dict[str, Any]], pool: int) -> list[tuple[str, int, int]]:
    """THE FAIR SHARE (spec 6.5): each free place in the pool goes to the running study with the fewest workers out
    (ties: the study started first), so several studies share the pool evenly and no study waits behind another for
    ever. Workers already out (sent, waiting on a Celery slot, or working) hold their places whatever their study's
    status now. Pure."""
    def out(w: Mapping[str, Any]) -> bool:
        return bool(w.get("dispatched")) and w.get("state") in ("waiting", "working")
    busy = sum(1 for r in rounds for w in r["workers"] if out(w))
    free = max(0, int(pool) - busy)
    order = sorted((s for s in active if s.get("status") == "running"),
                   key=lambda s: (s.get("started_at") or "", s.get("created_at") or "", s["id"]))
    queues: dict[str, list[tuple[str, int, int]]] = {}
    held: dict[str, int] = {}
    for s in order:
        mine = sorted((r for r in rounds if r["study_id"] == s["id"]), key=lambda r: r["n"])
        held[s["id"]] = sum(1 for r in mine for w in r["workers"] if out(w))
        queues[s["id"]] = [(s["id"], r["n"], int(w["build"])) for r in mine
                           for w in sorted(r["workers"], key=lambda w: int(w["build"]))
                           if w.get("state") == "waiting" and not w.get("dispatched")]
    rank = {s["id"]: i for i, s in enumerate(order)}
    chosen: list[tuple[str, int, int]] = []
    while free > 0:
        waiting = [sid for sid, q in queues.items() if q]
        if not waiting:
            break
        sid = min(waiting, key=lambda x: (held[x], rank[x]))
        chosen.append(queues[sid].pop(0))
        held[sid] += 1
        free -= 1
    return chosen


def attempt_of(w: Mapping[str, Any]) -> int:
    """Which start of its build the worker row is on: 1, or 1 + the restarts after a machine loss."""
    return int(w.get("attempt") or 1)


# ================================================================================================== one worker
def _find(rnd: Mapping[str, Any], build: int) -> dict[str, Any] | None:
    return next((w for w in rnd["workers"] if int(w.get("build") or 0) == int(build)), None)


def round_brief(b: Any, worker_mode: Any, ceiling: int) -> Any:
    """One brief of a round as start_round reads it before its build number is reserved: (the brief as a dict, its
    worker mode, its commands with every element count held to the ceiling, a line for each one held, its engine)."""
    b = dict(b or {})
    mode = b.get("mode") if b.get("mode") in cfg.WORKER_MODES else worker_mode
    commands, held = _held(list(b.get("commands") or []), ceiling)
    engine = _engine_of(commands)
    return b, mode, commands, held, engine


def round_worker(b: Any, mode: Any, commands: Any, held: Any, engine: Any, ceiling: int, number: int,
                 stamp: str) -> dict[str, Any]:
    """The round's row for one worker (waiting for a place), from its brief as round_brief read it and the build number
    the ledger reserved for it; `stamp` is the engine's clock now."""
    brief = {"commands": commands, "mode": mode, "report": [str(k) for k in b.get("report") or []],
             "parent": b.get("parent"), "rework_of": b.get("rework_of"), "note": str(b.get("note") or ""),
             "held": held, "cell_ceiling": ceiling}
    if b.get("family_cells"):
        # (a mesh family's level: its planned count, the band its worker keeps to - engineer/session)
        brief["family_cells"] = int(b["family_cells"])
        if b.get("family_band"):
            brief["family_band"] = float(b["family_band"])
    if engine:
        brief["engine"] = engine
    return {"build": number, "state": "waiting", "doing": "Waiting for a place", "step": None, "of": None,
            "status": None, "numbers": {}, "since": stamp, "brief": brief, "dispatched": False}


def mark_worker(w: dict[str, Any], stamp: str) -> None:
    """A worker given a place in the pool: sent, at `stamp`."""
    w["dispatched"] = True
    w["dispatched_at"] = stamp
    # (a build restarted after its machine was lost keeps saying so until its new worker begins)
    w["doing"] = w.get("doing") if w.get("lost") and w.get("doing") else "Starting"


def marked(w: Any, stamp: str) -> Any:
    """mark_worker's change, on a copy of the row (its only output is the row it changes)."""
    out = dict(w)
    mark_worker(out, stamp)
    return out


__all__ = ["_engine_of", "_find", "_held", "_study_dict", "attempt_of", "marked", "pick", "public_worker", "round_brief",
           "round_worker"]
