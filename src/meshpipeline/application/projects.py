# Responsibility: THE PROJECTS LIST (Areen, 19 Dec): one row per project - a part's conversation - with the runs made
#   inside it, newest activity first. A redo in the same chat is a run of that project, never a row of its own.
# Owns: the grouping (a run belongs to the session its dispatch payload names; a run with no session is a project of
#       its own), a project's title, what a rename stores, and the two reads/one write the routes are transport over.
# Boundaries: `group` is pure over the rows ProjectRepository reads; the service functions take the caller's db.
from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from meshpipeline.application.final_result import review_outcome_of
from meshpipeline.persistence.repositories.project_repository import ProjectRepository

#: The longest name a rename keeps: a project name is a title on one line, not a note.
NAME_MAX = 120
#: How many projects one read returns at most, whatever it asks for. The page asks for what its window shows.
PROJECTS_MAX = 500

repo = ProjectRepository()


def file_title(file: str | None) -> str:
    """A file name as the console shows a part: "front_arm_v3.step" -> "Front arm v3" (ui crumbs.js partName)."""
    base = re.sub(r"\.[a-z0-9_]+$", "", re.split(r"[\\/]", str(file or ""))[-1], flags=re.I)
    base = re.sub(r"[_-]+", " ", base).strip()
    return base[:1].upper() + base[1:] if base else ""


def clean_name(raw) -> str | None:
    """What a rename stores: the words on one line, spaces collapsed, at most NAME_MAX; None for nothing (the
    project is called after its file again)."""
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    return text[:NAME_MAX].rstrip() or None


def project_title(*, name: str | None, file: str | None, label: str | None) -> str:
    """The one title a project is shown under everywhere (the list, the sidebar, the top bar)."""
    return (name or "").strip() or file_title(file) or (label or "").strip() or "Untitled project"


_STATUS_WORDS = {"succeeded": "Ready", "failed": "Failed", "running": "Running", "pending": "Queued",
                 "queued": "Queued", "pending_review": "Needs your review", "cancelled": "Cancelled"}
#: What a delivered run that is not a clean pass says of itself. A run nobody reviewed ("delivered_not_reviewed", or no
#: outcome at all) is one of them: never "Passed".
_VERDICT_WORDS = {"passed_with_notes": "Delivered, with notes", "delivered_with_concerns": "Delivered with concerns",
                  "asks_not_met": "Delivered, but not everything you asked for was met",
                  "review_inconclusive": "Delivered, review not finished",
                  "delivered_not_reviewed": "Delivered, not reviewed"}
_LIVE = frozenset({"running", "pending", "queued", "pending_review"})
KIND_WORDS = {"cfd_external": "CFD external", "cfd_internal": "CFD internal", "fea_solid": "FEA solid",
              "shell": "Shell", "mixed": "Shell and solid", "fea": "FEA"}


def mark(status: str | None, outcome: str | None) -> dict:
    """How a run is marked: the mark's tone, the status word and what the mark means in words. A run that is over is
    green or red, never yellow (Areen, 22 Dec): "ok" when it delivered its mesh, "bad" when it made none. What is off in
    a delivered mesh is told in the verdict's words. "live" runs or waits; "" (grey) for a run the user stopped."""
    s = str(status or "")
    if s == "succeeded":
        # (no outcome on a succeeded run: nobody's review is on record - "delivered, not reviewed", never "Passed")
        said = outcome or "delivered_not_reviewed"
        tone, verdict = "ok", _VERDICT_WORDS.get(said, "Passed")
    else:
        tone = "bad" if s == "failed" else "live" if s in _LIVE else ""
        verdict = ("Failed: the mesh did not fit the request" if s == "failed" and outcome == "wrong_problem"
                   else _STATUS_WORDS.get(s, s.replace("_", " ").capitalize()))
    words = _STATUS_WORDS.get(s, s.replace("_", " ").capitalize())
    return {"tone": tone, "status_words": words, "verdict": verdict}


def project_mark(runs: list[dict]) -> dict:
    """How a project is marked, from its runs newest first: its latest run's mark - and when that run ended without a
    mesh and an earlier one of the project delivered one, that mesh's, for it is what the project still has to open;
    the words say how the latest run ended."""
    if not runs:
        return {"tone": "", "status_words": "No run yet", "verdict": "No run yet"}
    latest = {k: runs[0][k] for k in ("tone", "status_words", "verdict")}
    kept = next((r for r in runs if r["tone"] == "ok"), None)
    if kept is None or latest["tone"] in ("ok", "live"):
        return latest
    return {"tone": kept["tone"], "status_words": kept["status_words"],
            "verdict": f"{latest['verdict']}; an earlier mesh is ready"}


_NEVER = datetime.min.replace(tzinfo=UTC)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _value(v):
    return getattr(v, "value", v)


def run_item(row, *, kind_of: Callable) -> dict:
    """One run inside a project, as its line in the project's menu needs it. `kind_of` reads the mesh kind from a
    job-shaped object (api/v1/simulation.mesh_kind_of, the run list's own rule)."""
    final = row.final if isinstance(row.final, dict) else {}
    job = SimpleNamespace(dispatch_payload={"purpose": row.purpose} if row.purpose else {}, final_result=final)
    status, outcome, kind = _value(row.status), review_outcome_of(final), kind_of(job)
    return {
        "id": str(row.id),
        "status": status,
        "review_outcome": outcome,
        **mark(status, outcome),
        "mesh_kind": kind,
        "kind_words": KIND_WORDS.get(kind or "", ""),
        "created_at": _iso(_aware(row.created_at)),
        "ended_at": _iso(_aware(row.ended_at)),
        "attempts": row.current_attempt,
        "failed_reason": _value(row.failed_reason),
        "is_rerun": bool(row.is_rerun),
        "build_number": row.build_number,
        # the run's build as the user reads it everywhere else (the build picker's "Build k"), never the ledger "#n"
        "build_name": f"Build {int(k)}" if (k := getattr(row, "build_k", None)) else None,
        "label": row.label,
    }


@dataclass
class Place:
    """A project before any of its runs is opened: where it stands in the list and what a search can know of it."""

    id: str
    when: datetime
    part: Any = None                                 # its session row; none for a run with no chat of its own
    runs: list = field(default_factory=list)         # its runs' light rows, newest first

    @property
    def cursor(self) -> tuple[datetime, str]:
        return self.when, self.id

    def words(self) -> str:
        """What a search is matched against, all but the kind of mesh: the title and the file, as `group` says them."""
        name, label = (self.part.name, self.part.domain) if self.part else (None, None)
        file = (self.part.file if self.part else None) or next((r.file for r in self.runs if r.file), None)
        return f"{project_title(name=name, file=file, label=label)} {file or ''}".lower()

    def facts(self) -> list:
        """What this project's row and its runs are written from, as far as it can change: the same facts, the same row.
        A run that is over says when it was last written; a live one is written every few seconds by its worker."""
        p = self.part
        return [self.id, self.when, [p.name, p.file, p.domain] if p else None,
                [[r.id, _value(r.status), r.ended_at, r.current_attempt, r.build_number, r.file,
                  r.updated_at if r.ended_at else None] for r in self.runs]]


def newest(parts: list, runs: list) -> list[Place]:
    """Every project from the light rows alone, in the order `group` gives them: the newest activity first."""
    acc = {str(s.id): Place(str(s.id), _aware(s.updated_at) or _NEVER, s) for s in parts}
    for r in runs:
        key = r.session_id or f"run:{r.id}"
        p = acc.setdefault(key, Place(key, _NEVER))
        p.when = max(p.when, _aware(r.created_at) or _NEVER)
        p.runs.append(r)
    return sorted(acc.values(), key=lambda p: p.cursor, reverse=True)


def cursor_words(place: Place) -> str:
    """Where a list goes on after this project, as the page hands it back (`before`)."""
    return f"{place.when.isoformat()}~{place.id}"


def cursor_of(words: str) -> tuple[datetime, str]:
    """The place `cursor_words` names. ValueError for anything else."""
    when, _, key = words.partition("~")
    at = _aware(datetime.fromisoformat(when))
    if at is None or not key:
        raise ValueError(words)
    return at, key


def group(parts: list, runs: list, *, kind_of: Callable) -> list[dict]:
    """The projects, newest activity first. `parts` are session rows, `runs` lean job rows newest first."""
    acc: dict[str, dict] = {}

    def project(key: str, *, session_id: str | None) -> dict:
        p = acc.get(key)
        if p is None:
            p = acc[key] = {"id": key, "session_id": session_id, "name": None, "file": None, "label": None,
                            "created": None, "updated": None, "runs": []}
        return p

    def touch(p: dict, created: datetime | None, updated: datetime | None) -> None:
        if created and (p["created"] is None or created < p["created"]):
            p["created"] = created
        if updated and (p["updated"] is None or updated > p["updated"]):
            p["updated"] = updated

    for s in parts:
        p = project(str(s.id), session_id=str(s.id))
        p.update(name=s.name, file=s.file, label=s.domain)
        touch(p, _aware(s.created_at), _aware(s.updated_at))
    for r in runs:
        sid = str(r.session_id) if r.session_id else None
        p = project(sid or f"run:{r.id}", session_id=sid)
        p["runs"].append(run_item(r, kind_of=kind_of))
        # a part read without its file (or not read at all) takes its run's: the list never says "Untitled" for a file
        p["file"] = p["file"] or r.file
        p["label"] = p["label"] or r.label
        when = _aware(r.created_at)
        touch(p, when, when)

    out = []
    for p in acc.values():
        latest = p["runs"][0] if p["runs"] else None
        out.append({
            "id": p["id"], "session_id": p["session_id"],
            "title": project_title(name=p["name"], file=p["file"], label=p["label"]),
            "name": p["name"], "file": p["file"],
            "created_at": _iso(p["created"]), "updated_at": _iso(p["updated"]),
            "status": latest["status"] if latest else None,
            "review_outcome": latest["review_outcome"] if latest else None,
            **project_mark(p["runs"]),
            "mesh_kind": latest["mesh_kind"] if latest else None,
            "kind_words": latest["kind_words"] if latest else "",
            "latest_run_id": latest["id"] if latest else None,
            "run_count": len(p["runs"]),
            "runs": p["runs"],
            "_sort": (p["updated"] or _NEVER, p["id"]),
        })
    out.sort(key=lambda p: p["_sort"], reverse=True)
    for p in out:
        del p["_sort"]
    return out


async def _found(db, owner_id: str, places: list[Place], q: str, *, organization_id: str, kind_of: Callable) -> list[Place]:
    """The projects a search finds: every word typed is in the project's title, its file or its kind of mesh. The kind is
    written in a run's records, so it is read only for the projects a word leaves in doubt, and of their newest run."""
    words = q.lower().split()
    kinds = " ".join(KIND_WORDS.values()).lower()
    missing = {p.id: [w for w in words if w not in said] for p, said in ((p, p.words()) for p in places)}
    maybe = {p.runs[0].id: p.id for p in places if p.runs and missing[p.id] and all(w in kinds for w in missing[p.id])}
    if maybe:
        for row in await repo.runs(db, owner_id, list(maybe), organization_id=organization_id):
            said = run_item(row, kind_of=kind_of)["kind_words"].lower()
            missing[maybe[row.id]] = [w for w in missing[maybe[row.id]] if w not in said]
    return [p for p in places if not missing[p.id]]


async def list_projects(db, owner_id: str, *, organization_id: str = "", limit: int = PROJECTS_MAX,
                        after: tuple[datetime, str] | None = None, q: str = "", known: str = "",
                        kind_of: Callable) -> dict:
    """The caller's projects, newest activity first: at most `limit` of them, those that stand after a place in
    it (`cursor_of` a list's own `next`), those a search for `q` finds. `more` when others follow, and `next` where they begin.

    Three queries: the parts and every run's place, both light, and then the runs of the projects returned. `stamp`
    names what the answer is written from; when it is the one the caller has (`known`), nothing more is read and `items`
    is None."""
    bounded = max(1, min(PROJECTS_MAX, int(limit or PROJECTS_MAX)))
    parts = await repo.parts(db, owner_id, organization_id=organization_id)
    places = newest(parts, await repo.places(db, owner_id, organization_id=organization_id))
    if after:
        places = [p for p in places if p.cursor < after]
    if q.strip():
        places = await _found(db, owner_id, places, q, organization_id=organization_id, kind_of=kind_of)
    shown, more = places[:bounded], len(places) > bounded
    stamp = hashlib.sha256(json.dumps([more, [p.facts() for p in shown]], default=str).encode()).hexdigest()
    answer: dict = {"items": None, "more": more, "next": cursor_words(shown[-1]) if more else None, "stamp": stamp}
    if known == stamp:
        return answer
    ids = [r.id for p in shown for r in p.runs]
    runs = await repo.runs(db, owner_id, ids, organization_id=organization_id) if ids else []
    return {**answer, "items": group([p.part for p in shown if p.part], runs, kind_of=kind_of)}


async def read_project(db, session_id: uuid.UUID, owner_id: str, *, organization_id: str = "") -> dict | None:
    """One part's name and title (the top bar's crumb), or None when it is not the caller's."""
    row = await repo.part(db, session_id, owner_id, organization_id=organization_id)
    if row is None:
        return None
    return {"id": str(row.id), "session_id": str(row.id), "name": row.name, "file": row.file,
            "title": project_title(name=row.name, file=row.file, label=row.domain)}


async def rename_project(db, session_id: uuid.UUID, owner_id: str, raw_name, *,
                         organization_id: str = "") -> dict | None:
    """Store the part's new name (nothing = its file's name again) and answer the part as it reads now; None when
    the part is not the caller's."""
    if not await repo.rename(db, session_id, owner_id, organization_id=organization_id, name=clean_name(raw_name)):
        return None
    return await read_project(db, session_id, owner_id, organization_id=organization_id)


__all__ = ["NAME_MAX", "PROJECTS_MAX", "clean_name", "cursor_of", "cursor_words", "file_title", "group", "list_projects",
           "newest", "project_title", "read_project", "rename_project", "run_item"]
