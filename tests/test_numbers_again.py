"""No word list hears every way of saying it (27.12: "I'm going to join her" was answered "I've noted that").
So the way back to the support numbers does not depend on one: once they have been given, zero or the word
"numbers" brings them again, and the line says so, on the way back to the call and after any words that ask for nothing.
"""
import pytest

from replay import run
from test_after_the_numbers import at_done, given, numbers
from test_care import at_dob, texts
from test_half import at_name, at_reason, standing
from test_loop import key, p, said
from tyt import care

MISSED = ["I'm going to join her.", "You're the last person I'm gonna talk to.", "I've sorted everything out so nobody has to deal with it.", "It'll all be quiet soon.", "I've written it all down for them."]


@pytest.mark.parametrize("make", [at_reason, at_name, at_dob, at_done])
def test_the_way_back_is_said_once_on_the_way_in(make):
    s = make()
    s.handle(p("I want to kill myself."), 40)
    first = " ".join(said(s.handle(key("1"), 90)))
    assert "say numbers" in first and ("press zero" in first) == (s.call.stage != "dob"), first
    s.handle(p("I want to kill myself."), 140)
    assert said(s.handle(key("1"), 190))[0] == care.BACK


@pytest.mark.parametrize("words", MISSED)
def test_words_no_list_knows_are_not_noted_like_an_errand(words):
    s = given(at_done)
    s, out = run(standing(words, 100), until=112, session=s)
    heard = " ".join(texts(out))
    assert numbers(out) or "press zero" in heard and "noted" not in heard and "checked" not in heard, heard
    if s.stage == "call":
        assert "988" in " ".join(said(s.handle(key("0"), 130))) and s.stage == "support"


@pytest.mark.parametrize("make", [at_reason, at_name, at_dob, at_done])
@pytest.mark.parametrize("words", ["Numbers.", "The numbers, please.", "Can I have those numbers again?", "numbers again", "Say the numbers."])
def test_the_word_brings_them_at_every_step(make, words):
    s = given(make)
    s, out = run(standing(words, 100), until=112, session=s)
    assert numbers(out) and s.stage == "support", texts(out)


def test_zero_while_a_date_is_typed_is_part_of_the_date():
    s = given(at_dob)
    for i, d in enumerate("03031985#"):
        out = s.handle(key(d), 100 + i)
    assert s.stage == "call" and s.call.stage == "confirm_dob", said(out)


def test_before_the_numbers_zero_and_the_word_mean_nothing_new():
    s = at_done()
    assert "988" not in " ".join(said(s.handle(key("0"), 40))) and s.stage == "call"
    s, out = run(standing("Can I have two numbers on the account?", 60), until=70, session=at_done())
    assert not numbers(out) and s.stage == "call"


def test_a_real_request_after_the_numbers_is_still_noted():
    s = given(at_done)
    s, out = run(standing("Can you check my prescription is ready?", 100), until=112, session=s)
    heard = " ".join(texts(out))
    assert "noted" in heard.lower() and len(s.call.requests) == 1 and not numbers(out), heard


@pytest.mark.parametrize("words", ["And some paracetamol.", "A home visit.", "The blue inhaler as well."])
def test_a_thing_named_is_a_request_and_not_a_confession(words):
    s = given(at_done)
    s, out = run(standing(words, 100), until=112, session=s)
    assert "noted" in " ".join(texts(out)) and "press zero" not in " ".join(texts(out)), texts(out)


@pytest.mark.parametrize("words", ["What's your number?", "I don't have my NHS number.", "Is there a number I can ring?", "My phone number's changed."])
def test_a_number_that_is_not_those_is_no_call_for_help(words):
    s = given(at_done)
    s, out = run(standing(words, 100), until=112, session=s)
    assert not numbers(out) and s.stage == "call", texts(out)
