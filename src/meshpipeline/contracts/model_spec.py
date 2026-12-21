# Responsibility: THE MODEL SPEC (NOTE-spec1..4): one structured, editable description of the model the user wants -
# per body shell / solid / hex / left out with its thickness, material, element order and size, per face sizes, the
# connections, constraints, loads and analyses - built by the intake from the user's words and clicks, shown on the
# "Your model" panel, and obeyed by every route. Its shape, its checks, the user's edits on top, the plain rows the
# panel draws and the lines saying what each solver deck will carry.
# Boundaries: pure over plain data (no model, no store, no engine). A value nobody said is None: the route decides it
# as it always did (NOTE-9). Nothing here drops an ask silently: what cannot be kept lands in `said` with why.
# Collaborates with: agents/intake/model_spec_reader.py (fills it from words), application/model_spec.py (stores it,
# applies the edits, serves the panel, hands it to the run), engines/fea_driver.py, engines/shell_run.py and
# engines/body_treatment.py (obey it), the Nastran deck writer (connections, constraints, loads, analysis).
"""THE MODEL SPEC.

    {"version": 1,
     "analysis": ["modal", "static"],
     "bodies": {"Part_1": {"name": "Bottom plate", "treatment": "shell" | "solid" | "solid_hex" | "leave_out" | None,
                           "thickness_mm": None | n, "material": "aluminium" | ... | None,
                           "element_order": 1 | 2 | None, "size_mm": None | n}},
     "faces": {"Part_1_Face_3": {"size_mm": n, "role": "..."}},
     "shell_elements": "quads" | "triangles" | None,
     "connections": [{"kind": "bolt" | "bonded" | "contact", "between": ["Part_1", "Part_2"], "at": "holes" | [...],
                      "element": "CBUSH" | "RBE2" | ..., "stiffness": None | {...}}],
     "constraints": [{"kind": "spc", "at": "bolts_of:<feature>" | "<face id>" | "central_node_of:<feature>",
                      "dofs": "123456", "via": "rbe2" | None}],
     "loads": [{"kind": "grav", "g": 1.0, "axes": ["x", "y", "z"], "separate_subcases": True}],
     "options": {"modes": 20, "freq_max_hz": 2000.0},      # the ACTIONS registry's generic kinds (NOTE-spec5)
     "places": {"Feature_7": {"name": "12 holes, 6.6 mm across", "part": "Part_1", "ring": True, ...}},
     "said": [{"text": "...", "applied_as": "...", "status": "applied" | "next_best" | "not_possible", "why": "..."}],
     "question": ""}

`said` records every ask in the user's words and what became of it (NOTE-spec2): nothing is dropped unsaid.
`question` is the one short question the intake still has, in plain words ("" when none).
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from meshpipeline.contracts.spec_card import (  # noqa: F401 - re-exported: its callers read them here
    ACROSS_FEATURE_WHY,
    ANALYSIS_WORDS,
    BODY_KEYS,
    DECK_WRITTEN,
    HEX_ORDER_NEXT_BEST,
    LEAVE_OUT_ON_SOLID,
    NO_SETTING_WHY,
    NOT_BUILT_WHY,
    NOT_IN_FILE,
    NOT_IN_FILE_LINE,
    SHELL_ORDER_NEXT_BEST,
    SOL,
    SOLID_ORDER_NEXT_BEST,
    TREATMENT_WORDS,
    _brief_requirements,
    analysis_line,
    asked_of_file,
    body_line,
    builds_model,
    connection_line,
    constraint_line,
    deck_lines,
    face_sizes,
    in_file,
    kept_solid,
    left_out,
    load_line,
    mesh_as,
    name_of,
    not_in_file,
    per_body,
    pieces_of,
    requirements,
    said_anything,
    treatments,
    view,
)
from meshpipeline.contracts.spec_edits import (  # noqa: F401 - re-exported: its callers read them here
    FOLDED,
    LATER_WHOLE_WHY,
    RULE_LATEST_SIZE,
    edits_overtaken,
    fold,
    get_at,
    latest_whole_size,
    set_at,
    with_edits,
)
from meshpipeline.contracts.spec_fields import (  # noqa: F401 - re-exported: its callers read them here
    ACTIONS,
    ANALYSES,
    AXES,
    BRIEF_KINDS,
    BRIEF_STATUSES,
    CARRIED_BY_NOTES,
    CONNECTION_KINDS,
    CONSTRAINT_KINDS,
    EDITABLE_BODY,
    ELEMENTS,
    LOAD_KINDS,
    MATERIAL_WORDS,
    MAX_BRIEF,
    MAX_MM,
    MAX_SAID,
    MAX_TEXT,
    MIN_MM,
    OPTION_ACTIONS,
    PART_SET_WHY,
    PLACE_KEYS,
    SHELL_ELEMENTS,
    STATUSES,
    TREATMENTS,
    VERSION,
    WEIGHTS,
    brief_rows,
    clean,
    edit_ok,
    empty,
    material_of,
    read_options,
)

#: the rules this module is the code of (docs/RULES.md, NOTE family)
RULE_SPEC = "NOTE-spec1"        # one spec from words and clicks, shown and editable, obeyed by every route
# NOTE-spec2: every ask recorded with what became of it; nothing said, nothing changes
# NOTE-spec3: the user's edits on the panel win over the reading, until newer words say otherwise
RULE_ROWS = "NOTE-spec5"        # requirement rows (said, set, proposed; next best or not possible, with why); ACTIONS
# NOTE-spec6: anything the user gives, read by the model into open rows quoting their words

#: the file every run's workspace gets (the deck writer reads it beside the mesh)
FILE = "model_spec.json"


# #
# the workspace's copy
# #

def write(workspace: Any, spec: Mapping | None) -> bool:
    """The spec in the run's workspace (FILE) when it asks anything; nothing written when it says nothing (NOTE-9)."""
    if not said_anything(spec):
        return False
    Path(workspace, FILE).write_text(json.dumps(spec, indent=1, sort_keys=True))
    return True


def read(workspace: Any) -> dict | None:
    """The spec a run's workspace holds, checked; None when there is none."""
    try:
        got = json.loads(Path(workspace, FILE).read_text())
    except (OSError, ValueError):
        return None
    return clean(got) if isinstance(got, Mapping) else None


__all__ = ["ACTIONS", "builds_model", "DECK_WRITTEN", "NOT_IN_FILE", "OPTION_ACTIONS", "in_file", "not_in_file", "asked_of_file", "pieces_of", "read_options", "requirements", "ANALYSES", "FILE", "RULE_SPEC", "TREATMENTS", "analysis_line", "body_line",
           "clean", "connection_line", "constraint_line", "deck_lines", "edits_overtaken", "empty", "face_sizes",
           "get_at", "kept_solid", "left_out", "load_line", "mesh_as", "per_body", "read", "said_anything", "set_at",
           "treatments", "view", "with_edits", "write"]
