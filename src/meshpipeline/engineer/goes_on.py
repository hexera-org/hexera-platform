# Responsibility: Let Opus's turn go on in another worker from where the lost one stood: what it had seen, chosen and built.
# Owns: what of a running turn is kept with the record, reading it back, and which step the last worker was lost in.
# Boundaries: no mesher and no model is called here; a finished mesh is the build folder's to say (engineer/routes/stands).
# Collaborates with: engineer/session.py (keeps the turn after every call, and takes it up), engines/fea_engineer.py (the run),
#   application/run_goes_on.py (the steps of the run round this one).
"""A TURN IS KEPT AFTER EVERY CALL, so a worker that is lost has lost at most the one call it was in. The worker that takes the
run up reads the same conversation, with the turn as it stood before that call, and makes only the calls that have no answer:
Opus is asked nothing twice, and what it said, set and decided stands. It reads what was lost and what was kept with the answer.

THE SAME DEATH AT THE SAME STEP TWICE IS NOT A LOST MACHINE: that step is not made a third time. Opus is told its name, and a
mesh that was finished before it is still there to be handed over."""
from __future__ import annotations

import json
import os
import signal
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from meshpipeline.contracts.model_inference import ToolCallRequest

#: in the record while a build turn runs, and after it until another turn begins
KEY = "going"
#: in the record: how this run opens the part, so that a worker which goes on opens the same file and reads nothing again
OPENED = "opened"
#: beside the record while a step of a call runs that can end the program it runs in: its name
DOING = "doing.json"
#: how a route reads the part, beside its file and unit (engineer/reread)
_OF_THE_ROUTE = ("part", "reading", "as_staged")
#: of a turn, what belongs to the worker and not to the turn
_THIS_WORKERS = ("started", "run_now")
#: said to the user by the worker that takes the run up, once
LINE = "The machine was lost, going on from {what}."
BACK_LINE = "The program was restarted, going on from {what}."
FINISHED, LAST_STEP = "the finished mesh", "the last finished step"
MADE = ("the machine running this was lost after the mesh was made. The mesh was kept and not built again: only what came after it "
        "ran again")
ANEW = "the machine running this was lost during this call, so the call was made again from its start"
#: the steps a worker can be lost in, as Opus and the user read them
MEASURING, BUILDING, ASKING = "measuring the finished mesh", "building the mesh", "waiting for Opus"
COMPARING, CHECKING, SOLVING = "comparing the mesh with the part", "the check of the finished mesh", "the trial solve"
WRITING, WRITING_MESH = "writing the mesh's files", "writing the mesh without the other solvers' files"
#: on a build whose files are written without those another solver reads: writing them all ended two workers
ONLY_THE_MESH = "without_solver_files"
ONLY_THE_MESH_SAID = ("Writing the files for {files} ended the program twice, so the mesh is handed over without them. "      # (contracts/narration.MAX_CHARS)
                      "Ask for them here: they are written again, and the mesh is not made again.")
TWICE = "the program running this ended twice in the same step ({step}), so that step was not run a third time"
TWICE_LINE = "The program ended twice in the same step ({step}), so it is not run a third time."


class EndedTwice(Exception):
    """Two workers ended while the turn waited for Opus: it is not asked a third time, and `said` is what the user reads."""

    def __init__(self, step: str) -> None:
        super().__init__(TWICE.format(step=step))
        self.said = TWICE_LINE.format(step=step)


def at(folder: Path, job: str) -> dict[str, str]:
    """Which run and attempt a turn belongs to: the record goes on to later runs, and theirs are turns of their own."""
    return {"job": str(job or ""), "attempt": Path(folder).parent.name}


def opened(route: Any) -> dict[str, Any]:
    """What a route opens the part with now, whoever had it read anew or set its openings again in this turn; {} while it does not
    read at all."""
    if route is None or getattr(route, "not_read", None) or getattr(route, "open_part", None) is not None:
        return {}
    return {"cad": str(route.cad), "unit_to_mm": float(route.k), **{k: getattr(route, k, None) for k in _OF_THE_ROUTE},
            "patches": (getattr(route, "state", None) or {}).get("intake_patches")}


def open_again(route: Any, was: Mapping[str, Any]) -> Any:
    """`route` as the lost worker had it."""
    for k in _OF_THE_ROUTE:
        if was.get(k):
            setattr(route, k, was[k])
    if was.get("patches") and getattr(route, "state", None) is not None:
        route.state = {**route.state, "intake_patches": was["patches"]}
    return route


def _mine(s: Mapping[str, Any], folder: Path, job: str) -> dict[str, Any] | None:
    g = s.get(KEY)
    return g if job and isinstance(g, dict) and all(g.get(k) == v for k, v in at(folder, job).items()) else None


def left_in(folder: Path, job: str) -> dict[str, Any] | None:
    """The record in a run's own folder when a worker of this very run was lost in its turn, or after it; None when the run begins
    its turn."""
    try:
        s = json.loads((Path(folder) / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    opened = s.get(OPENED) or {}
    return s if _mine(s, folder, job) and opened.get("cad") and Path(opened["cad"]).is_file() else None


def how_far(run: Path, job: str) -> tuple[bool, str]:
    """Of a run's whole folder (its generation's): whether its last attempt left a turn to go on with, and how far its turns came -
    another word as soon as one more call has its answer."""
    def number(p: Path) -> int:
        return int(p.name.rsplit("_", 1)[-1]) if p.name.rsplit("_", 1)[-1].isdigit() else -1
    attempts = sorted((p for p in Path(run).glob("attempt_*") if p.is_dir()), key=number)
    if not attempts:
        return False, ""
    s = left_in(attempts[-1] / "engineer", job)
    return s is not None, f"{attempts[-1].name}:{len((s or {}).get('messages') or [])}:{(s or {}).get('next_build', 0)}:" \
                          f"{bool(((s or {}).get(KEY) or {}).get('over'))}"


def of(session: Any) -> dict[str, Any] | None:
    """The turn this very run was in when its worker was lost; None when the run begins one of its own."""
    return _mine(session.s, session.dir, str(getattr(session, "job_id", "") or ""))


def kept(session: Any, out: Any, *, over: bool) -> dict[str, Any]:
    """The turn as it stands, for the record (an ended one is in the record's turns)."""
    return {**at(session.dir, getattr(session, "job_id", "")), "over": over, "elapsed_s": round(session.elapsed(), 1),
            "said": {"messages": list(out.messages), "delivered": out.delivered, "mesh_path": out.mesh_path, "asked": out.asked},
            "chat_from": session.chat_from, "followup_from": session.followup_from, "in_turns": session.in_turns,
            **({} if over else {"turn": {k: v for k, v in session.t.items() if k not in _THIS_WORKERS},
                                "pictures": session.kept_pictures()}),
            "lost_in": list((session.s.get(KEY) or {}).get("lost_in") or [])}


def unanswered(live: list[dict[str, Any]]) -> list[ToolCallRequest]:
    """The calls of Opus's last reply that have no answer yet, in its order."""
    last = next((i for i in range(len(live) - 1, -1, -1) if live[i].get("role") == "assistant"), None)
    if last is None or any(m.get("role") == "user" for m in live[last + 1:]):
        return []
    done = {str(m.get("tool_call_id")) for m in live[last + 1:] if m.get("role") == "tool"}
    return [ToolCallRequest(id=str(c.get("id")), name=str((c.get("function") or {}).get("name") or ""),
                            arguments=str((c.get("function") or {}).get("arguments") or "{}"))
            for c in live[last].get("tool_calls") or [] if str(c.get("id")) not in done]


def may(session: Any, step: str) -> bool:
    """A step that can end the program it runs in begins: its name is on disk before it runs. False when it has ended two of them
    already: it is not run, and what it would have said is told as not known."""
    if session.twice == step:
        return False
    (session.dir / DOING).write_text(json.dumps({"step": step}), encoding="utf-8")
    return True


def begins(session: Any) -> None:
    """A call begins: no step of it runs yet."""
    (session.dir / DOING).unlink(missing_ok=True)


def leaves(session: Any) -> None:
    """THIS WORKER GIVES ITS RUN BACK (a deploy, a machine about to be taken): it was not lost in the step it is in."""
    (session.dir / DOING).write_text(json.dumps({"given_back": True}), encoding="utf-8")


def _doing(session: Any) -> dict[str, Any]:
    try:
        return dict(json.loads((session.dir / DOING).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}


def step_of(session: Any, call: ToolCallRequest | None) -> str:
    """The step a worker was lost in, in plain words."""
    from meshpipeline.engineer.routes import stands as ST
    if call is None:
        return str(_doing(session).get("step") or WRITING) if (session.s.get(KEY) or {}).get("over") else ASKING
    if call.name == "build" and ST.is_made(session.dir / "builds" / f"b{session.s['next_build']}") == ST.UNMEASURED:
        return MEASURING
    return str(_doing(session).get("step") or session.doing_words(call.name) or call.name)


def lost_again(session: Any, call: ToolCallRequest | None, step: str) -> bool:
    """Written down that a worker was lost in `step`; whether one was lost there before, with nothing finished between the two. A
    worker that gave the run back was not lost."""
    back = bool(_doing(session).get("given_back"))
    here = {"call": call.name if call is not None else "", "finished": len(session.s.get("messages") or []), "step": step}
    before = session.s[KEY].setdefault("lost_in", [])
    before.append({**here, "given_back": True} if back else here)
    return not back and before.count(here) > 1


def line(session: Any) -> str:
    """The user's one line: from what the run goes on."""
    from meshpipeline.engineer import ready_mesh as RM
    from meshpipeline.engineer.routes import stands as ST
    turn = (session.s.get(KEY) or {}).get("turn") or (session.s["turns"] or [{}])[-1]
    there = ST.is_made(session.dir / "builds" / f"b{session.s['next_build']}") or bool(RM.ready_ids(session.s, turn))
    return (BACK_LINE if _doing(session).get("given_back") else LINE).format(what=FINISHED if there else LAST_STEP)


def end_left_programs(folder: Path) -> int:
    """PROGRAMS THE LOST WORKER HAD STARTED may still run and write in this run's folder: ended, before anything there is read.
    Only programs that name the folder in what they were started with, and never this one or what it runs under. How many."""
    mine, pid = set(), os.getpid()
    while pid > 1:
        mine.add(pid)
        try:
            pid = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    ended, name = 0, os.fsencode(str(folder))
    for p in Path("/proc").glob("[0-9]*"):
        try:
            if int(p.name) not in mine and name in (p / "cmdline").read_bytes():
                os.kill(int(p.name), signal.SIGKILL)
                ended += 1
        except OSError:            # (over by itself, or not ours to see)
            continue
    return ended
