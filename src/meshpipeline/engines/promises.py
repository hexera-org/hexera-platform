# Responsibility: PROMISES KEPT (NOTE-35, NOTE-36). What the system told the user it set - the model spec's settings
# (the "Your model" card), the checklist's rows (the parts reader as the card showed them), the requirements reading's
# rows and the sizes typed with faces picked (the chat's short way) - as ONE normalised list, each promise {id, kind,
# where {whole | bodies | faces | words}, value, quote, told_as, sources}; two sources that disagree about the same
# words are settled here (the user's own pick and the number in their words win) and the disagreement is kept. On the
# plan card's cost (engines/fea_plan_options.requirements_plan) each promise is compared with what the planner is
# handed and mended in code where that is exact. Routes whose planners cannot be probed yet record each promise "not checked on this
# route" - never silently skipped.
# Boundaries: pure over plain data, except `write` / `not_checked` (the run's workspace and its progress line). Never
# raises into a run: a guard that fails leaves the run as it was, logged. Reads the readers, never rewrites them.
# Collaborates with: engines/mesh_requirements (bind_picks, says_whole_mesh, plain_size_mm, picked_where, bucket),
# engines/fea_requirements (whole_sizes),
# agents/intake/plan_talk.plain_face_rows (the chat's short way is from_pick), contracts/model_spec.
from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from meshpipeline.contracts import body_names as BN
from meshpipeline.engines import mesh_requirements as MR

logger = logging.getLogger(__name__)

RULE_CHECK = "NOTE-36"           # each promise checked against the planner's inputs before meshing; mended or told
FILE = "promises.json"
#: a size held to within this share of the value promised
TOL = 0.10

MET, DIFFERENTLY, NOT_MET = MR.MET, MR.DIFFERENTLY, MR.NOT_MET
NOT_CHECKED = "not_checked"

#: spec / requirement statuses that were told as set (a promise); a "not possible" row was told as not done
_TOLD_SET = ("applied", "next_best")


def _squash(text: Any) -> str:
    return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


def _same_words(a: Any, b: Any) -> bool:
    x, y = _squash(a), _squash(b)
    return bool(x) and bool(y) and (x in y or y in x)


def _g(v: Any) -> str:
    """A number as the requirements write it (`v` a number or its text: float() reads it)."""
    return MR._g(float(v))


def _promise(kind: str, where: Mapping, value: Any, quote: str, told_as: str, source: str, **extra) -> dict:
    return {"kind": kind, "where": dict(where), "value": value, "quote": " ".join(str(quote or "").split())[:300],
            "told_as": told_as, "sources": [source], **extra}


def where_words(where: Mapping, names: Mapping[str, str] | None = None) -> str:
    """The place of a promise in the user's words, never an id."""
    if where.get("words"):
        return str(where["words"])
    if where.get("faces"):
        n = len(where["faces"])
        return "the face you picked" if n == 1 else f"the {n} faces you picked"
    if where.get("bodies"):
        got = [str((names or {}).get(b) or "") for b in where["bodies"]]
        got = [g for g in got if g]
        n = len(where["bodies"])
        return ", ".join(got[:3]) if got and len(got) == n else ("the part" if n == 1 else f"{n} parts")
    return "the whole mesh"


# #
# (a) THE LIST
# #

def from_pick(note: Mapping | None) -> dict | None:
    """NOTE-35: the promise a note sent with faces picked makes when its words hold one plain size and do not say the
    whole mesh - THE rule the chat's short way (agents/intake/plan_talk.plain_face_rows) and the run (bind_picks,
    NOTE-32) share, so the chat never says "set on the faces you picked" where the run sizes the whole mesh. None
    otherwise."""
    if not isinstance(note, Mapping):
        return None
    from meshpipeline.contracts.user_notes import mark_of
    faces = [f for f in note.get("faces") or () if isinstance(f, Mapping) and f.get("id")]
    text = str(note.get("text") or "")
    if not faces or not text.strip() or mark_of(note) or MR.says_whole_mesh(text):
        return None
    mm = MR.plain_size_mm(text)
    if mm is None:
        return None
    where = {"faces": [str(f["id"]) for f in faces], "words": MR.picked_where(faces)}
    return _promise("size", where, mm, text, f"{_g(mm)} mm on {where['words']}", "pick")


_ROW_KINDS = {"global": "size", "max_edge": "max_edge", "min_edge": "min_edge", "growth": "growth",
              "linear": "order", "quadratic": "order", "control:wall_elements": "wall_elements",
              "thickness": "thickness"}


def _from_requirements(req: Mapping | None) -> list[dict]:
    out: list[dict] = []
    if not isinstance(req, Mapping):
        return out
    sizes = req.get("sizes") or {}
    local = {str(e.get("id")): e for e in req.get("local") or [] if isinstance(e, Mapping)}
    for r in req.get("rows") or []:
        if not isinstance(r, Mapping) or r.get("proposed") is True or r.get("mark"):
            continue
        f, quote, asked = str(r.get("field") or ""), str(r.get("quote") or ""), str(r.get("asked") or "")
        src = "settings" if r.get("from") == "settings" else "notes"
        if f == "global" and sizes.get("global_mm") is not None:
            out.append(_promise("size", {"whole": True}, float(sizes["global_mm"]), quote, asked, src, row=r.get("id")))
        elif f == "local":
            e = local.get(str(r.get("id"))) or {}
            what = str(e.get("what") or "size")
            where = ({"faces": [str(x) for x in e["faces"]], "words": str(e.get("where") or "")} if e.get("faces")
                     else {"words": str(e.get("where") or "")})
            out.append(_promise("size" if what == "size" else what, where, e.get("mm"), quote, asked, src,
                                row=r.get("id")))
        elif f.startswith(MR.NOT_PLACED):
            continue                     # told not met by the reading itself (NOTE-34)
        elif f in _ROW_KINDS:
            value = {"max_edge": sizes.get("max_edge_mm"), "min_edge": sizes.get("min_edge_mm"),
                     "growth": sizes.get("growth"), "linear": 1, "quadratic": 2}.get(f)
            if f == "control:wall_elements":
                value = ((req.get("controls") or {}).get("wall_elements") or {}).get("value")
            out.append(_promise(_ROW_KINDS[f], {"whole": True}, value, quote, asked, src, row=r.get("id")))
        elif f.startswith("cells:"):
            out.append(_promise("count", {"whole": True}, None, quote, asked, src, row=r.get("id"), after=True))
        elif f.startswith(("limit:", "layers:", "control:")) or f == "near_wall":
            out.append(_promise("other", {"whole": True}, None, quote, asked, src, row=r.get("id"), after=True))
    return out


def _from_checklist(reading: Mapping | None) -> list[dict]:
    """The checklist's rows as the card showed them (the parts reader's entries the user approved)."""
    out: list[dict] = []
    if not isinstance(reading, Mapping) or reading.get("status") != "used":
        return out
    features = dict(reading.get("features") or {})
    for e in reading.get("entries") or []:
        if not isinstance(e, Mapping) or e.get("ask") != "size" or e.get("min_mm") is None:
            continue
        if e.get("min_mm") != e.get("max_mm"):
            continue                     # a range: the planner holds a band - left to the report
        parts = [str(p) for p in e.get("parts") or []]
        faces = [str(f) for p in parts if p in features for f in features[p]]
        bodies = [p for p in parts if p not in features]
        where = {"faces": faces} if faces and not bodies else {"bodies": bodies} if bodies and not faces else {}
        if not where:
            continue
        out.append(_promise("size", where, float(e["min_mm"]), str(e.get("quote") or ""),
                            f"{_g(float(e['min_mm']))} mm", "checklist"))
    return out


def _from_spec(spec: Mapping | None) -> list[dict]:
    out: list[dict] = []
    if not isinstance(spec, Mapping):
        return out
    quotes: dict[str, str] = {}
    status: dict[str, str] = {}
    for r in spec.get("brief") or []:
        if isinstance(r, Mapping):
            for s in r.get("set") or []:
                if isinstance(s, Mapping) and s.get("path"):
                    quotes[str(s["path"])] = str(r.get("quote") or "")
                    status[str(s["path"])] = str(r.get("status") or "applied")
    names = {str(k): str((v or {}).get("name") or "") for k, v in (spec.get("bodies") or {}).items()}
    for bid, b in (spec.get("bodies") or {}).items():
        if not isinstance(b, Mapping):
            continue
        for key, kind in (("treatment", "treatment"), ("size_mm", "size"), ("element_order", "order"),
                          ("thickness_mm", "thickness")):
            v = b.get(key)
            path = f"bodies.{bid}.{key}"
            if v in (None, "") or status.get(path, "applied") not in _TOLD_SET:
                continue
            told = (f"{_g(v)} mm" if kind in ("size", "thickness") else
                    f"{'1st' if v == 1 else '2nd'}-order elements" if kind == "order" else str(v).replace("_", " "))
            out.append(_promise(kind, {"bodies": [str(bid)], "words": names.get(str(bid)) or ""}, v,
                                quotes.get(path, ""), f"{told} on {names.get(str(bid)) or 'the part'}", "spec"))
    for fid, f in (spec.get("faces") or {}).items():
        if isinstance(f, Mapping) and f.get("size_mm") is not None:
            path = f"faces.{fid}.size_mm"
            out.append(_promise("size", {"faces": [str(fid)]}, float(f["size_mm"]), quotes.get(path, ""),
                                f"{_g(f['size_mm'])} mm on the face you picked", "spec"))
    return out


_PLACE_RANK = {"pick": 0, "spec": 1, "notes": 2, "settings": 3, "checklist": 4}


def _rank(p: Mapping) -> tuple:
    w = p.get("where") or {}
    return (0 if w.get("faces") and "pick" in p["sources"] else 1 if w.get("faces") else 2 if w.get("bodies") else 3,
            min(_PLACE_RANK.get(s, 9) for s in p["sources"]))


def build(*, req: Mapping | None = None, spec: Mapping | None = None, checklist: Mapping | None = None,
          notes: Iterable[Mapping] = ()) -> dict:
    """NOTE-35: THE PROMISE LIST: {"promises": [...], "disagreements": [...]}. Promises about the same words and the
    same kind are one: its place is the user's own pick before a place a reader chose, and its value the number the
    user's own words hold; where the sources said different things that is kept in `disagreements` (and on the
    promise, `overruled`). Pure."""
    from meshpipeline.contracts.user_notes import own_notes
    own = own_notes(list(notes or []))
    picks = [p for p in (from_pick(n) for n in own) if p]
    # each picked face's signature (area, centre): a face id is trusted on a run only with it (NOTE-17)
    sigs = {str(f["id"]): dict(f["sig"]) for n in own for f in n.get("faces") or ()
            if isinstance(f, Mapping) and f.get("id") and isinstance(f.get("sig"), Mapping)}
    items = [*picks, *_from_spec(spec), *_from_requirements(req), *_from_checklist(checklist)]
    groups: list[list[dict]] = []
    for p in items:
        g = next((g for g in groups if g[0]["kind"] == p["kind"] and (
            (p["quote"] and _same_words(g[0]["quote"], p["quote"]))
            or (not p["quote"] and not g[0]["quote"] and g[0]["where"] == p["where"]))), None)
        if g is None:
            groups.append([p])
        else:
            g.append(p)
    out, disagreements = [], []
    for k, g in enumerate(groups, start=1):
        g = sorted(g, key=_rank)
        best = dict(g[0])
        best["sources"] = sorted({s for p in g for s in p["sources"]}, key=lambda s: _PLACE_RANK.get(s, 9))
        typed = MR.plain_size_mm(best["quote"]) if best["kind"] == "size" else None
        values = {p["value"] for p in g if p["value"] is not None}
        if typed is not None and any(abs(float(v) - typed) <= 1e-9 for v in values if isinstance(v, (int, float))):
            best["value"] = typed
        rows = [p.get("row") for p in g if p.get("row")]
        if rows:
            best["row"] = rows[0]
        others = [p for p in g[1:] if p["where"] != best["where"] or p["value"] != best["value"]]
        if others:
            said = [{"source": p["sources"][0], "where": p["where"], "value": p["value"]} for p in others]
            best["overruled"] = said
            disagreements.append({"quote": best["quote"], "kept": {"where": best["where"], "value": best["value"]},
                                  "others": said})
        faces = (best.get("where") or {}).get("faces") or []
        if any(f in sigs for f in faces):
            best["sigs"] = {f: sigs[f] for f in faces if f in sigs}
        best["id"] = f"P{k}"
        out.append(best)
    return {"promises": out, "disagreements": disagreements}


# #
# (b) THE CHECK BEFORE MESHING (solid FEA): each promise against what the planner is handed
# #

def _mid_mm(e: Mapping) -> float | None:
    try:
        return 0.5 * (float(e["min_m"]) + float(e["max_m"])) * 1000.0
    except (KeyError, TypeError, ValueError):
        return None


def _near(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) <= TOL * max(abs(float(b)), 1e-12)


def _is_area(e: Mapping) -> bool:
    return bool(e.get("faces"))


def check_solid(promises: list[dict], sizes: dict, *, part_ids: Iterable[str],
                known_faces: Iterable[str] | None = None, gone: Iterable[str] = (), fm=None,
                body_names: Iterable[str] = ()) -> tuple[dict, bool]:
    """NOTE-36 on the solid route: each size promise against the planner's sizes (`sizes`, PLAN-fea-29's part / area ->
    {min_m, max_m, faces?, whole?, quote?}), MENDED where that is exact: a size on picked faces forced onto them - and
    the same words taken off a whole part, whose own size the caller gives back (fea_requirements.whole_sizes); a
    body's promised size put back on it. `gone`: the lines the parts reader told for faces no longer on the model
    (never mended by id). Returns (the sizes, whether a pick's words were taken off a part or a picked face was lost -
    the caller then gives the whole mesh's size back). Pure: no result rows (nothing showed them)."""
    sizes = {k: dict(v) for k, v in (sizes or {}).items()}
    parts = [str(p) for p in part_ids] or ["Part_1"]
    known = set(known_faces) if known_faces is not None else None
    gone_lines = [str(x) for x in gone or ()]
    changed = False
    face_promises = [p for p in promises if p["kind"] == "size" and (p.get("where") or {}).get("faces")]
    # part entries a promise stands behind (a body's size from the spec or the checklist): never taken off
    claimed = {str(b) for p in promises if p["kind"] == "size" for b in (p.get("where") or {}).get("bodies") or []}
    # sizes on picked faces first: they may take a whole part's entry made of the same words off it
    for p in face_promises:
        faces, v = [str(f) for f in p["where"]["faces"]], p["value"]
        if v is None:
            continue
        lost = _lost_faces(fm, faces, p.get("sigs") or {})
        if lost:
            # a face id is not the face the user saw (the part was renumbered, MESH-1g): never sized as another face
            for k in [k for k, e in sizes.items() if _is_area(e) and str(k).startswith(SPEC_AREA)]:
                sizes[k]["faces"] = [f for f in sizes[k]["faces"] if str(f) not in lost]
                if not sizes[k]["faces"]:
                    sizes.pop(k)
            faces = [f for f in faces if f not in lost]
            if not faces:
                changed = True
                continue
        held = [k for k, e in sizes.items() if _is_area(e) and set(map(str, e["faces"])) & set(faces)
                and _near(_mid_mm(e), v)]
        covered = {str(f) for k in held for f in sizes[k]["faces"]}
        wide = [k for k, e in sizes.items() if not _is_area(e) and not e.get("whole") and k not in claimed
                and _near(_mid_mm(e), v) and _same_words(e.get("quote"), p["quote"])]
        # NOTE-43: a body another reader sized from these same words (the model spec's "3 mm (Your model)", F13) is
        # taken off too - unless the words say the body ("this part", its name)
        if not MR.says_body(p["quote"], body_names):
            over = {str(b) for o in p.get("overruled") or () if isinstance(o, Mapping) and _near(o.get("value"), v)
                    for b in (o.get("where") or {}).get("bodies") or ()}
            wide += [k for k in sorted(over) if k in sizes and k not in wide and not _is_area(sizes[k])
                     and not sizes[k].get("whole") and k not in claimed and _near(_mid_mm(sizes[k]), v)]
        for k in wide:
            sizes.pop(k)                      # the pick's words never size a whole part (NOTE-31)
        if set(faces) <= covered:
            changed = changed or bool(wide) or bool(lost)
            continue
        if any(_same_words(p["quote"], line.split('":', 1)[0]) for line in gone_lines):
            continue                          # the faces picked are not on the part as meshed: no other face guessed
        missing = [f for f in faces if f not in covered and (known is None or f in known)]
        if not missing:
            continue
        mm = float(v) * 1e-3
        sizes[f"Promise_{p['id']}"] = {"min_m": mm, "max_m": mm, "faces": missing, "name": where_words(p["where"]),
                                       "quote": p["quote"], "rule": RULE_CHECK}
        changed = True
    for p in promises:
        w, v = p.get("where") or {}, p["value"]
        if p in face_promises or p["kind"] != "size" or not w.get("bodies") or v is None:
            continue
        bad = [b for b in w["bodies"] if not _near(_mid_mm(sizes.get(b) or {}), v)]
        changed = changed or bool(bad)
        for b in bad:
            if b in parts:
                sizes[b] = {"min_m": float(v) * 1e-3, "max_m": float(v) * 1e-3, "quote": p["quote"],
                            "rule": RULE_CHECK}
    return sizes, changed


#: the planner's area made from a face the model spec sized (engines/fea_driver.spec_sizes)
SPEC_AREA = "Spec_Face_"


def _lost_faces(fm, faces: Iterable[str], sigs: Mapping) -> list[str]:
    """The faces whose signature does not match the face of that name on the part as meshed (cad/face_map.same_face);
    none when the face map or the signatures cannot say."""
    if fm is None or not sigs:
        return []
    from meshpipeline.cad.face_map import same_face
    out = []
    for f in faces:
        sig = sigs.get(f)
        try:
            if isinstance(sig, Mapping) and not same_face(fm, f, dict(sig)):
                out.append(f)
        except Exception as exc:  # noqa: BLE001 - a face that cannot be checked is left to the report
            logger.debug("promises: face %s not checked (%s)", f, type(exc).__name__)
    return out


def mend_solid(state: Mapping | None, asked: Mapping | None, part_sizes: Mapping | None, sizes: dict | None,
               record: Mapping, surface, diag_m: float) -> dict | None:
    """NOTE-36's check on the solid route, with no workspace: the sizes to plan with. THE ONE COPY the plan step's
    cost (engines/fea_plan_options.requirements_plan) uses, so the count on the plan card is the run's own. Raises
    only what its callers guard."""
    from meshpipeline.engines import fea_plan as P
    from meshpipeline.engines import fea_requirements as FR
    state = state or {}
    req = MR.requirements_of(asked or {}) or {}
    built = build(req=req, spec=state.get("model_spec"), checklist=state.get("part_matches"),
                  notes=state.get("user_notes") or [])
    if not built["promises"]:
        return sizes
    parts = FR.part_ids(P.zones(record))
    names = getattr(surface, "names", None)
    mended, changed = check_solid(built["promises"], sizes or {}, part_ids=parts,
                                  known_faces=list(names) if names else None,
                                  gone=[str(d) for d in (part_sizes or {}).get("dropped") or []], fm=surface,
                                  body_names=[str((b or {}).get("name") or "") for b in
                                              ((state.get("model_spec") or {}).get("bodies") or {}).values()
                                              if isinstance(b, Mapping)])
    if changed:
        # the whole mesh's own size back on every part a pick's words were taken off (PLAN-fea-33)
        mended = FR.whole_sizes(mended, req, parts, base_m=P.base_size(diag_m))
    return mended


#: what became of one ask of a chat turn (turn_outcome)
SET, SET_DIFFERENTLY, NOT_PLACED, WAITING = "set", "set_differently", "not_placed", "waiting"


def turn_outcome(note: Mapping | None, spec: Mapping | None = None) -> list[dict]:
    """NOTE-35 FOR THE CHAT: what ONE message (a user note, with its picked faces) actually set, from the card's own
    rows - the one source a chat reply is written from, so it never says "I've set" beside a card row that set nothing.
    One entry per ask read from the message's words: {"asked": what (the card's point), "where": in words, "status":
    SET | SET_DIFFERENTLY (the next best, said why) | NOT_PLACED (nothing set: why) | WAITING (the user's click or the
    reading is still to come), "why", "quote", "words": one plain sentence}. Before the card has read the message, the
    run's own rule for a size typed with a pick (from_pick) is the one entry, SET. Pure; [] when nothing was asked."""
    if not isinstance(note, Mapping):
        return []
    text = str(note.get("text") or "")
    rows = [r for r in (spec or {}).get("brief") or [] if isinstance(r, Mapping)
            and r.get("quote") and _same_words(r["quote"], text) and len(_squash(r["quote"])) <= len(_squash(text))]
    out = []
    for r in rows:
        about = r.get("about") or {}
        kind, ids = str(about.get("kind") or "model"), list(about.get("ids") or [])
        if kind == "part" and ids and BN.is_id_said(about.get("name")):
            # NOTE-52: a part said as the Parts list names it, never its id ("recorded for part 6" on Block)
            about = {**about, "name": BN.listed([str(i) for i in ids], BN.of_spec(spec))}
        where = (str(about.get("name") or "") if kind in ("face", "feature", "part") and about.get("name") else
                 "the whole model" if kind == "model" else (f"{len(ids)} place{'s' if len(ids) != 1 else ''}"
                                                              if ids else "a place not found yet"))
        status = str(r.get("status") or "noted")
        sets = list(r.get("set") or [])
        got = (SET if status == "applied" and sets else
               SET_DIFFERENTLY if status == "next_best" and sets else
               WAITING if kind in ("face", "feature", "part") and not ids else
               NOT_PLACED)
        why = str(r.get("why") or "")
        point = str(r.get("point") or "").rstrip(".")
        words = {SET: f"{point}: set on {where}.", SET_DIFFERENTLY: f"{point}: the nearest there is on {where} - {why}.",
                 WAITING: f"{point}: not set yet - {why or 'pick the place on the model'}.",
                 NOT_PLACED: f"{point}: not set - {why or 'nothing in the model takes it yet'}."}[got]
        out.append({"asked": point, "where": where, "status": got, "why": why, "quote": str(r["quote"]),
                    "words": words})
    if not out:
        p = from_pick(note)
        if p is not None:
            out.append({"asked": f"{_g(p['value'])} mm elements", "where": p["where"]["words"], "status": SET,
                        "why": "", "quote": p["quote"], "words": f"{_g(p['value'])} mm elements: set on "
                                                                  f"{p['where']['words']}."})
    return out


def write(ws: Path | str, data: Mapping) -> None:
    try:
        Path(ws, FILE).write_text(json.dumps(data, default=str))
    except Exception as exc:  # noqa: BLE001 - the run as before, logged
        logger.warning("promises: not kept in the workspace (%s)", type(exc).__name__)


def read(ws: Path | str | None) -> dict:
    try:
        return json.loads(Path(ws, FILE).read_text()) if ws is not None else {}
    except Exception:  # noqa: BLE001 - none kept
        return {}


def not_checked(ws: Path | str, state: Mapping | None, *, route: str, req: Mapping | None = None) -> list[dict]:
    """NOTE-36 where a route's planner cannot be probed yet: every promise is recorded "not checked on this route" in
    the run's workspace and log - never silently skipped. Never raises."""
    try:
        state = state or {}
        built = build(req=req, spec=state.get("model_spec"), checklist=state.get("part_matches"),
                      notes=state.get("user_notes") or [])
        results = [{"id": p["id"], "kind": p["kind"], "outcome": NOT_CHECKED, "quote": p["quote"],
                    "told_as": p["told_as"], "said": f"not checked on the {route} route before meshing"}
                   for p in built["promises"]]
        for r in results:
            logger.info("promises: %s (%s) not checked on the %s route", r["id"], r["kind"], route)
        write(ws, {**built, "route": route, "results": results})
        return results
    except Exception as exc:  # noqa: BLE001 - the run as before
        logger.warning("promises: not recorded (%s)", type(exc).__name__)
        return []


# #
# (b2) THE SHELL ROUTE: each body's treatment checked before meshing and judged on the delivered mesh (NOTE-40)
# #

_KIND_WORDS = {"shell": "a shell", "solid": "a solid", "solid_hex": "a hex solid", "leave_out": "left out"}


ONE_SIZE = "this mesh is built at one size per part"


__all__ = ["DIFFERENTLY", "FILE", "MET", "NOT_CHECKED", "NOT_MET", "RULE_CHECK", "build", "check_solid", "from_pick", "mend_solid", "turn_outcome", "not_checked", "read", "where_words", "write"]
