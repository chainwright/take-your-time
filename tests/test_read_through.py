"""What reading six whole conversations as the caller turned up.

Each test is a moment from those conversations where the line said something a person
who stammers would wince at, or missed what they said.
"""
import pytest

from tyt import care
from tyt.floor import HOLD_ACK, NUDGE_1
from tyt.receptionist import _as_request
from tyt.session import ASK_AFTER, ASK_PREDICT, OFFER_BUSIER, OFFER_KEYS, OFFER_SAME, Session

from test_loop import TODAY, key, p, said, to_debrief


def at(stage, scen="1"):
    """A call that has reached `stage` of the receptionist's questions. Returns (session, clock)."""
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0.0)
    s.handle(key(scen), 16.0)
    s.handle(key("6"), 20.0)
    t = 30.0
    for name, line in [("name", "I'd like to order my repeat prescription, please."), ("dob", "Daniel Harper."),
                       ("confirm_dob", "The third of March nineteen eighty five."), ("done", "Yes.")]:
        if s.call.stage == stage:
            break
        s.handle(p(line), t)
        t += 10.0
    assert s.call.stage == stage
    return s, t


# ------------------------------------------------- a stammered "I can't" is still "I can't"
@pytest.mark.parametrize("words, kind", [
    ("I I can't do this. Sorry.", "stop"), ("I, I can't do this, sorry.", "stop"), ("I c can't do this", "stop"),
    ("I I I can't do this", "stop"), ("S s stop.", "stop"), ("I can't do this. Sorry. Sorry.", "stop"),
    ("St stop please. Sorry.", "stop"), ("I want want to stop", "stop"), ("It's too too much. Sorry.", "stop"),
    ("I I need help.", "help?"), ("I, I need help.", "help?"), ("H help me. Sorry.", "help?"),
    ("I I don't know what to say.", "help"), ("I don't know what to to say, sorry", "help"),
    ("C can I have a minute?", "pause"), ("Hold hold on.", "pause"), ("W wait. Sorry.", "pause"),
])
def test_repeated_sounds_and_a_trailing_sorry_do_not_hide_what_was_asked(words, kind):
    assert care.signal(words) == kind


@pytest.mark.parametrize("words", ["I can't do Thursday. Sorry.", "My name is Sam Sam Lee.", "Sorry.", "Sorry, sorry.",
                                   "Help with with my prescription, please.", "I I need a repeat prescription.",
                                   "the the third of March", "No no, that's all.", "S Sam Lee"])
def test_ordinary_stammered_answers_are_still_answers(words):
    assert care.signal(words) is None


def test_a_stammered_i_cant_stops_the_role_in_the_middle_of_the_call():
    s, t = at("name", "3")
    out = said(s.handle(p("I I can't do this. Sorry."), t))
    assert out == [care.STEP_OUT] and s.stage == "stepped_out"
    assert s.call.stage == "name" and s.call.name is None        # it was not taken as the name


def test_a_stammered_request_for_help_stops_the_role():
    s, t = at("name", "2")
    out = said(s.handle(p("I I need help."), t))
    assert len(out) == 1 and "I've stopped the practice call for a moment." in out[0]
    assert said(s.handle(p("Finish."), t + 20))[-1].startswith("Okay, stopping here.")
