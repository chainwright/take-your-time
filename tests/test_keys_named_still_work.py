"""The line says "Press one for a pharmacy, two for a doctor's appointment, three for a bank, or four to practise your own call."
Found on 1 January by a caller who does exactly what she is told (attack_2027-01-01/obey.py): after four, or after words taken for
"my own call", the other keys went into silence, six times in a row. Until she has begun to say her call, they still choose."""
import pytest

from datetime import date
from tyt.floor import HOLD_ACK, NUDGE_2
from tyt.session import OWN_ASK, Session


def key(d): return {"type": "dtmf", "digit": d}


def said(out): return " ".join(m["token"].strip() for m in out if m["type"] == "text")


def own():
    s = Session(today=date(2027, 1, 1)); s.handle({"type": "setup", "callSid": "CA1", "from": "+12025550143"}, 0); s.handle(key("4"), 20)
    assert s.stage == "describe"
    return s


@pytest.mark.parametrize("digit, scenario", [("1", "pharmacy"), ("2", "doctor"), ("3", "bank")])
def test_she_meant_another_key(digit, scenario):
    s = own(); out = said(s.handle(key(digit), 30))
    assert s.stage == "worry" and s.scenario_key == scenario and "most worried" in out


def test_four_again_says_the_question_again():
    s = own(); assert said(s.handle(key("4"), 30)) == OWN_ASK and s.stage == "describe"


def test_then_her_own_words_are_her_call():
    s = own(); s.handle(key("4"), 30); s.handle({"type": "prompt", "voicePrompt": "I need to ring the dentist to book a check-up.", "last": True}, 40)
    for t in range(41, 60): s.tick(t)
    assert s.stage == "worry" and s.scenario_key == "own"


def test_a_key_in_the_middle_of_her_words_chooses_nothing():
    s = own(); s.handle({"type": "prompt", "voicePrompt": "I need to ring the d", "last": False}, 30); s.handle(key("1"), 30.5)
    assert s.stage == "describe"


def test_two_is_more_time_once_she_was_told_so():
    s = own(); heard = ""; t = 20.0
    while NUDGE_2.split(",")[0] not in heard and t < 120: t += .5; heard += said(s.tick(t))
    assert t < 120
    assert HOLD_ACK in said(s.handle(key("2"), t + 1)) and s.stage == "describe"
