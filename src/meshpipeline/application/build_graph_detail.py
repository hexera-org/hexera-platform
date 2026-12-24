# Responsibility: THE STEP DETAIL of the build graph (UI brief item 4, Areen's feedback point 3): each node's own panel
#   payload, `node["detail"]`, from the records the graph already reads - the file and its units (CAD in), every
#   finding with where it is on the part (Check), what the repair did to which faces (Repair), the sizes asked per face
#   group and measured per part (Surface mesh), the far-field box (Far field), the mesher chosen and why, with its own
#   steps (Volume mesh), the layers asked and found (Layers), the quality numbers and worst spots (Quality), each review
#   round with what Opus saw, what it changed and the numbers before and after (Opus review, each Fix), and the files
#   with their sizes and links (Export). And each node's `views` (point 4, "the part travels"): which real artifact
#   shows the part as it was at that step.
# Owns: the detail's shape per kind (DETAIL_KEYS) and the view rule (no mesh view while the build runs).
# Boundaries: pure over the records application/build_graph hands it. A value no record holds is left out, never
#   guessed; a kind with nothing recorded has no detail. Nothing is measured or fetched here.
# Collaborates with: application/build_graph (calls attach and views), api/v1/workspace/builds.py (says which view
#   artifacts are stored).
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

#: every key a node's detail may carry, per kind (the panel's schema); a key with no data is absent
DETAIL_KEYS = {
    "cad": ("file", "format", "schema", "bytes", "units", "counts", "box_mm", "diag_mm", "shape", "reader"),
    "check": ("findings", "units", "clean", "complete", "measured", "version", "seconds"),
    "repair": ("ran", "engine", "outcome", "problems", "changes", "counts", "max_change_mm",
               "allowed_change_mm", "volume_ratio", "size_ratio", "meshes_with_hexera", "summary", "check", "seconds"),
    "surface": ("asked", "measured", "measured_by_part", "triangles", "quads", "steps"),
    "far_field": ("asked", "box_mm", "patches", "flow", "openings", "fluid", "steps"),
    "volume": ("mesher", "chosen", "threads", "mesh_seconds", "elements", "nodes", "kinds", "order", "steps"),
    "layers": ("asked", "found", "cover_pct", "built", "top_jump", "steps"),
    "quality": ("quality", "growth", "gap_to_cad", "under_floor", "floor", "worst_elements", "checks"),
    "review": ("rounds",),
    "fix": ("round", "mesher", "steps"),
    "export": ("files", "formats"),
}
#: the measured numbers a review round compares, before and after (engineer/session._numbers' keys)
ROUND_NUMBERS = ("elements", "nodes", "quality", "under_floor", "size_mm", "growth", "gap_to_cad")
#: the mesher commands that choose the volume mesher (engineer/controls ops)
CHOOSE_OPS = ("volume_mesher", "engine", "elements", "structured")
#: the commands that mesh faces together
JOIN_OPS = ("small_features", "mesh_faces_as_one")
#: what each view kind shows and the nodes it belongs to; `mesh` views are never served while the build runs
VIEW_KINDS = {
    "cad_skin": ("cad",),
    "cad_pictures": ("cad",),
    "findings": ("check",),
    "repair_surfaces": ("repair",),
    "surface_mesh": ("surface", "fix"),
    "section": ("volume", "fix"),
    "quality_colours": ("quality", "fix"),
}
MESH_VIEWS = ("surface_mesh", "section", "quality_colours")
#: THE LIGHT VIEWS (render/stage_views, stored per build of a run): kind -> (its file, the nodes it pictures), in the
#: order a node prefers them (the Pipeline draws a node by its first view: a round's quality colours say most about it,
#: then its cut, its layers, its far field, its bare surface). Each is a build's own: offered to the nodes of the build
#: that made it (refs key "<kind>@<build id>"), only on a finished step - while the build's later steps still run too.
#: the place a build stopped at, on the step it stopped in: that step has no other picture (views)
STOPPED = "stopped_at"
LIGHT_KINDS = {
    "round_quality": ("surface", ("quality", "review", "fix")),
    "volume_cut": ("volume_cut", ("volume", "fix")),
    "layer_cover": ("layers", ("layers",)),
    "far_field_box": ("far_field", ("far_field",)),
    "round_surface": ("surface", ("surface", "fix")),
    STOPPED: ("stop", ()),
}


def _m(v: Any) -> Mapping[str, Any]:
    return v if isinstance(v, Mapping) else {}


def _present(d: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if v not in (None, "", [], {})}


def _value(c: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in c.items() if k not in ("id", "op", "sources", "note", "warnings")}


def _why(c: Mapping[str, Any]) -> dict[str, Any]:
    """Why a command is set, as the run recorded it: Opus's note on it and the sources it quoted (the user's words, a
    measurement, a derivation)."""
    out: dict[str, Any] = {}
    if c.get("note"):
        out["note"] = str(c["note"])
    src = _m(c.get("sources"))
    quoted = [_present({"field": k, "from": _m(v).get("from"), "quote": _m(v).get("quote")})
              for k, v in src.items() if isinstance(v, Mapping)]
    if quoted:
        out["sources"] = quoted
    return out


def _asked(controls: list[Mapping[str, Any]], ops: tuple[str, ...] | None = None, *,
           stage: str | None = None) -> list[dict[str, Any]]:
    from meshpipeline.application.build_graph import OP_STAGE
    out = []
    for c in controls:
        op = str(c.get("op") or "")
        if not op or (ops is not None and op not in ops) or (stage and OP_STAGE.get(op, "volume") != stage):
            continue
        out.append(_present({"op": op, "id": c.get("id"), **_value(c), **_why(c)}))
    return out


# ---------------------------------------------------------------------------------------------------------- per kind
def _cad(trace: Mapping[str, Any], check: Mapping[str, Any]) -> dict[str, Any]:
    cad, facts = _m(trace.get("cad")), _m(check.get("facts"))
    name = str(facts.get("upload_name") or "")
    fmt = name.rsplit(".", 1)[1].lower() if "." in name else None
    from meshpipeline.application.geometry_check import checked_size_bytes
    units = _present({"unit_to_mm": cad.get("unit_to_mm"), "scale_to_m": facts.get("scale_to_m"),
                      "assumed": facts.get("unit_assumed") if isinstance(facts.get("unit_assumed"), bool) else None})
    return _present({
        "file": facts.get("upload_name") or facts.get("file_name"), "format": fmt, "schema": facts.get("file_schema"),
        "bytes": checked_size_bytes(dict(check)), "units": units,
        "counts": _present({k: cad.get(k) for k in ("bodies", "faces", "edges")}),
        "box_mm": cad.get("box_mm"), "diag_mm": cad.get("diag_mm"),
        "shape": _present({k: cad.get(k) for k in ("bonded", "surface", "closed", "triangles", "faces_from",
                                                     "solid_from_faces")}),
        "reader": dict(cad["reader"]) if isinstance(cad.get("reader"), Mapping) else None})


def _check(check: Mapping[str, Any]) -> dict[str, Any]:
    from meshpipeline.application.fea_check import check_said
    v = _m(_m(check.get("facts")).get("validity"))
    own, clean, _said = check_said(_m(check.get("facts")))
    findings = []
    for sev, word in (("reasons", "error"), ("warnings", "warning"), ("notes", "info")):
        for f in v.get(sev) or []:
            if not isinstance(f, Mapping) or not f.get("code") or f["code"] in own:
                continue
            # where it is: the check's own places (a point, how many there, the spot's size; a gap's length or a
            # tolerance), in the part's own units - it records no face or edge ids
            places = [dict(p) for p in f.get("places") or [] if isinstance(p, Mapping)]
            findings.append(_present({"code": str(f["code"]), "severity": word, "message": f.get("message"),
                                      "count": f.get("count"), "places": places}))
    # the unit those places are in: the CAD check's own record of the part's unit, not a mesh's (contracts/mesh_units)
    return _present({"findings": findings, "units": v["units"] if "units" in v else None,
                     "clean": clean,
                     "complete": v.get("complete") if isinstance(v.get("complete"), bool) else None,
                     "measured": v.get("measured"), "version": v.get("version"), "seconds": v.get("seconds")})


def _repair(repair: Mapping[str, Any] | None) -> dict[str, Any]:
    r = _m(repair)
    if not r:
        return {}
    problems = []
    for p in r.get("problems") or []:
        if not isinstance(p, Mapping):
            continue
        loc = _present({k: list(_m(p.get("location")).get(k) or []) for k in ("faces", "bodies", "points")})
        problems.append(_present({"id": p.get("id"), "type": p.get("type"), "says": p.get("type_text"),
                                  "status": p.get("status"), "why": p.get("reason_text"),
                                  "change_mm": p.get("change_mm"), "over_allowed": p.get("over_allowed") or None,
                                  "location": loc}))
    keys = ("engine", "outcome", "changes", "counts", "max_change_mm", "allowed_change_mm", "volume_ratio",
            "size_ratio", "meshes_with_hexera", "summary", "check", "seconds")
    return _present({"ran": bool(r.get("ran")) if "ran" in r else None, "problems": problems,
                     **{k: r.get(k) for k in keys}})


def _surface(row: Mapping[str, Any], node: Mapping[str, Any]) -> dict[str, Any]:
    numbers = _m(row.get("numbers"))
    controls = [c for c in row.get("controls") or [] if isinstance(c, Mapping)]
    surf = _m(row.get("surface"))
    by_part = {str(k): _present(dict(v)) for k, v in _m(numbers.get("parts")).items() if isinstance(v, Mapping)}
    # (which faces are meshed as one is the mesher's to find: how many it joined, or why none, stands with the command)
    did = {a.get("id"): a.get("note") for a in row.get("applied") or [] if isinstance(a, Mapping) and a.get("op") in JOIN_OPS}
    asked = [_present({**c, "did": did.get(c.get("id"))}) for c in _asked(controls, stage="surface")]
    return _present({"asked": asked, "measured": numbers.get("size_mm"),
                     "measured_by_part": {k: v for k, v in by_part.items() if v},
                     "triangles": surf.get("triangles"), "quads": surf.get("quads"), "steps": node.get("steps")})


def _mesher(row: Mapping[str, Any]) -> dict[str, Any] | None:
    tool = _m(row.get("tool"))
    return dict(tool) if tool else None


def _volume(row: Mapping[str, Any], node: Mapping[str, Any]) -> dict[str, Any]:
    numbers = _m(row.get("numbers"))
    controls = [c for c in row.get("controls") or [] if isinstance(c, Mapping)]
    # which mesher and why: the commands that chose it with Opus's own note and quotes, and what the run said it did
    chosen = _asked(controls, CHOOSE_OPS)
    applied = [str(a["note"]) for a in row.get("applied") or [] if isinstance(a, Mapping) and a.get("note")
               and str(a.get("op") or "") in CHOOSE_OPS]
    choice = _present({"engine": row.get("engine"), "commands": chosen, "applied": applied,
                       "build_note": row.get("note"), "speed_mesher": _m(row.get("speed")).get("mesher")})
    speed = _m(row.get("speed"))
    return _present({"mesher": _mesher(row), "chosen": choice, "threads": speed.get("threads"),
                     "mesh_seconds": speed.get("mesh_seconds"),
                     "elements": numbers.get("elements") or row.get("elements"),
                     **{k: numbers.get(k) for k in ("nodes", "kinds", "order")}, "steps": node.get("steps")})


def _quality(row: Mapping[str, Any], node: Mapping[str, Any]) -> dict[str, Any]:
    numbers = _m(row.get("numbers"))
    return _present({**{k: numbers.get(k) for k in ("quality", "growth", "gap_to_cad", "under_floor", "floor")},
                     "worst_elements": [dict(w) for w in numbers.get("worst_elements") or [] if isinstance(w, Mapping)],
                     "checks": node.get("checks")})


def _numbers(row: Mapping[str, Any]) -> dict[str, Any]:
    numbers = _m(row.get("numbers"))
    return _present({k: numbers.get(k) for k in ROUND_NUMBERS})


def _round(row: Mapping[str, Any], nxt: Mapping[str, Any] | None, decision: Mapping[str, Any] | None,
           changed: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """One review round: the build it judged, what Opus saw (its review and the checklist as measured), what it
    decided, which commands the next build changed (with Opus's note on each), and the numbers before and after."""
    review = _m(row.get("review"))
    saw = _present({"summary": review.get("summary"), "notes": review.get("notes"),
                    "broken": review.get("broken") if isinstance(review.get("broken"), bool) else None,
                    "lines": [_present({k: c.get(k) for k in ("id", "says", "measured", "bar", "built", "passed")})
                              for c in row.get("checklist") or [] if isinstance(c, Mapping)],
                    "product_check": [_present({k: m.get(k) for k in ("what", "measured", "not_judged")})
                                      for m in row.get("final_check") or [] if isinstance(m, Mapping)]})
    out = _present({"build": row.get("id"), "saw": saw,
                    "decided": _present({k: _m(decision).get(k) for k in ("action", "why")}),
                    "changed": [dict(c) for c in changed], "before": _numbers(row)})
    if nxt is not None:
        after = _numbers(nxt)
        if after:
            out["after"] = after
            out["after_build"] = nxt.get("id")
    return out


def _was(before: list[Any], cmd: Mapping[str, Any]) -> dict[str, Any] | None:
    """The same command in the build before (same op on the same place), its value: what a changed setting was."""
    if not cmd:
        return None
    for c in before:
        if isinstance(c, Mapping) and c.get("op") == cmd.get("op") and c.get("where") == cmd.get("where") \
                and _value(c) != _value(cmd):
            return {k: v for k, v in _value(c).items() if k != "where"} or None
    return None


def _export(outputs: list[Mapping[str, Any]] | None, controls: list[Mapping[str, Any]]) -> dict[str, Any]:
    files = [_present({k: o.get(k) for k in ("kind", "label", "name", "bytes", "url")}) for o in outputs or []
             if isinstance(o, Mapping)]
    formats = [f for c in controls if c.get("op") == "exports" for f in c.get("formats") or []]
    return _present({"files": files, "formats": formats})


# ------------------------------------------------------------------------------------------------------- the attach
def attach(nodes: list[dict[str, Any]], *, trace: Mapping[str, Any], check: Mapping[str, Any],
           repair: Mapping[str, Any] | None, outputs: list[Mapping[str, Any]] | None) -> None:
    """Each node's `detail` from the records (in place). A node whose records hold nothing for it gets none."""
    from meshpipeline.application.build_graph import _changed, _decided, names_of
    rows = [dict(r) for r in trace.get("builds") or [] if isinstance(r, Mapping)]
    by_id = {str(r.get("id")): r for r in rows if r.get("id")}
    decisions = [d for d in trace.get("decisions") or [] if isinstance(d, Mapping)]
    names = names_of(rows)

    def round_of(i: int, reviewed: bool = True, after: Any = None) -> dict[str, Any]:
        """`reviewed`: its review had been said by then; `after`: the build whose decision this round tells (its own, or the one
        Opus had made since when it came back to this mesh)."""
        row = rows[i] if reviewed else {k: v for k, v in rows[i].items() if k != "review"}
        nxt = rows[i + 1] if i + 1 < len(rows) and after == row.get("id") else None
        changed = []
        if nxt is not None:
            # (what the next build changed, each command with Opus's own note on it)
            now = {str(c.get("id")): c for c in nxt.get("controls") or [] if isinstance(c, Mapping)}
            for c in _changed(row.get("controls") or [], nxt.get("controls") or []):
                cmd = _m(now.get(str(c.get("id"))))
                was = _was(row.get("controls") or [], cmd)
                faces = _m(cmd.get("where")).get("faces")
                changed.append({**c, **({"was": was} if was else {}),
                                **({"faces": len(faces)} if isinstance(faces, list) and faces else {}), **_why(cmd)})
        return {"name": names[i], **_round(row, nxt, _decided(decisions, after) if after else None, changed)}

    for n in nodes:
        kind, rounds = n.get("kind"), n.pop("rounds", None)
        row = by_id.get(str(n.get("build"))) if n.get("build") is not None else None
        detail: dict[str, Any] = {}
        if kind == "cad":
            detail = _cad(trace, check)
        elif kind == "check":
            detail = _check(check)
        elif kind == "repair":
            detail = _repair(repair)
        elif kind == "export":
            ctl = [c for c in _m(by_id.get(str(n.get("build")))).get("controls") or [] if isinstance(c, Mapping)]
            detail = _export(outputs, ctl)
        elif row is None:
            detail = {}
        elif kind == "surface":
            detail = _surface(row, n)
        elif kind == "far_field":
            cfd = _m(row.get("cfd"))
            detail = _present({"asked": _asked([c for c in row.get("controls") or [] if isinstance(c, Mapping)],
                                               stage="far_field"),
                               **{k: cfd.get(k) for k in ("box_mm", "patches", "flow", "openings", "fluid")},
                               "steps": n.get("steps")})
        elif kind == "volume":
            detail = _volume(row, n)
        elif kind == "layers":
            detail = _present({"asked": _asked([c for c in row.get("controls") or [] if isinstance(c, Mapping)],
                                               stage="layers"),
                               "found": _m(row.get("numbers")).get("layer_groups"),
                               "cover_pct": _m(row.get("cfd")).get("layer_coverage_pct"),
                               "shares": _m(row.get("cfd")).get("layer_shares"),
                               "built": row.get("layers_built"), "top_jump": _m(row.get("cfd")).get("layer_top_jump"),
                               "steps": n.get("steps")})
        elif kind == "quality":
            detail = _quality(row, n)
        elif kind == "review":
            # the rounds Opus looked at up to there (application/build_graph._reviews says which, and what was known by then)
            detail = _present({"rounds": [round_of(*r) for r in rounds or () if r[0] < len(rows) and (
                rows[r[0]].get("review") or rows[r[0]].get("checklist") or (r[2] and _decided(decisions, r[2])))]})
        elif kind == "fix":
            i = rows.index(row)
            prev = rows[i - 1] if i else None
            # (this round: what the build before it was judged and why this one was asked for, then its numbers)
            detail = _present({"round": round_of(i - 1, after=prev.get("id")) if prev is not None else None, "mesher": _mesher(row),
                               "steps": n.get("steps")})
        if detail:
            n["detail"] = detail


def views(nodes: list[dict[str, Any]], refs: Mapping[str, str] | None, *, live: bool,
          delivered: Any = None) -> None:
    """Each node's `views` (in place): {kind, url} of each stored artifact that shows the part at that step. `refs`:
    view kind -> its url, only for artifacts that are stored. The stored mesh is the delivered build's, so its views go
    to that build's nodes only (`delivered`: its id; None when the run kept no trace - its one build's). The light
    views (LIGHT_KINDS, refs "<kind>@<build id>") go to the finished steps of their own build, every round, as each
    step ends: never a partial mesh. A step that did not finish shows the place its build stopped at, and nothing else."""
    broke = {k.partition("@")[2] for k in refs or {} if k.startswith(f"{STOPPED}@")}
    for n in nodes:
        # (a step no build is noted for is its own build's, and a build that stopped has no more than the notes say)
        of, stopped = n.pop("seen_in", None), n.pop("stopped_in", None)
        ended = n.get("status") == "done" or (n.get("kind") == "fix" and bool(of))       # (a fix that did not help made its mesh too)
        of = of if of is not None else [b for b in [n.get("build")] if b not in broke]
        if not refs:
            continue
        got = []
        for kind, owners in VIEW_KINDS.items():
            if kind not in refs or n.get("kind") not in owners:
                continue
            if kind in MESH_VIEWS and (live or n.get("status") != "done" or delivered not in (n.get("build"), n.get("went_through"))):
                continue
            got.append({"kind": kind, "url": refs[kind]})
        if ended and n.get("build"):
            for kind, (_file, owners) in LIGHT_KINDS.items():
                url = next((u for b in of if (u := refs.get(f"{kind}@{b}"))), None)
                if url and n.get("kind") in owners:
                    got.append({"kind": kind, "url": url})
        elif n.get("status") != "running":
            by = stopped or (n.get("build") if n.get("kind") == "fix" else None)
            if url := refs.get(f"{STOPPED}@{by}"):
                got.append({"kind": STOPPED, "url": url})
        if got:
            n["views"] = got


__all__ = ["DETAIL_KEYS", "LIGHT_KINDS", "MESH_VIEWS", "ROUND_NUMBERS", "VIEW_KINDS", "attach", "views"]
