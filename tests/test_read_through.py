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


# ------------------------------------------------- "Hi." and "Sorry." are not the answer
@pytest.mark.parametrize("hello", ["Hi.", "Hello.", "Hi there.", "Good morning.", "Oh, hello. Hi.", "Hi, sorry."])
def test_a_greeting_alone_is_not_the_reason_for_calling(hello):
    s, t = at("reason")
    assert s.handle(p(hello), t) == [] and s.call.stage == "reason"
    out = said(s.handle(p("I'd like to order my repeat prescription."), t + 8))
    assert out == ["Sure. Can I take your name, please?"]


def test_a_greeting_that_stands_as_a_partial_is_waited_on_like_a_block():
    s, t = at("reason")
    s.handle(p("Hi.", last=False), t)
    for i in range(1, 14 * 4):                      # 14 s: nothing from the line
        assert s.tick(t + i * 0.25) == []
    assert s.call.stage == "reason"
    assert said(s.tick(t + 15.25)) == [NUDGE_1]


@pytest.mark.parametrize("stage", ["reason", "name", "dob", "confirm_dob", "done"])
@pytest.mark.parametrize("sorry", ["Sorry.", "Sorry", "I'm sorry.", "Sorry, sorry.", "Sorry about that.", "Excuse me."])
def test_an_apology_alone_is_not_an_answer_at_any_question(stage, sorry):
    s, t = at(stage)
    assert s.handle(p(sorry), t) == [] and s.call.stage == stage


def test_the_name_that_follows_an_apology_is_only_the_name():
    s, t = at("name")
    s.handle(p("Sorry."), t)
    s.handle(p("D Daniel Harper."), t + 6)
    assert s.call.name == "Daniel Harper" and s.call.stage == "dob"


def test_sorry_over_a_question_that_was_cut_off_still_gets_the_question_again():
    s, t = at("name")                               # the line is asking for the date of birth
    s.handle(p("Daniel Harper."), t)
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Thanks. And"}, t + 0.8)
    s.handle(p("Sorry", last=False), t + 0.9)
    assert s.handle(p("Sorry"), t + 3.0) == []
    out = []
    for i in range(1, 40):
        out += said(s.tick(t + 3.0 + i * 0.25))
    assert len(out) == 1 and out[0].startswith("I'm still here. I was asking for your date of birth.")
    assert s.call.stage == "dob"
