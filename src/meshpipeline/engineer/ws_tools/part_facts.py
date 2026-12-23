# Responsibility: THE PART'S FACTS IN EVERY TURN (Areen's rule: Opus sees everything the moment it exists; live 18 Dec,
#   "Shaft family v1": Opus could read family builds #4 and #5 but its number check could not, so it would not say their
#   cell counts): each build of the part as the Builds list holds it - a single mesh, a rebuild, a study or family
#   worker's point alike - with every fact, check and its summary; each study or family with its rounds and best; the
#   card in front, approved or not, with every row it shows and whose each is (a build has it whole: the_pipeline step 4); the
#   gaps the part check found, in a build; the part's check list. Given to the session's turn_facts hook point,
#   which says each item in the turn's input the first time it exists and again when it changes, in every turn of every
#   route and mode, for the lead and the workers - and so every number in them is one the number check accepts.
# Boundaries: reads only, decides nothing, never raises out (a source that cannot be read is logged and left out; the
#   turn goes on with the rest). Writes nothing: which items were said is the session's record (session._part_news).
# Collaborates with: engineer/ws_registry.py (turn_facts), engineer/session.py (_part_news, the number check),
#   application/build_ledger.py (the builds, the check list), application/study_lead.py (the study engine),
#   application/card_rule.py (the card).
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from meshpipeline.engineer import ws_registry as REG

logger = logging.getLogger(__name__)

#: a study worker's fields that change while it works (its step, what it is doing, since when): not said again for them
_PASSING = ("doing", "step", "of", "since")
#: the count a build is compared by (before -> after ratios between builds): cells, else elements
_COUNT_KEYS = ("cells", "elements")


def _js(x: Any) -> str:
    return json.dumps(x, ensure_ascii=False, separators=(", ", ": "), default=str)


def build_item(b: dict[str, Any]) -> dict[str, Any]:
    """One row of the Builds list as one line for Opus: everything the user can see of it, numbers as measured."""
    head = [f"#{b['number']}", str(b.get("status_words") or b.get("status") or "")]
    if b.get("study_id"):
        head.append(f"study {b['study_id']}" + (f" round {b['round']}" if b.get("round") is not None else ""))
    for k, say in (("version", "{}"), ("engine", "engine {}"), ("worker_mode", "worker mode {}"),
                   ("parent", "made from #{}"), ("started_by", "started by {}"), ("seconds", "{} s")):
        if b.get(k) not in (None, ""):
            head.append(say.format(b[k]))
    text = " · ".join(h for h in head if h)
    if b.get("facts"):
        text += f". Facts: {_js(b['facts'])}"
    checks = [c for c in b.get("checks") or [] if isinstance(c, dict)]
    if checks:
        text += ". Checks: " + "; ".join(
            f"{c.get('name')} ({c.get('field')} {c.get('op')} {c.get('limit')}): {c.get('value')} {c.get('result')}"
            for c in checks) + f" ({int(b.get('fails') or 0)} failed)"
    if b.get("summary"):
        text += f". Summary: {str(b['summary']).strip()}"
    count = next((b["facts"][k] for k in _COUNT_KEYS if isinstance((b.get("facts") or {}).get(k), int | float)
                  and not isinstance(b["facts"][k], bool)), None)
    facts = b.get("facts") or {}
    sizes = {"size_min": _num(facts.get("size_min_mm")), "size_max": _num(facts.get("size_max_mm"))}
    return {"key": f"build:{b['number']}", "text": text, "build": int(b["number"]), "count": count, "sizes": sizes}


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def study_item(st: dict[str, Any]) -> dict[str, Any]:
    """A study or family as it stands: its aim, limits, ranges, budget, every round with its workers, and its best."""
    kind = str(st.get("kind") or "study")
    head = f"{'FAMILY' if kind == 'family' else kind.upper().replace('_', ' ')} “{st.get('name')}” ({st.get('id')})"
    keep = {k: st.get(k) for k in ("status", "worker_mode", "aim", "limits", "vary", "budget", "estimate",
                                   "card_numbers", "best", "plan", "started_at", "ended_at")
            if st.get(k) not in (None, "", [], {})}
    rounds = []
    for r in st.get("rounds") or []:
        r = dict(r or {})
        r["workers"] = [{k: v for k, v in dict(w or {}).items() if k not in _PASSING and v not in (None, "", {})}
                        for w in r.get("workers") or []]
        rounds.append(r)
    if rounds:
        keep["rounds"] = rounds
    return {"key": f"study:{st.get('id')}", "text": f"{head}: {_js(keep)}"}


#: behind a row of the card whose value the user set on it themselves (card_form.told_rows)
THEIRS = " (the user set this on the card)"


def card_item(row: dict[str, Any] | None, session_id: str = "") -> dict[str, Any] | None:
    """The card in front, with every row its page draws (card_form.told_rows: the sizes, layers, limits and files, a flow's
    direction, ground, far field and reference length) and which of them the user set, whether it waits for its Proceed or was
    approved (and what it started)."""
    if not row or row.get("state") == "withdrawn":
        return None
    from meshpipeline.application.card_form import told_rows
    rows = "; ".join(f"{a}: {b}" + (THEIRS if mine else "") for a, b, mine in told_rows(row, session_id))
    state = "approved with its Proceed button" if row.get("state") == "approved" else "waiting for its Proceed"
    started = row.get("started") or {}
    what = ", ".join(f"{k} {v}" for k, v in started.items() if k in ("job_id", "study_id") and v)
    # THE REPAIR CHOICE THE RUN SET IS TOLD TO OPUS (clean-out wave 3, end_to_end R19): a direct run whose CAD could
    # not be meshed brings its card back with repair chosen (ws_tools/card_repair) - Opus hears it as a fact
    repair = dict(row.get("repair") or {})
    by_run = (f". The run set its repair choice to {repair.get('choice')}"
              + (f": {repair['why']}" if repair.get("why") else "") + " - tell the user in your own words"
              if repair.get("by") == "run" and repair.get("choice") else "")
    return {"key": "card", "text": f"THE CARD: “{row.get('title')}” (revision {row.get('revision')}, {state}"
                                   + (f", started {what}" if what else "") + ")" + (f". {rows}" if rows else "")
                                   + by_run}


def of_this_worker(row: dict[str, Any] | None, brief: dict[str, Any] | None) -> bool:
    """Whether the card in front is the one a study's or family's worker builds for: a card put up since, for something else,
    is not what its user approved for this build."""
    mine = str((brief or {}).get("study_id") or "")
    started = str(((row or {}).get("started") or {}).get("study_id") or "")
    return not row or not mine or started == mine or str(row.get("ref") or "") == mine \
        or (row.get("kind") == "family" and row.get("state") == "starting")


def gaps_item(sid: str, row: dict[str, Any] | None) -> dict[str, Any] | None:
    """WHAT IS BROKEN IN THE CAD THIS RUN MESHES, as the part check found it, and what the card says to do with it: a fact of
    every build (a chat turn has it from card_rule.repair_fact, with what to tell the user)."""
    from meshpipeline.application import card_rule as CR
    from meshpipeline.application.card_press import repair_hint
    found, said = repair_hint(sid)
    if not found:
        return None
    done = ("the CAD is repaired before it is meshed" if row and CR.repair_of(row)["choice"] == CR.REPAIR else
            "the CAD is meshed as it is")
    return {"key": "gaps", "text": f"GAPS IN THE CAD: {said} The card's choice: {done}."}


def checks_item(checks: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not checks:
        return None
    said = "; ".join(f"{c.get('name') or c.get('field')}: {c.get('field')} {c.get('op')} {c.get('limit')}"
                     for c in checks if isinstance(c, dict))
    return {"key": "part_checks", "text": f"THE PART'S CHECK LIST (every build is checked against it): {said}"}


def _studies(sid: str) -> list[dict[str, Any]]:
    from meshpipeline.application import study_lead as LEAD
    return [LEAD._dict(s) for s in LEAD.engine().list_studies(sid) or []]


def _card(sid: str) -> dict[str, Any] | None:
    from meshpipeline.application import card_rule as CR
    return CR.front(sid)


async def _read(what: str, fn: Any, *args: Any) -> Any:
    try:
        got = fn(*args)
        return await got if asyncio.iscoroutine(got) else got
    except Exception:  # noqa: BLE001 - one source that cannot be read never costs the turn the others
        logger.warning("part facts: the %s were not read - session=%s", what, args[0] if args else "", exc_info=True)
        return None


@REG.hook("turn_facts")
async def part_facts(session: Any) -> list[dict[str, Any]]:
    """Hook turn_facts: the part's check list, its card, its studies and its builds, as they stand now."""
    from meshpipeline.application import build_ledger as BL
    sid = str(getattr(session, "session_id", "") or "")
    if not sid:
        return []
    builds = await _read("builds", BL.alist_builds, sid) or []
    checks = await _read("part checks", BL.apart_checks, sid) or []
    studies = await _read("studies", lambda s: asyncio.to_thread(_studies, s), sid) or []
    card = await _read("card", lambda s: asyncio.to_thread(_card, s), sid)
    if str(getattr(session, "role", "")) == "worker" and not of_this_worker(card, getattr(session, "brief", None)):
        card = None
    items = [checks_item(list(checks)), await _read("card's rows", lambda s: asyncio.to_thread(card_item, card, s), sid)]
    if (getattr(session, "t", None) or {}).get("mode") == "build":
        items.append(await _read("gaps", lambda s: asyncio.to_thread(gaps_item, s, card), sid))
    items += [study_item(s) for s in studies]
    for b in builds:
        row = b.model_dump(mode="json", by_alias=True) if hasattr(b, "model_dump") else dict(b)
        items.append(build_item({k: v for k, v in row.items() if k not in ("id", "job_id", "steps", "tries",
                                                                             "pictures")}))
    return [i for i in items if i]


REG.prompt(
    "THE PART'S FACTS. A turn's input may end with THE PART'S FACTS: every build of this part (the Builds list's #n, "
    "single meshes and study or family workers alike), every study or family with its rounds, the card in front and "
    "the part's check list - each the first time it exists and again when it changes. They stay true until a later "
    "turn says one changed. Every number in them, and every number a tool gave you, is one you may say; say a build by "
    "its #number.", roles=("lead", "worker"))
