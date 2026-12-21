"""Your own call's open question: the one thing a real receptionist asks that no script prepares you for.

The rails can only hear a name and a date of birth, so the answer is taken whatever it is: never
parsed, never said back, never kept. What the caller practises is saying it, not getting it right.
"""
import copy
import json
from datetime import date

import pytest

from tyt import own
from tyt.receptionist import SCENARIOS, Call
from tyt.session import Session

TODAY = date(2026, 12, 11)

DENTIST = {
    "ok": True, "place": "Smile Dental", "needs_dob": True,
    "greeting": "Good morning, Smile Dental. How can I help?",
    "ask_name": "I can help with that. What's your name, please?",
    "ask_dob": "Thanks. And your date of birth?",
    "ask_detail": "No problem. What day would suit you instead?",
    "detail_ack": "Okay, let me put that in.",
    "done": "That's your check-up moved.",
    "task": "You moved your dentist check-up.",
    "busy": {"greeting": "Smile Dental, go ahead.", "ask_name": "Name, please?",
             "ask_dob": "Date of birth?", "ask_detail": "Which day instead?", "detail_ack": "Okay.",
             "done": "Moved."},
}

LANDLORD = {
    "ok": True, "place": "Oak Lettings", "needs_dob": False,
    "greeting": "Oak Lettings, how can I help?",
    "ask_name": "Sure. What's your name?",
    "ask_dob": "",
    "ask_detail": "What's it doing exactly?",
    "detail_ack": "Right, I'll pass that on.",
    "done": "Someone will be in touch about the boiler.",
    "task": "You reported the broken boiler.",
    "busy": {"greeting": "Oak Lettings.", "ask_name": "Name?", "ask_dob": "",
             "ask_detail": "", "detail_ack": "", "done": "Passed on."},
}


def _with(base=DENTIST, **kw):
    d = copy.deepcopy(base)
    for k, v in kw.items():
        if k.startswith("busy_"):
            d["busy"][k[5:]] = v
        else:
            d[k] = v
    return d


def test_the_open_question_comes_after_the_date_of_birth_and_any_answer_is_taken():
    s = own.scenario_from(DENTIST)
    c = Call(s, today=TODAY)
    c.hear("I need to move my check-up on Thursday")
    c.hear("Sam Lee")
    c.hear("the first of May 1990")
    assert c.hear("yes") == DENTIST["ask_detail"] and c.stage == "detail"
    out = c.hear("um, any m-m-morning next week, I d-don't mind")
    assert out == "Okay, let me put that in. That's your check-up moved. Anything else?"
    assert c.stage == "done"


@pytest.mark.parametrize("answer", ["Friday", "I don't know", "no", "sorry, the, the", "[keypad] 5"])
def test_no_answer_to_the_open_question_is_wrong(answer):
    c = Call(own.scenario_from(DENTIST), today=TODAY)
    for turn in ["move my check-up", "Sam Lee", "1 May 1990", "yes"]:
        c.hear(turn)
    assert c.hear(answer).startswith("Okay, let me put that in.") and c.stage == "done"


def test_the_answer_is_never_said_back_or_kept():
    c = Call(own.scenario_from(DENTIST), today=TODAY)
    for turn in ["move my check-up", "Sam Lee", "1 May 1990", "yes"]:
        c.hear(turn)
    out = c.hear("Wednesday the ninth, after school pickup")
    assert "Wednesday" not in out and "school" not in out
    assert "Wednesday" not in json.dumps(c.__dict__, default=str)


def test_without_a_date_of_birth_the_question_comes_after_the_name():
    c = Call(own.scenario_from(LANDLORD), today=TODAY)
    assert c.hear("my boiler's broken") == LANDLORD["ask_name"]
    assert c.hear("Sam Lee") == LANDLORD["ask_detail"]
    assert c.hear("it k-k-keeps cutting out") == "Right, I'll pass that on. Someone will be in touch about the boiler. Anything else?"


def test_level_two_asks_the_brisk_question_and_falls_back_to_the_first_when_there_is_none():
    c = Call(own.scenario_from(DENTIST), today=TODAY, level=2)
    for turn in ["move my check-up", "Sam Lee", "1 May 1990"]:
        c.hear(turn)
    assert c.hear("yes") == "Which day instead?"
    assert c.hear("Monday") == "Okay. Moved. Anything else?"
    c = Call(own.scenario_from(LANDLORD), today=TODAY, level=2)
    c.hear("boiler")
    assert c.hear("Sam Lee") == LANDLORD["ask_detail"]          # busy has none: the level-1 question


def test_built_in_calls_have_no_open_question():
    assert not any(s.ask_detail for s in SCENARIOS.values())
    c = Call(SCENARIOS["pharmacy"], today=TODAY)
    for turn in ["repeat prescription", "Sam Lee", "1 May 1990"]:
        c.hear(turn)
    assert c.hear("yes").endswith("Anything else?") and c.stage == "done"


def test_a_reply_without_the_question_is_still_a_call():
    d = {k: v for k, v in DENTIST.items() if k not in own.DETAIL}
    d["busy"] = {k: v for k, v in DENTIST["busy"].items() if k not in own.DETAIL}
    s = own.scenario_from(d)
    assert s and s.ask_detail == "" and s.detail_ack == ""


def test_both_empty_is_a_call_without_the_question():
    s = own.scenario_from(_with(ask_detail="", detail_ack="", busy_ask_detail="", busy_detail_ack=""))
    assert s and not s.ask_detail and "ask_detail" not in s.busy


@pytest.mark.parametrize("bad", [
    _with(ask_detail="What day would suit you instead."),                     # not a question
    _with(ask_detail="Which day? And what time?"),                            # two questions
    _with(ask_detail="", detail_ack="Okay."),                                 # one without the other
    _with(detail_ack=""),
    _with(ask_detail="Could you spell the medicine for me?"),                 # nothing to spell
    _with(ask_detail="What's the booking code on your letter?"),
    _with(ask_detail="What's your phone number?"),                            # the rails can't hear it
    _with(ask_detail="And your name again?"),
    _with(ask_detail="Take a breath. What day suits?"),                       # banned wording
    _with(ask_detail="word " * 20 + "?"),                                     # over 20 words
    _with(detail_ack="Okay, so Thursday then?"),                              # the ack asks nothing
    _with(detail_ack="Okay, I've put that in for you on the system right now then."),   # over 10 words
    _with(detail_ack="Thanks, I guarantee that's fine."),                     # nothing past the call
    _with(busy_ask_detail="Which day.", busy_detail_ack="Okay."),             # level 2 is held to it too
    _with(extra="field"),
])
def test_an_open_question_that_breaks_a_rail_refuses_the_scenario(bad):
    assert own.scenario_from(bad) is None


def test_the_model_is_asked_for_the_question_and_told_the_answer_is_never_checked():
    assert "ask_detail" in own.SCHEMA["required"] and "detail_ack" in own.SCHEMA["required"]
    assert set(own.DETAIL) <= set(own.SCHEMA["properties"]["busy"]["required"])
    assert "never checked" in own.SYSTEM
    assert "done must fit any answer" in own.SYSTEM


def test_a_caller_cut_off_mid_question_hears_the_question_again():
    from tests.test_own_call import _to_ringing, p, said
    s = Session(today=TODAY)
    _to_ringing(s)
    s.own_ready(own.scenario_from(DENTIST), 18)
    for t, line in enumerate(["move my check-up", "Sam Lee", "the first of May 1990"]):
        s.handle(p(line), 30 + t * 10)
    assert said(s.handle(p("yes"), 60)) == [DENTIST["ask_detail"]]
    assert s._asking() == "I'm still here. " + DENTIST["ask_detail"]


def test_can_you_help_at_the_open_question_is_an_answer_not_an_aside():
    from tests.test_own_call import _to_ringing, p, said
    s = Session(today=TODAY)
    _to_ringing(s)
    s.own_ready(own.scenario_from(DENTIST), 18)
    for t, line in enumerate(["move my check-up", "Sam Lee", "the first of May 1990", "yes"]):
        s.handle(p(line), 30 + t * 10)
    out = said(s.handle(p("can you help me find an early one?"), 80))
    assert out and out[0].startswith("Okay, let me put that in.")
