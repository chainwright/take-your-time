"""A year that ends on a round ten may only have begun: "nineteen eighty" [block] "five" (judge, 27.12).

The line read "That's the 3rd of March, 1980?" into the block, and after key 0 it then told the caller
they had said it in one go. When the recogniser wrote "1980." and "5.", the year became 2005. Now the
year is held, and after six seconds the line asks one short question. A wrong year is never said into a block.
"""
import pytest

from replay import run
from test_care import at_dob, texts
from test_half import at_name, at_reason, standing
from test_just_wait import pressed
from test_loop import key, p, said
from tyt.floor import ALL_OF_IT
from tyt.session import YEAR_ASK

BACK = "Thank you. That's the 3rd of March, {}?"


def pieces(make, *parts, until, t=30.0):
    evs = []
    for at, words in parts:
        evs += standing(words, t + at, 5.0 if at == 0 else 2.0)
    return run(evs, until=t + until, session=make())


@pytest.mark.parametrize("first,rest,year", [
    ("The third of March, nineteen eighty", "five", 1985), ("The third of March, nineteen eighty.", "Five.", 1985),
    ("The third of March 1980.", "5.", 1985), ("The 3rd of March, 1980", "'85.", 1985), ("The third of March 1980", "eighty five", 1985),
    ("The third of March, nineteen eighty", "nineteen eighty five", 1985), ("The third of March, 1980", "The third of March 1985", 1985),
    ("The third of March, two thousand", "and five", 2005), ("The third of March, 2000.", "5.", 2005), ("March third, two thousand", "and twelve", 2012),
    ("The third of March two thousand and twenty", "one", 2021), ("The third of March, twenty twenty", "three", 2023),
    ("Three three eighty", "five", 1985), ("The third of March, nineteen nineteen", "eighty five", 1985), ("The third of March 1919", "85", 1985),
    ("The third of March, nineteen nineteen", "nineteen eighty five", 1985), ("The third of March, nineteen eight", "eighty five", 1985)])
@pytest.mark.parametrize("gap", [8, 14, 40])
def test_the_year_is_not_said_into_the_block(first, rest, year, gap):
    s, out = pieces(at_dob, (0, first), (gap, rest), until=gap + 6)
    heard = texts(out)
    assert heard[-1] == BACK.format(year) and [x for x in heard if "3rd" in x] == [heard[-1]], heard
    assert heard[0] == YEAR_ASK and 35.9 <= [t for t, m in out if m["type"] == "text"][0] <= 36.5


@pytest.mark.parametrize("words", ["The third of March, nineteen eighty", "The third of March 1980.", "The third of March, two thousand", "The third of March, nineteen nineteen"])
def test_silence_never_makes_it_a_year(words):
    s, out = pieces(at_dob, (0, words), until=300)
    assert not [x for x in texts(out) if "3rd" in x] and s.call.stage == "dob"
    assert texts(out)[0] == YEAR_ASK and texts(out).count(YEAR_ASK) == 1


@pytest.mark.parametrize("yes", ["Yes.", "That's it.", "Yeah.", "Yes, that's it.", "That's the whole year.", "It is.", "Yes, nineteen eighty.", "Just 1980.", "No, that's all."])
def test_born_in_1980_one_question_and_a_yes(yes):
    s, out = pieces(at_dob, (0, "The third of March, nineteen eighty"), (10, yes), until=16)
    assert texts(out) == [YEAR_ASK, BACK.format(1980)]
    assert "ready to collect" in said(s.handle(p("Yes."), 60))[0] and s.call.dob.year == 1980


@pytest.mark.parametrize("words", ["The third of March 1980. That's it.", "The third of March 1980, thank you.", "Yes, that's it"])
def test_and_no_question_for_someone_who_says_so_at_once(words):
    parts = [(0, words)] if "March" in words else [(0, "The third of March 1980"), (5.5, words)]
    s, out = pieces(at_dob, *parts, until=9)
    assert texts(out) == [BACK.format(1980)]


@pytest.mark.parametrize("more", ["No.", "There's more.", "Not yet.", "Nineteen eighty."])
def test_not_yet_is_waited_for(more):
    s, out = pieces(at_dob, (0, "The third of March, nineteen eighty"), (10, more), (24, "five"), until=30)
    assert not [x for x in texts(out)[:-1] if "3rd" in x] and texts(out)[-1] == BACK.format(1985), texts(out)


@pytest.mark.parametrize("no", ["No, eighty five.", "No, it's 1985.", "No, five.", "There's more, five."])
def test_the_rest_said_with_a_no(no):
    s, out = pieces(at_dob, (0, "The third of March, nineteen eighty"), (10, no), until=16)
    assert texts(out) == [YEAR_ASK, BACK.format(1985)]


def test_the_same_year_said_again_and_then_quiet_is_told_how_to_end_it():
    s, out = pieces(at_dob, (0, "The third of March, nineteen eighty"), (10, "Nineteen eighty."), until=20)
    assert texts(out) == [YEAR_ASK, ALL_OF_IT]


def test_typing_it_is_a_way_out_too_and_the_half_said_year_is_gone():
    s, out = pieces(at_dob, (0, "The third of March, nineteen eighty"), until=8)
    for i, d in enumerate("03031985#"):
        out = s.handle(key(d), 40 + i)
    assert said(out) == [BACK.format(1985)]
    s.handle(p("Yes."), 60)
    assert s.call.dob.year == 1985


@pytest.mark.parametrize("words", ["The third of March nineteen eighty five", "The third of March 1985.", "03/03/1985", "The third of March two thousand and five",
                                   "The third of March 2010", "Three three eighty five", "March 3rd, 1991"])
def test_a_finished_year_is_answered_as_quickly_as_before(words):
    s, out = pieces(at_dob, (0, words), until=5)
    assert len(texts(out)) == 1 and "3rd" in texts(out)[0]


def test_at_the_read_back_and_after_the_year_was_asked_for():
    s = at_dob()
    s.handle(p("The third of March 1991"), 30)
    s, out = run(standing("No, nineteen eighty", 40, 1.5) + standing("five", 52, 1.5), until=60, session=s)
    assert texts(out) == [YEAR_ASK, "Sorry about that. Is it the 3rd of March, 1985?"]
    s = at_dob()
    s.handle(p("The third of March, um, the year was"), 30)
    s.handle(p("I forget"), 38)
    assert s.call.got_dm
    s, out = run(standing("nineteen eighty", 60) + standing("five", 72, 2), until=80, session=s)
    assert texts(out) == [YEAR_ASK, BACK.format(1985)]


def test_a_date_given_with_the_name():
    s, out = pieces(at_name, (0, "My name is Sam Lee, date of birth the third of March nineteen eighty"), (12, "five"), until=20, t=40.0)
    assert texts(out) == [YEAR_ASK, "Thank you. That's March 3rd, 1985?"] and s.call.name == "Sam Lee"


# ------------------------------------------------------------------ key 0
@pytest.mark.parametrize("first,rest", [("The third of March, nineteen eighty", "five"), ("The third of March, two thousand", "and five"), ("The third of March 1980.", "5.")])
@pytest.mark.parametrize("stop", [4, 9, 20])
def test_key_0_tells_the_real_stop(first, rest, stop):
    evs = [{"t": 10, "in": "prompt", "text": first, "last": False}]
    if stop > 5:
        evs.append({"t": 15, "in": "prompt", "text": first, "last": True})
    evs += [{"t": 10 + stop, "in": "prompt", "text": rest if stop > 5 else f"{first} {rest}", "last": False},
            {"t": 12 + stop, "in": "prompt", "text": rest if stop > 5 else f"{first} {rest}", "last": True}]
    s, out = run(evs, until=14 + stop, session=pressed())
    (after,) = said(s.handle(p("Yes."), 20 + stop))
    assert after.startswith(f"You stopped for {stop} seconds"), after


def test_key_0_a_yes_to_the_question_is_not_the_end_of_a_stop():
    s, out = run(standing("The third of March, nineteen eighty", 10) + standing("Yes.", 20, 2), until=26, session=pressed())
    (after,) = said(s.handle(p("Yes."), 30))
    assert after.startswith("You said it in one go.")


@pytest.mark.parametrize("rest", ["Sorry, I got stuck, eighty one.", "It's one, nineteen eighty one.", "One, eighty one."])
def test_the_rest_however_it_comes(rest):
    s, out = pieces(at_dob, (0, "The third of March, nineteen eighty"), (10, rest), until=16)
    assert texts(out)[-1] == BACK.format(1981)


@pytest.mark.parametrize("words", ["You cut me off.", "That's only part of it.", "Let me get it out."])
def test_words_that_are_neither_yes_nor_a_number_are_waited_on(words):
    s, out = pieces(at_dob, (0, "The third of March, nineteen eighty"), (10, words), until=120)
    assert not [x for x in texts(out) if "3rd" in x]


@pytest.mark.parametrize("words", ["You didn't get the end of it.", "I was only taking a breath.", "I've got one digit left.", "Two more seconds."])
def test_nor_are_words_with_an_it_or_a_number_in_them(words):
    s, out = pieces(at_dob, (0, "The third of March, nineteen eighty"), (10, words), until=120)
    assert not [x for x in texts(out) if "3rd" in x]


@pytest.mark.parametrize("words,year", [("One nine eight zero.", 1980)])
def test_the_year_digit_by_digit(words, year):
    s, out = pieces(at_dob, (0, "The third of March, nineteen eighty"), (10, words), until=16)
    assert texts(out)[-1] == BACK.format(year)
