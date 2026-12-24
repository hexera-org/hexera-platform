# Responsibility: THE BODIES OF THE FILE, as they are drawn, before an assembly is joined where its bodies touch: what the first
#   card of an assembly stands on when its join takes long. A body has an id of its own (body7), never a part's: the join cuts
#   bodies that overlap, and a part's number can stand for a piece of another body afterwards.
# Owns: the facts of the bodies as drawn (drawn), the one reading of what each of them became (became), a command moved from
#   bodies to the parts they became (on_parts), all bodies of one name (called, by_name), a body in the user's words (said, said_all), and the
#   same bodies in another reading of the part (follow).
# Boundaries: the facts of a scene.json only: no gmsh, no file, no model. It decides nothing.
# Collaborates with: engineer/gmsh_facts.py (reads the bodies and joins them: gmsh_prep.bond's "bodies"), engineer/session.py and
#   engineer/record.py (a record whose commands name bodies meets the joined part), engines/said_names.py (what the user reads).
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from meshpipeline.cad.regions import _meaningful

#: a command's words and numbers, never places
NOT_PLACES = frozenset({"id", "op", "sources", "note", "warnings", "code"})
#: the same body in another reading: its volume this alike (the join keeps a body's volume to a thousandth: gmsh_prep), its
#: middle this close, as a share of the part's size (a screw whose thread the join cuts: 1.2 thousandths, of 64 assemblies the most)
SAME_VOLUME, SAME_PLACE = 2e-3, 2e-3
#: what is not known of an assembly before its join, in the words the page and Opus say it in
JOINED_LATER = "the faces of its joined parts"
#: between the names of the bodies that a part of the joined part lies in
OVERLAPS = " where it overlaps "


def is_body(ref: Any) -> bool:
    return isinstance(ref, str) and ref[:4] == "body" and ref[4:].isdigit()


def is_part(ref: Any) -> bool:
    """Whether a place is a whole part: one of the joined part's (P3), or a body of the file (body3)."""
    return is_body(ref) or (isinstance(ref, str) and ref[:1] == "P" and ref[1:].isdigit())


def id_of(tag: Any) -> str:
    return f"body{int(tag)}"


def drawn(facts: Mapping[str, Any], finest: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(the facts of the part as drawn, before its join, with bodies only; what is said of it as a whole). A face or an edge has
    no number here that anybody may use: the join gives the faces of bodies that touch new ones. `finest`: the finest things
    drawn (engineer/scene.finest), told by place and body."""
    area = {r["id"]: float(r.get("area_mm2") or 0.0) for r in facts["faces"]}
    rows = [{**p, "id": id_of(p["tag"]), "touches": [], "area_mm2": sum(area.get(f, 0.0) for f in p["faces"])} for p in facts["parts"]]
    whole = {"bodies": len(rows), "faces": len(facts["faces"])}
    if fine := _of_bodies(finest):
        whole["finest_in_the_cad"] = fine
    return {**facts, "parts": rows, "faces": [], "edges": []}, whole


def _of_bodies(v: Any) -> Any:
    """What is said of faces and edges by number, said by body and place."""
    if isinstance(v, Mapping):
        return {("body" if k == "part" else "bodies" if k == "parts" else k): _of_bodies(x) for k, x in v.items() if k not in ("face", "edge")}
    if isinstance(v, list):
        return [_of_bodies(x) for x in v]
    return id_of(v[1:]) if isinstance(v, str) and v[:1] == "P" and v[1:].isdigit() else v


def as_drawn(facts: Mapping[str, Any] | None) -> bool:
    """Whether these are the facts of the bodies before their join."""
    return any(is_body(p.get("id")) for p in (facts or {}).get("parts") or [])


def became(facts: Mapping[str, Any] | None) -> dict[str, list[str]]:
    """THE ONE READING of "this body became these parts": every body of the file -> the parts it is in the joined part, those it
    shares with a body it overlaps among them. {} for a part with one body, and before the join."""
    of = ((facts or {}).get("loaded") or {}).get("bodies") or {}
    return {str(b): [str(p) for p in parts] for b, parts in of.items()}


def of_part(ref: str, facts: Mapping[str, Any] | None) -> list[str]:
    """The bodies of the file a part of the joined part comes from: two where they overlap."""
    return [b for b, parts in became(facts).items() if ref in parts]


def on_parts(obj: Any, to: Mapping[str, Any]) -> Any:
    """A command, a line or a list of them with its places renamed (`to`: an id -> its id now, or the several it became). One that
    became several stands for all of them, a pair of bodies for every pair of theirs; an id `to` does not hold stays."""
    if isinstance(obj, str):
        got = to.get(obj, obj)
        return got[0] if isinstance(got, list) and len(got) == 1 else got
    if isinstance(obj, list):
        out: list[Any] = []
        for v in obj:
            now = on_parts(v, to)
            out += now if isinstance(v, str) and isinstance(now, list) else [now]
        # (two bodies that overlap share a part: once is enough)
        return list(dict.fromkeys(out)) if out and all(isinstance(v, str) for v in out) else out
    if isinstance(obj, Mapping):
        return {k: v if k in NOT_PLACES else _pairs(v, to) if k == "pairs" else on_parts(v, to) for k, v in obj.items()}
    return obj


def _pairs(v: Any, to: Mapping[str, Any]) -> Any:
    if not isinstance(v, list):
        return on_parts(v, to)
    out: list[Any] = []
    for pair in v:
        if not (isinstance(pair, list) and len(pair) == 2 and all(isinstance(r, str) for r in pair)):
            out.append(on_parts(pair, to))
            continue
        a, b = ([got] if isinstance(got := on_parts(r, to), str) else got for r in pair)
        out += [[x, y] for x in a for y in b if x != y]
    return out


def names_bodies(obj: Any) -> bool:
    """Whether a command, a line or a list of them names a body, or all of one name, where a place stands."""
    if isinstance(obj, Mapping):
        return "called" in obj or any(names_bodies(v) for k, v in obj.items() if k not in NOT_PLACES)
    return any(map(names_bodies, obj)) if isinstance(obj, list | tuple) else is_body(obj)


def follow(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, list[str]]:
    """The bodies of one reading -> the parts they are in another, joined one (the talk's part and a run's, read from another copy
    of the file): by the same place and volume, whatever its number. One that is not found is left out."""
    of = became(new)
    if not of or not as_drawn(old):
        return {}
    rows = {str(p["id"]): p for p in new.get("parts") or []}
    reach = SAME_PLACE * float(new.get("diag_mm") or old.get("diag_mm") or 1.0)
    now = {}
    for b, parts in of.items():
        own = [rows[p] for p in parts if p in rows]
        volume = sum(float(p.get("volume_mm3") or 0.0) for p in own)
        if own and volume:
            now[b] = volume, [sum(float(p["volume_mm3"]) * float(p["centre_mm"][i]) for p in own) / volume for i in range(3)]
    out: dict[str, list[str]] = {}
    for row in old.get("parts") or []:
        volume, at = float(row.get("volume_mm3") or 0.0), [float(x) for x in row.get("centre_mm") or [0, 0, 0]]

        def off(b: str, volume: float = volume, at: list[float] = at) -> float:
            return math.dist(now[b][1], at) if abs(now[b][0] - volume) <= SAME_VOLUME * abs(volume) + 1e-9 else math.inf
        same = str(row["id"])
        best = same if same in now and off(same) <= reach else min(now, key=off, default="")
        if best and off(best) <= reach:
            out[same] = of[best]
    return out


def called(name: Any, rows: Iterable[Mapping[str, Any]]) -> list[str]:
    """The ids of all parts or bodies the file gives this name, those where such a body overlaps another among them."""
    want = _plain(name)
    return [str(p["id"]) for p in rows if want and want in (_plain(p.get("name")), *map(_plain, _last(p.get("name")).split(OVERLAPS)))]


def name_of_all(names: Iterable[str]) -> str:
    """What a part of the joined part is called: the name of its body as the file has it, or those of the bodies that overlap in it.
    One that nobody gave is left out."""
    own = [n for n in names if own_name({"name": n})]
    return own[0] if len(own) == 1 else OVERLAPS.join(dict.fromkeys(map(_last, own)))


def by_name(obj: Any, rows: list[Mapping[str, Any]]) -> Any:
    """A command with {"called": a name} among its places replaced by the ids of all of that name (one nobody has stays, and is
    refused: engineer/controls.Checker.places)."""
    if isinstance(obj, list):
        out: list[Any] = []
        for v in obj:
            own = called(v["called"], rows) if isinstance(v, Mapping) and "called" in v else []
            out += own or [by_name(v, rows)]
        return out
    if isinstance(obj, Mapping):
        return {k: v if k in NOT_PLACES else by_name(v, rows) for k, v in obj.items()}
    return obj


def _plain(name: Any) -> str:
    return " ".join(str(name or "").split()).casefold()


def _last(name: Any) -> str:
    return str(name or "").rsplit("/", 1)[-1].strip()


def own_name(row: Mapping[str, Any]) -> str:
    """The name somebody gave this body or part in the file; "" for none, or for one the program that wrote the file made up."""
    name = _last(row.get("name"))
    return name if _meaningful(name) else ""


def said(ref: str, rows: Iterable[Mapping[str, Any]]) -> str:
    """One body in the user's words: the name its file gives it, when it is that one's alone; else what tells it apart, its size and
    its place."""
    every = list(rows)
    row = next((p for p in every if p.get("id") == ref), None)
    return "a part" if row is None else _said(row, sum(_plain(own_name(p)) == _plain(own_name(row)) for p in every))


def said_all(rows: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """Each body in the user's words (said): an assembly has a thousand of them, and a card names every one."""
    every = list(rows)
    many = Counter(n for p in every for n in {_plain(p.get("name")), _plain(_last(p.get("name")))})
    return {str(p["id"]): _said(p, many[_plain(own_name(p))]) for p in every}


def _said(row: Mapping[str, Any], of_its_name: int) -> str:
    name = own_name(row)
    if name and of_its_name == 1:
        return name
    box = [float(v) for v in row["box_mm"]]
    size = " x ".join(f"{v:.3g}" for v in sorted((box[i + 3] - box[i] for i in range(3)), reverse=True))
    middle = ", ".join(f"{(box[i] + box[i + 3]) / 2 + 0.0:.4g}" for i in range(3))
    return f"the {name or 'part'} of {size} mm near ({middle})"
