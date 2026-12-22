# Responsibility: THE PARTS CHECKLIST'S ROWS, as the request card shows them: the reader's checked reading of the user's
#   notes turned into one row per phrase that holds ("frame rail -> part 9 -> 3-4 mm") and one line per phrase not
#   placed, the parts in words ("parts 2, 3 and 5", "the rest of the part") and each size in words.
# Boundaries: pure over the stored reading and the check's kept parts (plain data); nothing here reads the store, the
#   clock or a model.
# Collaborates with: application/part_matches.py (which re-exports it and draws the card), render/part_pictures.py (each
#   part's number and colour), engines/fea_part_sizes.py (rows along the edges), contracts/body_names.py.
"""The parts checklist's rows and their words (moved out of application/part_matches.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: the parts listed in the picker at most (the largest first beyond it)
MAX_LISTED = 60


def _num(pid: str) -> str:
    return str(pid).rsplit("_", 1)[-1]


def parts_words(ids: list[str], names: dict[str, str] | None = None) -> str:
    """"part 9", "parts 2, 3 and 5", "parts 1-4 and 7" (runs of three or more joined); an area inside a part
    (NOTE-6) by its own name ("4 holes, 8.5 mm across"), two at most, then how many."""
    names = names or {}
    areas = [names[p] for p in ids if p in names]
    ids = [p for p in ids if p not in names]
    said = _part_words(ids) if ids else ""
    if areas:
        # one area by its name; several alike ("2 bosses ...", "2 bosses ...") or long names as a count
        uniq = list(dict.fromkeys(areas))
        if len(uniq) == 1 and len(areas) == 1:
            shown = uniq[0]
        elif len(areas) == 2 and len(uniq) == 2 and len(uniq[0]) + len(uniq[1]) <= 44:
            shown = f"{uniq[0]} and {uniq[1]}"
        else:
            shown = f"{len(areas)} areas"
        return f"{said}, {shown}" if said else shown
    return said


def _where(e: Mapping, ids: list[str], names: dict[str, str], one_part: bool) -> str:
    """Where a row's size goes, in words: "parts 9-12", "4 holes, 8.5 mm across", "the other 6 parts", and on a
    single part "the rest of the part" / "the whole part"."""
    if e.get("rest_parts") and not e.get("parts"):
        if one_part:
            return "the rest of the part"
        return f"the other {len(ids)} part{'s' if len(ids) != 1 else ''}"
    if one_part and [p for p in ids if p not in names] == ["Part_1"]:
        areas = [p for p in ids if p in names]
        return "the whole part" + (f", {parts_words(areas, names)}" if areas else "")
    return parts_words(ids, names)


WHOLE_PART, REST_OF_PART = "the whole part", "the rest of the part"


def whole_or_rest(rows: list[dict]) -> list[dict]:
    """On a single part, a size the reader put on everything else (`rest`) is "the rest of the part" only when another
    row of the checklist sizes a place of its own (an area, a picked face); alone it is "the whole part" (the C5
    knuckle, 26 Nov: "3 mm elements on the rest of the part" for the first size typed). Pure."""
    others = any(not r.get("rest") and not r.get("count") and r.get("size") for r in rows)
    return [({**r, "parts_text": REST_OF_PART if others else WHOLE_PART} if r.get("rest") else r) for r in rows]


def _part_words(ids: list[str]) -> str:
    nums = sorted({int(_num(p)) for p in ids if _num(p).isdigit()})
    if not nums:
        return ""
    runs: list[str] = []
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        runs.extend([f"{nums[i]}–{nums[j]}"] if j - i >= 2 else [str(n) for n in nums[i:j + 1]])
        i = j + 1
    if len(nums) == 1:
        return f"part {runs[0]}"
    if len(runs) > 4:
        # a long scatter of parts ("parts 5–8, 11–14, 19, 62, ...") is a count: the model shows which
        return f"{len(nums)} parts"
    return "parts " + (", ".join(runs[:-1]) + " and " + runs[-1] if len(runs) > 1 else runs[0])


def _mm(v) -> str:
    x = float(v)
    return f"{x:.3g}"


def size_words(e: Mapping) -> str:
    ask = str(e.get("ask") or "size")
    if ask == "size":
        lo, hi = e.get("min_mm"), e.get("max_mm")
        if lo is None or hi is None:
            return ""
        return f"{_mm(lo)} mm" if abs(float(lo) - float(hi)) < 1e-12 else f"{_mm(lo)}–{_mm(hi)} mm"
    return {"refine": "finer", "coarsen": "coarser", "name": "named"}.get(ask, "")


def _unsure_text(u: Mapping) -> str:
    """The card's line for a phrase not placed: which part was unclear, or (NOTE-21) which one of several places."""
    quote = " ".join(str(u.get("quote") or "").split())        # CHAT-new3: whole, never cut
    n = u.get("which_one")
    if isinstance(n, int) and n > 1:
        noun = str(u.get("noun") or "place")
        nouns = noun + ("es" if noun.endswith(("ch", "sh", "s", "x")) else "s")
        return f"Not set yet: “{quote}” - there are {n} {nouns}, click the one you mean"
    if u.get("none_of"):
        # NOTE-23: a kind of place the part does not have - none found, the face asked for
        noun = str(u["none_of"])
        nouns = noun + ("es" if noun.endswith(("ch", "sh", "s", "x")) else "s")
        return f"Not set yet: “{quote}” - no {nouns} on this part, click the face you mean"
    return f"Couldn't tell which part is “{quote}”"


def rows_of(reading: Mapping, seen: Mapping, session_id: str) -> dict | None:
    """The card's rows from a checked reading: one per phrase that holds ("frame rail → part 9 → 3–4 mm"), one
    line per phrase the model could not place ("Couldn't tell which part is 'X'"); None when the notes name no
    part (or the AI step did not answer: the run reads them again)."""
    from meshpipeline.render.part_pictures import colour_of, number
    if reading.get("status") != "used":
        return None
    table = list(seen.get("table") or [])
    names = {str(r["id"]): str(r.get("name") or "") for r in table if r.get("feature")}
    one_part = sum(1 for r in table if not r.get("feature")) == 1
    rows = []
    from meshpipeline.engines.fea_part_sizes import _edges_entry
    for e in reading.get("entries") or []:
        ids = [*e.get("parts", []), *e.get("rest_parts", [])]
        # NOTE-xx: "finer at the edges" goes along the part's sharp edges, never on the whole part - the row says so
        edges = _edges_entry(e, set(names))
        # CHAT-new3: the user's words whole (the card wraps them), never cut with "…"
        rows.append({"phrase": e.get("phrase"), "words": " ".join(str(e.get("quote") or "").split()),
                     "quote": e.get("quote") or "", "parts": ids,
                     # NOTE-54: the holes our reading took for "the bolt holes", by their sizes
                     "parts_text": "the edges" if edges else (str(e["chosen"]) if e.get("chosen") else
                                                              _where(e, ids, names, one_part)),
                     **({"chosen": True} if e.get("chosen") else {}),
                     "size": size_words(e), "picked": e.get("why") == "picked by you",
                     **({"edges": True} if edges else {}),
                     **({"rest": True} if one_part and e.get("rest_parts") and not e.get("parts") and not edges
                        else {})})
    unsure = [{"phrase": u.get("phrase"), "words": " ".join(str(u.get("quote") or "").split()),
               "quote": u.get("quote") or "",
               "text": _unsure_text(u), "size": size_words(u),
               # NOTE-21: one place named, several it could be - how many, and what they are
               **({"which_one": int(u["which_one"]), "noun": str(u.get("noun") or "")}
                  if isinstance(u.get("which_one"), int) else {}),
               # NOTE-23: a kind of place the part does not have - which, and what it does have
               **({"none_of": str(u["none_of"]), "noun": str(u["none_of"]), "found": str(u.get("found") or "")}
                  if u.get("none_of") else {})}
              for u in reading.get("unsure") or []]
    if not rows and not unsure:
        return None
    rows = whole_or_rest(rows)
    # WHAT A ROW COVERS on the picture: its parts, and the areas inside them no other row sized (a part's size holds
    # on its holes and fillets too, unless they were named for their own) - so "the rest of the part" lights the
    # whole rest of it
    inside = {str(r["id"]): str(r.get("in_part") or "") for r in table if r.get("feature")}
    claimed = {p for r in rows for p in r["parts"]}
    for r in rows:
        lit = [*r["parts"], *[f for f, p in inside.items() if p in r["parts"] and f not in claimed]]
        if len(lit) > len(r["parts"]):
            r["lit"] = lit
    parts = [{"id": r["id"], "n": number(r["id"]),
              "name": (str(r.get("name") or "") if r.get("feature") else readable(r.get("name") or "")),
              "colour": colour_of(i)}
             for i, r in enumerate(table)]
    if len(parts) > MAX_LISTED:
        keep = {r["id"] for r in sorted(table, key=lambda r: -float(r.get("volume_mm3") or 0))[:MAX_LISTED]}
        parts = [p for p in parts if p["id"] in keep]
    # order: the part under each id of the card's id picture (the table's order)
    out: dict[str, Any] = {"status": "done", "rows": rows, "unsure": unsure, "parts": parts,
                           "order": [r["id"] for r in table]}
    # the part each area is inside: a click on an area picks its part unless the row is about areas
    if inside:
        out["inside"] = {f: p for f, p in inside.items() if p}
    # THE CARD'S VIEWS (render/part_pictures CARD_VIEWS): the first view always, the second only when the first
    # hides a part
    stored = {p.get("name") for p in seen.get("pictures") or []}
    views = [{k: v[k] for k in ("name", "w", "h", "tags", "hidden", "rings") if k in v} for v in seen.get("views") or []
             if v.get("name") in stored and f"{v.get('name')}_ids" in stored]
    if views:
        out["views"] = views if views[0].get("hidden") else views[:1]
    # THE MODEL THE USER TURNS (GET .../check/parts/model): the console draws it in 3D, the pictures its fallback
    if seen.get("model"):
        out["model"] = True
    return out


def readable(name: str) -> str:
    """A CAD part name shown to the user only when it reads as a name ("Bolt M8", "Rail"); "p5 (3)", "Body1",
    "Solid_12" and the like say nothing and are left out. The one rule every body name follows (contracts/body_names,
    NOTE-52)."""
    from meshpipeline.contracts.body_names import readable as _readable
    return _readable(name)


__all__ = ["MAX_LISTED", "REST_OF_PART", "WHOLE_PART", "parts_words", "readable", "rows_of", "size_words",
           "whole_or_rest"]
