# Responsibility: THE SLOT OF A FAMILY'S OR STUDY'S BUILD (wave 8, lead decision 2): which mesh of its family or study
#   a ledger row is (`slot`, 0-based), which try at that mesh it is (`try`, 1..), the slot's name ("coarse", "medium",
#   "fine" or the name a family's added mesh was given) and, on a rebuild, the one-line why Opus gave for it. The
#   console's one build picker groups and names the meshes from these fields.
# Boundaries: reads only; the fields are derived on every read from the records that already hold them - a family's
#   plan (each member's `build` and its `earlier` tries, written by version_service.start_family and
#   family_fix_started) and the study's rounds (each round's why) - so nothing is stored twice and no migration is
#   needed. A row the records do not place keeps null fields; the console then falls back to its order in the study.
# Collaborates with: api/v1/workspace/builds.py (the builds list), application/study_service.py (the studies and their
#   rounds), application/version_service.py (the family proposals).
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterable, Mapping
from typing import Any

logger = logging.getLogger(__name__)

#: the fields this adds to a build row (contracts/workspace.BuildSummary)
FIELDS = ("slot", "try", "slot_name", "study_kind", "why")


def _round_whys(study: Mapping[str, Any]) -> dict[int, str]:
    return {int(r.get("n")): str(r.get("why") or "") for r in study.get("rounds") or [] if r.get("n") is not None}


def place(builds: Iterable[dict], studies: Iterable[Mapping[str, Any]],
          plans: Mapping[str, list[Mapping[str, Any]]]) -> list[dict]:
    """The rows with FIELDS set. `studies`: the part's studies as the API sends them ({id, kind, rounds: [{n, why}]});
    `plans`: a family's plan by its study id ([{role, build, earlier: [n, ...]}], coarse to fine plus added meshes).
    A family's row is placed by the plan member that names it (its `earlier` tries first, then its `build`); a study's
    row (each one its own mesh, never rebuilt) is the k-th of the study in number order. The rows are returned in the
    order given, each a new dict."""
    rows = [dict(b) for b in builds]
    by_id = {str(s.get("id")): s for s in studies or []}
    for r in rows:
        for field in FIELDS:
            r.setdefault(field, None)
    in_study: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("study_id"):
            in_study.setdefault(str(r["study_id"]), []).append(r)
    for sid, mine in in_study.items():
        st = by_id.get(sid)
        if st is None and sid not in plans:
            continue                        # (its record was not read: unplaced, never guessed)
        st = st or {}
        kind = str(st.get("kind") or "") or ("family" if sid in plans else "study")
        whys = _round_whys(st)
        for r in mine:
            r["study_kind"] = kind
        plan = plans.get(sid)
        if kind == "family" and plan:
            at: dict[int, tuple[int, int, str]] = {}
            for i, m in enumerate(plan):
                tries = [n for n in [*(m.get("earlier") or []), m.get("build")] if n]
                for k, n in enumerate(tries, 1):
                    at[int(n)] = (i, k, str(m.get("role") or ""))
            for r in mine:
                got = at.get(int(r["number"]))
                if got is None:
                    continue
                r["slot"], r["try"], r["slot_name"] = got
                if got[1] > 1 and r.get("round") is not None:
                    r["why"] = whys.get(int(r["round"])) or None
            continue
        if kind != "family":
            for i, r in enumerate(sorted(mine, key=lambda x: int(x["number"]))):
                r["slot"], r["try"] = i, 1
    return rows


async def aplace(session_id: str, builds: list[dict]) -> list[dict]:
    """place() with the part's own studies and family plans read here. Only a part with a study or family build is
    read further; a record that cannot be read leaves the rows unplaced (the list is the answer)."""
    if not any(b.get("study_id") for b in builds):
        return place(builds, [], {})
    studies: list[dict] = []
    plans: dict[str, list[Mapping[str, Any]]] = {}
    try:
        from meshpipeline.application import study_service as SS
        studies = [SS.dump(s) for s in await asyncio.to_thread(SS.list_studies, str(session_id))]
        from meshpipeline.application import version_service as VS
        for s in studies:
            if s.get("kind") != "family":
                continue
            found = [p for p in await VS.store().find_proposals(study_id=str(s["id"]), kind="family")
                     if p.get("status") in ("started", "done")]
            if found:
                plans[str(s["id"])] = list((found[-1].get("payload") or {}).get("plan") or [])
    except Exception:  # noqa: BLE001 - the rows stay unplaced; the console falls back to their order in the study
        logger.info("builds list: the slots were not read", exc_info=True)
    return place(builds, studies, plans)


# ------------------------------------------------------------------------------------------- the picker's names
#: what user-facing text says for a build whose picker name cannot be derived (its builds not read): never "#n"
UNNAMED = "the build"


def _int(v: Any) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


def _num(v: Any) -> float:
    try:
        return float(v) if v is not None and not isinstance(v, bool) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _cap(s: Any) -> str:
    s = str(s or "")
    return s[:1].upper() + s[1:]


def _slots(rows: list[Mapping[str, Any]], kind: str) -> list[tuple[str, list[Mapping[str, Any]]]]:
    """picker.js slotsOf: a family's or study's meshes, [(name, tries oldest first)], the slot's mesh the last try."""
    ordered = sorted(rows, key=lambda r: r["number"])
    placed = [(slot, r) for r in ordered if (slot := _int(r.get("slot"))) is not None]
    by_slot: dict[int, list[Mapping[str, Any]]] = {}
    if not placed:
        for i, r in enumerate(ordered):
            by_slot[i] = [r]
    else:
        for slot, r in placed:
            by_slot.setdefault(slot, []).append(r)
        if kind != "family":
            nxt = max(slot for slot, _ in placed) + 1
            for r in ordered:
                if _int(r.get("slot")) is None:
                    by_slot[nxt] = [r]
                    nxt += 1
    out = []
    for i, slot in enumerate(sorted(by_slot)):
        tries = sorted(by_slot[slot], key=lambda t: (_num(t.get("try")), t["number"]))
        named = next((t.get("slot_name") for t in tries if t.get("slot_name")), None)
        out.append((_cap(named) if kind == "family" and named else f"Mesh {i + 1}", tries))
    return out


def picker_names(rows: Iterable[Mapping[str, Any]], studies: Iterable[Mapping[str, Any]] = ()) -> dict[int, str]:
    """THE PICKER'S NAME OF EVERY BUILD ROW (a port of the console's workspace/builds/picker.js groupBuilds + rowLabel;
    tests pin the two to the same words): ledger number -> "Build 3", "Build 2 · Medium", "Build 2 · Medium, try 1"
    (a replaced try), "Build 4 · Mesh 2" (a study's mesh). `rows`: the builds list's rows with their slot fields
    (place / aplace); `studies`: the part's studies, for a row whose kind was not sent. A row the picker does not show
    (a family's mesh its plan has not placed) has no name here."""
    kinds = {str(s.get("id")): s.get("kind") for s in studies or [] if s}
    groups: list[dict[str, Any]] = []
    by_study: dict[str, dict[str, Any]] = {}
    for r in rows or []:
        if not r or _int(r.get("number")) is None:
            continue
        sid = r.get("study_id")
        if not sid:
            groups.append({"first": r["number"], "rows": [r], "kind": "single"})
            continue
        g = by_study.get(sid)
        if g is None:
            k = r.get("study_kind") or kinds.get(str(sid))
            g = {"first": r["number"], "rows": [], "kind": "family" if k == "family" else "study"}
            by_study[sid] = g
            groups.append(g)
        g["rows"].append(r)
        g["first"] = min(g["first"], r["number"])
        if r.get("study_kind"):
            g["kind"] = "family" if r["study_kind"] == "family" else "study"
    groups.sort(key=lambda g: g["first"])
    names: dict[int, str] = {}
    for k, g in enumerate(groups, 1):
        base = f"Build {k}"
        if g["kind"] == "single":
            names.setdefault(g["rows"][0]["number"], base)
            continue
        for name, tries in _slots(g["rows"], g["kind"]):
            names.setdefault(tries[-1]["number"], f"{base} · {name}")
            for i, t in enumerate(tries[:-1]):
                names.setdefault(t["number"], f"{base} · {name}, try {int(_num(t.get('try'))) or i + 1}")
    return names


async def anames(session_id: str, rows: Iterable[Any] | None = None) -> dict[int, str]:
    """picker_names for a part, its rows read (or the ledger rows given) and placed here. {} when they cannot be read:
    the caller then says UNNAMED."""
    try:
        if rows is None:
            from meshpipeline.application import build_ledger as BL
            rows = await BL.alist_builds(str(session_id))
        dumped = [r.model_dump(mode="json", by_alias=True) if hasattr(r, "model_dump") else dict(r) for r in rows or []]
        return picker_names(await aplace(str(session_id), dumped))
    except Exception:  # noqa: BLE001 - user text then says "the build"; it never falls back to the ledger number
        logger.info("build names: the builds were not read", exc_info=True)
        return {}


def said(names: Mapping[int, str], n: Any, *, start: bool = False) -> str:
    """The name of ledger row `n` in a sentence: its picker name, else UNNAMED ("The build" at a sentence's start)."""
    k = _int(n)
    if k is None:
        try:
            k = int(n)
        except (TypeError, ValueError):
            k = None
    got = names.get(k, "") if k is not None else ""
    if got:
        return got
    return _cap(UNNAMED) if start else UNNAMED


_LEDGER_REF = re.compile(r"\b([Bb])uild #\d+\b")


def this_build(text: Any, say: str = "this build") -> str:
    """A reason written with the ledger number for Opus or a worker ("build #4 kept no mesh") made fit for the window
    that shows that build: "this build kept no mesh" (`say`: "that build" when it is about another one). Only
    "build #n" is rewritten."""
    return _LEDGER_REF.sub(lambda m: say[:1].upper() + say[1:] if m.group(1) == "B" else say, str(text or ""))
