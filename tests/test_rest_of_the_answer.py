"""A block inside an answer that outlasts the next question, everywhere but the reason
(tests/test_reason_goes_on.py) and the date.

"Daniel" [block] "Harper": the date of birth was asked at 2.5 s, and the surname, the word people
who stammer block on most, got "Sorry, I missed part of that". At a place that needs no date it got
"You asked: harper. I've noted that". Both the words said back and what the line kept are checked.
"""
import pytest

from replay import run
from test_care import texts
from test_half import at_name, blocked
from test_loop import TODAY, p, said
from test_own_call import LANDLORD, _to_ringing
from tyt.receptionist import _is_done
from tyt.session import Session

GAPS = [3.0, 4.5, 8.0, 15.0, 40.0]


def at_dob():
    s = at_name()
    s.handle(p("Sam Lee"), 30)
    assert s.call.stage == "dob"
    return s


def at_readback():
    s = at_dob()
    s.handle(p("the third of March nineteen eighty five"), 35)
    assert s.call.stage == "confirm_dob"
    return s


def at_anything_else():
    s = at_readback()
    s.handle(p("yes"), 38)
    assert s.call.stage == "done"
    return s


def at_landlord_name():
    s = Session(today=TODAY)
    _to_ringing(s, "my landlord about the boiler")
    s.own_ready(LANDLORD, 20)
    s.handle(p("the boiler's broken"), 30)
    assert s.call.stage == "name"
    return s


def cuts(words):
    return range(1, len(words.split()))


def blocked_at(make, words, cut, gap):
    s = make()
    evs, on = blocked(words, cut, gap)
    s, out = run(evs, until=on + 8, session=s)
    return s, texts(out), on


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("words, name", [
    ("Daniel Harper", "Daniel Harper"), ("My name is Daniel Harper", "Daniel Harper"), ("It's Daniel Harper", "Daniel Harper"),
    ("Maria de la Cruz", "Maria De La Cruz"), ("Mohammed Al Said", "Mohammed Al Said"), ("Sean O'Brien", "Sean O'Brien"),
    ("My name is Daniel, D A N I E L", "Daniel")])
def test_the_rest_of_a_name_is_the_name_and_nothing_was_missed(words, name, gap):
    for cut in cuts(words):
        if words.split()[cut:] == ["L"]:
            continue                       # one last letter alone sounds like a word starting, and is waited on
        s, heard, on = blocked_at(at_name, words, cut, gap)
        assert not [h for h in heard if "missed" in h or "You asked" in h], (cut, heard)
        assert s.call.stage == "dob" and s.call.name.lower() == name.lower(), (cut, s.call.name)
        s.handle(p("the third of March nineteen eighty five"), on + 20)
        assert s.call.stage == "confirm_dob" and s.call.dob_options[0].value.year == 1985


def test_the_question_is_said_again_word_for_word_and_only_once():
    s = at_name()
    ask = said(s.handle(p("Daniel."), 30))
    assert said(s.handle(p("Harper."), 45)) == ask
    assert "missed" in said(s.handle(p("Harper."), 60))[0] and s.call.name == "Daniel Harper"


@pytest.mark.parametrize("tail", ["And I need it today.", "Because I can't get there."])
def test_the_rest_of_a_sentence_after_the_name_is_not_a_missed_date(tail):
    s = at_name()
    ask = said(s.handle(p("It's Daniel Harper."), 30))
    assert said(s.handle(p(tail), 45)) == ask and s.call.name == "Daniel Harper"


@pytest.mark.parametrize("words", ["I don't know.", "I'd rather not say.", "I can't remember.", "Why do you need that?", "Next question.", "No."])
def test_an_answer_that_is_no_name_is_not_added_to_the_name(words):
    s = at_dob()
    s.handle(p(words), 50)
    assert s.call.name == "Sam Lee"


@pytest.mark.parametrize("gap", GAPS)
def test_a_place_without_a_date_of_birth_never_reads_the_surname_back_as_a_request(gap):
    s, heard, on = blocked_at(at_landlord_name, "Daniel Harper", 1, gap)
    assert not [h for h in heard if "You asked" in h], heard
    assert s.call.name == "Daniel Harper" and s.call.requests == [] and s.call.stage == "done"
    out = said(s.handle(p("Can they ring before they come?"), on + 20))
    assert "ring before they come" in out[0] and s.call.name == "Daniel Harper"


def test_a_short_request_after_a_full_name_is_still_a_request():
    s = at_landlord_name()
    s.handle(p("Sam Lee"), 40)
    assert "You asked: window locks" in said(s.handle(p("Window locks."), 50))[0]


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("words", ["Yes that's right thank you", "Yes it is thanks", "Yes that's correct thank you very much", "Yes please"])
def test_the_rest_of_a_yes_is_never_said_back_as_a_request(words, gap):
    for cut in cuts(words):
        s, heard, _ = blocked_at(at_readback, words, cut, gap)
        assert not [h for h in heard if "You asked" in h], (cut, heard)
        assert s.call.requests == [] and s.call.dob.year == 1985


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("words", ["No that's all thank you", "No thank you", "That's everything thanks very much", "No thank you very much"])
def test_a_goodbye_in_two_pieces_is_never_said_back_as_a_request(words, gap):
    for cut in cuts(words):
        s, heard, _ = blocked_at(at_anything_else, words, cut, gap)
        assert not [h for h in heard if "You asked" in h], (cut, heard)
        assert s.call.requests == []


@pytest.mark.parametrize("gap", GAPS)
def test_a_please_that_comes_late_asks_for_nothing_new(gap):
    s, heard, _ = blocked_at(at_anything_else, "Can it be delivered to my flat please", 7, gap)
    assert not [h for h in heard if "go ahead" in h], heard
    assert len(s.call.requests) == 1


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("words, year", [("No nineteen eighty six", 1986), ("No it's nineteen ninety two", 1992), ("No it was nineteen seventy one", 1971)])
def test_a_corrected_year_said_in_two_pieces(words, year, gap):
    for cut in cuts(words):
        s, heard, _ = blocked_at(at_readback, words, cut, gap)
        assert s.call.dob_options and (s.call.dob_options[0].value.year, s.call.dob_options[0].value.month) == (year, 3), (cut, heard)


def test_what_is_and_is_not_a_goodbye():
    for t in ("all thank you", "that's all thank", "thank", "no thank"):
        assert _is_done(t), t
    for t in ("all right", "all right then can i ask", "very important", "everything else", "everything is fine", "all of them", "all my tablets", "thank the doctor for me", "no all of them"):
        assert not _is_done(t), t
