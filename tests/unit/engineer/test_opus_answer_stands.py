# Responsibility: Prove that the user always gets Opus's own answer: a number it worked out stands, however it wrote the arithmetic down;
#   only arithmetic that comes to something else, and a number found nowhere, is sent back, once, with what was measured.
# Boundaries: hand-made sessions and recorded replies; the fan's words, plan and arithmetic are the live ones (22 Dec, session bca6e232).
# Collaborates with: meshpipeline.engineer.session (_back_to_opus), .numbers (worked, unknown).
from __future__ import annotations

from tests.unit.engineer.test_older_routes_engineer_words import _talk

from meshpipeline.engineer import numbers as NUM
from meshpipeline.engineer import session as S

#: what the record holds of the fan: the user's words, the part's size, the jump the layers aim for
FAN = [3.0, 18.0, 0.029, 1.25, 80.0, 369.8, 400.0, 2.0]
ANSWER = (
    "Got it: a CFD mesh of the air round the fan. The fan is 80 mm thick and about 370 × 400 mm across. The plan: 3 mm cells on "
    "the fan's wall, and 18 layers starting at 0.029 mm and growing 1.25, about 6.32 mm thick in total. One thing to know: your "
    "last layer comes out about 1.29 mm thick under a 3 mm cell. That's a jump of about 2.3x at the top of the layers, which is a "
    "bit over the 2x I aim for. Press Proceed on the card when you're ready.")
PLAN = "Air round the fan, flow +x: 3 mm wall cells, 18 layers from 0.029 mm growing 1.25 (about 6.32 mm thick)"
WORKED = [{"number": "6.32 mm", "how": "0.029*(1.25^18-1)/(1.25-1) = 0.029*54.51/0.25"},
          {"number": "1.29 mm", "how": "0.029*1.25^17 = 0.029*44.41"}, {"number": "2.3x", "how": "3/1.288"},
          {"number": "370 × 400 mm", "how": "part box 369.8 x 400.0 mm, rounded"}]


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
    assert "6.32 is not in the record" in told and "send the message again and it goes as it is" in told
    assert out.messages == []
    s._t_reply({"message": ANSWER, "plan": PLAN}, out)
    assert out.messages == [ANSWER] and s.s["card_plan"] == PLAN


def test_a_number_its_own_arithmetic_contradicts_is_told_with_what_it_comes_to(tmp_path):
    s, out = _fan(tmp_path), S.TurnOutcome()
    rows = [{"number": "7.4", "how": WORKED[0]["how"] + " = 7.4"}]
    told = s._t_reply({"message": "The layers are 7.4 mm in all.", "worked_out": rows}, out)["refused"]
    assert "7.4 is not what its arithmetic gives" in told and "comes to 6.32329" in told and "nearest" not in told
    s._t_reply({"message": "The layers are 6.32 mm in all.", "worked_out": WORKED[:1]}, out)
    assert out.messages == ["The layers are 6.32 mm in all."] and not s.t.get("unchecked_numbers")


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
    for number, how in (("0.08 m", "80 mm = 0.08 m"), ("3.15 in", "80/25.4"), ("12%", "0.029 mm / 0.25 mm"), ("29 µm", "0.029 mm * 1000"),
                        ("123,267", "369.8*400/1.2"), ("480 mm", "the 400 mm side and the 80 mm of the hub together"),
                        ("3", "max(1.25,3)"), ("83", "80 mm + 3 mm")):
        stand, wrong = of(number, how)
        assert not wrong and not NUM.unknown(number, stand), (number, how)
    assert of("2.9x", "3/1.288")[1] and of("84", "80+3")[1]
    assert of("712,000", "an estimate") == ([], {})
    # a line may use what another gives, whichever is written first
    stand, wrong = NUM.worked([{"number": "1.61", "how": "1.288*1.25"}, {"number": "1.288", "how": "0.029*1.25^17"}], [0.029, 1.25])
    assert not wrong and not NUM.unknown("1.61 and 1.288 mm", stand)


def test_a_size_said_in_another_unit_or_a_share_in_per_cent_is_the_records_own():
    assert NUM.unknown("0.08 m thick, 8 cm, 29 µm at the wall, 12% of it", [80.0, 0.029, 0.12]) == []
    assert NUM.unknown("0.09 m, 31 µm, 14%", [80.0, 0.029, 0.12]) == ["0.09", "31", "14"]


def test_no_line_of_the_code_stands_in_for_an_answer_opus_wrote():
    import inspect
    src = inspect.getsource(S)
    assert "could not be checked against" not in src and not hasattr(S.EngineerSession, "_record_reply")
