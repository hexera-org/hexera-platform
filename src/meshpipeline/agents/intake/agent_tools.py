# Responsibility: THE INTAKE MODEL'S TOOLS (split out of agents/intake/agent.py, text unchanged): the tool schemas the
#   intake loop offers, and submit_requirements' own argument names.
# Boundaries: pure constants over the engine registry's display names and the validation vocabulary.
# Collaborates with: agents/intake/agent.py (which imports these names back), agents/intake/validation.py,
#   agents/intake/vocabulary.py.
"""THE INTAKE MODEL'S TOOLS (see agents/intake/agent.py for the loop that offers them)."""
from __future__ import annotations

from meshpipeline.agents.intake import vocabulary as _vocab
from meshpipeline.agents.intake.validation import (
    _ALL_BOUNDARY_ROLES,
    _DIMENSIONALITY_VALUES,
    _MESH_FIDELITY_INPUT_VALUES,
)

# WHAT THE MODEL IS OFFERED. Display names only - the internal keys stay out of every enum,
# description and error message intake can see. `vocabulary.normalize_tool_args` converts back at
# the executor boundary, so validation and everything downstream still route on the keys.
_PURPOSE_CHOICES = list(_vocab.purpose_choices())
_INPUT_KIND_CHOICES = list(_vocab.input_kind_choices())
_ENGINE_CHOICES = list(_vocab.engine_choices())

#: CHAT-llm13: THE LOOKUP THE CHAT MODEL CALLS ITSELF - what the delivered mesh is at a place (application/mesh_lookup:
#: the place index the mesh machine built), for a place named in words or a follow-up; read only
LOOK_UP_MESH_TOOL: dict = {
    "type": "function",
    "function": {
        "name": "look_up_mesh",
        "description": (
            "Look up the mesh at a place. After a run: what the DELIVERED mesh is there, measured - element sizes on "
            "and behind the faces, each quality measure's worst and typical value with its limit, what the plan put "
            "there, elements through the wall and round holes, the neighbouring faces; on a CFD mesh, the wall there - the "
            "surface face width, the first cell and first layer height, the layers counted, and y+ only where the run "
            "holds it. Before any run: what the PLAN "
            "for the next run puts there - the planned element size, the planned count through a wall and per quarter "
            "turn of a hole or fillet (say these as planned, never as built). Give the place as any of: faces (ids "
            "such as Face_12, Part_3_Face_2, or a body such as Part_3), body (a body's id or the name the user sees), "
            "a point in mm with a radius, a kind of place the plan made (hole, fillet, notch, wall, thin spot, band, "
            "corner), or worst_by a quality measure (scaled_jacobian, aspect_ratio, min_dihedral; after a run). With "
            "none of them it returns the thinnest walls and the tightest places. After a run, close_up: true also looks at a "
            "picture of the mesh at that place and says what it looks like there (rows, grading, how it follows the "
            "CAD's edges, anything that looks wrong) - for how the mesh looks there; it takes some seconds. Read only: "
            "it changes nothing."),
        "parameters": {
            "type": "object",
            "properties": {
                "faces": {"type": "array", "items": {"type": "string"},
                          "description": "Face or body ids, e.g. [\"Face_12\"] or [\"Part_3\"]."},
                "body": {"type": "string", "description": "A body by its id (Part_3) or the name the user sees."},
                "point_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3,
                             "description": "A place by where it is, in mm in the delivered mesh's frame."},
                "radius_mm": {"type": "number", "description": "How far round point_mm to look (default 2)."},
                "kind": {"type": "string", "description": "A kind of place the plan made: hole, fillet, notch, "
                                                          "wall, thin spot, band, corner, round, edge, area."},
                "worst_by": {"type": "string", "description": "A quality measure: the worst faces by it."},
                "n": {"type": "integer", "description": "How many places to return (default 3, at most 12)."},
                "close_up": {"type": "boolean", "description": "After a run: also look at a close-up picture of "
                                                               "the mesh at that place."},
                "all_zones": {"type": "boolean", "description": "Before a run, with faces: also every plan zone "
                                                                "reaching them (only when the user asks what else "
                                                                "sizes the place; the size there is the one given)."},
            },
            "additionalProperties": False,
        },
    },
}

#: CHAT-llm13: A CHANGE ASKED IN THE CHAT ON THE DELIVERED MESH goes the send-back way - the same new run the Changes
#: box's Send starts (api/v1/simulation.dispute_job), on the faces the message carries. Offered only on a turn after a
#: delivered run whose message carries picked faces; the model calls it when the words ask the mesh to change there,
#: never for a question (a question is answered, and starts nothing)
SEND_BACK_CHANGE_TOOL: dict = {
    "type": "function",
    "function": {
        "name": "send_back_change",
        "description": (
            "Start the change the user asks for on the DELIVERED mesh, at the faces their message carries: a new run "
            "of the same part with their words as the change on those faces (the same as sending it from the result "
            "screen's Changes box). Call it only when their words ask the mesh to be different there (finer, "
            "coarser, a size, more layers, better quality, 'fix this'). Never for a question about the mesh, its "
            "numbers or why it is so - answer those in words; a question never starts a run. Their own words are "
            "sent as the change; the application writes the reply."),
        "parameters": {
            "type": "object",
            "properties": {
                "understood": {"type": "string",
                               "description": "What you understood they want changed there, in a few words."},
            },
            "required": ["understood"],
            "additionalProperties": False,
        },
    },
}

INTAKE_TOOLS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the web for reference examples and typical parameters for a "
                "specific geometry type and simulation domain. A search sub-agent "
                "retrieves and distills the results into a short answer. Use only "
                "after the user has established the simulation type (e.g. CFD, FEA, "
                "thermal) to look up representative configurations and sensible defaults."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "A specific question about the geometry type and simulation "
                            "scenario. E.g. 'typical domain sizing for rocket external "
                            "aerodynamics', 'centrifugal pump internal flow CFD setup', "
                            "'knee implant structural FEA mesh parameters'."
                        ),
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recommend_compatible_engines",
            "description": (
                "Compare the REGISTERED engines for the user's declared setup and get the admission "
                "catalog's own verdict for each. Call this ONLY when the user's latest message "
                "explicitly asked which engines are compatible, for a recommendation, or for "
                "alternatives. It is READ-ONLY: it selects no engine, writes nothing, and authorizes "
                "nothing. Report only the engines and reasons it returns - never add an engine, "
                "never invent a compatibility reason, never rank by your own knowledge. An "
                "incompatible candidate is just one row of the comparison, not a problem to solve. "
                "Even if exactly ONE engine is compatible it is NOT selected: say which are "
                "compatible, ask which the user wants, and STOP - in this turn you may not propose a "
                "selection, check admission, submit, or dispatch."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "purpose": {"type": "string", "enum": _PURPOSE_CHOICES,
                                "description": "The declared use case."},
                    "input_kind": {"type": "string", "enum": _INPUT_KIND_CHOICES,
                                   "description": "What the geometry represents."},
                    "dimensionality": {"type": "string", "enum": _DIMENSIONALITY_VALUES,
                                       "description": "2D or 3D, if the user declared it."},
                    "patches": {
                        "type": "array",
                        "description": "The boundary patches the user declared, EXACTLY as stated - "
                                       "compatibility can depend on patch count and roles.",
                        "items": {"type": "object", "properties": {
                            "name": {"type": "string"},
                            "type": {"type": "string", "enum": _ALL_BOUNDARY_ROLES}},
                            "required": ["name", "type"]},
                    },
                    "engine_params": {"type": "object",
                                      "description": "Declared engine params, if any were given."},
                },
                "required": ["purpose", "input_kind"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_engine_selection",
            "description": (
                "Settle the engine - the ONE way it is ever settled; it is never asked. Two uses: (1) the "
                "user NAMED or CHANGED the engine in their own words (e.g. 'use Gmsh', 'switch to "
                "cfMesh'): pass their words in user_named_verbatim and it is selected at once. (2) The "
                "user has named NO engine: propose the one you would use for THIS case, with a one-line "
                "`reason`. The application selects the engine for the part itself (the measured "
                "recommendation, or an engine that reads the file itself, else your capable pick) with "
                "no question to the user; the plan card names it. You never ask about the engine in your "
                "own words. An engine already selected is never proposed again. NEVER call "
                "this in a turn where you compared engines, to replace an engine the user chose, or to "
                "route around a refusal."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "engine": {"type": "string", "enum": _ENGINE_CHOICES,
                               "description": ("The engine the user named, or - when they named "
                                               "none - the one you would use for this case.")},
                    "reason": {
                        "type": "string",
                        "description": (
                            "Only when the user named no engine: ONE short line, in plain words, "
                            "on why this engine suits THIS part - e.g. 'it fits the mesh to the "
                            "nozzle's curved walls and grows thin layers along them'. No other "
                            "engine's name, no question, no jargon the user did not use."),
                    },
                    "user_named_verbatim": {
                        "type": "string",
                        "description": (
                            "The user's OWN words that ask for this engine, quoted exactly from "
                            "their latest message - by its name ('use snappyHexMesh') or by what they "
                            "want from it ('polyhedral cells at the wall', 'keep it all gmsh', "
                            "'whatever is fastest'): you read what they mean. Supply this whenever "
                            "their words chose it - the application then selects it, over its own choice. "
                            "A plain yes is not a choice of an engine. Leave it out if "
                            "their words did not ask for an engine; never invent or paraphrase it."),
                    },
                },
                "required": ["engine"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "preview_selected_admission",
            "description": (
                "DETERMINISTICALLY check whether the SELECTED engine can mesh their DECLARED "
                "setup, decided by the engine admission catalog - NOT your own judgement. Requires the "
                "engine propose_engine_selection selected (the user's own, or the application's choice); "
                "an engine that was merely recommended, compared, or assumed will be refused. Pass EVERY value the user has "
                "declared (purpose, input_kind, and also dimensionality, patches and engine_params "
                "when known) - declaring patches is essential because some impossibilities depend on "
                "patch count/roles. You MUST call this before telling the user their setup is "
                "impossible, and before submit_requirements, which accepts ONLY the token this "
                "returns for the EXACT payload previewed. If the verdict is 'impossible' the result "
                "says why and what would pass, and NOTHING was recorded: a value that was your own "
                "(a patch the user never named, a role you assigned) you repair and check again in "
                "the same turn; a value the USER declared you keep - put the finding to them with "
                "the one revision that would pass, and ask. Never add an engine suggestion. NEVER "
                "silently drop, merge, rename or re-role a patch the user declared to make it fit."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "selected_engine": {"type": "string", "enum": _ENGINE_CHOICES,
                                        "description": "The engine the user confirmed."},
                    "purpose": {"type": "string", "enum": _PURPOSE_CHOICES,
                                "description": "The declared use case."},
                    "input_kind": {"type": "string", "enum": _INPUT_KIND_CHOICES,
                                   "description": "What the geometry represents."},
                    "input_kind_user_words": {
                        "type": "string",
                        "description": (
                            "Only when input_kind differs from the one the user confirmed on the geometry "
                            "stage BECAUSE THE USER CORRECTED IT in the chat after the stage: their words "
                            "saying so, copied exactly from that message. Leave it out otherwise; never "
                            "invent or paraphrase it."),
                    },
                    "dimensionality": {"type": "string", "enum": _DIMENSIONALITY_VALUES,
                                       "description": "2D or 3D, if the user declared it."},
                    "patches": {
                        "type": "array",
                        "description": "The boundary patches the user declared, EXACTLY as stated - "
                                       "every separately named patch, none merged or dropped.",
                        "items": {"type": "object", "properties": {
                            "name": {"type": "string"},
                            "type": {"type": "string", "enum": _ALL_BOUNDARY_ROLES}},
                            "required": ["name", "type"]},
                    },
                    "engine_params": {"type": "object",
                                      "description": "The chosen engine's declared params, if known."},
                },
                "required": ["selected_engine", "purpose", "input_kind"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_requirements",
            "description": (
                "Call this when all required information has been gathered and you are ready "
                "to submit the simulation requirements. This signals completion of the intake "
                "conversation and triggers mesh generation. "
                "All domain-specific parameters the user stated (flow conditions, load cases, material "
                "properties, etc.) must be captured inside request_txt - do not submit until the user has "
                "confirmed every parameter you intend to include."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "domain": {
                        "type": "string",
                        "description": "2-5 word plain-English label for the geometry and task, e.g. 'aircraft external aerodynamics', 'elbow internal flow'. DESCRIPTIVE only - it becomes the reviewer's task context and the run's corpus label; nothing routes on it.",
                    },
                    "request_txt": {
                        "type": "string",
                        "description": (
                            "Complete natural language summary of all user requirements. "
                            "Must include: geometry description, simulation type and purpose, "
                            "all domain-specific parameters confirmed by the user (e.g. flow "
                            "conditions, loads, material constraints), mesh density target, "
                            "domain sizing constraints, geometry problem areas, and patch/boundary "
                            "requirements. 4-10 sentences. "
                            "Every quantitative requirement you record MUST be unambiguous (admit a "
                            "single interpretation) and be worded IDENTICALLY here and in "
                            "review_brief_txt, so the builder and the reviewer cannot read it "
                            "differently. If the user did NOT specify a given parameter, do NOT "
                            "invent a value - state plainly that it is unspecified and left to the "
                            "builder's engineering discretion. (This applies per simulation type: "
                            "for external-flow it is most often the far-field domain extent - avoid "
                            "vague phrasings such as 'N body-lengths in all directions'; for "
                            "internal-flow, biomedical, or structural cases it applies to whatever "
                            "parameters the user left open.) "
                            "CRITICAL: treat 'standard', 'typical', 'normal', or 'at your discretion' "
                            "as UNSPECIFIED - do NOT substitute a textbook figure (e.g. '100 chord "
                            "lengths', '50 diameters', '20 body-lengths'). The builder uses its own "
                            "sound default; your job is only to record explicit user-given values, "
                            "not to invent acceptance thresholds the builder never agreed to. "
                            "If the user leaves a parameter unspecified but gave OTHER values that "
                            "bound or imply it, say so explicitly instead of inventing a number "
                            "(e.g. 'first-layer thickness unspecified - size it for a y+ estimate of about 50 at the "
                            "stated 70 m/s and sea-level air') - the builder then computes it."
                        ),
                    },
                    "review_brief_txt": {
                        "type": "string",
                        "description": (
                            "Qualitative acceptance criteria for the mesh reviewer. "
                            "Must include: expected domain/region sizing, required patch structure, "
                            "near-wall or near-surface cell quality targets, surface integrity "
                            "requirements, transition smoothness, and any "
                            "case-specific quality criteria from the conversation. 5-10 sentences. "
                            "Do NOT include a cell-count target or budget - mesh size is gated by "
                            "the executor for compute feasibility, not judged by the reviewer. "
                            "Word every quantitative criterion IDENTICALLY to request_txt (same "
                            "single interpretation). Wherever the user left a parameter to the "
                            "builder's engineering discretion, instruct the reviewer to ACCEPT any "
                            "sound choice (sanity only - e.g. for external flow a far-field that "
                            "comfortably encloses the body and is not clipped) rather than fail for "
                            "a specific figure the user never required."
                        ),
                    },
                    "patches": {
                        "type": "array",
                        "description": (
                            "Structured list of boundary patches the user wants the mesh to expose, captured "
                            "verbatim from the conversation. The downstream pipeline enforces this list "
                            "exactly - patch names AND types must match what is produced. Use the names the "
                            "user actually said (e.g. 'airfoil', 'fuselage', 'inlet1') - do NOT translate or "
                            "normalise them. Each patch entry needs a name and a ROLE from the "
                            "chosen engine's vocabulary (validated mechanically against that engine)."
                        ),
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {
                                    "type": "string",
                                    "description": "Patch name exactly as the user named it (or as inferred from their description if they didn't name it explicitly).",
                                },
                                "type": {
                                    "type": "string",
                                    "enum": _ALL_BOUNDARY_ROLES,
                                    "description": (
                                        "Boundary ROLE in the declared PURPOSE's vocabulary (roles belong "
                                        "to the workflow, not to any engine) - flow purposes "
                                        "(external/internal CFD): 'wall' for solid surfaces, "
                                        "'inlet'/'outlet' for explicit flow boundaries, 'farfield' for a "
                                        "single combined freestream patch, 'symmetry' for symmetry planes, "
                                        "'empty' for the front/back faces of a true 2D case. Structural: "
                                        "'fixed' for constrained faces, 'load' where forces act, "
                                        "'contact', 'free'. Only the declared purpose's roles are accepted."
                                    ),
                                },
                            },
                            "required": ["name", "type"],
                            "additionalProperties": True,
                        },
                    },
                    "port_details_note": {
                        "type": "string",
                        "description": (
                            "INTERNAL FLOW ONLY, and only when the user stated them: each "
                            "inlet/outlet patch entry may also carry the user's OWN dimensions "
                            "and hints as extra fields on the patch object - 'diameter_mm' (a "
                            "circular bore diameter - the pipe's bore, NEVER the radial gap; "
                            "for an ANNULAR opening add 'inner_diameter_mm', the centre body's "
                            "diameter, and state both as given - never compute the ring's area "
                            "yourself), OR 'area_mm2', "
                            "OR 'width_mm' plus 'height_mm' (rectangular); 'near_mm' as [x, y, z] in the "
                            "geometry's millimetre coordinates when the user located the port; "
                            "'interchangeable_with' as a list of other port names ONLY when the "
                            "user explicitly confirmed those same-size ports carry no distinct "
                            "streams. Capture verbatim from the conversation - NEVER invent a "
                            "dimension, location or interchangeability the user did not state. "
                            "Set this field to 'captured' when any port carries details, else "
                            "omit it."
                        ),
                    },
                    "requested_extents": {
                        "type": "object",
                        "description": (
                            "EXTERNAL FLOW ONLY, and only when the user stated far-field "
                            "margins in body/reference lengths (e.g. '5 lengths upstream, 8 "
                            "downstream'): capture them VERBATIM as numbers per direction. "
                            "Never invent margins the user did not state."
                        ),
                        "properties": {
                            "upstream": {"type": "number"},
                            "downstream": {"type": "number"},
                            "lateral": {"type": "number"},
                            "vertical": {"type": "number"},
                        },
                    },
                    "flow_axis": {
                        "type": "string",
                        "enum": ["+x", "-x", "+y", "-y", "+z", "-z"],
                        "description": (
                            "EXTERNAL FLOW: the direction the flow travels, as the user stated "
                            "it (e.g. 'flow is along +Y' -> '+y'). REQUIRED whenever "
                            "requested_extents is captured - upstream/downstream are "
                            "meaningless without it. Never guess it from the geometry."
                        ),
                    },
                    "reference_length_m": {
                        "type": "number",
                        "description": (
                            "The reference length IN METRES the user's extents multiply (their "
                            "stated chord/body length - convert their unit to metres). Required "
                            "whenever requested_extents is given. Never invent it."
                        ),
                    },
                    "repair_goal": {
                        "type": "string",
                        "enum": ["meshing", "standalone", "off"],
                        "description": (
                            "WHAT HAPPENS TO THE CAD: 'meshing' (default - check the CAD, repair "
                            "what it can, then mesh), 'standalone' (the user only wants the CAD "
                            "fixed - e.g. 'just fix my STEP', 'repair the file, no mesh' - the run "
                            "delivers the repaired STEP and meshes nothing), 'off' (the user wants "
                            "no repair at all - e.g. 'mesh only', 'don't touch my geometry'). Carry "
                            "the geometry check's choice (its declaration's 'Repair:' sentence) "
                            "unless the user said otherwise in the chat afterwards; omit it for "
                            "the default."
                        ),
                    },
                    "requirements_strict": {
                        "type": "boolean",
                        "description": (
                            "true ONLY if the user explicitly said requirements must be met "
                            "exactly (no near-miss deliveries). Default false: a measured "
                            "NEAR-miss on a stated requirement is delivered with the miss "
                            "stated plainly, rather than refused."
                        ),
                    },
                    "mesh_engine": {
                        "type": "string",
                        "enum": _ENGINE_CHOICES,
                        "description": (
                            "The engine that builds the mesh - a DIRECT USER INPUT, never "
                            "an inferred output. Either the user named their toolchain "
                            "(authoritative - do not second-guess it from the geometry), or "
                            "they named none and the application selected it through "
                            "propose_engine_selection, with no question to the user. Pass the "
                            "selected engine."
                        ),
                    },
                    "engine_source": {
                        "type": "string",
                        "enum": ["user_direct", "suggested_confirmed"],
                        "description": (
                            "Provenance of mesh_engine: 'user_direct' = the user named "
                            "their engine/toolchain themselves; 'suggested_confirmed' = "
                            "they named none and the application selected it "
                            "(propose_engine_selection); nobody was asked."
                        ),
                    },
                    "dimensionality": {
                        "type": "string",
                        "enum": _DIMENSIONALITY_VALUES,
                        "description": (
                            "Geometric dimensionality of the simulation: "
                            "'2D' - true 2D problem (e.g. NACA airfoil cross-section, fully developed flow); "
                            "the mesh will be a single layer of cells with front/back faces marked 'empty' "
                            "and simpleFoam will skip the spanwise dimension. "
                            "'3D' - fully three-dimensional case (default; a thin slab meshed in "
                            "full 3D with symmetry patches is declared '3D', not 2D)."
                        ),
                    },
                    "purpose": {
                        "type": "string",
                        "enum": _PURPOSE_CHOICES,
                        "description": (
                            "The user's declared USE CASE for the mesh - what they will DO with it, "
                            "derived from the analysis type they described: 'structural' (FEA - stress, "
                            "modal), 'external_cfd' (flow AROUND a body in a far-field), 'internal_cfd' "
                            "(flow THROUGH a cavity/duct), 'conjugate_heat_transfer' (coupled fluid + "
                            "solid heat transfer - a multi-region CHT case: fluid plus one or more solids "
                            "meshed together with fluid-solid interfaces). This drives the boundary-role "
                            "vocabulary and the (engine × purpose × geometry) compatibility gate. A USER "
                            "declaration - never inferred from the geometry or filename."
                        ),
                    },
                    "input_kind": {
                        "type": "string",
                        "enum": _INPUT_KIND_CHOICES,
                        "description": (
                            "What the submitted geometry REPRESENTS (ask the user; never infer from the "
                            "filename): 'solid-body' - a CAD solid of the physical part (mesh its interior "
                            "for structural); 'fluid-domain' - a CAD solid of the FLUID region itself, e.g. "
                            "the wetted volume or a body already subtracted from a box (mesh it directly for "
                            "CFD); 'body-surface' - the body's surface, to wrap with a fluid domain or fill "
                            "as a cavity (the usual external/internal CFD input); 'solid-assembly' - a "
                            "multi-solid CAD assembly, one closed solid per region (fluid + each solid), for "
                            "a multi-region case such as conjugate heat transfer; 'planar-domain' - a FLAT "
                            "face/sheet body for 2D plane-stress/strain FEA (boundary conditions on its "
                            "edges). Which engines can consume "
                            "which kind is DECLARED per engine (capabilities) and enforced at submit - the "
                            "engine must be able to produce the purpose's mesh from THIS geometry kind."
                        ),
                    },
                    "engine_params": {
                        "type": "object",
                        "description": (
                            "The chosen engine's OWN declared parameters - keys and "
                            "allowed values come from that engine's spec (the native "
                            "questions listed for it in the ENGINE FIRST block). Many "
                            "engines declare none: pass {}. Do NOT put topology here - "
                            "internal-vs-external follows from the purpose and is derived "
                            "automatically. Validated MECHANICALLY against the submitted "
                            "mesh_engine: unknown keys, missing required params, or "
                            "out-of-enum values are rejected and you must re-ask. Answers "
                            "given for a previously-considered engine do NOT carry over - "
                            "re-confirm after any engine switch."
                        ),
                    },
                    "mesh_fidelity": {
                        "type": "string",
                        "enum": _MESH_FIDELITY_INPUT_VALUES,
                        "description": (
                            "OPTIONAL. The user's mesh DETAIL preference, if they expressed one: "
                            "'draft' (fast, coarse - geometry checks, boundary setup, early "
                            "iteration), 'standard' (the balanced default), or 'max' (the highest "
                            "bounded detail the engine supports). "
                            "DO NOT ASK for this - never spend a turn obtaining a tier, and never "
                            "hold up a submission for it. OMIT the field entirely when the user has "
                            "expressed no speed/detail preference; the system then applies Standard "
                            "as its own default and says so in the confirmation summary. "
                            "Record a tier ONLY when the user selects one or clearly states an "
                            "equivalent preference: 'make it quick'/'rough pass' -> draft; 'use the "
                            "standard tier' -> standard; 'high fidelity'/'high detail'/'high "
                            "quality'/'maximum detail'/'prioritize detail'/'production-quality "
                            "detail' -> max. There are exactly three tiers: draft, standard, max. "
                            "It is a QUALITATIVE preference, never a cell count: never ask the user "
                            "for target cells, maximum cells, element counts or refinement levels."
                        ),
                    },
                    "user_note_quotes": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "OPTIONAL. For every message in which the user themselves stated a "
                            "specific requirement for this simulation or its mesh (a region to "
                            "refine, a layer count, an element type, a solver, a pasted spec, a "
                            "support or load, the outputs they want), a short quote copied EXACTLY "
                            "from that message. The application keeps each whole message word for "
                            "word as the user's notes and refuses quotes they did not write - never "
                            "paraphrase. Their answer to the application's notes question is kept "
                            "without a quote. Omit when they stated nothing specific."),
                    },
                    "preview_token": {
                        "type": "string",
                        "description": (
                            "The token returned by a SUCCESSFUL single-engine preview_admission of "
                            "the EXACT payload you are submitting (same engine, purpose, input_kind, "
                            "dimensionality, patches, engine_params). Submission is IMPOSSIBLE "
                            "without it; a token for a different payload, from recommendation "
                            "exploration, or from before the user's latest message is rejected."
                        ),
                    },
                },
                "required": ["domain", "request_txt", "review_brief_txt", "patches", "dimensionality", "purpose", "input_kind", "mesh_engine", "engine_source", "engine_params", "preview_token"],
            },
        },
    },
    LOOK_UP_MESH_TOOL,
]


def submit_fields() -> tuple[str, ...]:
    """submit_requirements' own argument names, less the single-use preview token - read off the
    tool definition, so the rerun context can never fall behind an argument the tool gains."""
    for tool in INTAKE_TOOLS:
        fn = tool.get("function") or {}
        if fn.get("name") == "submit_requirements":
            return tuple(k for k in fn["parameters"]["properties"] if k != "preview_token")
    return ()


__all__ = ["INTAKE_TOOLS", "LOOK_UP_MESH_TOOL", "SEND_BACK_CHANGE_TOOL", "submit_fields"]
