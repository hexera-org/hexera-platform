# Responsibility: Verify on the FEA stage in a real browser that what reading the file says (RHINO-2: a Rhino model's
# objects carried as their triangles or left out) is part of the check's detail - behind the Check line's expander, one
# line on the panel (chat flow, 20 Dec) - and follows in place when it lands.
# Boundaries: the view is the server's shape (application/fea_check.fea_view's file_notes); only the network is stood in.
from __future__ import annotations

import json

import pytest
from conftest import assert_clean
from test_fea_stage_mesh_as import _open

pytestmark = pytest.mark.ui

NOTE = "1 of 2 objects in this Rhino file is a mesh; it is meshed from its triangles."


def _check(notes: list[str]) -> dict:
    fea = {"question": "Is this your part and are the units right?", "bodies": 2, "clean": True,
           "clean_summary": "", "single_part_only": "", "way_out": "", "blocked_kind": "", "can_proceed": True,
           "waiting": "", "measure": None, "clean_short": "No problem found", "clean_details": [], "warnings": []}
    if notes:
        fea["file_notes"] = notes
    return {"status": "ready", "named": True, "skin": True, "pictures": [],
            "proposal": {"part": "mixed", "input_kind": "body-surface", "size_mm": [80.0, 30.0, 20.0],
                         "unit": "mm", "unit_basis": "file", "notes": [], "openings": [], "faces": [], "holes": []},
            "fea": fea}


def _notes(live, sid: str) -> dict:
    return live.evaluate(f"""(() => {{
      const c = document.querySelector('#gstage-{sid} .fea-clean'), more = c && c.querySelector('.fea-clean-more');
      return {{expander: !!(c && c.querySelector('.fea-clean-btn')), hidden: !more || more.hidden,
               line: c ? c.querySelector('.fea-clean-short').textContent : '', text: more ? more.textContent : ''}}; }})()""")


def test_the_files_reading_is_said_behind_the_check_line(live):
    sid = "feafilenotes"
    _open(live, sid, _check([]))
    s = _notes(live, sid)
    assert s["line"] == "No problem found" and not s["expander"]              # a clean part, nothing more to say: no expander
    live.evaluate(f"window.__stages['{sid}'].update({json.dumps(_check([NOTE]))})")
    live.wait_for(f"!!document.querySelector('#gstage-{sid} .fea-clean .fea-clean-btn')", timeout=20,
                  what="the check line to get its expander")
    s = _notes(live, sid)
    assert s["line"] == "No problem found" and s["hidden"] and NOTE in s["text"]   # still one line; the note behind it
    live.evaluate(f"document.querySelector('#gstage-{sid} .fea-clean-btn').click()")
    assert not _notes(live, sid)["hidden"]
    assert_clean(live, "an FEA stage with a note from reading the file")
