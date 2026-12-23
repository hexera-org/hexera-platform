# Responsibility: THE MODEL'S READING OF A SPEC FILLED AND HELD TO WHAT CAN BE MESHED (NOTE-53, spec15, NOTE-46, NOTE-49): the
#   asks among the user's words (never a question), a body's treatment or a whole-model setting the words state that the
#   model's reading left out, and a whole-mesh size no machine can mesh said as its one not-possible row.
# Boundaries: pure over plain data and the measured facts, but for the largest machine's limit when none is given.
# Collaborates with: agents/intake/model_spec_reader.py (which re-exports it), agents/intake/spec_rules.py (the rules'
#   reading of one ask), contracts/model_spec.py, contracts/said_kind.py.
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence

from meshpipeline.agents.intake.spec_rules import _norm, asks_of, rules_read
from meshpipeline.contracts import model_spec as MS
from meshpipeline.contracts import said_kind as SK

logger = logging.getLogger(__name__)

# #
# NOTE-53: the asks, never the questions
# #

def _is_document(w: Mapping) -> bool:
    return str(w.get("source") or "").startswith("document")


def asks_only(words: Sequence[Mapping]) -> list[dict]:
    """NOTE-53: the words the readers may set anything from - a question or small talk left out, and in a message that
    mixes them ("is 5 mm ok? if so use it everywhere") only its sentences that ask for something."""
    out = []
    for w in words:
        if not SK.asks(w):
            continue
        text = str(w.get("text") or "")
        parts = asks_of(text)
        keep = [p for p in parts if SK.clause_kind(p) == SK.ASK]
        if len(parts) > 1 and keep and len(keep) < len(parts) and not _is_document(w):
            w = {**w, "text": " ".join(keep)}
        out.append(dict(w))
    return out


#: NOTE-spec15: a body's treatment the words name that the model's reading left out
RULE_MISSED = "NOTE-spec15"
MISSED_POINT = "{name}: {what}"
#: NOTE-46 (11 Dec, fault 6): the same for a whole-model setting the words state - "use 5 mm on the whole part" was
#: told "set" by the plan while the card's row set nothing, and the chat then said the size "was not committed"
RULE_MISSED_OPTION = "NOTE-46"

#: NOTE-49 (11 Dec, fault 5): a whole-mesh size no machine can mesh - more than BEYOND times the elements the largest
#: machine holds - is one clear row, "not possible: about N elements; the finest this part allows is X mm", and the whole
#: mesh keeps the size it had ("0.001 mm everywhere" was told set, then "not retained" on the next turn). A size
#: past the largest machine but within BEYOND is the user's, planned as any plan over its limit (PLAN-fea-8) and said.
RULE_NOT_MESHABLE = "NOTE-49"
BEYOND = 100.0
#: regular tetrahedra of edge h fill h^3 / (6 sqrt 2) each: about 8.5 / h^3 elements per unit volume
TETS_PER_CUBE = 8.5


def _count_words(n: float) -> str:
    if n >= 1e12:
        return f"{n:.1e}".replace("e+", " x 10^")
    if n >= 1e9:
        return f"{n / 1e9:,.0f} billion"
    return f"{n / 1e6:,.0f} million"


def not_meshable(size_mm: float, facts: Mapping, limit: int | None = None) -> str:
    """NOTE-49: "" when a whole-mesh size of `size_mm` can be meshed somewhere; else the one plain reason. The volume is
    the bodies' boxes (an upper bound: the count is "about"). Pure but for the largest machine's limit."""
    try:
        vol = 0.0
        for b in facts.get("bodies") or []:
            lo, hi = (b.get("box_mm") or [None, None])[:2]
            if lo and hi:
                vol += max(0.0, (hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2]))
        h = float(size_mm)
        if vol <= 0.0 or h <= 0.0:
            return ""
        if limit is None:
            from meshpipeline.engines.fea_driver import element_limit
            limit = int(element_limit({})[0])
        n = TETS_PER_CUBE * vol / h ** 3
        if n <= BEYOND * limit:
            return ""
        finest = (TETS_PER_CUBE * vol / limit) ** (1.0 / 3.0)
        finest = float(f"{finest * 1.05:.2g}")
        return f"not possible: about {_count_words(n)} elements; the finest this part allows is {finest:g} mm"
    except Exception:  # noqa: BLE001 - not judged: planned as asked
        return ""


def with_meshable_sizes(spec: dict, facts: Mapping, limit: int | None = None) -> dict:
    """NOTE-49: the spec with a whole-mesh size no machine can mesh turned into its one not-possible row (the brief's
    rows and the rules' said rows alike) and taken off the whole mesh, which keeps the size the other rows give it."""
    size = (spec.get("options") or {}).get("global_size_mm")
    if size is None:
        return spec
    why = not_meshable(size, facts, limit)
    if not why:
        return spec
    out = dict(spec)
    rows = [dict(r) for r in spec.get("brief") or [] if isinstance(r, Mapping)]
    gone: set[str] = set()
    for r in rows:
        if any(s.get("path") == "options.global_size_mm" and _num_eq(s.get("value"), size) for s in r.get("set") or []):
            r.update(status="not_possible", why=why, set=[])
            gone.add(_norm(str(r.get("quote") or "")))
    opts = {k: v for k, v in (spec.get("options") or {}).items() if k != "global_size_mm"}
    if rows:
        bodies = [str(b.get("id")) for b in facts.get("bodies") or [] if b.get("id")] or None
        kept = MS.fold(MS.brief_rows(rows), bodies=bodies).get("options") or {}
        if kept.get("global_size_mm") is not None:
            opts["global_size_mm"] = kept["global_size_mm"]
        out["brief"] = MS.brief_rows(rows)
    out["options"] = opts
    said = []
    for s in spec.get("said") or []:
        s = dict(s)
        if _norm(str(s.get("text") or "")) in gone or (not rows and _mm_words(size) in str(s.get("applied_as") or "")):
            s.update(status="not_possible", why=why, applied_as="")
        said.append(s)
    out["said"] = said
    logger.info("model spec: a whole-mesh size of %g mm is not meshable (%s) - %s", float(size), RULE_NOT_MESHABLE, why)
    return out


def _num_eq(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(b)))
    except (TypeError, ValueError):
        return False


def _mm_words(v) -> str:
    """The said row's own words for a whole-mesh size."""
    return f"elements about {float(v):g} mm"


def _same_quote(a, b) -> bool:
    x, y = _norm(str(a or "")), _norm(str(b or ""))
    return bool(x and y) and (x in y or y in x)


def with_missed_treatments(spec: dict, words: Sequence[Mapping], facts: Mapping) -> dict:
    """NOTE-spec15: the model's reading with every body treatment the fixed rules read from the user's own words and
    the model left unset added as a row of its own, quoting the sentence it came from ("Shells on the panels, a hexa
    bottom plate": the model set the panels and dropped the plate, which was then proposed a shell). Only bodies the
    model set nothing for; never over the model's or the user's own setting. Never raises."""
    try:
        have = MS.treatments(spec)
        rows = [dict(r) for r in spec.get("brief") or [] if isinstance(r, Mapping)]
        # NOTE-53: the asks only - a question ("how does a tet mesh differ from a hex mesh?") sets no treatment
        texts = asks_only([w for w in words if not str(w.get("source") or "").startswith("document")] or list(words))
        added: list[dict] = []
        upgraded: list[str] = []
        for w in texts:
            text = str(w.get("text") or "")
            for ask in asks_of(text):
                one = rules_read([{"text": ask, "faces": w.get("faces") or []}], facts)
                for pid, t in MS.treatments(one).items():
                    if pid in have or any(pid in r["about"]["ids"] for r in added):
                        continue
                    name = str((one.get("bodies") or {}).get(pid, {}).get("name") or pid)
                    quote = ask if ask in text else text
                    added.append({"id": f"B{len(rows) + len(added) + 1}",
                                  "about": {"kind": "part", "ids": [pid], "name": name},
                                  "point": MISSED_POINT.format(name=name, what=MS.TREATMENT_WORDS.get(t, t)),
                                  "weight": "stated", "quote": quote[:MS.MAX_TEXT], "source": "",
                                  "status": "applied", "why": "",
                                  "set": [{"path": f"bodies.{pid}.treatment", "value": t}]})
                # NOTE-46: a whole-model setting the words state ("use 5 mm on the whole part") that the model's
                # reading left unset - never over its own value, never where it placed those words on a part
                opts = spec.get("options") or {}
                for key, value, told in MS.read_options(ask):
                    path = f"options.{key}"
                    if key in opts or any(s.get("path") == path for r in added for s in r["set"]):
                        continue
                    if any((r.get("about") or {}).get("ids") and _same_quote(r.get("quote"), ask) for r in rows):
                        continue
                    told_row = next((r for r in rows if _same_quote(r.get("quote"), ask) and not r.get("set")
                                     and (r.get("about") or {}).get("kind") in ("model", "general")), None)
                    if told_row is not None:
                        # the model's own row for these words, kept as a note only: it sets the value now
                        told_row.update(status="applied", why="", set=[{"path": path, "value": value}])
                        upgraded.append(told_row["id"])
                        continue
                    added.append({"id": f"B{len(rows) + len(added) + 1}",
                                  "about": {"kind": "model", "ids": [], "name": ""},
                                  "point": told[:1].upper() + told[1:], "weight": "stated",
                                  "quote": (ask if ask in text else text)[:MS.MAX_TEXT],
                                  "source": str(w.get("source") or ""),
                                  "status": "applied", "why": "", "set": [{"path": path, "value": value}]})
        if not added and not upgraded:
            return spec
        rows = MS.brief_rows(rows + added)
        bodies = [str(b.get("id")) for b in facts.get("bodies") or [] if b.get("id")] or None
        out = dict(spec)
        out.update({k: v for k, v in MS.fold(rows, bodies=bodies).items() if k in MS.FOLDED})
        # the rows the model made keep their own reading of everything else (names, places, said, question)
        out["bodies"] = {**{k: dict(v) for k, v in (spec.get("bodies") or {}).items()},
                         **{k: {**(spec.get("bodies") or {}).get(k, {}), **v} for k, v in out["bodies"].items()}}
        out["brief"] = rows
        now = {a["id"] for a in added} | set(upgraded)
        quotes = {_norm(r["quote"]) for r in rows if r["id"] in upgraded}
        out["said"] = [*(s for s in spec.get("said") or [] if _norm(str(s.get("text") or "")) not in quotes),
                       *({"text": r["quote"], "applied_as": r["point"], "status": "applied", "why": ""}
                         for r in rows if r["id"] in now)]
        logger.info("model spec: %d setting(s) the model left out were read from the words (%s, %s)", len(now),
                    RULE_MISSED, RULE_MISSED_OPTION)
        return out
    except Exception as exc:  # noqa: BLE001 - the model's reading stands as it was
        logger.warning("model spec: the missed treatments were not filled (%s)", type(exc).__name__)
        return spec


__all__ = ["BEYOND", "MISSED_POINT", "RULE_MISSED", "RULE_MISSED_OPTION", "RULE_NOT_MESHABLE", "TETS_PER_CUBE",
           "asks_only", "not_meshable", "with_meshable_sizes", "with_missed_treatments"]
