# Responsibility: Prove that the user always gets Opus's own answer: a number it worked out stands, however it wrote the arithmetic down;
#   only arithmetic that comes to something else, and a number found nowhere, is sent back, once, with what was measured.
# Boundaries: hand-made sessions and replies; the fan, its plan and its numbers are made up, and their arithmetic is right. The
#   workspace's own checks of a reply (ws_registry hook reply_check) are kept out, whichever test loaded them before: one of them
#   sends a plan back whose numbers no command sets, and the hand-made session sets none.
# Collaborates with: meshpipeline.engineer.session (_back_to_opus), .numbers (worked, unknown).
from __future__ import annotations

import pytest
from tests.unit.engineer.test_older_routes_engineer_words import _talk

from meshpipeline.engineer import numbers as NUM
from meshpipeline.engineer import session as S
from meshpipeline.engineer import ws_registry as WS

#: what the record holds of the fan: the user's words, the part's size, the jump the layers aim for
FAN = [0.9, 14.0, 0.04, 1.2, 60.0, 249.7, 310.0, 2.0]
ANSWER = (
    "This is a flow mesh of the air round the fan, which is 60 mm thick and about 250 × 310 mm across: 0.9 mm cells on its "
    "wall and 14 layers from 0.04 mm growing 1.2, about 2.37 mm thick together. The last layer is about 0.43 mm thick under a "
    "0.9 mm cell, a jump of about 2.1x, a little over the 2x I aim for. Press Proceed on the card to start it.")
PLAN = "Air round the fan, flow +x: 0.9 mm wall cells, 14 layers from 0.04 mm growing 1.2 (about 2.37 mm thick)"
WORKED = [{"number": "2.37 mm", "how": "0.04*(1.2^14-1)/(1.2-1) = 0.04*11.84/0.2"},
          {"number": "0.43 mm", "how": "0.04*1.2^13 = 0.04*10.7"}, {"number": "2.1x", "how": "0.9/0.428"},
          {"number": "250 × 310 mm", "how": "part box 249.7 x 310.0 mm, rounded"}]


@pytest.fixture(autouse=True)
def no_checks_of_the_workspace(monkeypatch):
    monkeypatch.setitem(WS._hooks, "reply_check", [])


def _fan(tmp_path):
    s = _talk(tmp_path, purpose="cfd")
    s._allowed_numbers = lambda *a, **k: list(FAN)
    return s


def test_the_fans_answer_goes_at_once_with_its_plan(tmp_path):
    s, out = _fan(tmp_path), S.TurnOutcome()
    got = s._t_reply({"message": ANSWER, "plan": PLAN, "worked_out": WORKED}, out)
    assert got[2] is True and out.messages == [ANSWER] and s.s["card_plan"] == PLAN
    assert not s.t.get("tries") and not s.t.get("unchecked_numbers")


def test_without_its_arithmetic_it_is_asked_once_and_told_that_a_right_number_may_stay(tmp_path):
    s, out = _fan(tmp_path), S.TurnOutcome()
    told = s._t_reply({"message": ANSWER, "plan": PLAN}, out)["refused"]
    assert "2.37 is not in the record" in told and "send the message again and it goes as it is" in told
    assert out.messages == []
    s._t_reply({"message": ANSWER, "plan": PLAN}, out)
    assert out.messages == [ANSWER] and s.s["card_plan"] == PLAN


def test_a_number_its_own_arithmetic_contradicts_is_told_with_what_it_comes_to(tmp_path):
    s, out = _fan(tmp_path), S.TurnOutcome()
    rows = [{"number": "7.4", "how": WORKED[0]["how"] + " = 7.4"}]
    told = s._t_reply({"message": "The layers are 7.4 mm in all.", "worked_out": rows}, out)["refused"]
    assert "7.4 is not what its arithmetic gives" in told and "comes to 2.36784" in told and "nearest" not in told
    s._t_reply({"message": "The layers are 2.37 mm in all.", "worked_out": WORKED[:1]}, out)
    assert out.messages == ["The layers are 2.37 mm in all."] and not s.t.get("unchecked_numbers")


def test_each_number_is_told_once_whatever_else_is_still_to_put_right(tmp_path):
    s, out = _fan(tmp_path), S.TurnOutcome()
    assert "7.4 is not in the record" in s._t_reply({"message": "It is 7.4 mm in b6."}, out)["refused"]
    s._t_reply({"message": "It is 7.4 mm in b6."}, out)
    assert out.messages == ["It is 7.4 mm in b6."] and len(s.t["tries"]["reply"]) == 2
    s, out = _fan(tmp_path), S.TurnOutcome()
    s._t_reply({"message": "It is 7.4 mm."}, out)
    told = s._t_reply({"message": "It is 7.4 mm, and 9.6 mm there."}, out)
    assert not isinstance(told, dict) and out.messages            # (nothing put right: no round without an end)


def test_what_the_code_cannot_follow_is_not_wrong_and_what_it_can_is_read():
    def of(number, how):
        return NUM.worked([{"number": number, "how": how}], FAN)
    for number, how in (("0.06 m", "60 mm = 0.06 m"), ("2.36 in", "60/25.4"), ("16%", "0.04 mm / 0.25 mm"), ("40 µm", "0.04 mm * 1000"),
                        ("64,506", "249.7*310/1.2"), ("370 mm", "the 310 mm side and the 60 mm of the hub together"),
                        ("1.2", "max(0.9,1.2)"), ("60.9", "60 mm + 0.9 mm")):
        stand, wrong = of(number, how)
        assert not wrong and not NUM.unknown(number, stand), (number, how)
    assert of("2.9x", "0.9/0.428")[1] and of("63", "60+0.9")[1]
    assert of("712,000", "an estimate") == ([], {})
    # a line may use what another gives, whichever is written first
    stand, wrong = NUM.worked([{"number": "0.514", "how": "0.428*1.2"}, {"number": "0.428", "how": "0.04*1.2^13"}], [0.04, 1.2])
    assert not wrong and not NUM.unknown("0.514 and 0.428 mm", stand)


def test_a_size_said_in_another_unit_or_a_share_in_per_cent_is_the_records_own():
    assert NUM.unknown("0.06 m thick, 6 cm, 40 µm at the wall, 16% of it", [60.0, 0.04, 0.16]) == []
    assert NUM.unknown("0.07 m, 43 µm, 19%", [60.0, 0.04, 0.16]) == ["0.07", "43", "19"]


def test_no_line_of_the_code_stands_in_for_an_answer_opus_wrote():
    import inspect
    src = inspect.getsource(S)
    assert "could not be checked against" not in src and not hasattr(S.EngineerSession, "_record_reply")
