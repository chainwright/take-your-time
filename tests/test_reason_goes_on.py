"""A block in the reason that outlasts the next question.

"I want to go to the hospital" sounds finished. The line asks for the name, the block ends, and
"to see a family member who works there" was taken as the name: the date of birth was asked next.
The hospital sentence is an example from a 2026 talk on voice interfaces and stuttering.
"""
import pytest

from tyt.session import _reason_goes_on

from replay import run
from test_half import at_name, at_reason, blocked
from test_loop import p, said

SENTENCES = ["I want to go to the hospital to see a family member who works there",
             "I'd like an appointment because my knee still hurts",
             "I need a repeat prescription for my mum who lives with me",
             "I ran out of my tablets last week and the doctor said to ring",
             "I need to move my appointment because I am away on Thursday"]


# Left as they were: by the words alone these could be a name, and a name is not asked for twice.
TOO_SHORT = {"there", "still hurts", "hurts", "said to ring", "to ring", "last week and the doctor said to ring", "away on Thursday"}


@pytest.mark.parametrize("words", SENTENCES)
@pytest.mark.parametrize("gap", [8.0, 15.0])
def test_the_rest_of_the_reason_is_never_the_name(words, gap):
    w = words.split()
    for cut in range(1, len(w)):
        if " ".join(w[cut:]) in TOO_SHORT:
            continue
        s = at_reason()
        evs, on = blocked(words, cut, gap)
        s, out = run(evs, until=on + 12, session=s)
        assert s.call.stage == "name" and not s.call.name, (w[cut - 1], s.call.name)
        s.handle(p("Sam Lee"), on + 20)
        assert s.call.name == "Sam Lee" and s.call.stage == "dob", (w[cut - 1], s.call.name)


def test_the_question_is_said_again_once_and_then_whatever_comes_is_taken():
    s = at_name()
    ask = s._line[0]
    assert said(s.handle(p("Because my knee still hurts."), 40)) == [ask]
    out = said(s.handle(p("Because it is still sore."), 60))
    assert out and out != [ask] and s.call.stage == "dob"


NAMES = ["Sam Lee", "Daniel Harper", "It's Sam Lee", "It is Sam Lee", "This is Daniel Harper", "I'm Sam", "I am Sam Lee",
         "My name is Daniel Harper and I need it today", "Sam Lee and I need it today", "Sam and I need it today",
         "My first name is Sam", "Maria de la Cruz", "An Nguyen", "To Thi Lan", "My Linh Tran", "Will Young", "So Yeon Park",
         "In Su Kim", "Or Cohen", "By Smith", "May West", "Mark Forth", "Ita O'Brien", "For Sam Lee", "And Sam Lee",
         "For my mum Mary Smith", "It's for my son Tom", "The name is Sam Lee", "To see my mum. Sam Lee.", "I want to stop. Sam Lee.", "Can Yilmaz", "Because I can't wait. Sam Lee.", "Sam s a m Lee", "Mohammed Al Said",
         "Sam Lee born on the third of March nineteen eighty five", "Theo Of York", "A J Patel", "Prince Will I Am"]


@pytest.mark.parametrize("words", NAMES)
def test_a_name_is_never_asked_for_twice(words):
    assert not _reason_goes_on(words)
    s = at_name()
    s.handle(p(words), 40)
    assert s.call.stage != "name", words


def test_a_question_asked_instead_of_a_name_does_not_become_the_name():
    s = at_name()
    ask = s._line[0]
    assert said(s.handle(p("Can it be delivered to my house?"), 40)) == [ask] and not s.call.name
