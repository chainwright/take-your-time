""""I stammer" said at the name, the date or "Anything else?" (judge, 27.12). It was heard only at the first
question: later it became the name "I Stammer", a missed date, or "You asked: you have a stammer. I've noted that."
Now it is acknowledged, and the question stays open."""
import pytest

from replay import run
from test_after_the_numbers import at_done
from test_care import at_dob, texts
from test_half import at_name, standing
from test_loop import p, said
from tyt.session import DISCLOSE_ACK

ONLY = ["I stammer.", "I have a stammer.", "Sorry, I've got a stammer.", "I stutter", "I'm a stammerer.", "I have a really bad stammer, sorry.",
        "It's my stammer.", "I have a stammer so I may take a little longer.", "I st st stammer.", "Just so you know, I stammer.", "I've got a speech impediment."]


@pytest.mark.parametrize("words", ONLY)
@pytest.mark.parametrize("make", [at_name, at_dob, at_done])
def test_it_is_acknowledged_and_the_question_stays_open(make, words):
    s = make()
    where, name = s.call.stage, s.call.name
    s, out = run(standing(words, 60), until=70, session=s)
    assert texts(out) == [DISCLOSE_ACK] and s.stage == "call" and s.call.stage == where, texts(out)
    assert s.call.name == name and not s.call.requests and not s.call.misses
    answer = {"name": "Sam Lee", "dob": "The third of March 1985", "done": "Can it be delivered?"}[where]
    s.handle(p(answer), 90)
    assert (s.call.name, s.call.stage) == ("Sam Lee", "dob") if where == "name" else s.call.stage == "confirm_dob" if where == "dob" else s.call.requests


def test_a_half_said_date_is_kept_under_it():
    s = at_dob()
    s, out = run(standing("The third of March, nineteen", 60) + standing("Sorry, I have a stammer.", 68, 2) + standing("eighty five", 80, 2), until=86, session=s)
    assert texts(out)[-1] == "Thank you. That's the 3rd of March, 1985?" and DISCLOSE_ACK in texts(out) and len([x for x in texts(out) if "3rd" in x]) == 1


def test_it_is_not_a_yes_to_the_read_back():
    s = at_dob()
    s.handle(p("The third of March 1985"), 60)
    assert said(s.handle(p("I have a stammer."), 70)) == [DISCLOSE_ACK] and s.call.stage == "confirm_dob" and s.call.dob is None


@pytest.mark.parametrize("words", ["I stammer, my name is Sam Lee.", "I have a stammer. Sam Lee.", "Sam Lee, sorry, I stammer.", "I have a stammer it's Sam Lee"])
def test_the_name_said_with_it_is_taken(words):
    s = at_name()
    s.handle(p(words), 60)
    assert s.call.name == "Sam Lee" and s.call.stage == "dob"


def test_the_date_and_the_request_said_with_it_are_taken():
    s = at_dob()
    assert "1985" in " ".join(said(s.handle(p("I stammer, it's the third of March 1985."), 60)))
    s = at_done()
    out = " ".join(said(s.handle(p("I have a stammer. Can it be delivered to my house?"), 60)))
    assert "You asked: can it be delivered to your house." in out


@pytest.mark.parametrize("words", ["I need to see someone about my stammer.", "I have a stammer clinic appointment.", "My son has a stammer.",
                                   "Is there a group for people who stammer?", "Can you help me with my stammer?", "I want a letter about my stutter."])
def test_a_request_about_it_is_still_a_request(words):
    s = at_done()
    out = said(s.handle(p(words), 60))
    assert len(s.call.requests) == 1 and out[0].startswith(("You asked:", "Of course. I've noted that")), out


def test_mr_stammers_is_a_name():
    s = at_name()
    s.handle(p("My name is John Stammers."), 60)
    assert s.call.name == "John Stammers"


@pytest.mark.parametrize("words", ["Sorry, I'm a person who stutters, so there may be some pauses.", "If I go quiet, it's because I stammer.", "I might get stuck.",
                                   "I do have a stammer by the way.", "I'm not hanging up, I just stammer."])
@pytest.mark.parametrize("make", [at_name, at_dob, at_done])
def test_whatever_it_is_wrapped_in(make, words):
    s = make()
    where = s.call.stage
    s, out = run(standing(words, 60), until=70, session=s)
    assert texts(out) == [DISCLOSE_ACK] and s.call.stage == where and not s.call.requests, texts(out)


def test_a_date_with_it_is_read_back_and_half_of_one_is_held():
    s = at_dob()
    assert "17th of August, 1994" in " ".join(said(s.handle(p("17th of August 1994 and I stammer so sorry if that was slow"), 60)))
    s = at_dob()
    assert s.handle(p("I stammer, it's the third of March, nineteen"), 60) == []
    assert "1985" in " ".join(said(s.handle(p("eighty five"), 75)))
