"""Closing the loop: the guess before the call, the rating after it, and what the line says about the gap."""
import json
from datetime import date

import pytest

from tyt.receptionist import check_wording
from tyt.session import Session

TODAY = date(2026, 12, 11)


def p(text, last=True):
    return {"type": "prompt", "voicePrompt": text, "last": last, "lang": "en-US"}


def key(d):
    return {"type": "dtmf", "digit": d}


def said(out):
    return [m["token"] for m in out if m["type"] == "text"]


def to_debrief(pred="7", scen="1", t=0.0):
    """A whole first call, up to the coach's question after it. Returns (session, messages, clock)."""
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, t)
    s.handle(key(scen), t + 1)
    s.handle(key(pred), t + 2)
    for i, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1990", "yes"]):
        s.handle(p(line), t + 10 + 10 * i)
    out = s.handle(p("no that's all thanks"), t + 50)
    assert s.stage == "debrief"
    return s, out, t + 60


def test_the_question_after_the_call_uses_the_scale_of_the_guess_and_states_the_task_as_a_fact():
    s, out, _ = to_debrief("7")
    q = said(out)[-1]
    assert "You ordered your repeat prescription." in q and "You did it" not in q
    assert "you said 7 out of ten" in q and "how badly did it go" in q


@pytest.mark.parametrize("answer", ["about a three", "Maybe a 3.", "It went better than I thought. Maybe a 3.",
                                    "three out of ten", "I said seven but it was a three", "th three"])
def test_a_spoken_number_is_understood_and_both_numbers_are_said_side_by_side(answer):
    s, _, t = to_debrief("7")
    out = said(s.handle(p(answer), t))
    assert "Before the call you said 7. Now you say 3." in out[0]
    assert "real call" in out[0]
    assert (s.summary()["after"], s.summary()["felt"]) == (3, "better")


def test_a_key_answers_the_question_and_one_then_zero_is_ten():
    s, _, t = to_debrief("7")
    assert "Before the call you said 7. Now you say 2." in said(s.handle(key("2"), t))[0]
    s, _, t = to_debrief("4")
    assert s.handle(key("1"), t) == []
    assert "Now you say 10." in said(s.handle(key("0"), t + 0.5))[0]
    s, _, t = to_debrief("4")
    s.handle(key("1"), t)
    assert "Now you say 1." in said(s.tick(t + 2.0))[0]


def test_a_phrase_without_a_number_is_understood():
    s, _, t = to_debrief("7")
    out = said(s.handle(p("better than I thought"), t))[0]
    assert "you said 7 out of ten" in out and "better than you expected" in out and "real call" in out
    assert (s.summary()["after"], s.summary()["felt"]) == (None, "better")
    # "fine" and "awful" describe the call; they are not a comparison with the guess (read-through, 20.12)
    for phrase, felt in [("it wasn't that bad", "better"), ("fine", "okay"), ("not as bad as I thought", "better"),
                         ("worse than I expected", "worse"), ("awful", "hard"), ("not good", "hard"),
                         ("pretty bad", "hard"), ("about the same", "same"), ("as expected really", "same"),
                         ("I don't know", None)]:
        s, _, t = to_debrief("7")
        s.handle(p(phrase), t)
        assert s.summary()["felt"] == felt, phrase


def test_a_harder_call_than_expected_gets_its_own_answer_and_no_busier_level():
    s, _, t = to_debrief("4")
    out = said(s.handle(p("awful, like an eight"), t))[0]
    assert "Before the call you said 4. Now you say 8." in out
    assert "harder than you expected" in out
    assert "busier" not in out and "same receptionist" in out        # judge review r1: no step up after a hard call
    better = said(to_debrief("7")[0].handle(p("a three"), 60))[0]
    assert "busier receptionist" in better


def test_the_same_number_is_said_as_the_same():
    s, _, t = to_debrief("7")
    out = said(s.handle(p("seven"), t))[0]
    assert "Before the call you said 7. Now you say 7." in out and "as hard as you expected" in out
    assert s.summary()["felt"] == "same"


def test_an_unclear_answer_still_names_the_guess_and_asks_nothing_more():
    s, _, t = to_debrief("7")
    out = said(s.handle(p("I don't know"), t))
    assert len(out) == 1 and "you said 7 out of ten" in out[0] and "real call" in out[0]
    assert s.stage == "offer_level"


def test_nothing_the_coach_says_praises_how_the_caller_spoke():
    for answer in ["a three", "seven", "an eight", "better than I thought", "awful", "I don't know"]:
        s, q, t = to_debrief("7")
        lines = said(q) + said(s.handle(p(answer), t)) + said(s.handle(p("no"), t + 5))
        for line in lines:
            assert not check_wording(line), line
            assert not any(w in line.lower() for w in ("well done", "you did it", "proud", "brave", "fluent",
                                                       "great", "amazing", "you sound", "your speech")), line


def test_no_guess_before_the_call_still_gets_a_number_after_it():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    s.handle(p("I'm not sure"), 5)                       # no number: the call starts anyway
    for i, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1990", "yes"]):
        s.handle(p(line), 10 + 10 * i)
    q = said(s.handle(p("no thanks"), 50))[-1]
    assert "how badly did it go" in q and "you said" not in q
    out = said(s.handle(p("a four"), 60))[0]
    assert "You say 4 out of ten." in out


def test_oh_is_not_zero_in_a_spoken_rating():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    s.handle(p("oh, maybe a six"), 5)
    assert s.prediction == 6


# ---- the reminder to try the real call survives every way out ---------------------------------

def test_star_at_the_offer_keeps_the_real_call_reminder():
    s, _, t = to_debrief("7")
    s.handle(p("a three"), t)
    out = s.handle(key("*"), t + 5)
    assert "real call" in said(out)[0] and out[-1]["type"] == "end"


def test_star_before_answering_the_question_keeps_it_too():
    s, _, t = to_debrief("7")
    out = s.handle(key("*"), t)
    assert "real call" in said(out)[0] and out[-1]["type"] == "end"
    assert json.loads(out[-1]["handoffData"])["completed"] is True


def test_star_after_a_hard_call_does_not_push():
    s, _, t = to_debrief("4")
    s.handle(p("a nine"), t)
    bye = said(s.handle(key("*"), t + 5))[0]
    assert "real call" in bye and "now is a good time" not in bye


def test_star_in_the_middle_of_the_first_call_puts_no_pressure_on():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("5"), 2)
    s.handle(p("repeat prescription"), 10)
    assert said(s.handle(key("*"), 15)) == ["Okay, stopping here. You can call back any time."]


def test_second_call_is_the_last_and_names_all_three_numbers():
    s, _, t = to_debrief("7")
    s.handle(p("a three"), t)
    s.handle(key("1"), t + 5)                             # yes to the busier receptionist
    assert s.level == 2 and s.stage == "call"
    for i, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1990", "yes"]):
        s.handle(p(line), t + 20 + 10 * i)
    q = said(s.handle(p("no that's all"), t + 60))[-1]
    assert "how badly did that one go" in q
    out = s.handle(p("four"), t + 70)
    assert "Before the first call you said 7. After it, 3. After this one, 4." in said(out)[0]
    assert "real call" in said(out)[0] and out[-1]["type"] == "end"
    assert json.loads(out[-1]["handoffData"])["levels_done"] == 2


# ---- the busier receptionist: brisker words, the same patience -------------------------------

from tyt.floor import NUDGE_1
from tyt.receptionist import SCENARIOS, Call
from tyt.session import PATIENCE

TURNS = ["I need my repeat prescription", "Sam Lee", "sorry what", "the first of May 1991",
         "no, the first of May 1990", "no", "the first of May 1990", "yes", "can it be delivered", "yes",
         "no that's all"]


def lines_at(level, scen):
    c = Call(SCENARIOS[scen], today=TODAY, level=level)
    return [c.opening()] + [c.hear(t) for t in TURNS]


@pytest.mark.parametrize("scen", ["pharmacy", "doctor", "bank"])
def test_every_line_of_the_busier_receptionist_is_its_own_and_shorter(scen):
    warm, busy = lines_at(1, scen), lines_at(2, scen)
    assert len(warm) == len(busy) == len(TURNS) + 1
    for a, b in zip(warm, busy):
        assert a != b, a                                   # it used to be the same script with one new greeting
        assert len(b.split()) <= len(a.split()), (a, b)
        assert not check_wording(b), b
        assert not any(w in b.lower() for w in ("hello?", "say again", "quick", "waiting", "haven't got")), b
    assert sum(len(b.split()) for b in busy) <= 0.75 * sum(len(a.split()) for a in warm)
    assert all("the 1st of May, 199" in b for b in (busy[4], busy[7]))     # the read-back keeps the date in full


def test_busier_receptionist_is_spoken_through_the_session_and_patience_is_unchanged():
    s, _, t = to_debrief("7")
    s.handle(p("a three"), t)
    out = s.handle(key("1"), t + 5)
    assert said(out)[-1] == SCENARIOS["pharmacy"].busy["greeting"]
    # open question: Relay patience is the long one again, and a block is held exactly as before
    assert {"type": "config", "session": PATIENCE["long"]} in out
    assert s.handle(p("I I need a"), t + 15) == []
    quiet = [m for k in range(1, 16) for m in s.tick(t + 15 + k)]
    assert said(quiet) == [NUDGE_1]                        # first words after 15 s of silence, the same words
    out = said(s.handle(p("repeat prescription"), t + 40))
    assert out == [SCENARIOS["pharmacy"].busy["ask_name"]]
    out = s.handle(p("Sam Lee"), t + 50)
    assert "keypad" in said(out)[0] and out[-1]["_voice"]["must_keep"] == "keypad"
    out = s.handle(p("the first of May 1990"), t + 60)
    assert out[-1]["_voice"]["must_keep"] == "the 1st of May, 1990" and out[-1]["_voice"]["manner"] == "busy"
