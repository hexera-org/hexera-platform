# Responsibility: One realistic FEA build's records as the build graph reads them (UI brief item 4): the ledger row, the
#   run's trace (engineer/build_trace's shape), the run's event log (the run box's own events), the part's geometry
#   check, the job's repair section and its files - a bracket meshed by gmsh, reviewed by Opus, fixed once.
# Boundaries: test data only. tests/fixtures/workspace/build_graph.json is graph_of over these records, word for word
#   (test_build_graph.test_the_fixture_is_what_the_server_makes keeps them equal); write_fixture() writes it again.
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

T0 = datetime(2026, 12, 21, 9, 0, 0, tzinfo=UTC).timestamp()
FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "workspace" / "build_graph.json"
MOCK = (Path(__file__).resolve().parents[2] / "ui" / "fixtures" / "static" / "js" / "api" / "mock_data"
        / "build_graph.json")
NOW = T0 + 900
#: a picture a page can draw with no server behind it (one clear point)
WORST = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def at(s: float) -> float:
    return round(T0 + s, 3)


def iso(s: float) -> str:
    return datetime.fromtimestamp(T0 + s, tz=UTC).isoformat()


GMSH = {"name": "gmsh", "version": "4.15.2", "occ_version": "7.8.1", "surface_algorithm": "Frontal-Delaunay", "volume_algorithm": "Delaunay"}
CONTROLS = [{"id": "C1", "op": "size", "size_mm": 3.0, "where": "everywhere"},
            {"id": "C2", "op": "size", "size_mm": 0.8, "where": {"faces": ["F12", "F13"]}, "note": "the bolt holes"},
            {"id": "C3", "op": "elements", "kind": "tetrahedra", "order": 2},
            {"id": "C6", "op": "volume_mesher", "algorithm": "delaunay",
             "note": "Delaunay fills a bracket this size fastest; HXT gains nothing at 400k",
             "sources": {"algorithm": {"from": "derived", "quote": "one solid, 48 faces, about 400k elements"}}},
            {"id": "C4", "op": "exports", "formats": ["inp", "bdf"]}]
CONTROLS_2 = [*(c if c["id"] != "C2" else {**c, "id": "C7", "size_mm": 0.6, "note": "finer on the holes' rims"}
                for c in CONTROLS),
              {"id": "C5", "op": "optimise", "method": "netgen", "note": "lift the slivers at the rib"}]


def build_row(status: str = "passed") -> dict:
    return {"number": 3, "id": "b_3", "job_id": "4f1c0e2a-0000-4000-8000-000000000003", "parent": None,
            "study_id": None, "round": None, "version": None, "status": status,
            "status_words": "Passed" if status == "passed" else "Building", "engine": "gmsh", "started_by": "user",
            "worker_mode": None, "started_at": iso(0), "ended_at": iso(640) if status != "building" else None,
            "seconds": 640.0 if status != "building" else None,
            "facts": {"cells": 412000, "worst_shape": 0.21}, "fails": 0,
            "checks": [{"name": "Worst shape", "field": "worst_shape", "op": ">=", "limit": 0.1, "value": 0.21,
                        "result": "passed", "measure": "scaled_jacobian"},
                       {"name": "Elements", "field": "cells", "op": "<=", "limit": 1000000, "value": 412000,
                        "result": "passed", "measure": None}],
            "summary": "Passed at 412k elements.",
            "steps": [], "tries": [{"id": "b1", "kept": False, "why": "worse"}, {"id": "b2", "kept": True, "why": ""}],
            "pictures": [{"url": WORST, "caption": "Rib root, coloured by shape"}]}


def _b1() -> dict:
    return {"id": "b1", "engine": "gmsh", "ok": True, "seconds": 214.6, "started_at": at(40), "ended_at": at(255),
            "tool": GMSH,
            "steps": [{"key": "edges", "start": at(46), "end": at(49), "mesher_s": 2.71},
                      {"key": "surface", "start": at(49), "end": at(88), "mesher_s": 38.2},
                      {"key": "volume", "start": at(88), "end": at(201), "n": 398112, "unit": "elements",
                       "mesher_s": 112.4},
                      {"key": "optimising", "start": at(201), "end": at(236), "n": 398112, "unit": "elements",
                       "mesher_s": 34.6},
                      {"key": "curving", "start": at(236), "end": at(251), "mesher_s": 14.9},
                      {"key": "writing", "start": at(251), "end": at(255)}],
            "elements": 398112, "surface": {"triangles": 51230, "quads": 0},
            "speed": {"mesher": "delaunay", "threads": 16, "mesh_seconds": 202.8, "elements": 398112},
            "controls": CONTROLS, "applied": [{"id": "C1", "op": "size", "done": True, "note": "3 mm everywhere"}],
            "note": "first build at the planned sizes",
            "numbers": {"elements": 398112, "nodes": 581004, "kinds": {"tetrahedra": 398112}, "order": 2,
                        "size_mm": {"min": 0.62, "median": 2.7, "max": 3.4},
                        "parts": {"P1": {"median": 2.7, "min": 0.62, "max": 3.4, "count": 398112}},
                        "quality": {"min": 0.04, "p1": 0.31, "median": 0.71}, "under_floor": 37, "floor": 0.1,
                        "worst_elements": [{"shape": 0.04, "at_mm": [41.2, 8.0, 12.5], "part": "rib"}]},
            "final_check": [{"what": "every element's scaled Jacobian at least 0.1", "measured": 0.04,
                             "line": "floor"}],
            "checklist": [{"id": "L1", "says": "0.8 mm on the bolt holes", "measured": 0.79, "bar": "asked 0.8 mm", "built": "0.79 mm", "passed": True},
                          {"id": "floor", "says": "every element's scaled Jacobian at least 0.1", "measured": 0.04,
                           "row": "worst shape", "bar": "limit 0.1", "built": "0.04", "passed": False}],
            "review": {"summary": "Holes are right; 37 slivers at the rib root.", "broken": False, "at": at(300)}}


def _b2() -> dict:
    return {"id": "b2", "engine": "gmsh", "ok": True, "seconds": 301.2, "started_at": at(330), "ended_at": at(632),
            "tool": GMSH,
            "steps": [{"key": "edges", "start": at(335), "end": at(338)},
                      {"key": "surface", "start": at(338), "end": at(377)},
                      {"key": "volume", "start": at(377), "end": at(489), "n": 412377, "unit": "elements"},
                      {"key": "optimising", "start": at(489), "end": at(611), "n": 412377, "unit": "elements"},
                      {"key": "curving", "start": at(611), "end": at(627)},
                      {"key": "writing", "start": at(627), "end": at(632)}],
            "elements": 412377, "surface": {"triangles": 51230, "quads": 0},
            "speed": {"mesher": "delaunay", "threads": 16, "mesh_seconds": 289.4, "elements": 412377},
            "controls": CONTROLS_2, "note": "netgen pass on the rib slivers",
            "fix": {"name": "Shape pass at the rib root",
                    "wrong": "37 flat slivers where the rib meets the plate, the worst at 0.04 where 0.1 is asked for.",
                    "why": "They sit in the volume, so the surface can stay: a second pass over the shape of the elements, with "
                           "finer elements on the bolt holes' rims."},
            "numbers": {"elements": 412377, "nodes": 598870, "kinds": {"tetrahedra": 412377}, "order": 2,
                        "size_mm": {"min": 0.61, "median": 2.7, "max": 3.4},
                        "parts": {"P1": {"median": 2.7, "min": 0.61, "max": 3.4, "count": 412377}},
                        "quality": {"min": 0.21, "p1": 0.34, "median": 0.72}, "under_floor": 0, "floor": 0.1},
            "checklist": [{"id": "L1", "says": "0.8 mm on the bolt holes", "measured": 0.79, "bar": "asked 0.8 mm", "built": "0.79 mm", "passed": True},
                          {"id": "floor", "says": "every element's scaled Jacobian at least 0.1", "measured": 0.21,
                           "row": "worst shape", "bar": "limit 0.1", "built": "0.21", "passed": True}],
            "review": {"summary": "Every line met; the rib root is clean now.", "broken": False, "at": at(636)}}


def trace(done: bool = True) -> dict:
    out = {"version": 1, "job_id": "4f1c0e2a-0000-4000-8000-000000000003", "written_at": at(638), "done": done,
           "cad": {"bodies": 1, "faces": 48, "edges": 126, "box_mm": [0, 0, 0, 120.0, 40.0, 30.0], "diag_mm": 130.0,
                   "unit_to_mm": 1.0, "bonded": False, "reader": {"name": "gmsh", "version": "4.15.2", "occ_version": "7.8.1"}},
           "builds": [_b1(), _b2()] if done else [_b1()],
           "decisions": [{"action": "rebuild", "why": "37 slivers at the rib root: a netgen pass there",
                          "after": "b1", "best": "b1", "at": at(318)}]}
    if done:
        out["decisions"].append({"action": "deliver", "why": "every line met", "after": "b2", "best": "b2",
                                 "build": "b2", "at": at(637)})
        out.update(best="b2", delivered="b2")
    return out


def events(done: bool = True) -> list[str]:
    def ev(s: float, **kw) -> str:
        return json.dumps({"ts": iso(s), "stage": "", **kw})
    out = [ev(40, type="narrate", kind="machine", text="Meshing on a 16-core machine"),
           ev(41, type="meshing", engine="Tetrahedra (gmsh)", budget_s=0),
           ev(46, type="mesh_stage", key="edges", label="edges"),
           ev(46.1, type="narrate", kind="refine", text="Meshing the edges"),
           ev(49, type="mesh_stage", key="surface", label="surface"),
           ev(88, type="mesh_stage", key="volume", label="volume"),
           ev(150, type="narrate", kind="fill", text="Filling the volume", n=210000, unit="elements"),
           ev(201, type="mesh_stage", key="optimising", label="optimising"),
           ev(236, type="mesh_stage", key="curving", label="curving"),
           ev(251, type="mesh_stage", key="writing", label="writing"),
           ev(255, type="meshed", cells=398112, unit="elements"),
           ev(310, type="narrate", kind="plan", text="Rebuilding with a shape pass at the rib root"),
           ev(331, type="meshing", engine="Tetrahedra (gmsh)", budget_s=0),
           ev(335, type="mesh_stage", key="edges", label="edges"),
           ev(338, type="mesh_stage", key="surface", label="surface"),
           ev(377, type="mesh_stage", key="volume", label="volume"),
           ev(430, type="narrate", kind="fill", text="Filling the volume", n=260000, unit="elements")]
    if done:
        out += [ev(489, type="mesh_stage", key="optimising", label="optimising"),
                ev(611, type="mesh_stage", key="curving", label="curving"),
                ev(627, type="mesh_stage", key="writing", label="writing"),
                ev(632, type="meshed", cells=412377, unit="elements")]
    return out


CHECK = {"status": "ready", "source": {"size_bytes": 2400000}, "facts": {
    "upload_name": "bracket_v4.step", "file_schema": "AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }", "file_name": "bracket_v4", "scale_to_m": 0.001, "unit_assumed": False,
    "validity": {"clean": False, "kind": "brep", "version": "clean-1", "complete": True,
                 "summary": "The geometry is not clean: 2 edges are open (1 more reason)",
                 "reasons": [{"code": "open_edges", "severity": "error", "message": "2 edges are open", "count": 2,
                              "places": [{"at": [12.0, 4.0, 30.0]}]},
                             {"code": "loose_tolerance", "severity": "error",
                              "message": "1 edge carries a tolerance that hides a gap", "count": 1}],
                 "warnings": [{"code": "small_edges", "severity": "warning",
                               "message": "6 edges are shorter than 0.05 mm", "count": 6}],
                 "notes": [], "measured": {"faces": 48, "edges": 126}, "units": "mm", "seconds": 3.41}}}
REPAIR_OFF = {"choice": "off", "ran": False, "needs_review": False, "auto_accepted": False, "review_bypass": False,
              "skipped_by_request": True, "summary": "Repair not used; meshing your file as uploaded"}
#: a repair the user asked for, that found nothing to do
REPAIR_ON = {"choice": "meshing", "ran": True, "engine": "v5", "outcome": "unchanged"}
SIGNED = "https://storage.example/jobs/4f1c0e2a/{}?X-Goog-Expires=3600&X-Goog-Signature=0f3a"
OUTPUTS = [{"kind": "mesh", "label": "CalculiX / Abaqus deck (.inp)", "name": "mesh.inp", "bytes": 41200000,
            "url": SIGNED.format("mesh.inp")},
           {"kind": "mesh", "label": "Nastran bulk data (.bdf)", "bytes": 38900000, "url": SIGNED.format("mesh.bdf")},
           {"kind": "report", "label": "Mesh report", "bytes": 210000, "url": SIGNED.format("report.html")}]
SID = "7a1d2c3e-0000-4000-8000-0000000000aa"
#: the views the part has stored (api/v1/workspace/builds.view_refs): its check's skin and findings, the delivered
#: mesh's surface, quality colours and section
VIEWS = {"cad_skin": f"/api/v1/geometry/{SID}/check/skin", "findings": f"/api/v1/geometry/{SID}/check/edge-health",
         "surface_mesh": f"/api/v1/parts/{SID}/builds/3/surface",
         "quality_colours": f"/api/v1/parts/{SID}/builds/3/surface",
         "section": "/api/v1/simulation/4f1c0e2a-0000-4000-8000-000000000003/section.bin",
         # each round's light views (render/stage_views; builds.view_refs "<kind>@<build>"): the first try's own
         # surface, cut and quality, and the fix round's
         **{f"{kind}@{b}": f"/api/v1/parts/{SID}/builds/3/stage-views/{b}/{name}"
            for b in ("b1", "b2") for kind, name in (("round_quality", "surface"), ("volume_cut", "volume_cut"),
                                                      ("round_surface", "surface"))}}


def graph(done: bool = True, check: dict | None = None) -> dict:
    from meshpipeline.application.build_graph import graph_of
    return graph_of(build_row("passed" if done else "building"), trace=trace(done), events=events(done), check=check or CHECK,
                    repair=REPAIR_OFF, outputs=OUTPUTS if done else None, now=NOW,
                    views=VIEWS if done else {k: VIEWS[k] for k in ("cad_skin", "findings")})


# ------------------------------------------------------------------------------------------------ a flow build (CFD)
#: an external-flow build of a side mirror: the repair ran (closed two gaps, merged a sliver), snappyHexMesh meshed it
#: in a far-field box with five layers on the wall, and Opus delivered the first build
SNAPPY = {"name": "snappyHexMesh", "version": "OpenFOAM v2312"}
CFD_CONTROLS = [{"id": "C1", "op": "size", "size_mm": 4.0, "where": "everywhere"},
                {"id": "C2", "op": "size", "size_mm": 1.0, "where": {"faces": ["F3", "F4", "F9"]},
                 "note": "the mirror's lip, where the flow leaves the part"},
                {"id": "C3", "op": "flow", "direction": "+x",
                 "sources": {"direction": {"from": "user", "quote": "air comes along x"}}},
                {"id": "C4", "op": "domain", "upstream": 3, "downstream": 6, "sides": 2.5, "unit": "lengths",
                 "note": "three lengths ahead and six behind so the wake leaves the box"},
                {"id": "C5", "op": "layers", "count": 5, "first_mm": 0.05, "growth": 1.2,
                 "where": {"faces": ["F2", "F3", "F4", "F9"]}},
                {"id": "C6", "op": "engine", "engine": "snappy",
                 "note": "an external flow round one closed body: snappyHexMesh gives hex cells with wall layers"},
                {"id": "C7", "op": "exports", "formats": ["foam", "msh"]}]
CFD_REPAIR = {"choice": "auto", "ran": True, "engine": "crs", "outcome": "repaired", "seconds": 41.2,
              "max_change_mm": 0.09, "allowed_change_mm": 2.4, "volume_ratio": 0.99998, "size_ratio": 1.0,
              "meshes_with_hexera": True,
              "counts": {"found": 3, "fixed": 3, "not_fixed": 0, "left_as_is": 0},
              "problems": [{"id": "p1", "type": "gap", "type_text": "Gap between faces", "status": "fixed",
                            "reason_text": "Sewn", "change_mm": 0.04, "location": {"faces": ["12", "13"]}},
                           {"id": "p2", "type": "gap", "type_text": "Gap between faces", "status": "fixed",
                            "reason_text": "Sewn", "change_mm": 0.03, "location": {"faces": ["13", "14"]}},
                           {"id": "p3", "type": "sliver_face", "type_text": "Sliver face", "status": "fixed",
                            "reason_text": "Merged into the face beside it", "change_mm": 0.09,
                            "location": {"faces": ["21"]}}],
              "changes": ["Sewed two gaps on the mirror's lip (0.04 mm and 0.03 mm)",
                          "Merged a 0.09 mm sliver face into the face beside it"],
              "check": "Same part: one body, the box unchanged, the volume within 0.01 %",
              "summary": "Two small gaps on the lip were closed and a thin sliver merged away; the mirror's shape is "
                         "unchanged."}
CFD_CHECK = {"status": "ready", "source": {"size_bytes": 3100000}, "facts": {
    "upload_name": "mirror.step", "file_schema": "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF { 1 0 10303 442 1 1 4 }",
    "scale_to_m": 0.001, "unit_assumed": False,
    "validity": {"clean": False, "kind": "brep", "version": "clean-1", "complete": True,
                 "summary": "The geometry is not clean: 2 gaps between faces (1 more reason)",
                 "reasons": [{"code": "gaps", "severity": "error", "message": "2 gaps between faces", "count": 2,
                              "places": [{"at": [182.0, 40.5, 61.0], "size": 0.04},
                                         {"at": [190.2, 38.0, 60.1], "size": 0.03}]},
                             {"code": "sliver_faces", "severity": "error", "message": "1 sliver face", "count": 1,
                              "places": [{"at": [150.0, 12.0, 80.4], "size": 0.09}]}],
                 "warnings": [], "notes": [], "measured": {"faces": 62, "edges": 171}, "units": "mm",
                 "seconds": 4.2}}}


def _cfd_build() -> dict:
    return {"id": "b1", "engine": "snappy", "ok": True, "seconds": 262.0, "started_at": at(90), "ended_at": at(352),
            "tool": SNAPPY,
            "steps": [{"key": "surface", "start": at(96), "end": at(112)},
                      {"key": "background", "start": at(112), "end": at(118)},
                      {"key": "castellating", "start": at(118), "end": at(176)},
                      {"key": "snapping", "start": at(176), "end": at(238)},
                      {"key": "layers", "start": at(238), "end": at(330)},
                      {"key": "writing", "start": at(330), "end": at(352)}],
            "elements": 2184330, "surface": {"triangles": 38412},
            "controls": CFD_CONTROLS, "note": "first build at the planned sizes",
            "numbers": {"elements": 2184330, "kinds": {"hexahedra": 1987740, "prisms": 196590}, "order": 1,
                        "size_mm": {"min": 0.9, "median": 3.8, "max": 64.0},
                        "quality": {"min": 0.18, "p1": 0.42, "median": 0.88}, "under_floor": 0, "floor": 0.1,
                        "layer_groups": [{"id": "wall", "faces": ["F2", "F3", "F4", "F9"], "asked": 5,
                                          "any_pct": 94.1}]},
            "cfd": {"engine": "snappy", "patches": ["inlet", "outlet", "farfield", "mirror"], "flow": "external",
                    "box_mm": [-660.0, -550.0, -300.0, 1540.0, 550.0, 800.0], "layer_coverage_pct": 94.1,
                    "layer_shares": {"asked": 5, "every_pct": 91.2, "fewer_pct": 4.3, "none_pct": 4.5},
                    "layer_top_jump": {"median": 1.6, "warn_above": 2.5}},
            "layers_built": 4.7,
            "checklist": [{"id": "L1", "says": "five layers on the mirror", "measured": 4.7, "bar": "asked 5", "built": "4.7", "passed": True},
                          {"id": "L2", "says": "layers on at least 90 % of the wall", "measured": 94.1,
                           "bar": "asked at least 90%", "built": "94.1%", "passed": True}],
            "review": {"summary": "Layers cover 94 % of the wall; the wake fits in the box.", "broken": False,
                       "at": at(370)}}


def cfd_trace() -> dict:
    return {"version": 1, "job_id": "9b2e5d10-0000-4000-8000-000000000007", "written_at": at(380), "done": True,
            "cad": {"bodies": 1, "faces": 62, "edges": 171, "box_mm": [0, -45.0, 0, 220.0, 45.0, 110.0],
                    "diag_mm": 254.0, "unit_to_mm": 1.0, "closed": True,
                    "reader": {"name": "gmsh", "version": "4.15.2", "occ_version": "7.8.1"}},
            "builds": [_cfd_build()],
            "decisions": [{"action": "deliver", "why": "both lines met", "after": "b1", "best": "b1", "build": "b1",
                           "at": at(372)}],
            "best": "b1", "delivered": "b1"}


def cfd_events() -> list[str]:
    def ev(s: float, **kw) -> str:
        return json.dumps({"ts": iso(s), "stage": "", **kw})
    return [ev(8, type="repair_progress", progress={"stage": "finding", "text": "Looking for gaps and slivers"}),
            ev(20, type="repair_progress", progress={"stage": "repairing", "text": "Sewing 2 gaps"}),
            ev(41, type="repair_progress", progress={"stage": "checking", "text": "Checking it is the same part"}),
            ev(49, type="repair_progress", progress={"stage": "done", "text": "Repaired: 3 of 3 fixed"}),
            ev(90, type="narrate", kind="machine", text="Meshing on a 16-core machine"),
            ev(91, type="meshing", engine="Hex-dominant (snappyHexMesh)", budget_s=0),
            ev(96, type="mesh_stage", key="surface", label="surface"),
            ev(112, type="mesh_stage", key="background", label="background"),
            ev(118, type="mesh_stage", key="castellating", label="castellating"),
            ev(140, type="narrate", kind="fill", text="Cutting the cells round the mirror"),
            ev(176, type="mesh_stage", key="snapping", label="snapping"),
            ev(238, type="mesh_stage", key="layers", label="layers"),
            ev(300, type="narrate", kind="layers", text="Adding 5 layers on the mirror"),
            ev(330, type="mesh_stage", key="writing", label="writing"),
            ev(352, type="meshed", cells=2184330, unit="cells")]


CFD_OUTPUTS = [{"kind": "mesh", "label": "OpenFOAM case (.zip)", "name": "mirror_foam.zip", "bytes": 212400000,
                "url": SIGNED.format("mirror_foam.zip")},
               {"kind": "mesh", "label": "Fluent mesh (.msh)", "name": "mirror.msh", "bytes": 188100000,
                "url": SIGNED.format("mirror.msh")},
               {"kind": "report", "label": "Mesh report", "bytes": 240000, "url": SIGNED.format("report_cfd.html")}]


#: the flow part's own session and the views it stored: its check's skin and findings, the repair's before/after and
#: the delivered mesh's surface (and its quality colours); a hex-dominant mesh keeps no section
CFD_SID = "7a1d2c3e-0000-4000-8000-0000000000cf"
CFD_VIEWS = {"cad_skin": f"/api/v1/geometry/{CFD_SID}/check/skin",
             "findings": f"/api/v1/geometry/{CFD_SID}/check/edge-health",
             "repair_surfaces": "/api/v1/simulation/9b2e5d10-0000-4000-8000-000000000007/repair/surfaces",
             "surface_mesh": f"/api/v1/parts/{CFD_SID}/builds/5/surface",
             "quality_colours": f"/api/v1/parts/{CFD_SID}/builds/5/surface",
             # the build's light views: its cut volume, its far field, its layers, its surface with quality
             **{f"{kind}@b1": f"/api/v1/parts/{CFD_SID}/builds/5/stage-views/b1/{name}"
                for kind, name in (("round_quality", "surface"), ("volume_cut", "volume_cut"),
                                   ("layer_cover", "layers"), ("far_field_box", "far_field"),
                                   ("round_surface", "surface"))}}


def cfd_graph() -> dict:
    from meshpipeline.application.build_graph import graph_of
    row = {**build_row(), "number": 5, "id": "b_5", "job_id": "9b2e5d10-0000-4000-8000-000000000007",
           "engine": "snappy", "ended_at": iso(380), "seconds": 380.0, "pictures": [], "tries": [],
           "checks": [{"name": "Layer cover", "field": "layer_cover_pct", "op": ">=", "limit": 90, "value": 94.1,
                       "result": "passed", "measure": None}],
           "facts": {"cells": 2184330}, "summary": "Passed at 2.2 M cells."}
    return graph_of(row, trace=cfd_trace(), events=cfd_events(), check=CFD_CHECK, repair=CFD_REPAIR,
                    outputs=CFD_OUTPUTS, views=CFD_VIEWS)


CFD_FIXTURE = FIXTURE.with_name("build_graph_cfd.json")
CFD_MOCK = MOCK.with_name("build_graph_cfd.json")
LIVE_FIXTURE = FIXTURE.with_name("build_graph_live.json")
LIVE_MOCK = MOCK.with_name("build_graph_live.json")
STUDY_FIXTURE = FIXTURE.with_name("study_graph.json")
STUDY_MOCK = MOCK.with_name("study_graph.json")


def study_graph() -> dict:
    """A family of three meshes: coarse delivered, medium on its fix round now, fine not started."""
    from meshpipeline.application.build_graph import family_of
    rows = [({"number": 3, "status": "passed", "slot": 0, "slot_name": "coarse", "try": 1}, graph()),
            ({"number": 4, "status": "building", "slot": 1, "slot_name": "medium", "try": 1}, graph(done=False))]
    return family_of({"id": "st_41", "kind": "family", "budget": {"builds": 3}}, rows)


def write_fixture() -> None:
    """The fixtures, and their copies the ?mock=1 page reads, written again from these records."""
    for got, paths in ((graph(), (FIXTURE, MOCK)), (study_graph(), (STUDY_FIXTURE, STUDY_MOCK)),
                       (cfd_graph(), (CFD_FIXTURE, CFD_MOCK)), (graph(done=False), (LIVE_FIXTURE, LIVE_MOCK))):
        text = json.dumps(got, indent=1) + "\n"
        for p in paths:
            p.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    write_fixture()
