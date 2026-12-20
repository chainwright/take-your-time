"""What the caller has already said is never asked for again."""
import pytest

from test_guard import HUSH, at_request, part
from test_loop import TODAY, p, said
from tyt.receptionist import SCENARIOS, Call, given_name
from tyt.normalize import collapse
from tyt.session import FINISHED_S


def call():
    return Call(SCENARIOS["pharmacy"], today=TODAY)


def test_request_name_and_date_in_one_breath_go_straight_to_the_read_back():
    c = call()
    r = c.hear("Hi, my name is Daniel Harper, born on the third of March 1985, I'd like my repeat prescription.")
    assert (c.name, c.stage) == ("Daniel Harper", "confirm_dob") and "the 3rd of March, 1985" in r
    assert "ordered" in c.hear("Yes.")


def test_name_with_the_request_is_not_asked_for():
    c = call()
    r = c.hear("Hello, my name is Daniel Harper and I need my repeat prescription.")
    assert (c.name, c.stage) == ("Daniel Harper", "dob") and "name" not in r


def test_date_with_the_name_is_not_asked_for():
    c = call()
    c.hear("My repeat prescription, please.")
    assert "the 3rd of March, 1985" in c.hear("Daniel Harper, the third of March, nineteen eighty five.")


def test_date_of_birth_given_first_is_kept_until_the_name():
    c = call()
    assert "name" in c.hear("I need my prescription, date of birth 3 March 1985.")
    assert "the 3rd of March, 1985" in c.hear("Daniel Harper")


def test_a_date_about_something_else_is_not_the_date_of_birth():
    c = call()
    c.hear("I ordered my prescription on the 3rd of December 2026 and it never came.")
    assert c.stage == "name" and not c.dob_options


@pytest.mark.parametrize("t,name", [
    ("My name is D- D- Daniel Harper.", "Daniel Harper"), ("My name is wrong on the label.", None),
    ("My full name is Daniel James Harper, date of birth", "Daniel James Harper"),
    ("This is about my prescription.", None), ("My name is", None), ("Daniel Harper", None)])
def test_given_name(t, name):
    assert given_name(collapse(t)) == name


def test_live_call_d13a_request_carried_on_and_the_name_in_one_breath():
    """20.12, call …d13a: the caller stopped the question, finished the request and said the name.
    The line asked for the name again."""
    s, t = at_request()
    s.handle(p("Hi. I'd like to order my repeat prescription. Please."), t)
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": ""}, t + 2.2)
    s.handle(part("And some cough syrup as well. My name is Daniel Harper."), t + 6.6)
    out = s.tick(t + 6.6 + FINISHED_S + 0.1)
    assert s.call.name == "Daniel Harper" and s.call.stage == "dob" and "birth" in said(out)[0]
    out = s.handle(part("And some cough syrup as well. My name is Daniel Harper. The 3rd of"), t + 12)
    assert out[0]["source"] == HUSH
    out = s.handle(p("And some cough syrup as well. My name is Daniel Harper. The 03/03/1985."), t + 16)
    assert "the 3rd of March, 1985" in said(out)[0]
