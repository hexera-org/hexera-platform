# Responsibility: THE THIN-SHEET BUILD OF THE FEA ROUTE: parts set to thin sheet or mix (engineer/mesh_as) meshed on the middle of their walls, with any part set solid in the same model, from Opus's commands alone; then the mesh measured in the engineer's own facts.
# Owns: the child program (`python -m meshpipeline.engineer.routes.sheet_fea <job.json>`), the match of the scene's F / P numbers to the shell engine's names, and the sheet's facts.
# Boundaries: no decision of what to mesh and no words read; a command it cannot carry out comes back as not done, with why. The shell engine (engines/shell_run) meshes; this only gives it Opus's numbers.
# Collaborates with: engineer/routes/gmsh_fea.py (hands over a build with a thin part), engines/shell_run.py, engines/body_treatment.py, engineer/mesh_facts.py (reads the facts), engines/fea_engineer.py (delivers the files).
from __future__ import annotations

import json
import logging
import sys
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer import mesh_as as MA
from meshpipeline.engines import cell_size as CS

logger = logging.getLogger(__name__)

MODULE = "meshpipeline.engineer.routes.sheet_fea"
#: the folder of the build the shell engine works in (its files are what the delivery copies)
WORK = "sheet"
#: a scene face and a CAD face are the same one when their centres and areas agree to these shares
SAME_CENTRE, SAME_AREA = 2e-3, 0.02
#: a sheet element lies on a CAD face when it is within this many half walls of it (plus a share of its own size)
NEAR_WALL, NEAR_SIZE = 1.25, 0.1
#: the files a sheet's walls can be read from
CAD = (".step", ".stp", ".brep", ".iges", ".igs")
#: limits on a sheet's elements: the engineer's name -> (the shell engine's measure, its direction)
LIMITS = {"max_aspect_ratio": ("aspect_ratio", "<="), "min_quality": ("jacobian", ">=")}
#: what a rework may do at a place of a finished sheet (engines/shell_mark makes it there and keeps the rest)
REWORKS = ("remesh_size", "improve_quality")


# THE NAMES --------------------------------------------------------------------------------------------------------

def _props(shape, *, solid: bool = False) -> tuple[float, np.ndarray]:
    """(area, or volume of a solid; centre) of an OpenCASCADE shape."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    g = GProp_GProps()
    (BRepGProp.VolumeProperties_s if solid else BRepGProp.SurfaceProperties_s)(shape, g)
    c = g.CentreOfMass()
    return abs(float(g.Mass())), np.array([c.X(), c.Y(), c.Z()])


def cad_names(step: Path, mm: float) -> tuple[dict[str, tuple[float, np.ndarray]], dict[str, tuple[float, np.ndarray]]]:
    """({part: (volume mm3, centre mm)}, {face: (area mm2, centre mm)}) of the CAD under the shell engine's own names
    (Part_k; Face_k, or Part_k_Face_j with several parts)."""
    from meshpipeline.cad import fea_assembly as FA
    from meshpipeline.cad import midsurface as ms
    from meshpipeline.cad.scout import read_cad

    shape = ms.solidify(read_cad(step), mm)[0]
    solids = FA.solids(shape)
    parts = {f"Part_{k}": _props(s, solid=True) for k, s in enumerate(solids, start=1)}
    faces = ms._faces(shape)
    names = FA.global_face_names(shape) if len(solids) > 1 else [f"Face_{k}" for k in range(1, len(faces) + 1)]
    out = {n: _props(f) for n, f in zip(names, faces, strict=True)}
    return ({n: (v * mm ** 3, c * mm) for n, (v, c) in parts.items()},
            {n: (a * mm ** 2, c * mm) for n, (a, c) in out.items()})


def match(scene: list[Mapping[str, Any]], measure: str, cad: Mapping[str, tuple[float, np.ndarray]],
          diag: float) -> dict[str, str]:
    """{the scene's id: the engine's name} of the same part or face, by where it is and how big it is. One with no
    match is left out (its command's row says so)."""
    names = list(cad)
    if not names:
        return {}
    size = np.array([cad[n][0] for n in names])
    centre = np.vstack([cad[n][1] for n in names])
    out: dict[str, str] = {}
    for row in scene:
        a = float(row.get(measure) or 0.0)
        d = np.linalg.norm(centre - np.asarray(row["centre_mm"], float), axis=1) / max(diag, 1e-9)
        r = np.abs(size - a) / max(a, 1e-12)
        ok = (d <= SAME_CENTRE) & (r <= SAME_AREA)
        if ok.any():
            k = np.flatnonzero(ok)[np.argmin((d + r)[ok])]
            out[str(row["id"])] = names[int(k)]
    if len(scene) == len(names) == 1:
        out = {str(scene[0]["id"]): names[0]}
    return out


# THE COMMANDS -----------------------------------------------------------------------------------------------------

def _ball(ref: Mapping[str, Any]) -> tuple[list[float], bool] | None:
    """([x, y, z, r] mm, whether it is exactly the region asked) - the shell engine sizes a place in a ball."""
    v = {k: [float(x) for x in ref[k]] for k in ("sphere", "box", "cylinder", "cone") if ref.get(k)}
    if "sphere" in v:
        return v["sphere"], True
    if ref.get("point"):
        return [*(float(x) for x in ref["point"]), float(ref.get("radius_mm") or 0.0)], True
    if "box" in v:
        lo, hi = np.array(v["box"][:3]), np.array(v["box"][3:])
        return [*((lo + hi) / 2).tolist(), float(np.linalg.norm(hi - lo) / 2)], False
    got = v.get("cylinder") or v.get("cone")
    if got is None:
        return None
    a, b = np.array(got[:3]), np.array(got[3:6])
    return [*((a + b) / 2).tolist(), float(np.hypot(np.linalg.norm(b - a) / 2, max(got[6:])))], False


def _box_gap(box: list[float], p: tuple[float, float, float]) -> float:
    lo, hi, q = np.array(box[:3]), np.array(box[3:]), np.asarray(p, float)
    return float(np.linalg.norm(np.maximum(np.maximum(lo - q, q - hi), 0.0)))


class Plan:
    """Opus's commands as the shell engine's inputs: the sizes, the kind, the limits, the count, each part's treatment,
    and a row for every command."""

    def __init__(self, controls: list[dict[str, Any]], scene: Mapping[str, Any], parts: Mapping[str, str],
                 faces: Mapping[str, str], tris: Any = None):
        from meshpipeline.contracts import model_spec as MS
        from meshpipeline.engines import mesh_requirements as MR

        self.controls, self.scene, self.parts, self.faces, self.tris = controls, scene, parts, faces, tris
        self.req = MR.empty()
        self.spec = MS.empty()
        self.target: dict[str, Any] | None = None
        self.places: list[dict[str, Any]] = []
        self.rows: dict[str, dict[str, Any]] = {}
        #: the groups, written into the finished files
        self.groups: list[dict[str, Any]] = []
        #: the places of a finished build to change alone, the build they are on, and what its commands came to
        self.reworks: list[dict[str, Any]] = []
        self.base = ""
        self.base_rows: dict[str, dict[str, Any]] = {}
        self.edge_of = {str(e["id"]): e for e in scene.get("edges") or []}
        self.face_of = {str(f["id"]): f for f in scene.get("faces") or []}
        self.kinds = MA.of(controls, [str(p["id"]) for p in scene.get("parts") or []])
        #: what Opus gives the sheet before its first step (engines/shell_run.FIRST): its walls read otherwise, or its own script
        self.first: dict[str, Any] = {}
        self.keep_thick = any(v["as"] == MA.MIX for v in self.kinds.values())
        for c in controls:
            getattr(self, f"_{c.get('op')}", self._other)(c)
        self._treat()

    def say(self, c: Mapping[str, Any], done: bool | None, note: str) -> None:
        self.rows[str(c.get("id"))] = {"id": c.get("id"), "op": c.get("op"), "done": done, "note": note}

    def _ask(self, c: Mapping[str, Any], field: str, asked: str) -> str:
        """A row the engine reports asked against delivered on, under the command's own id."""
        rid = f"{c.get('id')}:{len(self.req['rows'])}"
        self.req["rows"].append({"id": rid, "field": field, "asked": asked, "quote": rid})
        return rid

    # each command -------------------------------------------------------------------------------------------------
    def _treat(self) -> None:
        of = {MA.SOLID: "solid", MA.SHEET: "shell", MA.MIX: "shell", MA.LEAVE_OUT: "leave_out"}
        for p, v in self.kinds.items():
            name = self.parts.get(p)
            if name is None:
                continue
            row = self.spec["bodies"].setdefault(name, {})
            row["treatment"] = of.get(v["as"], "solid")
            if v["thickness_mm"]:
                row["thickness_mm"] = float(v["thickness_mm"])

    def _mesh_as(self, c: dict[str, Any]) -> None:
        self.say(c, True, "")           # (its words come from the finished mesh: told)

    def _size(self, c: dict[str, Any]) -> None:
        mm = float(c["size_mm"])
        off = []
        for ref in c.get("where") or []:
            if str(ref) == "all":
                self.req["sizes"]["global_mm"] = mm
                self.req["rows"] = [r for r in self.req["rows"] if r["field"] != "global"]
                self._ask(c, "global", f"{mm:g} mm")
                continue
            why = self._place(c, ref, mm)
            if why:
                off.append(why)
        self.say(c, not off, "; ".join(off))

    def _place(self, c: Mapping[str, Any], ref: Any, mm: float) -> str:
        """One place sized; "" or why it could not be."""
        if isinstance(ref, Mapping):
            got = _ball(ref)
            if got is None:
                return "that region could not be read"
            (x, y, z, r), exact = got
            near = [f for f in self.face_of if self.faces.get(f) and _box_gap(self.face_of[f]["box_mm"], (x, y, z)) <= r]
            if not near:
                return "no face of the part is inside that region"
            target = {"id": "spot", "name": "the region" if exact else "the ball round the region", "area": True,
                      "kind": "picked", "faces": [self.faces[f] for f in near]}
            entry: dict[str, Any] = {"spot_m": [x / 1e3, y / 1e3, z / 1e3, r / 1e3]}
        elif str(ref).startswith("P"):
            if str(ref) not in self.parts:
                return f"{ref} was not found in the sheet's CAD"
            target, entry = {"id": self.parts[str(ref)], "name": str(ref), "area": False, "kind": ""}, {}
            self.spec["bodies"].setdefault(self.parts[str(ref)], {})["size_mm"] = mm
        else:
            fids = [str(ref)] if str(ref).startswith("F") else self._beside(str(ref))
            names = [self.faces[f] for f in fids if f in self.faces]
            if not names:
                return f"{ref} was not found in the sheet's CAD"
            target, entry = {"id": names[0], "name": str(ref), "area": True, "kind": "picked", "faces": names}, {}
            if self.tris is not None and (t := self.tris(fids)):
                target["tris_mm"] = t
        rid = self._ask(c, "local", f"{mm:g} mm")
        self.req["local"].append({"id": rid, "where": target["name"], "what": "size", "mm": mm, "quote": rid})
        self.places.append({"quote": rid, "ask": "size", "min_mm": mm, "max_mm": mm, "targets": [target], **entry})
        return ""

    def _beside(self, edge: str) -> list[str]:
        """The CAD face an edge of the sheet is met on: the narrowest face beside it (the wall's own edge face)."""
        got = [f for f in (self.edge_of.get(edge) or {}).get("faces") or [] if f in self.face_of]
        return sorted(got, key=lambda f: float(self.face_of[f].get("width_mm") or np.inf))[:1]

    def _graded_size(self, c: dict[str, Any]) -> None:
        near, far, over = (float(c[k]) for k in ("near_mm", "far_mm", "over_mm"))
        off = [w for ref in c.get("from") or [] if (w := self._place(c, ref, near))]
        # (the growth that takes near to far over that distance: sizes grow by one share per element)
        growth = 1.0 + max(far - near, 0.0) / max(over, 1e-9)
        if self.req["sizes"]["growth"] is None and growth > 1.0:
            self.req["sizes"]["growth"] = round(min(growth, 2.0), 4)
        self.say(c, not off, "; ".join([*off, f"{near:g} mm there, growing about {growth:.3g}x per element to the "
                                              "size round it (a sheet has no size set by distance)"]))

    def _growth(self, c: dict[str, Any]) -> None:
        self.req["sizes"]["growth"] = float(c["rate"])
        self._ask(c, "growth", f"{float(c['rate']):g}x")
        self.say(c, True, "")

    def _count_target(self, c: dict[str, Any]) -> None:
        self.target = {"elements": int(c["elements"]), "mode": "about"}
        self.say(c, True, "")

    def _elements(self, c: dict[str, Any]) -> None:
        kind, order = str(c.get("kind") or "").lower(), c.get("order")
        said = []
        shell = next((s for w, s in (("tri", "triangles"), ("quad", "quads")) if kind.startswith(w)), None)
        if shell:
            self.req["kind"]["shell"] = self.spec["shell_elements"] = shell
            self._ask(c, f"{shell}_only", shell)
        else:
            said.append(f"{c.get('kind')} is for the solid parts; the sheets are quads with a triangle where it fits")
        if order is not None:
            for p, v in self.kinds.items():
                if v["as"] == MA.SOLID and p in self.parts:
                    self.spec["bodies"].setdefault(self.parts[p], {})["element_order"] = int(order)
        if order == 2:
            said.append("sheets are written as first-order elements (S4, CQUAD4): second-order ones are not made")
        self.say(c, order != 2, "; ".join(said))

    def _quality_limits(self, c: dict[str, Any]) -> None:
        off = []
        for k in ("max_aspect_ratio", "min_quality", "max_growth", "max_skewness", "max_non_ortho"):
            if c.get(k) is None:
                continue
            if k == "max_growth":
                self.req["sizes"]["growth"] = float(c[k])
                continue
            if k not in LIMITS:
                off.append(f"{k} is not measured on a thin sheet")
                continue
            measure, op = LIMITS[k]
            rid = self._ask(c, f"limit:{measure}", f"{op} {float(c[k]):g}")
            self.req["limits"].append({"id": rid, "measure": measure, "shape": "any", "op": op,
                                       "target": float(c[k]), "share": 0.0, "outer": None, "quote": rid})
        self.say(c, not off, "; ".join(off))

    def _group(self, c: dict[str, Any]) -> None:
        self.groups.append(c)

    def _structured(self, c: dict[str, Any]) -> None:
        self.req["kind"]["structure"] = "structured"
        self._ask(c, "structured", "structured")
        self.say(c, True, "")

    def _auto_refinement(self, c: dict[str, Any]) -> None:
        if c.get("on") is False:
            self.req["kind"]["structure"] = "free"
            self._ask(c, "free_mesh", "off")
            self.say(c, True, "curved walls keep enough elements to stay curved")
        else:
            self.say(c, not (c.get("points_per_circle") or c.get("elements_through_thickness")),
                     "holes get rings and bends their own rows; the number round a circle is the sheet mesher's own, and "
                     "a sheet is one element through its wall")

    def _exports(self, c: dict[str, Any]) -> None:
        self.say(c, False, "a thin-sheet mesh is written as Nastran, Abaqus, CalculiX, Ansys and gmsh files; other files "
                           "are not made for it")

    def _joints(self, c: dict[str, Any]) -> None:
        contact = str(c.get("how") or "") == "contact"
        self.say(c, not contact, "contact between sheets is not written yet; where they meet they are joined" if contact
                 else "sheets that meet share their nodes and a solid part is tied to the sheet it meets")

    def _rework(self, c: dict[str, Any]) -> None:
        self.reworks.append(c)
        self.say(c, False, "")

    def _mark(self, k: int, c: Mapping[str, Any]) -> dict[str, Any] | str:
        """One rework as the sheet engine's change at a place reads it, or why it cannot be made."""
        args, where = c.get("args") or {}, c.get("where") or {}
        size, factor = args.get("size_mm"), args.get("factor")
        if c.get("tool") == "improve_quality":
            ask: dict[str, Any] = {"kind": "quality"}
        elif c.get("tool") != "remesh_size":
            return f"a thin sheet takes {' or '.join(REWORKS)} at a place"
        elif size:
            ask = {"kind": "size", "size_mm": float(size)}
        elif factor:
            ask = {"kind": "finer" if float(factor) < 1.0 else "coarser", "factor": float(factor)}
        else:
            return "remesh_size takes size_mm, or factor x the size there"
        if where.get("faces"):
            named = [self.faces[str(f)] for f in where["faces"] if str(f) in self.faces]
            return {"ordinal": k, "ask": ask, "picked": True, "faces": named} if named else "none of those faces is on the sheet"
        if where.get("box"):
            lo, hi = np.asarray(where["box"][:3], float), np.asarray(where["box"][3:], float)
            at, r = (lo + hi) / 2.0, float(np.linalg.norm(hi - lo)) / 2.0
        elif where.get("point"):
            at, r = np.asarray(where["point"], float), float(where.get("radius_mm") or 0.0)
        else:
            return "it names no place"
        return {"ordinal": k, "ask": ask, "center_m": (at / 1e3).tolist(), "radius_m": r / 1e3}

    def on_base(self, builds: Path, work: Path) -> str:
        """The reworks handed to the sheet engine with the finished sheet they are on, or why they cannot run on it: they
        change their places and nothing else, never the whole sheet unasked."""
        from meshpipeline.engineer.routes.gmsh_fea import _plain
        from meshpipeline.engines import shell_mark as SM
        from meshpipeline.engines.mark_measure import PREV_DIR

        self.base = str(self.reworks[-1].get("base") or "")
        bdir = (builds / self.base).resolve()
        try:
            was = json.loads((bdir / "job.json").read_text(encoding="utf-8")).get("controls") or []
            kinds = json.loads((bdir / "mesh_facts.json").read_text(encoding="utf-8")).get("kinds") or {}
            rows = json.loads((bdir / "result.json").read_text(encoding="utf-8")).get("applied") or []
        except (OSError, ValueError):
            return f"there is no mesh {self.base} to rework"
        if _plain(was) != _plain(self.controls):
            return f"the commands changed since {self.base} (a rework keeps every other command as it was)"
        if len(self.kinds) != 1 or not set(kinds) <= {"quads", "triangles"}:
            return f"only a sheet of one part is changed at one place, and {self.base} is more than that: set a size there and build"
        if SM.parent_mesh(bdir / WORK) is None:
            return f"the sheet of {self.base} could not be read"
        marks = []
        for k, c in enumerate(self.reworks, 1):
            got = self._mark(k, c) if str(c.get("base")) == self.base else f"it is on {c.get('base')}, not {self.base} (one base a build)"
            if isinstance(got, str):
                self.say(c, False, got)
            else:
                marks.append(got)
        if not marks:
            return "; ".join(dict.fromkeys(self.rows[str(c.get("id"))]["note"] for c in self.reworks))
        self.base_rows = {str(r.get("id")): r for r in rows}
        (work / PREV_DIR).mkdir(parents=True, exist_ok=True)
        (work / PREV_DIR / self.base).symlink_to(bdir / WORK, target_is_directory=True)
        (work / SM.MARKS_FILE).write_text(json.dumps({"job": self.base, "marks": marks}), encoding="utf-8")
        self.keep_thick = False         # (the sheet it is on is a sheet alone)
        return ""

    def _reworked(self, rec: Mapping[str, Any]) -> None:
        """Each rework's row: the size there before and after, and that the rest of the base stands."""
        change = rec.get("mark_change") or {}
        done = {int(d.get("ordinal") or 0): d for d in change.get("marks_done") or []}
        total, gone = (change.get("elements") or [0])[0], (change.get("changed") or [0])[0]
        for k, c in enumerate(self.reworks, 1):
            d = done.get(k)
            if d is None:
                if not self.rows[str(c.get("id"))]["note"]:
                    self.say(c, False, "it could not be changed at that place alone, so the whole sheet was meshed again"
                             + (f" ({change['why']})" if change.get("why") else ""))
                continue
            if d.get("kept") or d.get("unchanged"):
                self.say(c, False, str(d.get("note") or "nothing better could be made there: it is as it was")
                         + (f" ({d['why']})" if d.get("why") else ""))
                continue
            was, now = d.get("measured_mm"), d.get("size_mm")
            said = "better shapes there" if d.get("kind") == "quality" else f"about {was:.3g} mm -> {now:.3g} mm there" if was and now \
                else "changed there"
            self.say(c, True, f"{said}; the other {max(int(total) - int(gone), 0):,} elements are {self.base}'s, untouched")

    def _script(self, c: dict[str, Any]) -> None:
        self.first = {**self.first, "how": "script", "code": c["code"], "why": c.get("note")}
        self.say(c, None, "")           # (told: whether its mesh was taken)

    def _fix_spot(self, c: dict[str, Any]) -> None:
        if c.get("how") != "join":
            return self._other(c)
        from meshpipeline.engines.shell_spot import joined
        self.first = {"how": "join", **joined({k: v for k, v in self.first.items() if k in ("plates", "slivers", "walls_out")}, c)}
        self.say(c, None, "")

    def _other(self, c: dict[str, Any]) -> None:
        self.say(c, False, f"{str(c.get('op')).replace('_', ' ')} does nothing on a thin-sheet mesh")

    def inputs(self) -> dict[str, Any]:
        from meshpipeline.engines import mesh_requirements as MR
        req = None if MR.is_empty(self.req) else self.req
        return {"spec": self.spec, "requirements": req, "target": self.target,
                "places": {"status": "used", "note": "", "entries": self.places, "dropped": [], "unsure": []}
                if self.places else None}

    def told(self, rec: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Every command's row, with what the finished mesh gives against it."""
        if self.reworks:
            self._reworked(rec)
            mine = {str(c.get("id")) for c in self.reworks}
            if (rec.get("mark_change") or {}).get("route") == "local":
                return [r if cid in mine else self.base_rows.get(cid, r) for cid, r in self.rows.items()]
        got: dict[str, list[dict]] = {}
        for r in ((rec.get("requirements") or {}).get("rows") or []):
            got.setdefault(str(r.get("id")).split(":")[0], []).append(r)
        for cid, rows in got.items():
            row = self.rows.get(cid)
            if row is None:
                continue
            row["note"] = "; ".join([*([row["note"]] if row["note"] else []), *(str(r.get("delivered") or "") for r in rows)])
            if any(r.get("applied") is False or r.get("met") is False for r in rows):
                row["done"] = False
        for c in self.controls:
            row = self.rows.get(str(c.get("id")))
            if row is None:
                continue
            if c.get("op") == "count_target":
                n, asked = int(rec.get("elements") or 0), int(c["elements"])
                aside = bool(rec.get("count_set_aside"))
                row["note"] = f"{n:,} elements against the {asked:,} asked" + (
                    "; the size set for the whole mesh decides, so the count was set aside" if aside else "")
                row["done"] = not aside and 0.67 <= n / max(asked, 1) <= 1.65
            elif c.get("op") == "mesh_as":
                self._as_row(c, row, rec)
            elif row["done"] is None:
                made = bool(rec.get("made"))
                row.update(done=made, note=("the sheet is your script's own mesh" if c["op"] == "script" else "its walls are read that way")
                           if made else str(rec.get("why") or "the sheet was not made"))
        return list(self.rows.values())

    def _as_row(self, c: Mapping[str, Any], row: dict[str, Any], rec: Mapping[str, Any]) -> None:
        mine = [p for p, v in self.kinds.items() if v["id"] == c.get("id")]
        if not self.kinds:
            wall = f"{float(c['thickness_mm']):g} mm thick, as set" if c.get("thickness_mm") else "no thickness given"
            row.update(done=True, note=f"thin sheet: the surface as the file draws it, {wall}")
            return
        if not mine:
            row.update(done=True, note="a later command sets these parts")
            return
        lost = [p for p in mine if p not in self.parts]
        walls = rec.get("walls_mm") or []
        said = [f"{', '.join(mine[:8])}{' ...' if len(mine) > 8 else ''}: {MA.KINDS[str(c.get('as'))].lower()}"]
        if c.get("as") in MA.THIN:
            if c.get("thickness_mm"):
                said.append(f"thickness {float(c['thickness_mm']):g} mm, as set")
            elif walls:
                said.append(f"thickness {', '.join(f'{w:g}' for w in walls[:6])} mm, the CAD's own walls")
            left = rec.get("left_out") or {}
            if left.get("volume_share"):
                said.append(f"{100 * float(left['volume_share']):.1f}% of the volume is thick and has no elements: mix keeps "
                            "it solid where it can be joined, or set those parts solid")
        if lost:
            said.append(f"{', '.join(lost)} not found in the sheet's CAD")
        row.update(done=not lost, note="; ".join(said))


# THE FACTS --------------------------------------------------------------------------------------------------------

def read_msh(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(X mm, quads, their tags, triangles, their tags) of the shell engine's own shell.msh (2.2 text, metres)."""
    xyz: list[list[float]] = []
    quads: list[list[int]] = []
    trias: list[list[int]] = []
    qt: list[int] = []
    tt: list[int] = []
    at = ""
    with open(path, encoding="ascii") as fh:
        for line in fh:
            if line.startswith("$"):
                at = line.strip()
                if at in ("$Nodes", "$Elements", "$PhysicalNames"):
                    next(fh, None)          # (its count)
                continue
            v = line.split()
            if at == "$Nodes":
                xyz.append([float(x) for x in v[1:4]])
            elif at == "$Elements":
                quad = v[1] == "3"
                (quads if quad else trias).append([int(x) - 1 for x in v[3 + int(v[2]):]])
                (qt if quad else tt).append(int(v[3]))
    i = np.int64
    return (np.array(xyz, float).reshape(-1, 3) * 1e3, np.array(quads, i).reshape(-1, 4), np.array(qt, i),
            np.array(trias, i).reshape(-1, 3), np.array(tt, i))


def read_tets(deck: Path) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """(X mm, 10-node tetrahedra as rows of it, each one's element set) of the solid parts in the CalculiX file."""
    nodes: dict[int, list[float]] = {}
    tets: list[list[int]] = []
    sets: list[str] = []
    at, name = "", ""
    buf: list[int] = []
    with open(deck, encoding="ascii", errors="replace") as fh:
        for line in fh:
            if line.startswith("**"):
                continue
            if line.startswith("*"):
                key = line.strip().upper()
                at = "node" if key.split(",")[0] == "*NODE" else \
                    "tet" if key.startswith("*ELEMENT") and "C3D10" in key else ""
                name = next((x.split("=")[1].strip() for x in line.split(",") if x.strip().upper().startswith("ELSET=")), "")
                buf = []
            elif at == "node":
                v = line.split(",")
                nodes[int(v[0])] = [float(x) * 1e3 for x in v[1:4]]
            elif at == "tet":
                buf += [int(x) for x in line.split(",") if x.strip()]
                if len(buf) >= 11:
                    tets.append(buf[1:11])
                    sets.append(name)
                    buf = []
    if not tets:
        return np.zeros((0, 3)), np.zeros((0, 10), np.int64), []
    ids = np.array(sorted(nodes))
    row = np.full(int(ids.max()) + 1, -1, dtype=np.int64)
    row[ids] = np.arange(len(ids))
    return np.array([nodes[i] for i in ids.tolist()]), row[np.array(tets, np.int64)], sets


def corner_shape(X: np.ndarray, conn: np.ndarray) -> np.ndarray:
    """The scaled Jacobian at the corners of plane elements: 1 for a square and an equal-sided triangle, 0 or less for
    one folded on itself."""
    p = X[conn]
    k = conn.shape[1]
    nxt, prv = np.roll(p, -1, axis=1) - p, np.roll(p, 1, axis=1) - p
    cross = np.cross(nxt, prv)
    n = cross.sum(axis=1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-300)
    s = np.einsum("mki,mi->mk", cross, n) / np.maximum(np.linalg.norm(nxt, axis=2) * np.linalg.norm(prv, axis=2), 1e-300)
    return s.min(axis=1) * (2.0 / np.sqrt(3.0) if k == 3 else 1.0)


def _neighbour_growth(blocks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The size ratio of two sheet elements that share an edge: the largest and the 99th percentile."""
    from meshpipeline.engineer.gmsh_facts import _r

    keys, owner, start = [], [], 0
    for b in blocks:
        k = b["conn"].shape[1]
        for i in range(k):
            keys.append(np.sort(b["conn"][:, [i, (i + 1) % k]], axis=1))
            owner.append(np.arange(len(b["conn"])) + start)
        start += len(b["conn"])
    key, own = np.vstack(keys), np.concatenate(owner)
    order = np.lexsort(key.T[::-1])
    key, own = key[order], own[order]
    same = np.all(key[1:] == key[:-1], axis=1)
    if not same.any():
        return None
    h = np.concatenate([b["h"] for b in blocks])
    a, c = own[:-1][same], own[1:][same]
    ratio = np.maximum(h[a], h[c]) / np.maximum(np.minimum(h[a], h[c]), 1e-12)
    return {"max": _r(float(ratio.max()), 3), "p99": _r(float(np.percentile(ratio, 99)), 3),
            "meaning": "the size ratio of two sheet elements that share an edge"}


def facts_of(work: Path, rec: Mapping[str, Any], scene: Mapping[str, Any], faces: Mapping[str, str],
             parts: Mapping[str, str], surface: Mapping[str, np.ndarray],
             ) -> tuple[dict[str, Any], dict[str, np.ndarray], dict[str, list[int]]]:
    """The finished sheet in the engineer's facts (gmsh_facts.mesh_facts' form): sizes on every part, face and edge of
    the CAD as Opus numbers them, the kinds, the shape figure, the worst elements and where they are, the walls. Last:
    the elements (numbered from 1, as the solver files do) of every face and part, for the named groups."""
    from scipy.spatial import cKDTree

    from meshpipeline.engineer import gmsh_facts as GF

    X, Q, qt, T, tt = read_msh(work / "shell.msh")
    groups = list(rec.get("faces") or [])
    skin = [int(f["tag"]) for f in groups if f.get("solid")]
    body_of_tag = {int(f["tag"]): str(f.get("part") or "") for f in groups}
    mids = {str(m["id"]): m for m in json.loads((work / "shell.json").read_text(encoding="utf-8")).get("mids") or []}
    # (the CAD's own wall, not a thickness the user set: it is what lies between the sheet and the faces it stands for)
    wall_of_tag = {int(f["tag"]): float((mids.get(str(f["name"])) or {}).get("thickness_mm") or f.get("wall_mm") or 0.0)
                   for f in groups}
    name_of_tag = {int(f["tag"]): str(f["name"]) for f in groups}
    scene_part = {v: int(k[1:]) for k, v in parts.items()}
    on_skin = np.isin(tt, skin)
    sheets: list[dict[str, Any]] = []
    for conn, tag, kind in ((Q, qt, "quads"), (T[~on_skin], tt[~on_skin], "triangles")):
        if len(conn):
            sheets.append({"conn": conn, "tag": tag, "kind": kind, "q": corner_shape(X, conn), "h": CS.of_plane(X, conn), "w": CS.plane_area(X, conn),
                           "c": X[conn].mean(axis=1), "X": X,
                           "v": np.array([scene_part.get(body_of_tag.get(t, ""), 0) for t in tag.tolist()])})
    blocks = list(sheets)
    if skin:
        TX, tets, sets = read_tets(work / "shell.inp")
        if len(tets):
            solid_of = [str(f.get("part") or "") for f in groups if f.get("solid")]
            v = np.array([scene_part.get(s, scene_part.get(solid_of[0], 0)) for s in sets])
            blocks.append({"conn": tets[:, :4], "kind": "tetrahedra", "X": TX, "v": v,
                           "q": np.asarray(GF.tet_measures(TX[tets])["scaled_jacobian"]),
                           "h": CS.of_solids(TX, tets[:, :4]), "w": GF._amounts(TX, tets[:, :4], 3), "c": TX[tets[:, :4]].mean(axis=1)})
    if not sheets:
        raise RuntimeError("the sheet mesher made no elements")
    H, C = np.concatenate([b["h"] for b in blocks]), np.vstack([b["c"] for b in blocks])
    W = np.concatenate([b["w"] / max(float(b["w"].sum()), 1e-300) * len(b["w"]) for b in blocks])
    own, qall = np.concatenate([b["v"] for b in blocks]), np.concatenate([b["q"] for b in blocks])
    out: dict[str, Any] = {"parts": {}, "faces": {}, "edges": {}, "order": 1, "elements": int(len(H)),
                           "nodes": int(rec.get("nodes") or len(X)), "kinds": {b["kind"]: len(b["h"]) for b in blocks}}
    for p in sorted({int(x) for x in own.tolist() if x}):
        # (a part of sheet and solid both: each by its own kind of share)
        out["parts"][f"P{p}"] = {**CS.spread(H[own == p], W[own == p]), "min_quality": GF._r(float(qall[own == p].min()), 3)}

    # WHICH CAD FACES EACH SHEET ELEMENT STANDS FOR: of the faces its mid-face was made from, those within its wall
    SX, ST, SF = surface["X"], surface["T"], surface["F"]
    num = {n: int(f[1:]) for f, n in faces.items()}
    sh, sc = np.concatenate([b["h"] for b in sheets]), np.vstack([b["c"] for b in sheets])
    sw = np.concatenate([b["w"] for b in sheets])
    st = np.concatenate([b["tag"] for b in sheets])
    on: dict[int, list[np.ndarray]] = {}
    for tag in np.unique(st).tolist():
        rows = np.flatnonzero(st == tag)
        reach = NEAR_WALL * wall_of_tag.get(tag, 0.0) / 2 + NEAR_SIZE * sh[rows]
        cand = [num[n] for n in (mids.get(name_of_tag.get(tag, "")) or {}).get("faces") or [] if n in num]
        best_d, best_f, hit = np.full(len(rows), np.inf), np.zeros(len(rows), np.int64), np.zeros(len(rows), bool)
        for f in cand:
            pts = SX[np.unique(ST[SF == f])]
            d = cKDTree(pts).query(sc[rows])[0] if len(pts) else np.full(len(rows), np.inf)
            on.setdefault(f, []).append(rows[d <= reach])
            hit |= d <= reach
            best_f = np.where(d < best_d, f, best_f)
            best_d = np.minimum(d, best_d)
        for f in cand:                  # (one no face is within reach of - a step, a lap - goes to the nearest)
            on.setdefault(f, []).append(rows[~hit & (best_f == f)])

    # THE SURFACE FOR PICTURES: a sheet's triangles on every CAD face they stand for; a solid part's own skin
    tri, tri_el, start = [], [], 0
    for b in sheets:
        n = np.arange(len(b["conn"])) + start
        c = b["conn"]
        tri.append(np.vstack([c[:, [0, 1, 2]], c[:, [0, 2, 3]]]) if c.shape[1] == 4 else c)
        tri_el.append(np.concatenate([n, n]) if c.shape[1] == 4 else n)
        start += len(c)
    TR, TE = np.vstack(tri), np.concatenate(tri_el)
    drawn, drawn_on, seen = [], [], np.zeros(len(sh), bool)
    for f, got in sorted(on.items()):
        els = np.unique(np.concatenate(got))
        if not len(els):
            continue
        out["faces"][f"F{f}"] = CS.spread(sh[els], sw[els])
        sel = np.isin(TE, els)
        drawn.append(TR[sel])
        drawn_on.append(np.full(int(sel.sum()), f, np.int64))
        seen[els] = True
    if not seen.all():
        rest = TR[~seen[TE]]
        drawn.append(rest)
        drawn_on.append(np.zeros(len(rest), np.int64))
    if on_skin.any():
        S = T[on_skin]
        near = SF[cKDTree(SX[ST].mean(axis=1)).query(X[S].mean(axis=1))[1]]
        drawn.append(S)
        drawn_on.append(near)
        hs, on_s = CS.of_plane(X, S), CS.plane_area(X, S)
        for f in np.unique(near).tolist():
            out["faces"].setdefault(f"F{f}", CS.spread(hs[near == f], on_s[near == f]))

    # THE FACES AND EDGES A SHEET ONLY ENDS ON (a hole's wall, the plate's own edge): the elements along them
    nodes = cKDTree(X)
    corner_n = np.concatenate([b["conn"].ravel() for b in sheets])
    corner_e = np.concatenate([np.repeat(np.arange(len(b["conn"])), b["conn"].shape[1]) + sum(len(x["conn"]) for x in sheets[:i])
                               for i, b in enumerate(sheets)])
    by_node = np.argsort(corner_n, kind="stable")
    corner_n, corner_e = corner_n[by_node], corner_e[by_node]
    # (each within its OWN wall: an edge of a 1 mm sheet is never read off the 50 mm plate beside it)
    tags_on: dict[int, set[int]] = {}
    for mid_tag, name in name_of_tag.items():
        for n in (mids.get(name) or {}).get("faces") or []:
            if n in num:
                tags_on.setdefault(num[n], set()).add(mid_tag)
    tag_faces = {int(f["id"][1:]): {int(n[1:]) for n in f.get("neighbours") or []} | {int(f["id"][1:])}
                 for f in scene.get("faces") or []}

    def along(points: np.ndarray, beside: Iterable[int]) -> dict[str, Any]:
        if not len(points):
            return {"count": 0}
        got = []
        for tag in sorted(set().union(*(tags_on.get(f, set()) for f in beside))):
            near = nodes.query_ball_point(points, NEAR_WALL * wall_of_tag.get(tag, 0.0) / 2)
            near_n = np.unique(np.concatenate([np.asarray(g, np.int64) for g in near]))
            els = np.unique(corner_e[np.isin(corner_n, near_n)])
            got.append(els[st[els] == tag])
        els = np.unique(np.concatenate(got)) if got else np.zeros(0, np.int64)
        return {**CS.spread(sh[els], sw[els]), "note": "the sheet ends here: the elements along it"} if len(els) else {"count": 0}
    def edge_faces(e: Mapping[str, Any]) -> set[int]:
        """The faces an edge is on; where neither has a sheet (an edge down a hole's wall), those beside them."""
        mine = {int(f[1:]) for f in e.get("faces") or []}
        return mine if any(f in tags_on for f in mine) else mine.union(*(tag_faces.get(f, set()) for f in mine))
    for f in scene.get("faces") or []:
        if f["id"] not in out["faces"]:
            pts = SX[np.unique(ST[SF == int(f["id"][1:])])]
            out["faces"][f["id"]] = along(pts[:: max(len(pts) // 400, 1)], tag_faces[int(f["id"][1:])])
    for e in scene.get("edges") or []:
        out["edges"][e["id"]] = along(surface["L"][surface["Lc"] == int(e["id"][1:])].reshape(-1, 3),
                                        edge_faces(e))

    limit = GF.SHAPE_FLOOR
    out["quality"] = {"metric": "scaled Jacobian at each element's corners (1 is ideal, 0 or less is folded)",
                      "limit": limit, "min": GF._r(float(qall.min()), 3), "p1": GF._r(float(np.percentile(qall, 1)), 3),
                      "under_limit": int((qall < limit).sum()), "inverted": int((qall <= 0).sum()),
                      "min_by_kind": {b["kind"]: GF._r(float(b["q"].min()), 3) for b in blocks}}
    out["bad_elements"] = _worst(blocks, qall, limit, on, out["quality"]["metric"])
    g = _neighbour_growth(sheets)
    if g is not None:
        out["growth"] = g
    q = rec.get("quality") or {}
    out["limits"] = {k: {"past": int(n), **((q.get("figures") or {}).get(k) or {})}
                     for k, n in (q.get("past_limits") or {}).items()}
    out["sheet"] = {"on": "the middle of the wall: each element carries its thickness", "thickness_mm": rec.get("walls_mm"),
                    "covers": (rec.get("coverage") or {}).get("share"), "open_edges": rec.get("open_edges"),
                    "left_out": rec.get("left_out") or {}, "kept_solid": rec.get("kept_solid") or {},
                    "kept_solid_why": rec.get("kept_solid_why") or ""}
    keep = np.arange(len(H)) if len(H) <= GF.SAMPLE_CAP else \
        np.random.default_rng(0).choice(len(H), GF.SAMPLE_CAP, replace=False)
    held = {f"F{f}": (np.unique(np.concatenate(got)) + 1).tolist() for f, got in on.items()}
    held |= {p: (np.flatnonzero(own == int(p[1:])) + 1).tolist() for p in out["parts"]}
    return out, {"C": C[keep], "H": H[keep], "W": W[keep], "O": own[keep], "MX": X,
                 "MT": np.vstack(drawn).astype(np.int64), "MF": np.concatenate(drawn_on).astype(np.int64)}, held


def _worst(blocks: list[dict[str, Any]], qall: np.ndarray, floor: float, on: Mapping[int, list[np.ndarray]],
           metric: str) -> dict[str, Any]:
    """The worst elements and every one under the floor, with where each is (gmsh_facts.bad_elements' rows)."""
    from meshpipeline.engineer import gmsh_facts as GF

    starts = np.cumsum([0] + [len(b["q"]) for b in blocks])
    under = int((qall < floor).sum())
    pick = np.argsort(qall, kind="stable")[:max(GF.WORST_LISTED, min(under, GF.WORST_CAP))]
    face_of: dict[int, set[int]] = {}
    for f, got in on.items():
        for e in np.concatenate(got).tolist():
            face_of.setdefault(e, set()).add(f)
    rows = []
    for k, i in enumerate(pick.tolist()):
        bi = int(np.searchsorted(starts, i, side="right") - 1)
        b, j = blocks[bi], int(i - starts[bi])
        pts = b["X"][b["conn"][j]]
        n = len(pts)
        pairs = GF._EDGES[4] if b["kind"] == "tetrahedra" else [(a, (a + 1) % n) for a in range(n)]
        rows.append({"rank": k + 1, "shape": GF._r(float(b["q"][j]), 4), "kind": b["kind"],
                     "at_mm": [GF._r(float(x)) for x in b["c"][j]], "size_mm": GF._r(float(b["h"][j])),
                     "shortest_edge_mm": GF._r(min(float(np.linalg.norm(pts[a] - pts[c])) for a, c in pairs)),
                     "part": f"P{int(b['v'][j])}", "touches": sorted(f"F{f}" for f in face_of.get(i, ())),
                     **({"corners_mm": [[GF._r7(x) for x in p] for p in pts]} if k < 40 else {})})
    return {"floor": floor, "under_floor": under, "listed": len(rows), "worst": rows, "metric": metric}


# THE NAMED GROUPS -------------------------------------------------------------------------------------------------

def add_group(work: Path, name: str, elements: list[int]) -> None:
    """A named element set (1-based ids, as every file numbers them) in the Abaqus, CalculiX, Nastran and Ansys files."""
    rows = [", ".join(map(str, elements[i:i + 12])) for i in range(0, len(elements), 12)]
    for f in ("shell.inp", "shell_abaqus.inp"):
        with open(work / f, "a", encoding="ascii", newline="\n") as fh:
            fh.write(f"*ELSET, ELSET={name}\n" + ",\n".join(rows) + "\n")
    bdf = work / "shell.bdf"
    text = bdf.read_text(encoding="ascii")
    sid = 1 + max((int(x.split(",")[1]) for x in text.splitlines() if x.startswith("SET3,")), default=9000)
    first, rest = elements[:5], elements[5:]
    card = [f"$ {name}", f"SET3,{sid},ELEM," + ",".join(map(str, first))]
    card += ["," + ",".join(map(str, rest[i:i + 8])) for i in range(0, len(rest), 8)]
    head, end, tail = text.rpartition("ENDDATA")
    bdf.write_text((head + "\n".join(card) + "\n" + end + tail) if end else text + "\n".join(card) + "\n",
                   encoding="ascii")
    with open(work / "shell.cdb", "a", encoding="ascii", newline="\n") as fh:
        fh.write("ESEL,NONE\n" + "".join(f"ESEL,A,ELEM,,{e}\n" for e in elements) + f"CM,{name},ELEM\nALLSEL\n")


def _grouped(work: Path, c: Mapping[str, Any], on: Mapping[str, list[int]]) -> dict[str, Any]:
    """A named group written into the finished files: the elements standing for its faces, or those of its parts (`on`:
    facts_of's own reading, so a group holds what the facts count)."""
    refs = [str(x) for x in (c.get("faces") or c.get("parts") or [])]
    off = [r for r in refs if not on.get(r)]
    ids = sorted({e for r in refs for e in on.get(r) or ()})
    if ids:
        add_group(work, str(c.get("name")), ids)
    return {"id": c.get("id"), "op": "group", "done": bool(ids) and not off,
            "note": (f"{len(ids):,} elements named {c.get('name')!r} in the solver files" if ids else "not written")
            + (f"; {', '.join(off)}: no sheet elements of its own (the sheet ends there, or the part is solid)" if off else "")}


# THE CHILD --------------------------------------------------------------------------------------------------------

def _build(job: Mapping[str, Any]) -> None:
    from meshpipeline.cad import midsurface as ms
    from meshpipeline.contracts import model_spec as MS
    from meshpipeline.engineer.routes.base import write_json
    from meshpipeline.engines import shell_run as SR
    from meshpipeline.engines.shell_places import EDGE_TRIS_MAX

    out = Path(job["out"])
    work = out / WORK
    work.mkdir(parents=True, exist_ok=True)
    scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
    with np.load(Path(job["scene"]).with_suffix(".npz")) as z:
        surface = {k: z[k] for k in ("X", "T", "F", "L", "Lc")}
    mm = float(job.get("unit_to_mm") or 1.0)
    result: dict[str, Any] = {"ok": False, "engine": "gmsh", "applied": [], "notes": [], "error": ""}
    t0 = time.monotonic()
    try:
        step = Path(job["cad"])
        if abs(mm - 1.0) > 1e-9:
            step, mm = SR.in_millimetres(work, step, mm), 1.0       # (a sheet is made in millimetres, SHELL-18m)
        cad_parts, cad_faces = cad_names(step, mm)
        diag = float(scene.get("diag_mm") or 1.0)
        parts = match(scene.get("parts") or [], "volume_mm3", cad_parts, diag)
        faces = match(scene.get("faces") or [], "area_mm2", cad_faces, diag)

        def tris(fids: list[str]) -> list | None:
            sel = surface["T"][np.isin(surface["F"], [int(f[1:]) for f in fids])]
            sel = sel[:: max(int(np.ceil(len(sel) / EDGE_TRIS_MAX)), 1)]
            return np.round(surface["X"][sel], 4).tolist() if len(sel) else None
        plan = Plan(list(job.get("controls") or []), scene, parts, faces, tris)
        if plan.reworks and (why := plan.on_base(out.parent, work) if cad_parts else "a surface file's sheet is made whole: "
                             "set a size at the place and build"):
            for c in plan.reworks:
                plan.say(c, False, plan.rows[str(c.get("id"))]["note"] or why)
            result["applied"] = list(plan.rows.values())
            raise RuntimeError(f"the rework could not run: {why}. Nothing was built. Drop the rework for a whole build, or "
                               "rework another build")
        give = plan.inputs()
        (work / MS.FILE).write_text(json.dumps(give["spec"], indent=1), encoding="utf-8")
        write_json(out / "sheet_plan.json", {**give, "parts": parts, "faces": faces})
        req = give["requirements"]
        if req is not None and give["places"] is not None:
            req = {**req, "places": give["places"]}
        SR.KEEP_THICK, SR.FIRST = plan.keep_thick, plan.first
        source = Path(job["cad"]).name
        with ms.warm_extractions():
            if cad_parts:
                rec = SR.run(work, step, mm_per_unit=mm, source=source, target=give["target"], requirements=req)
            else:
                # A SURFACE FILE HOLDS NO SOLID: the surface as drawn is the sheet, its thickness the user's to give
                from meshpipeline.engines import surface_run as SURF
                wall = next((float(c["thickness_mm"]) for c in reversed(plan.controls)
                             if c.get("op") == "mesh_as" and c.get("thickness_mm")), None)
                rec = SURF.run(work, step, mm_per_unit=mm, source=source, target=give["target"], requirements=req,
                               thickness_mm=wall, said_shell=True)
        if not rec.get("made"):
            result["applied"] = plan.told(rec)
            raise RuntimeError(str(rec.get("why") or "the sheet could not be made"))
        facts, arrays, held = facts_of(work, rec, scene, faces, parts, surface)
        result["applied"] = [*plan.told(rec), *(_grouped(work, c, held) for c in plan.groups)]
        # (asked against got is Opus's own record now, on its commands: the engine's copy under command ids goes)
        rec.pop("requirements", None)
        write_json(work / SR.RECORD, rec)
        result["notes"] = [*(_spot_words(s) for s in rec.get("spots") or []), *(str(w) for w in (rec.get("kept_solid_why"), rec.get("plates_left_out"), rec.get("slivers_kept"),
                                            *(rec.get("spec_told") or [])) if w)]
        np.savez_compressed(out / "mesh_facts.npz", **arrays)
        write_json(out / "mesh_facts.json", facts)
        import gmsh
        result.update(ok=True, **({"reworked": plan.base} if plan.reworks else {}), elements=int(facts["elements"]), mesh_path=str(work / SR.MSH),
                      facts_path=str(out / "mesh_facts.json"), arrays_path=str(out / "mesh_facts.npz"),
                      surface={"triangles": int(rec.get("trias") or 0), "quads": int(rec.get("quads") or 0)},
                      tool={"name": "gmsh", "version": str(gmsh.__version__)})
    except Exception as exc:      # noqa: BLE001 - one bad build is reported, never fatal to the run
        logger.warning("the sheet build failed", exc_info=True)
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        from meshpipeline.engines.mark_measure import PREV_DIR
        for link in (work / PREV_DIR).glob("*"):
            link.unlink()               # (the base's own folder stands; only the way to it goes)
        result["seconds"] = round(time.monotonic() - t0, 2)
        write_json(out / "result.json", result)


def _spot_words(fix: Mapping[str, Any]) -> str:
    """One fix Opus made at a spot the mesh stopped at (shell_run's record), as the build tells it."""
    how = str(fix.get("how") or "").replace("_", " ")
    back = f"; it came back: {fix['came_back']}" if fix.get("came_back") else ""
    return f"the mesh stopped at one spot and you fixed it there ({how}): {str(fix.get('why') or '').rstrip('.')}{back}"


def build(route: Any, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *, stall_s: float,
          module: str = MODULE) -> Any:
    """The parent's side: the build in a child of its own, stopped only when it shows no progress."""
    from meshpipeline.engineer.routes.base import STALLED, BuildResult, exit_words, run_child, write_json

    out = run_dir / "builds" / build_id
    write_json(out / "job.json", {"cad": route.cad, "unit_to_mm": route.k, "out": str(out), "controls": controls,
                                  "scene": str(run_dir / "scene" / "scene.json")})
    # (a sheet that stops at one spot is Opus's to fix there, engines/shell_spot: its child is started with the model)
    from meshpipeline.engines import shell_ai_fix as SAF
    start = (SAF.placed([sys.executable, "-m", module]) or ["", "-m", module])[2:]
    if len(start) > 1:
        (out / WORK).mkdir(parents=True, exist_ok=True)
        SAF.hand_over(out / WORK, job_id=str(getattr(route, "job_id", "") or ""))
    code, seconds, tail = run_child(start[0], [*start[1:], str(out / "job.json")], log=out / "build.log", stall_s=stall_s,
                                    watch=out)
    res = out / "result.json"
    if res.exists():
        r = BuildResult.from_dict({**json.loads(res.read_text(encoding="utf-8")), "build_id": build_id,
                                   "seconds": round(seconds, 1)})
        if code != 0 and r.ok:
            r.ok, r.error = False, f"the mesher stopped ({exit_words(code)}): {tail}"
        return r
    why = "it made no progress for a long stretch, so it was stopped" if code == STALLED else \
        f"the mesher stopped ({exit_words(code)})"
    return BuildResult(build_id=build_id, ok=False, seconds=round(seconds, 1), engine=route.name, error=f"{why}: {tail}")


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO)
    _build(json.loads(Path(argv[0]).read_text(encoding="utf-8")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))


__all__ = ["Plan", "add_group", "build", "cad_names", "corner_shape", "facts_of", "match", "read_msh", "read_tets"]
