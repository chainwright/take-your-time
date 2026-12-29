"""Asked whether it is a robot, the line says so. 29.12: "Hello? Is this a robot?" got "Whether it's a robot or a
person, I'm here to help" from the model that words the receptionist's lines. Now code answers, at every step."""
import pytest

from tyt import care, meant
from tyt.receptionist import check_wording
from tyt.session import AI_LINE, JUST_WAIT_ANY, MENU_PROMPT, NOT_RECORDED, Session

from replay import run
from test_care import texts
from test_loop import TODAY, key, p, said

ASKS = ["Is this a robot?", "Hello? Is this a robot?", "Are you a robot?", "Are you a real person?", "Is this a real person?", "Are you human?", "Are you an AI?",
        "Is this A.I.?", "Am I talking to a machine?", "Am I speaking to a real person or a computer?", "Sorry, are you a, are you a robot?", "Wait, is this a recording?",
        "Are you a robot or a person?", "You're a robot, aren't you?", "Can I talk to a real person?", "Is there a real person there?", "Is this automated?", "are you ai"]
NOT_THAT = ["Am I speaking to the right person?", "Is this the doctor's?", "I need a real appointment.", "My mum is a real person who needs help.", "Is there a machine for blood pressure there?",
            "I'm not a robot.", "Can I speak to a person about my bill?", "Is this a real call?", "The third of March nineteen eighty five.", "I want to talk to the doctor.",
            "Is the card machine working?", "Are you open on Saturday?", "I need a recording of my heart."]


def at(*turns, caller="+15551234567"):
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1", "from": caller}, 0)
    now = 1.0
    for t in turns:
        s.handle(key(t) if len(t) == 1 else p(t), now)
        now += 30
    return s, now


@pytest.mark.parametrize("t", ASKS)
def test_the_question_is_heard(t):
    assert meant.about_the_line(t) == ("ai", "")


@pytest.mark.parametrize("t", NOT_THAT)
def test_other_sentences_are_not_that_question(t):
    assert meant.about_the_line(t)[0] is None


@pytest.mark.parametrize("t", ["Is this being recorded?", "Are you recording this?", "Is this call recorded?", "Is anyone listening?", "Do you record this?", "Is this being recorded at all?"])
def test_being_recorded_is_its_own_question(t):
    assert meant.about_the_line(t) == ("recorded", "")


STEPS = {"menu": (), "worry": ("2",), "predict": ("2", "1"), "disclose_offer": ("2", "1", "7"), "reason": ("2", "1", "7", "2"), "name": ("2", "1", "7", "2", "I need an appointment."),
         "dob": ("2", "1", "7", "2", "I need an appointment.", "Sam Lee."), "own": ("4",), "zero": ("0",)}


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("ask", ["Is this a robot?", "Are you a real person?"])
def test_every_step_says_it_and_asks_its_question_again(step, ask):
    s, now = at(*STEPS[step])
    stage, call = s.stage, s.call and s.call.stage
    table = s._line[0] if step != "menu" else MENU_PROMPT
    out = s.handle(p(ask), now)
    first, again = said(out)
    assert first == AI_LINE and again == table
    assert (s.stage, s.call and s.call.stage) == (stage, call)
    assert not any("_voice" in m for m in out)          # no model words either sentence
    if call == "name":
        assert s.call.name is None


def test_what_else_was_said_is_still_answered():
    s, now = at("2", "1", "7", "2", "I need an appointment.", "Sam Lee.")
    first, back = said(s.handle(p("Are you a robot? The third of March nineteen eighty five."), now))
    assert first == AI_LINE and "1985" in back


@pytest.mark.parametrize("first,then", [("Is this a", "robot?"), ("Am I talking to", "a machine?"), ("Are you", "a real person?"), ("Are you a, are you a", "robot?")])
def test_a_block_inside_the_question(first, then):
    s, now = at("2", "1", "7", "2", "I need an appointment.")
    evs = [{"t": now, "in": "prompt", "text": first, "last": False}, {"t": now + 5, "in": "prompt", "text": first + ".", "last": True},
           {"t": now + 11, "in": "prompt", "text": then, "last": False}, {"t": now + 12, "in": "prompt", "text": then, "last": True}]
    s, out = run(evs, until=now + 16, session=s)
    assert AI_LINE in texts(out) and s.call.stage == "name" and s.call.name is None


def test_an_emergency_comes_first():
    s, now = at("2", "1", "7", "2")
    assert AI_LINE not in said(s.handle(p("Are you a robot? I have chest pains."), now))


def test_after_the_support_numbers_it_says_so_and_gives_them_again():
    s, now = at("2", "1", "7", "2", "I want to die.")
    assert s.stage == "support"
    first, again = said(s.handle(p("Are you a real person?"), now))
    assert first == AI_LINE and again in care.SUPPORT_AGAIN.values() and s.stage == "support"


def test_the_recording_question_has_one_true_answer():
    s, now = at("2", "1", "7", "2", "I need an appointment.")
    first, again = said(s.handle(p("Is this being recorded?"), now))
    assert first == NOT_RECORDED and again == s._line[0] and s.call.stage == "name"
    assert not check_wording(AI_LINE + NOT_RECORDED + JUST_WAIT_ANY)


@pytest.mark.parametrize("t", ["I'm not giving you my date of birth.", "I'd rather not say.", "Why do you need that?", "Does it have to be real?", "Can I make one up?", "Can it be a fake one?"])
def test_key_zero_takes_any_date_and_says_so(t):
    """29.12: "I'm not giving you my date of birth" got "the name you'd like the prescription under"."""
    s, now = at("0")
    out = s.handle(p(t), now) or s.tick(now + 7)          # "I'd rather not say" may go on: six seconds for the rest
    assert said(out) == [JUST_WAIT_ANY] and s.just_wait and s.call.stage == "dob" and not any("_voice" in m for m in out)
    assert "1985" in said(s.handle(p("The third of March nineteen eighty five."), now + 20))[0]


def test_no_model_words_the_key_zero_try():
    s, now = at("0")
    assert not any("_voice" in m for m in s.handle(p("What a lovely day it is."), now))


def test_the_model_is_told_too():
    from tyt.voice import SYSTEM
    assert "you are an AI" in SYSTEM
