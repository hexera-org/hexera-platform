# Responsibility: Helpers for the engineer's recorded-reply tests: the recorded-reply fake model (Recorded, reply; moved here from engineer/ports, re-audit #3 dead_modules D1), replies that read numbers back from tool results, a checker that passes or always complains, and a session on a synthetic part.
# Boundaries: test helpers only.
# Collaborates with: meshpipeline.contracts.model_inference (ModelRoundResult), tests/unit/engineer/test_*.py.
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from meshpipeline.contracts.model_inference import ModelRoundResult, ToolCallRequest
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.engineer.session import Caps, EngineerSession


def reply(*calls: tuple[str, dict[str, Any]], text: str = "") -> ModelRoundResult:
    """A model round made by hand (recorded replies)."""
    return ModelRoundResult(
        tool_calls=tuple(ToolCallRequest(id=f"call_{i}_{name}", name=name, arguments=json.dumps(args))
                         for i, (name, args) in enumerate(calls)),
        assistant_text=text)


#: how a plan set and handed over in one round comes back (engineer/ws_tools/plan_check)
COMPARE_FIRST = "the plan was not compared with the part yet"
#: how a fix without its words comes back, once (contracts/fix_words.ask_once)
WORDS_ASKED = "the user reads beside every fix its name"
#: what every build after a run's first says to the user (contracts/fix_words)
SAID = {"name": "The mend", "wrong": "The mesh stops at one place of the part.", "why": "This way gets past it."}


class Recorded:
    """Plays back recorded model replies in order. An entry is a ModelRoundResult, or a function of the
    conversation so far that returns one (for replies that use numbers the tools returned). Every request is kept
    for the test to read. `gives_words`: asked for a fix's words, it gives them with the same call (a test about something else
    need not write them)."""

    def __init__(self, replies: list[Any], *, when_empty: ModelRoundResult | None = None, gives_words: bool = True):
        self.gives_words = gives_words
        self.replies = list(replies)
        self.requests: list[tuple[list[dict[str, Any]], list[str]]] = []
        #: the effort each request was asked at ("" = the route's own), in order
        self.efforts: list[str] = []
        #: each request's whole conversation as the provider would get it, serialized (the prefix tests read it)
        self.sent: list[str] = []
        self.when_empty = when_empty
        self.last: ModelRoundResult | None = None

    async def __call__(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                       effort: str = "") -> ModelRoundResult:
        self.requests.append(([dict(m) for m in messages], [t["function"]["name"] for t in tools]))
        self.efforts.append(effort)
        self.sent.append(json.dumps({"tools": tools, "messages": messages}, sort_keys=True, default=str))
        since = next((i for i in range(len(messages), 0, -1) if messages[i - 1].get("role") == "assistant"), 0)
        answers = str([m.get("content") for m in messages[since:]])
        if self.last is not None and COMPARE_FIRST in answers:
            return self.last        # (set and planned in one go: Opus reads the plan's numbers and gives the reply again)
        if self.last is not None and self.gives_words and WORDS_ASKED in answers:
            again = [(c.name, json.loads(c.arguments)) for c in self.last.tool_calls if c.name in ("fix_spot", "build")]
            return reply(*((n, {**a, **SAID} if n == "fix_spot" else {**a, "fix": SAID}) for n, a in again))
        if not self.replies:
            if self.when_empty is not None:
                return self.when_empty
            # (a request that is refused, not a service that is away: a run waits for that one without end - engineer/reach)
            return ModelRoundResult(failure_marker="non_transient: no more recorded replies")
        nxt = self.replies.pop(0)
        self.last = nxt(messages) if callable(nxt) else nxt
        return self.last


QUALITY = [{"id": "Q1", "says": "no inverted elements", "kind": "quality", "measure": {"what": "inverted"},
            "at_most": 0},
           {"id": "Q2", "says": "worst element shape at least 0.1", "kind": "quality",
            "measure": {"what": "min_quality"}, "at_least": 0.1}]


def user(quote: str) -> dict[str, Any]:
    return {"from": "user", "quote": quote}


def measured(look: str) -> dict[str, Any]:
    return {"from": "measured", "look": look}


def derived(how: str) -> dict[str, Any]:
    return {"from": "derived", "how": how}


def decide(action: str = "deliver", why: str = "every line is inside its bar") -> tuple[str, dict[str, Any]]:
    return ("decide", {"action": action, "how_far_off": "see the lines", "likely_gain": "small",
                       "build_time": "about 10 s per build", "user_waited": "under a minute",
                       "same_fix_failed_before": "no", "why": why})


def locked_ids(messages: list[dict[str, Any]]) -> list[str]:
    """The locked line ids of the review's first message (wherever the conversation is now: after a look, the last
    message is the look's, so the checklist is read from the message that carries it)."""
    for m in messages:
        c = m.get("content")
        text = c[0].get("text", "") if isinstance(c, list) and c and isinstance(c[0], dict) else str(c or "")
        if "measured numbers:\n" in text:
            rows, _end = json.JSONDecoder().raw_decode(text.split("measured numbers:\n", 1)[1])
            return [r["id"] for r in rows] if isinstance(rows, list) else []      # (a report's check has the numbers alone)
    return []


def checker_passes() -> Recorded:
    def ok(messages):
        return reply(("verdict", {"lines": [{"id": i, "pass": True, "measured": "ok"} for i in locked_ids(messages)],
                                  "summary": "all met"}))
    return _Repeat(ok)


def checker_always_fails() -> Recorded:
    def bad(messages):
        return reply(("verdict", {"lines": [{"id": i, "pass": False, "measured": "?", "note": "not good enough"}
                                            for i in locked_ids(messages)], "summary": "nothing is right"}))
    return _Repeat(bad)


class _Repeat(Recorded):
    """A checker that answers every call with the same rule."""

    def __init__(self, rule):
        super().__init__([])
        self.rule = rule

    async def __call__(self, messages, tools):
        self.requests.append(([dict(m) for m in messages], [t["function"]["name"] for t in tools]))
        return self.rule(messages)


def session(folder: Path, cad: Path, engineer: Recorded, checker: Recorded, **caps) -> EngineerSession:
    return EngineerSession(folder / "run", purpose="fea", routes={"gmsh": GmshFea(cad)}, engineer=engineer,
                           checker=checker, caps=Caps(**caps) if caps else None)


def result(messages: list[dict[str, Any]], tool: str) -> dict[str, Any]:
    """The newest result of a tool in the conversation, parsed (recorded replies read numbers from it)."""
    for m in reversed(messages):
        if m.get("role") == "tool" and m.get("name") == tool:
            try:
                return json.loads(m.get("content") or "{}")
            except json.JSONDecodeError:
                return {}
    return {}
