"""Wave 9 group T: the layer count a request states is never read by regex from Opus's case (contracts R1, as the
hex core's twin), and the kept-route lines carry no typed-word instruction and do not name Opus where Opus did not
read (application R7 / R8, contracts R5)."""
import json

from meshpipeline.engines import layer_census as LC


def _ws(tmp_path, request: str, *, engineer: bool = False):
    (tmp_path / "request.txt").write_text(request, encoding="utf-8")
    if engineer:
        (tmp_path / "mesh_quality.json").write_text(json.dumps({"engineer": {"made_by": "engineer"}}),
                                                    encoding="utf-8")
    return tmp_path


def test_a_kept_case_still_reads_the_layers_its_request_states(tmp_path):
    ws = _ws(tmp_path, "Resolve the near-wall flow with 5 prism layers.")
    assert LC.requested_layers_for(ws)[:2] == (5, 5)


def test_opus_case_reads_no_stated_layers_from_the_request_words(tmp_path):
    ws = _ws(tmp_path, "Resolve the near-wall flow with 5 prism layers.", engineer=True)
    assert LC.requested_layers_for(ws)[1] == 0


def test_opus_case_before_its_mark_reads_none_either(tmp_path):
    from meshpipeline.agents.intake.approval import ENGINEER_REQUEST
    ws = _ws(tmp_path, ENGINEER_REQUEST + "\n5 prism layers")
    assert LC.requested_layers_for(ws)[1] == 0


def test_the_kept_lines_ask_for_no_typed_words_and_name_no_opus():
    from meshpipeline.application import mesh_lookup as ML
    from meshpipeline.application import model_spec as SPEC
    from meshpipeline.cad import part_words as PW
    held = ML.held_said({"size_mm": 2.0, "walls": 1, "through": 0.75, "thickness_mm": 1.5})
    assert "they can say" not in held["what_this_is"] and "elements through the thin walls" not in held["what_this_is"]
    assert "Say them again" not in SPEC.UNREAD_WORDS and SPEC.UNREAD_WORDS.endswith("made before them.")
    assert "Opus" not in PW.UNREAD_WORDS and "did not answer" in PW.UNREAD_WORDS


def test_a_case_whose_owner_cannot_be_read_is_opus_and_its_request_words_are_not_read(tmp_path, monkeypatch):
    # (wave 12 decision 6: unknown is Opus's, as everywhere else - the delivery mark cannot be read here)
    from meshpipeline.engines import cfd_engineer as CE
    ws = _ws(tmp_path, "Resolve the near-wall flow with 5 prism layers.")

    def unreadable(_ws):
        raise OSError("the case folder cannot be read")
    monkeypatch.setattr(CE, "is_engineer_cfd", unreadable)
    assert LC._opus_case(ws) is True
    assert LC.requested_layers_for(ws)[1] == 0
