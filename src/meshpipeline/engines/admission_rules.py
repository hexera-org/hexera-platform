# Responsibility: Decide whether a declared setup (and, once measured, its geometry) may enter an engine: the rules
# every EngineSpec applies through its `admit`, `geometry_unsuitable` and `param_problems`.
# Owns: the admission rules and the words of each refusal, judged from the spec's own declarations.
# Boundaries: rules only - the spec types are engines/base.py, the evidence and rejection shapes engines/admission.py,
# and acting on a refusal is pipeline/geometry_admission.py and agents/intake/validation.py.
# Collaborates with: engines/purposes.py, engines/capability.py, engines/ground_plane.py, contracts/patch_names.py.
from __future__ import annotations

from meshpipeline.engines.ground_plane import ground_patch_name, is_ground
from meshpipeline.engines.purposes import PURPOSES, is_compatible, topology_of


def _label(name: str) -> str:
    from meshpipeline.contracts.display_names import display_name
    return display_name("mesh_engine", name)


def _mm(v: object) -> str:
    try:
        x = float(v) * 1000.0      # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "?"
    return f"{x:.3g}" if abs(x) < 100 else f"{x:.0f}"


def _crossing_words(report: object) -> str:
    """Where a self-intersection is and how big, in millimetres, from the measured report
    (cad/surface_checks.self_intersection_report) - '' when there is none."""
    if not isinstance(report, dict):
        return ""
    try:
        n = int(report.get("pairs") or 0)
        at = [_mm(v) for v in (report.get("first_at_m") or [])][:3]
        region = [_mm(v) for v in (report.get("region_m") or [])][:3]
    except (TypeError, ValueError):
        return ""
    if n <= 0 or len(at) != 3:
        return ""
    places = f"{n}{' or more' if report.get('more') else ''} place{'s' if n != 1 else ''}"
    where = f" in {places} - first near x={at[0]}, y={at[1]}, z={at[2]} mm"
    if len(region) == 3:
        where += f", within about {region[0]} x {region[1]} x {region[2]} mm"
    return where


def _region_source(evidence) -> str:
    return str((evidence.surface_analysis or {}).get("region_source") or "")


def _region_staged(spec, evidence) -> bool:
    # Whether this engine's staging KEEPS the regions the file distinguishes. A region the staged
    # surface no longer carries is a region the mesher never sees: snappyHexMesh and cfMesh mesh a
    # CAD file as one flattened surface, so the parts a STEP assembly names reach them as one body.
    # An unstated source (a caller that supplied a bare count) is taken as kept, as before.
    source = _region_source(evidence)
    return not source or source in spec.keeps_regions_from


def _region_count(evidence, spec=None) -> int | None:
    facts = evidence.surface_analysis or {}
    if "region_count" not in facts:
        return None
    if spec is not None and not _region_staged(spec, evidence):
        return min(1, int(facts["region_count"]))
    return int(facts["region_count"])


def _region_names(evidence) -> list[str]:
    return [str(n) for n in ((evidence.surface_analysis or {}).get("region_names") or [])]


def _unmatched_walls(evidence, walls: list[str]) -> list[str]:
    # Declared wall patches with no region of that name in the geometry. Names are what the mesher
    # writes the patches as, so a count alone proves nothing: six regions called a..f cannot become
    # "fuselage" and "wing" however many of them there are. Compared as the mesher will write them -
    # mesh-safe and case-blind - because a declared name is made mesh-safe where it enters ("Wing
    # Left" is declared as Wing_Left) and a CAD exporter's capitalisation is not a difference the
    # user meant; the engines stage each region under the declared spelling it matched.
    from meshpipeline.contracts.patch_names import same_patch_name
    available = _region_names(evidence)
    if not available:
        return []
    return [w for w in walls if not any(same_patch_name(w, n) for n in available)]


def _unassigned_regions(evidence, walls: list[str]) -> list[str]:
    # The file's named parts that no declared wall matches. On an engine whose staging writes every
    # part as a wall patch, such a part becomes a patch nobody approved - and nothing but the user
    # can say which wall it belongs to.
    from meshpipeline.contracts.patch_names import same_patch_name
    return [n for n in _region_names(evidence)
            if not any(same_patch_name(w, n) for w in walls)]


def _wall_limit(spec, evidence) -> int | None:
    return spec.boundary_limits_for(topology_of(evidence.purpose or "")).get("wall")


def _supplies_fewer_regions(spec, evidence, walls: list[str]) -> bool:
    # THREE questions, and a refusal needs only one answered no: can this engine deliver several
    # named wall patches at all (for this flow topology), does THIS geometry distinguish enough
    # parts in a form the engine's staging keeps, and are the parts it distinguishes the ones the
    # user asked for? An engine that can do it is never blocked on a file that carries the regions -
    # and no engine can name a part the file does not contain.
    if not spec.supports_multiple_wall_patches:
        return True
    limit = _wall_limit(spec, evidence)
    if limit is not None and len(walls) > limit:
        return True
    count = _region_count(evidence, spec)
    # Unknown says nothing: a caller that supplied no geometry facts is not asserting there are
    # none, and refusing on silence would block a request that may be perfectly deliverable.
    if count is None:
        return False
    if count < len(walls) or _unmatched_walls(evidence, walls):
        return True
    # ...and, where every staged part becomes a wall, is every part one of the declared walls?
    return bool(spec.parts_become_walls and _region_staged(spec, evidence)
                and _unassigned_regions(evidence, walls))


def _wall_patch_cause(spec, evidence, walls: list[str]) -> str:
    # WHOSE limit this is. Separate named patches need an engine this system can drive region-wise
    # AND a geometry that distinguishes the regions. Reporting the engine when the file carries one
    # unnamed body tells a user their setup is unsupported when what they have is a CAD export that
    # named nothing - a different problem, with a different fix, that they own.
    if not spec.supports_multiple_wall_patches:
        return (f"{spec.name} delivers one wall patch for the body. "
                + (spec.single_wall_patch_reason + " " if spec.single_wall_patch_reason else ""))
    limit = _wall_limit(spec, evidence)
    if limit is not None and len(walls) > limit:
        return (f"{spec.name} delivers {limit} wall patch{'es' if limit != 1 else ''} in "
                f"{topology_of(evidence.purpose or '')} flow - everything that is not an opening "
                "is one wall. ")
    if not _region_staged(spec, evidence) and (_region_count(evidence) or 0) > 1:
        return (f"Your CAD file names its parts ({', '.join(_region_names(evidence)[:8])}), but "
                f"{spec.name} meshes a CAD file as one surface, so the parts reach it as one "
                "body. An STL export whose parts are separate named solids keeps them apart. ")
    count = _region_count(evidence)
    if count is not None and count <= 1:
        return ("Your geometry is one region with no component names, so nothing downstream can "
                f"tell the parts apart - {spec.name} itself can keep named regions separate when "
                "the file distinguishes them. ")
    offered = ", ".join(_region_names(evidence)[:8])
    if count is not None and count < len(walls):
        return (f"Your geometry distinguishes {count} regions ({offered}), fewer than the "
                f"{len(walls)} wall patches you declared. ")
    missing = _unmatched_walls(evidence, walls)
    unassigned = _unassigned_regions(evidence, walls) if spec.parts_become_walls else []
    if not missing and unassigned:
        return (f"Your geometry names its parts {offered}; the walls you declared cover "
                f"{len(_region_names(evidence)) - len(unassigned)} of them, so "
                f"{', '.join(unassigned)} would become a patch nobody approved. Add a wall patch "
                "for each of those parts too, if they are meant to be kept apart. ")
    # A count that fits but names that do not: the mesher writes each patch under its REGION's
    # name, so a part the file never names cannot come back under a name the user chose. Saying
    # which names the file does offer is the actionable half - they rename their declaration to
    # match the CAD, or fix the export.
    return (f"Your geometry names its parts {offered}, which does not include "
            f"{', '.join(missing)}. Patches are written under the names the file carries. ")


def param_problems(spec, given: dict | None) -> list[str]:
    known = {p.key for p in spec.intake_params}
    problems = [f"unknown param {k!r} for engine {spec.name!r}"
                for k in (given or {}) if k not in known]
    for p in spec.intake_params:
        v = str((given or {}).get(p.key, "") or "").strip().lower()
        if not v:
            if p.required:
                problems.append(f"missing required param {p.key!r} - ask the user: {p.ask}")
        elif v not in p.values:
            problems.append(f"param {p.key!r} must be one of {list(p.values)}, got {v!r}")
    return problems


def admit(spec, evidence) -> tuple:
    out: list = []
    out.extend(_admit_declared(spec, evidence))
    if evidence.surface_analysis is not None:
        out.extend(_admit_measured(spec, evidence))
    return tuple(out)


def _admit_declared(spec, evidence) -> list:
    from meshpipeline.engines.admission import Rejection

    out: list = []
    purpose = evidence.purpose or ""
    ik = evidence.input_kind

    # (engine × purpose × input) CAPABILITY - the core "can it produce this at all". The file's
    # form is passed so a surface for internal flow is read as the one input it is, whichever
    # kind the user confirmed (purposes.kinds_admitted_as).
    if purpose in PURPOSES:
        if not is_compatible(spec, purpose, ik, form=str(evidence.geometry_form or "")):
            if not is_compatible(spec, purpose):
                out.append(Rejection(
                    code="purpose_incompatible", phase="declared", field="purpose",
                    actual=purpose,
                    message=f"{spec.name} cannot produce a {purpose} mesh - it is "
                            "physically incapable of it.",
                    fix_hint="use an engine whose capability produces this purpose's mesh kind"))
            elif ik:
                req = PURPOSES[purpose].requires_mesh_kind
                req = (req,) if isinstance(req, str) else tuple(req)
                topo = PURPOSES[purpose].flow_topology
                # only what this engine takes for THIS flow: gmsh takes a body for external
                # flow, and "submit a body-surface" to a body-surface internal case was a lie
                ok = sorted({c.input_kind for c in spec.capabilities if c.output_kind in req
                             and (not topo or topo in c.topologies)})
                out.append(Rejection(
                    code="input_kind_incompatible", phase="declared", field="input_kind",
                    actual=ik, expected=ok,
                    message=f"{spec.name} cannot produce a {purpose} mesh from a '{ik}' "
                            f"geometry - for {purpose} on {spec.name}, submit a "
                            f"{' or '.join(ok)} geometry (no fluid-domain generation/prep "
                            "step exists to derive it here).",
                    fix_hint=f"submit a {' or '.join(ok)} geometry"))

    # THE FILE'S FORM this bundle can take for this flow (declared in `accepts`). A surface
    # for internal flow on an engine whose internal carve needs a CAD solid is refused HERE,
    # before anything is built - not by the driver minutes in, where it read as a crash and
    # was retried unchanged (aorta STL, 2026-10-03). Unknown form or flow: nothing is claimed.
    from meshpipeline.engines.capability import flow_of, form_words, refusal
    _flow, _form = flow_of(purpose), str(evidence.geometry_form or "")
    _forms = spec.forms_for(_flow) if _flow else None
    if _form and _forms is not None and _form not in _forms:
        out.append(Rejection(
            code="geometry_form_unsupported", phase="declared", field="geometry",
            actual=_form, expected=list(_forms),
            message=refusal(spec, _flow, _form),
            fix_hint=(f"supply {' or '.join(form_words(f) for f in _forms)}, or use an "
                      f"engine that takes {form_words(_form, short=True)} for this flow")))

    # PATCH NAMES the mesher can write. The intake makes every name mesh-safe where it enters;
    # this is the same rule at the last gate before a mesh runs, so a name that slipped past
    # (an old snapshot, a direct API caller) costs one refusal instead of a whole run that
    # ends with "patch has zero faces".
    from meshpipeline.contracts.patch_names import (
        is_mesh_safe,
        is_reserved,
        mesh_safe,
        unreserved,
    )
    for p in evidence.patches:
        if p.name and not is_mesh_safe(p.name):
            out.append(Rejection(
                code="patch_name_unsafe", phase="declared", field="patches",
                actual=p.name, expected=mesh_safe(p.name),
                message=f"the patch name {p.name!r} cannot be written into a mesh - a boundary "
                        "name must start with a letter and hold only letters, digits and "
                        f"underscores. Use {mesh_safe(p.name)!r} instead.",
                fix_hint=f"rename the patch to {mesh_safe(p.name)!r}"))
        elif p.name and is_reserved(p.name):
            # the mesher writes a boundary of its own under this name, and one of the two
            # would come back empty or merged
            out.append(Rejection(
                code="patch_name_reserved", phase="declared", field="patches",
                actual=p.name, expected=unreserved(p.name),
                message=f"the patch name {p.name!r} is one the meshers use for a boundary of "
                        f"their own. Use {unreserved(p.name)!r} instead.",
                fix_hint=f"rename the patch to {unreserved(p.name)!r}"))

    # BOUNDARIES THIS ENGINE'S CASE WRITER CAN BUILD for this flow topology (declared on the
    # spec). Walls are counted by the wall-arity rule below, which also knows the geometry.
    _topology = topology_of(purpose)
    _limits = spec.boundary_limits_for(_topology)
    _counts: dict[str, list[str]] = {}
    for p in evidence.patches:
        _counts.setdefault(p.type, []).append(p.name)
    for role, most in sorted(_limits.items()):
        names = _counts.get(role, [])
        if role == "wall" or len(names) <= most:
            continue
        if most == 0:
            msg = (f"a '{role}' patch was declared ({', '.join(names)}), but {spec.name} "
                   f"cannot build a {role} boundary in {_topology} flow. Drop it, or use an "
                   f"engine that builds one.")
            hint = f"drop the '{role}' patch"
        else:
            msg = (f"{len(names)} '{role}' patches were declared ({', '.join(names)}), but "
                   f"{spec.name} builds at most {most} in {_topology} flow - "
                   + ("its far field is one box around the body, so it is one patch. "
                      if role == "farfield" else "")
                   + f"Declare {'ONE' if most == 1 else most} '{role}' patch"
                   + ("" if most == 1 else "es") + ".")
            hint = f"declare at most {most} '{role}' patch" + ("" if most == 1 else "es")
        out.append(Rejection(
            code="boundary_count_unsupported", phase="declared", field="patches",
            actual=names, expected=most, message=msg, fix_hint=hint))

    # DIMENSIONALITY the engine can consume (declared InputContract axis).
    ic = spec.input_contract
    if evidence.dimensionality and ic is not None and \
            evidence.dimensionality not in ic.dimensionalities:
        out.append(Rejection(
            code="dimensionality_unsupported", phase="declared", field="dimensionality",
            actual=evidence.dimensionality, expected=list(ic.dimensionalities),
            message=f"{spec.name} cannot mesh {evidence.dimensionality} geometry - it "
                    f"supports {', '.join(ic.dimensionalities)}.",
            fix_hint="use an engine that supports this dimensionality"))

    # ...and the capability that serves THIS purpose from THIS geometry must serve it too
    if (evidence.dimensionality and purpose in PURPOSES and ik
            and not any(r.code == "dimensionality_unsupported" for r in out)):
        from meshpipeline.engines.purposes import serving_capabilities
        caps = serving_capabilities(spec, purpose, ik)
        if caps and all(c.dimensionalities and evidence.dimensionality not in c.dimensionalities
                        for c in caps):
            dims = sorted({d for c in caps for d in c.dimensionalities})
            out.append(Rejection(
                code="dimensionality_unsupported", phase="declared", field="dimensionality",
                actual=evidence.dimensionality, expected=dims,
                message=f"{spec.name} cannot produce a {purpose} mesh from {evidence.dimensionality} "
                        f"'{ik}' geometry - it does that in {', '.join(dims)} only.",
                fix_hint="use an engine that supports this dimensionality"))

    # SYMMETRY-plane production - a declared symmetry patch needs half-domain meshing.
    if any(p.type == "symmetry" for p in evidence.patches) and not spec.supports_symmetry_plane:
        out.append(Rejection(
            code="symmetry_unsupported", phase="declared", field="patches",
            message=f"a 'symmetry' patch was declared, but the {spec.name} engine does not "
                    "produce symmetry-plane patches yet. For a full-span body, mesh the whole "
                    "domain with wall + farfield and drop 'symmetry'; for a half-model, "
                    "symmetry-plane meshing is not yet available on this engine.",
            fix_hint="drop 'symmetry' (full domain) or use an engine with symmetry-plane meshing"))

    # GROUND PLANE - a wall named ground in an external flow is the floor of the far-field
    # box. The DOMAIN makes it, so it is not a region the geometry has to supply, and only an
    # engine whose box builder lays that floor can deliver it.
    _ground = (ground_patch_name(evidence.patches)
               if topology_of(purpose) == "external" else None)
    if _ground and not spec.supports_ground_plane:
        out.append(Rejection(
            code="ground_plane_unsupported", phase="declared", field="patches",
            actual=_ground,
            message=spec.no_ground_words or (
                f"a ground plane was declared ('{_ground}'), but {spec.name} cannot lay "
                "the far-field box's floor under the body as a wall - every face of its "
                "box is far field. To proceed, mesh the body free in the flow (drop "
                f"'{_ground}'), or use an engine that builds a ground plane."),
            fix_hint=f"drop '{_ground}' (body free in the flow) or use an engine that builds "
                     "a ground plane"))

    # WALL-PATCH ARITY this setup can produce - the engine and the geometry together. A patch
    # the pair cannot deliver comes back with zero faces, and the patch contract rejects it
    # AFTER a full build; catching it here, from declared metadata, fails in seconds instead.
    # (An IMPOSSIBILITY of the declared combination, not a quality or feasibility judgement -
    # exactly what admission is for.) The ground plane is not counted: the domain makes it,
    # so a one-region car with car + ground + farfield asks the geometry for ONE wall.
    _walls = [p.name for p in evidence.patches if p.type == "wall"
              and not (_ground and is_ground(p.name, p.type))]
    if len(_walls) > 1 and _supplies_fewer_regions(spec, evidence, _walls):
        out.append(Rejection(
            code="multiple_wall_patches_unsupported", phase="declared", field="patches",
            actual=_walls,
            message=f"you declared {len(_walls)} wall patches ({', '.join(_walls)}), which "
                    f"cannot be delivered here. " + _wall_patch_cause(spec, evidence, _walls)
                    + "Declare ONE wall patch for the whole body to proceed.",
            fix_hint="declare a single wall patch for the body"))

    # THE FILE'S OWN PATCHES, on an engine that writes them as the file names them. Roles are
    # free; every patch the file declares keeps its own name, none is merged away, and no
    # other name appears (a remainder "wall" for the solid parts aside). Judged from the
    # confirmed geometry - unknown when the caller passed none, and then nothing is refused.
    if spec.patch_names_from_source and evidence.source_patches and evidence.patches:
        from meshpipeline.contracts.patch_names import same_patch_name
        own = list(evidence.source_patches)
        declared = [p.name for p in evidence.patches]
        unknown = [d for d in declared
                   if not any(same_patch_name(d, n) for n in own)
                   and not same_patch_name(d, "wall")]
        dropped = [n for n in own if not any(same_patch_name(n, d) for d in declared)]
        if unknown or dropped:
            word = "domain sides" if all(n.startswith("domain_") for n in own) else "patches"
            out.append(Rejection(
                code="patch_names_fixed_by_source", phase="declared", field="patches",
                actual=declared, expected=own,
                message=(f"This mesher keeps the file's {len(own)} {word} as separate patches "
                         f"({', '.join(own)}). I can set each one's role (inlet, outlet or "
                         "wall); merging or renaming them isn't possible with it."),
                fix_hint=(f"keep the file's {word} ({', '.join(own)}) under their own names "
                          "and set each one's role")))

    # STRUCTURAL patch requirements of a FLOW mesh (purpose-driven, knowable from declared
    # patches) - skipped when no patches are declared yet (intake flags the shape first).
    is_flow = purpose in PURPOSES and PURPOSES[purpose].requires_mesh_kind == "fluid-volume"
    if is_flow and evidence.patches:
        types = {p.type for p in evidence.patches}
        if "wall" not in types or (_ground and not _walls):
            out.append(Rejection(
                code="missing_wall_patch", phase="declared", field="patches",
                message="patches must include at least one entry of type 'wall' (the solid surface)."
                        + (f" '{_ground}' is the floor the domain builds, not the body - "
                           "add a wall patch for the body itself." if _ground else ""),
                fix_hint="add a wall patch"))
        if not (("inlet" in types and "outlet" in types) or "farfield" in types):
            out.append(Rejection(
                code="missing_flow_boundaries", phase="declared", field="patches",
                message="patches must include either both 'inlet'+'outlet' or a single "
                        "'farfield' (the flow boundaries).",
                fix_hint="add inlet+outlet, or a farfield"))

    # 2D/3D empty-patch consistency (OpenFOAM convention; needs dimensionality + patches).
    roles = set(PURPOSES[purpose].boundary_roles) if purpose in PURPOSES else set()
    types = {p.type for p in evidence.patches}
    if (evidence.dimensionality == "2D" and "empty" in roles
            and evidence.patches and "empty" not in types):
        out.append(Rejection(
            code="missing_empty_patch_2d", phase="declared", field="patches",
            message="dimensionality is '2D' but no patch has type 'empty'. True 2D OpenFOAM "
                    "cases require the front/back faces of the thin spanwise slab to be a "
                    "SINGLE patch of type 'empty' (e.g. 'frontAndBack'). Either add such a "
                    "patch or declare the case '3D' (a thin slab meshed in full 3D uses "
                    "symmetry patches, not 'empty').",
            fix_hint="add an 'empty' front/back patch or switch dimensionality"))
    if evidence.dimensionality == "3D" and "empty" in types:
        out.append(Rejection(
            code="empty_patch_in_3d", phase="declared", field="patches",
            message="dimensionality is '3D' but patches include a type 'empty' entry. "
                    "'empty' is OpenFOAM's 2D-case convention and only applies when "
                    "dimensionality='2D'. For a 3D case, remove the 'empty' patch (or switch "
                    "dimensionality to '2D').",
            fix_hint="remove the 'empty' patch or switch dimensionality to '2D'"))

    # engine_params validity against THIS engine's declared ParamSpecs - run even for an
    # empty mapping so a MISSING required param is caught, not just a bad value.
    for p in param_problems(spec, dict(evidence.engine_params)):
        out.append(Rejection(
            code="engine_param_invalid", phase="declared", field="engine_params",
            message=f"engine_params: {p}"))
    return out


def _admit_measured(spec, evidence) -> list:
    from meshpipeline.engines.admission import Rejection
    facts = evidence.surface_analysis or {}
    # A format this engine does not read is a physical impossibility, not a quality call. Only
    # judged when the facts NAME the upload's format: an older caller that never measured it
    # says nothing, and the build driver refuses a missing source on its own.
    fmt = str(facts.get("source_format") or "")
    if spec.reads_source_formats and fmt and fmt not in spec.reads_source_formats:
        wants = " or ".join(spec.reads_source_formats).upper()
        return [Rejection(
            code="source_format_unsupported", phase="measured", field="geometry",
            actual=fmt, expected=list(spec.reads_source_formats),
            message=f"{spec.name} reads only {wants} files - it meshes the model the file "
                    f"describes (its parts, their materials and positions), and a "
                    f"{fmt.upper()} file carries no such model.",
            fix_hint=f"upload the {wants} export of this model")]
    reason = geometry_unsuitable(spec, facts)
    if reason:
        return [Rejection(code="geometry_unsuitable", phase="measured", field="surface_analysis",
                          message=reason,
                          fix_hint="repair or replace the input surface upstream")]
    return []


def geometry_unsuitable(spec, analysis: dict) -> str:
    ic = spec.input_contract
    if ic is None:
        return ""
    # A self-intersecting surface cannot bound a volume - a fill engine physically
    # cannot mesh it, so it is rejected here rather than after wasted build attempts.
    # The flag is set upstream (builder geometry_report) only for engines that require it.
    if ic.require_no_self_intersection and analysis.get("self_intersecting"):
        return ("[GEOMETRY_UNSUITABLE] the input surface self-intersects"
                + _crossing_words(analysis.get("self_intersection"))
                + f": there its triangles pass through each other, so it encloses no single "
                f"volume and {_label(spec.name)} cannot fill it - no setting of it changes that. "
                "A mesher that wraps the surface does not need it to be clean. To mesh it on this "
                "one, fix the surface where it crosses - in a mesh tool, delete the crossing "
                "triangles and close the gap (MeshLab's self-intersecting-face selection, "
                "then Close Holes) - or export it again from the source model.")
    if ic.min_thickness_ratio <= 0:
        return ""
    diag = float(analysis.get("diag") or 0.0)
    thin = analysis.get("thin_gap")
    if diag > 0 and thin is not None:
        ratio = float(thin) / diag
        if ratio < ic.min_thickness_ratio:
            return (f"[GEOMETRY_UNSUITABLE] thinnest feature is {ratio:.4f}×the body "
                    f"diagonal - below {spec.name}'s {ic.min_thickness_ratio:.4f} floor. "
                    f"{ic.rationale}")
    return ""


# #
# as plain data: admission for a caller that holds no spec or evidence objects - the part rust/admission-rules-rs ports
# #

def admit_data(engine: str, purpose: str, input_kind: str | None = None, dimensionality: str | None = None,
               patches: list[tuple[str, str]] | None = None, engine_params: dict | None = None,
               surface_analysis: dict | None = None, geometry_form: str | None = None,
               source_patches: list[str] | None = None) -> list[dict]:
    """`get_spec(engine).admit(...)` with each patch as its (name, type) and each Rejection as the dict of its
    fields."""
    from dataclasses import asdict

    from meshpipeline.engines.admission import AdmissionEvidence, PatchSummary
    from meshpipeline.engines.registry import get_spec
    evidence = AdmissionEvidence(
        engine=engine, purpose=purpose, input_kind=input_kind, dimensionality=dimensionality,
        patches=tuple(PatchSummary(name=name, type=kind) for name, kind in patches or ()),
        engine_params=engine_params or {}, surface_analysis=surface_analysis, geometry_form=geometry_form,
        source_patches=tuple(source_patches or ()))
    return [asdict(r) for r in admit(get_spec(engine), evidence)]
