# Responsibility: WHAT A FIX SAYS TO THE USER: every build of a run after its first carries Opus's own words - its name in a few
#   words, what was wrong and where, why this fix. One that lacks them is sent back once, at no cost of a try; asked again it goes
#   ahead with the words it has: no run ends, and none waits, for want of words.
# Owns: the three fields, how long each may be, what the tools say of them (PROPERTIES, TOOL_FIELD) and what is still lacking
#   (lacking, ask_once). Which build needs them is the session's (engineer/session._t_build), how they are shown is the page's.
# Boundaries: text only. No word of ours stands in for one of Opus's.
# Collaborates with: contracts/fix_spot.py (the tool that carries them), engineer/tools.py (build's `fix`), engineer/session.py,
#   application/build_graph_fixes.py (the Pipeline's rows).
from __future__ import annotations

from collections.abc import Callable, Mapping, MutableMapping
from typing import Any

#: each field and the most characters it may have: the row beside a step holds three full lines of a sentence, and one of a name
MOST = {"name": 60, "wrong": 230, "why": 230}
PROPERTIES: dict[str, dict[str, Any]] = {
    "name": {"type": "string", "description": "for the user: this fix in a few words, its row's name on the Pipeline "
             f"(at most {MOST['name']} characters), e.g. 'Lower layers where the blade meets the hub'"},
    "wrong": {"type": "string", "description": "for the user: what was wrong and where on the part, in one plain sentence "
              f"(at most {MOST['wrong']} characters, no ids), with its number when there is one"},
    "why": {"type": "string", "description": "for the user: why this fix, what it does about it, in one plain sentence "
            f"(at most {MOST['why']} characters, no ids)"}}
#: the same three as one field of a tool that is no fix by itself
TOOL_FIELD: dict[str, Any] = {
    "type": "object", "description": "every build after the run's first, unless fix_spot said it: what the user reads beside it on "
    "the Pipeline while it runs", "properties": PROPERTIES, "required": list(PROPERTIES)}


def of(a: Mapping[str, Any] | None) -> dict[str, str]:
    """The words given, each on one line; one not given is absent."""
    got = {k: " ".join(str((a or {}).get(k) or "").split()) for k in PROPERTIES}
    return {k: v for k, v in got.items() if v}


def lacking(words: Mapping[str, str], ids: Callable[[str], list[str]] = lambda _t: []) -> str:
    """What stands between these words and the user, "" when nothing does. `ids`: the ids in a text the user never sees."""
    none = [k for k in PROPERTIES if not words.get(k)]
    bad = [f"{k} is {len(words[k])} characters, over {MOST[k]}" for k in PROPERTIES if len(words.get(k) or "") > MOST[k]]
    bad += [f"{k} has {', '.join(found)}, and the user sees no ids: say the place" for k in PROPERTIES if (found := ids(words.get(k) or ""))]
    said = [*([f"{', '.join(none)} missing"] if none else []), *bad]
    return "" if not said else (
        "the user reads beside every fix its name, what was wrong and why this one, in your words: " + "; ".join(said))


#: where a turn notes that the words of the fix in hand were asked for once already; the fix's build takes it off
ASKED = "words_asked"


def ask_once(seen: MutableMapping[str, Any], words: Mapping[str, str], ids: Callable[[str], list[str]] = lambda _t: []) -> str:
    """What is lacking, the first time this fix lacks anything; "" ever after, and when nothing does."""
    said = "" if seen.get(ASKED) else lacking(words, ids)
    if said:
        seen[ASKED] = True
    return said


__all__ = ["ASKED", "MOST", "PROPERTIES", "TOOL_FIELD", "ask_once", "lacking", "of"]
