# Responsibility: INS-54 - THE FLUID INSIDE A PART WRAPPED, WHEN OPUS CHOSE THE WRAP: its wall from the inside wrap (WRAP-7),
# written as the one staging record every internal mesher reads, and said on delivery (WRAP-8).
# Owns: the record it writes (patch STLs in metres, the one-file boundary, the openings, a point inside the fluid), the
# report the delivery reads, its stop with the place it knows; the binding of a staged fluid to the declared openings.
# Boundaries: reads the run's metre surface (input.stl, the part's own tessellation) and the confirmed openings; never
# changes the customer's file; meshes nothing; no step starts it by itself.
# Collaborates with: cad/alpha_wrap/inside.py (the wrap), cad/internal_surface.stage_internal (the one way a fluid is
# staged), engines/workspace_facts.read_fluid_way (what Opus chose), engines/manifest.py (the delivered words).
"""INS-54, IN ONE PARAGRAPH.

The internal staging builds the fluid's closed wall from the part: its B-rep's faces closed at the confirmed openings. On
awkward CAD - bodies that overlap, open shells, a rim no lid can span - it cannot, and the run stops there with the place.
The inside wrap is one of the ways on that Opus may choose at that stop: it builds the fluid's wall from the same part and
the same confirmed openings, at the size he gives or one it measures. It becomes the staging record (wall, one patch per
opening, a point inside), so every inside mesher meshes it as it meshes any closed fluid wall. A wrap that cannot be made
is a stop of its own, with its place and size. Every delivery built on it says so, with the part's own numbers.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

RULE = "INS-54"
#: what the wrap writes beside the run, and the folder it works in
REPORT_FILE = "inside_wrap_report.json"
WORK_DIR = "_inside_wrap"
# INT-tmp21 / INT-tmp33 (amended by INT-tmp48): THE WRAP HOLDS NO CLOCK. Each of its programs (the wrap, the remesh)
# and its wall gate runs to its end while it makes progress and is stopped only on a stall or a crawl - never cut to a
# staging deadline or a share of the job's time (a wrap started late was once given a minute and timed out)


def _report_path(ws: Path) -> Path:
    return Path(ws) / REPORT_FILE


def read_report(workspace) -> dict | None:
    """The inside wrap's report when this run's fluid wall was built by it (or it refused), else None."""
    try:
        p = _report_path(Path(workspace))
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except (OSError, ValueError):
        return None


#: INS-54: the inside wrap's refusals that are facts about the PART - no way from the inlet to an outlet, separate
#: spaces - hold for every engine: the run ends on them (pipeline/graph.route_after_executor)
PART_CLOSED_CODES: tuple[str, ...] = ()       # held: today's rules (INS-39/40) stand until the founder rules
PART_CLOSED_RULE = "INS-54"


def part_closed(workspace) -> str:
    """The inside wrap's words when it found the part closed between its openings (PART_CLOSED_CODES), else ''."""
    rep = read_report(workspace) or {}
    return str(rep.get("words") or "") if rep.get("refused") in PART_CLOSED_CODES else ""


def delivered_quality(workspace) -> dict:
    """WRAP-8 on the mesh's record (engines/manifest): {"wrap": {..., "words"}} when the fluid wall the mesh was built
    on is the inside wrap's, else {}. final_result says the words on every delivery."""
    rep = read_report(workspace)
    if not rep or not rep.get("built"):
        return {}
    d = rep.get("distances") or {}
    out = {"wrapped": True, "inside": True, "rule": "WRAP-8", "reason": rep.get("why"),
           "alpha_mm": rep.get("alpha_mm"), "sealed_gap_mm": rep.get("sealed_gap_mm"),
           "wall_to_file_p95_mm": d.get("wall_to_file_p95_mm"), "wall_to_file_max_mm": d.get("wall_to_file_max_mm"),
           "file_to_wall_p95_mm": d.get("file_to_wall_p95_mm"), "file_to_wall_max_mm": d.get("file_to_wall_max_mm"),
           "sharp_edges_p95_mm": d.get("sharp_edges_p95_mm"), "sharp_edges_max_mm": d.get("sharp_edges_max_mm"),
           # INT-tmp18 / INT-tmp20: the concerns it was handed on with
           "far": rep.get("far"), "coarsened": rep.get("coarsened"),
           "words": rep.get("words")}
    return {"wrap": {k: v for k, v in out.items() if v is not None}}


def _part_triangles_mm(ws: Path) -> np.ndarray | None:
    from meshpipeline.cad.alpha_wrap.mesh_ops import read_stl
    from meshpipeline.cad.staged_surface import drawn
    p = drawn(ws)
    if not p.exists():
        return None
    T = read_stl(p) * 1000.0
    return T if len(T) else None


def applies(intake_patches, input_kind: str) -> bool:
    """A flow through a part (not a fluid-domain upload: that solid IS the fluid), with at least one inlet and one
    outlet confirmed with a place."""
    from meshpipeline.cad.alpha_wrap.inside import openings_of
    if str(input_kind or "").strip() == "fluid-domain":
        return False
    ops = openings_of(intake_patches or [])
    return any(o.role == "inlet" for o in ops) and any(o.role == "outlet" for o in ops)


def stage_by_inside_wrap(workspace, out_dir, *, intake_patches, input_kind: str = "", why: str = "",
                         size_mm: float | None = None) -> dict:
    """INS-54: the fluid wall by the inside wrap, as the staging record (cad/internal_surface.write_staged's shape), at
    `size_mm` when a size was chosen. Raises InternalSurfaceError with why there is none and where, whatever stopped it."""
    from meshpipeline.cad.alpha_wrap import inside as IW
    from meshpipeline.cad.internal_surface import InternalSurfaceError
    ws = Path(workspace)
    out_dir = Path(out_dir)
    if not applies(intake_patches, input_kind):
        raise InternalSurfaceError("the inside cannot be wrapped: it needs one inlet and one outlet with a place, on a part "
                                   "that is not the fluid itself")
    T = _part_triangles_mm(ws)
    if T is None:
        raise InternalSurfaceError("the inside cannot be wrapped: the part's own surface was not found beside the run")
    ops = IW.openings_of(intake_patches)
    from meshpipeline.engines.workspace_facts import read_closed_holes, read_leak_closing
    closed = IW.closed_of(read_closed_holes(ws))
    leak_mm = 1000.0 * float(read_leak_closing(ws) or 0.0)
    logger.info("internal staging (%s): wrapping the part's inside from %d confirmed openings (%s)", RULE, len(ops), why[:200])
    try:
        wall = IW.wrap_inside(T, ops, ws / WORK_DIR, log=lambda s: logger.info("%s", s), seal_mm=leak_mm or None,
                              closed=closed, alpha_mm=size_mm)
    except IW.InsideRefused as exc:
        keep = {k: exc.record.get(k) for k in ("openings", "attempts", "alpha_mm", "spaces", "refusal", "steps_s")}
        _report_path(ws).write_text(json.dumps({"rule": RULE, "built": False, "refused": exc.code, "words": exc.words, "why": why,
                                                "record": keep}, indent=1, default=str))
        logger.warning("internal staging (%s): the inside wrap refused (%s): %s", RULE, exc.code, exc.words)
        raise InternalSurfaceError(exc.words, at_mm=_places(keep)) from None
    except Exception as exc:  # noqa: BLE001 - whatever stopped it is the stop
        words = f"the wrap of the inside stopped: {type(exc).__name__}: {exc}"[:400]
        logger.warning("internal staging (%s): %s", RULE, words, exc_info=True)
        _report_path(ws).write_text(json.dumps({"rule": RULE, "built": False, "refused": "error", "words": words, "why": why}))
        raise InternalSurfaceError(words) from exc
    rec = write_record(wall, out_dir, why=why)
    if rec.get("passage_wall"):
        # CFDREQ-57: beside the case too, where the passage measure of the delivered mesh reads it
        import shutil
        shutil.copyfile(rec["passage_wall"], ws / "passage_wall.stl")
    from meshpipeline.cad.alpha_wrap.words import inside_delivered_words
    r = wall.record
    rep = {"rule": RULE, "built": True, "why": why, "record_path": str(out_dir / "internal_surface.json"),
           "words": inside_delivered_words(r, why),
           **{k: r.get(k) for k in ("alpha_mm", "offset_mm", "sealed_gap_mm", "distances", "closed_off", "patches",
                                    "sealed_holes", "spaces_apart", "far", "coarsened",
                                    "wall_triangles", "volume_mm3", "seconds", "attempts", "openings", "steps_s",
                                    "alpha_from")}}
    _report_path(ws).write_text(json.dumps(rep, indent=1, default=str))
    logger.info("internal staging (%s): %s", RULE, rep["words"])
    return rec


def _places(record: dict) -> list[list[float]]:
    """Where a wrap that was refused says it failed (mm): the place itself, else the openings it names."""
    said = record.get("refusal") or {}
    at = said.get("at") or next((a.get("at_mm") for a in said.get("apart") or [] if a.get("at_mm")), None)
    if at:
        return [[round(float(v), 3) for v in at]]
    ops = record.get("openings") or {}
    return [[round(float(v), 3) for v in ops[n]["centre_mm"]] for n in said.get("names") or [] if (ops.get(n) or {}).get("centre_mm")]


def bind(t: dict, intake_patches: list, *, bore: bool = True) -> tuple[dict, str, str]:
    """The staged fluid bound to the declared openings (engines/port_binding.bind_intake, for every internal engine). A
    wrapped inside carries each opening's patch at the place the user marked, on the mouth's own outline: it is bound by
    name, and a typed size the mouth disagrees with is said, never a refusal (00212239: the confirmed "44 mm" was the
    flange's recess, the bore behind it 22 mm)."""
    from meshpipeline.engines.port_binding import BindError, bind_intake
    if intake_patches:
        t = with_normals(t)                     # INT-tmp14: each opening's plane, for a hint between two
    try:
        return bind_intake(t, intake_patches, bore=bore)
    except BindError as exc:
        if t.get("source") == "inside_wrap":
            return bind_by_name(t, intake_patches, exc)
        raise


def with_normals(t: dict) -> dict:
    """INT-tmp14: the staging record with a "plane_normal" on each opening that has no "normal" (the B-rep path
    records none): the unit normal of its staged lid's best-fit plane, its sign unknown (never read as "out of the
    fluid"). The binder tells two near-alike openings apart by it; unchanged when a lid cannot be read."""
    ops = t.get("openings") or {}
    stls = t.get("stls") or {}
    if not ops or all((o or {}).get("normal") or (o or {}).get("plane_normal") for o in ops.values()):
        return t
    from meshpipeline.cad.stl_io import read_stl_triangles
    out = dict(ops)
    for name, o in ops.items():
        if (o or {}).get("normal") or name not in stls:
            continue
        try:
            P = np.asarray(read_stl_triangles(Path(stls[name])), float).reshape(-1, 3)
        except (OSError, ValueError):
            continue
        if len(P) < 3:
            continue
        _u, s, vt = np.linalg.svd(P - P.mean(axis=0), full_matrices=False)
        if len(s) < 3 or s[1] <= 0.0 or s[2] > 0.05 * s[1]:
            continue                            # not one flat lid: no plane to tell by
        out[name] = {**o, "plane_normal": [round(float(v), 6) for v in vt[2] / (np.linalg.norm(vt[2]) or 1.0)]}
    return t if out == ops else {**t, "openings": out}


def bind_by_name(t: dict, intake_patches: list, exc: BaseException | None = None) -> tuple[dict, str, str]:
    """INS-54: the inside wrap's record bound to the declaration by name (its openings ARE the confirmed ones), with a
    plain note where a typed size disagrees with the mouth measured where the user marked it."""
    from meshpipeline.engines.port_binding import Binding, apply_binding
    declared = [p for p in intake_patches or [] if isinstance(p, dict)]
    wall = next((str(p.get("name")) for p in declared if str(p.get("type") or "") == "wall"), "wall")
    names = list(t.get("openings") or {})
    out = apply_binding(t, Binding(wall_name=wall, port_map={n: n for n in names}, folded_into_wall=(), evidence=()))
    notes = []
    for p in declared:
        n = str(p.get("name") or "")
        o = (t.get("openings") or {}).get(n)
        if not o:
            continue
        typed = None
        if p.get("diameter_mm"):
            import math
            typed = math.pi * (float(p["diameter_mm"]) / 2.0) ** 2
        elif p.get("width_mm") and p.get("height_mm"):
            typed = float(p["width_mm"]) * float(p["height_mm"])
        got = float(o.get("area") or 0.0) * 1e6
        if typed and got and not 0.75 <= got / typed <= 1.25:
            notes.append(f"{n} measures {got:.0f} mm2 at the place you marked (you gave {typed:.0f} mm2): the mouth's "
                         "own size is meshed")
    out["binding"]["size_notes"] = notes
    note = "bound by name to the openings the inside wrap laid at your marked places" + (
        ". Sizes: " + "; ".join(notes) if notes else "")
    if exc is not None:
        logger.info("internal staging (%s): %s (the binder had said: %s)", RULE, note, str(exc)[:160])
    return out, wall, note


def write_record(wall, out_dir: Path, *, why: str = "") -> dict:
    """The staging record (metres) every internal mesher reads, written into out_dir: a binary STL per patch (the wall
    under "wall"), the one-file named boundary, internal_surface.json."""
    from meshpipeline.cad.stl_io import _write_solid, write_stl_binary
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    V = np.asarray(wall.V, float) / 1000.0
    F = np.asarray(wall.F, np.int64)
    L = np.asarray(wall.labels, np.int64)
    names = ["wall"] + [o.name for o in wall.openings]
    stls: dict[str, str] = {}
    boundary = out_dir / "fluid_boundary.stl"
    openings: dict[str, dict] = {}
    with boundary.open("w", encoding="utf-8") as fh:
        for k, name in enumerate(names):
            T = V[F[L == k]]
            path = out_dir / ("wall.stl" if k == 0 else f"{_file_safe(name)}.stl")
            write_stl_binary(path, T)
            stls[name] = str(path)
            if len(T):
                _write_solid(fh, name, [tuple(map(tuple, t)) for t in T.tolist()])
            if k:
                o = wall.openings[k - 1]
                cr = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]) if len(T) else np.zeros((0, 3))
                a = 0.5 * np.linalg.norm(cr, axis=1)
                area = float(a.sum())
                cen = (T.mean(axis=1) * a[:, None]).sum(axis=0) / area if area > 0 else o.centre / 1000.0
                openings[name] = {"area": round(area, 10), "centroid": [round(float(v), 6) for v in cen],
                                  "normal": [round(float(v), 6) for v in o.normal], "kind": "lid",
                                  "flow_area": round(area, 10), "declared": True}
    lo, hi = V.min(axis=0), V.max(axis=0)
    passage_wall = None
    if len(getattr(wall, "inside_T", ())):
        # CFDREQ-57: the part's own inside faces, wound out of the fluid - where the meshers read the passages
        passage_wall = out_dir / "passage_wall.stl"
        write_stl_binary(passage_wall, np.asarray(wall.inside_T, float) / 1000.0)
    record = {
        "stls": stls,
        "interior_point": [round(float(v) / 1000.0, 7) for v in wall.interior],
        "bbox_min": [round(float(v), 6) for v in lo],
        "bbox_max": [round(float(v), 6) for v in hi],
        "openings": openings,
        "n_wall_faces": int(np.sum(L == 0)),
        "wall_bounds_fluid": True,
        "sealed": {"undeclared_openings": [], "open_rims": []},
        "fluid_boundary": str(boundary),
        "wall_name": "wall",
        "source": "inside_wrap",
        "passage_wall": str(passage_wall) if passage_wall else None,
        "inside_wrap": {"rule": RULE, "why": why, "alpha_mm": wall.record.get("alpha_mm"),
                        "offset_mm": wall.record.get("offset_mm")},
        "facts": {"inside_wrap": {k: wall.record.get(k) for k in ("alpha_mm", "offset_mm", "sealed_gap_mm",
                                                                   "wall_triangles", "volume_mm3", "patches")},
                  "staging_failed": why},
    }
    (out_dir / "internal_surface.json").write_text(json.dumps(record, indent=1, default=str))
    return record


def _file_safe(name: str) -> str:
    import re
    return re.sub(r"[^A-Za-z0-9_]", "_", str(name)) or "patch"


__all__ = ["REPORT_FILE", "RULE", "applies", "bind", "delivered_quality", "read_report",
           "stage_by_inside_wrap", "write_record"]
