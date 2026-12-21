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
        for k in FIELDS:
            r.setdefault(k, None)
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
