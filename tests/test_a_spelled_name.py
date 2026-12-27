"""A name said letter by letter, a way round a block on the whole word, and what receptionists ask for.

"Maria, M A R I A" ended on "a", a word that ends no sentence, and the line waited for the rest for good.
So did Emma, Naomi and Rossi; Lee, Anna and Bob have only two different letters and were taken for a
stammer; "D A N I E L" with nothing before it was taken for the end of the request. No block was needed.
"""
import pytest

from replay import run
from test_care import texts
from test_half import at_name
from test_loop import p, said
from test_rest_of_the_answer import at_dob, at_landlord_name, blocked_at, cuts
from tyt.normalize import as_letters, letters_only, looks_unfinished, next_letters
from tyt.receptionist import spelled_name

NAMES = [("Maria M A R I A", "Maria"), ("M A R I A", "Maria"), ("Emma E M M A", "Emma"), ("Naomi N A O M I", "Naomi"),
         ("It's Rossi R O S S I", "Rossi"), ("Sam Lee L E E", "Sam Lee"), ("Anna A N N A", "Anna"), ("A N N A", "Anna"),
         ("Bob B O B", "Bob"), ("My name is Daniel D A N I E L", "Daniel"), ("D A N I E L", "Daniel"), ("Harper H A R P E R", "Harper"),
         ("Sam Lloyd L L O Y D", "Sam Lloyd"), ("It's Nguyen N G U Y E N", "Nguyen"), ("Maria Diaz D I A Z", "Maria Diaz"),
         ("Sam Lee S A M L E E", "Sam Lee"), ("Daniel P E A R S O N", "Daniel Pearson")]
WAYS = [("Lloyd, double L O Y D", "Lloyd"), ("Sam Lee, L for Lima, E for echo, E for echo", "Sam Lee"), ("Diaz, D as in David, I, A, Z", "Diaz"),
        ("Daniel Harpur, D A N I E L H A R P E R", "Daniel Harper"), ("Sean O'Brien, O B R I E N", "Sean O'Brien"), ("Li, L I", "Li")]


@pytest.mark.parametrize("words, name", NAMES + WAYS)
def test_a_name_spelled_without_a_block_is_taken_at_once(words, name):
    s = at_name()
    s, out = run([{"t": 40, "in": "prompt", "text": words + ".", "last": False}, {"t": 41, "in": "prompt", "text": words + ".", "last": True}], until=46, session=s)
    assert (s.call.stage, s.call.name) == ("dob", name), texts(out)
    assert len([h for h in texts(out) if "date of birth" in h]) == 1


@pytest.mark.parametrize("gap", [3.0, 8.0, 15.0, 40.0])
@pytest.mark.parametrize("words, name", NAMES)
def test_a_block_after_any_letter_loses_none(words, name, gap):
    for cut in cuts(words):
        s, heard, on = blocked_at(at_name, words, cut, gap)
        assert (s.call.stage, s.call.name) == ("dob", name), (cut, heard)
        assert not [h for h in heard if "missed" in h or "You asked" in h or "patient's name" in h], (cut, heard)
        s.handle(p("the third of March nineteen eighty five"), on + 20)
        assert s.call.stage == "confirm_dob" and s.call.dob_options[0].value.year == 1985


@pytest.mark.parametrize("gap", [4.0, 8.0, 20.0])
@pytest.mark.parametrize("words, name", [("Harper H A R P E R", "Harper"), ("Sam Lee L E E", "Sam Lee"), ("Maria M A R I A", "Maria"), ("Anna A N N A", "Anna")])
def test_a_block_after_every_letter(words, name, gap):
    evs = [{"t": 40 + i * gap, "in": "prompt", "text": w + ".", "last": True} for i, w in enumerate(words.split())]
    s, out = run(evs, until=evs[-1]["t"] + 20, session=at_name())
    assert (s.call.stage, s.call.name) == ("dob", name), texts(out)
    assert not [h for h in texts(out) if "missed" in h]


@pytest.mark.parametrize("gap", [3.0, 8.0, 15.0])
def test_a_place_without_a_date_never_reads_the_letters_back_as_a_request(gap):
    words = "Daniel Harper H A R P E R"
    for cut in cuts(words):
        s, heard, _ = blocked_at(at_landlord_name, words, cut, gap)
        assert s.call.name == "Daniel Harper" and s.call.requests == [] and not [h for h in heard if "You asked" in h], (cut, heard)


def test_a_spelling_that_stops_is_answered_after_six_seconds():
    s, out = run([{"t": 40, "in": "prompt", "text": "Danielle, D A N I E L.", "last": True}], until=50, session=at_name())
    assert s.call.name == "Daniel"             # the letters correct what the recogniser heard
    assert [t for t, m in out if "date of birth" in m.get("token", "")] == [46.0]


@pytest.mark.parametrize("words", ["the t h.", "p p p", "s s s", "My name is D d d", "It's the th", "I w I", "I need a", "It's a b", "D", "My name is"])
def test_a_stammer_is_still_waited_on(words):
    s, out = run([{"t": 40, "in": "prompt", "text": words, "last": True}], until=45, session=at_name())
    assert s.call.stage == "name" and not texts(out), texts(out)


def test_letters_elsewhere_are_not_a_name():
    assert looks_unfinished("i w i") and looks_unfinished("a b a")
    assert letters_only("i") == letters_only("p p p") == letters_only("t h t h") == letters_only("Anna") == ""
    assert as_letters("double four") == "double four" and spelled_name("daniel j") == "daniel j"
    s = at_dob()
    s.handle(p("E."), 50)                      # the name was not spelled: this is no part of it
    assert s.call.name == "Sam Lee"
    s = at_dob()
    assert "1985" in said(s.handle(p("the third of March nineteen eighty five"), 50))[0]


def test_a_request_with_letters_in_it_keeps_its_words():
    s = at_landlord_name()
    s.handle(p("Sam Lee, L E E."), 40)
    assert s.call.name == "Sam Lee" and "vitamin d for diabetes" in said(s.handle(p("Can I get vitamin D for diabetes?"), 60))[0]


# What Deepgram wrote on a real phone call to a test copy, 26.12 (scripts of the call are ours, the caller is Polly).
CALLED = [("Sam Lee. L e e.", "Sam Lee"), ("A. N n. A", "Anna"), ("Lloyd. Double l, o y d", "Lloyd"), ("Diaz. D as in David, I a, z.", "Diaz")]


@pytest.mark.parametrize("words, name", CALLED)
def test_a_name_as_the_phone_recogniser_wrote_it(words, name):
    s, out = run([{"t": 40, "in": "prompt", "text": words, "last": True}], until=47, session=at_name())
    assert (s.call.stage, s.call.name) == ("dob", name), texts(out)


@pytest.mark.parametrize("gap", [3.0, 11.6, 30.0])
def test_a_last_letter_heard_as_a_word_is_that_letter(gap):
    """The real call: "Maria. M a r. I" [9 s] "Hey." """
    s, out = run([{"t": 40, "in": "prompt", "text": "Maria. M a r. I", "last": True}, {"t": 40 + gap, "in": "prompt", "text": "Hey.", "last": True}],
                 until=60 + gap, session=at_name())
    assert (s.call.stage, s.call.name) == ("dob", "Maria"), texts(out)
    assert "1985" in said(s.handle(p("The 03/03/1985."), 80 + gap))[0]


def test_only_the_letter_that_comes_next():
    assert next_letters("harper h a r p e", "Are.") == "r" and next_letters("harper h a r p", "E are.") == "e r"
    assert next_letters("maria m a r i", "Hi.") == next_letters("maria", "Hey.") == next_letters("maria m a r i a", "Hey.") == ""
    assert next_letters("i need an appointment", "Hey.") == next_letters("", "Hey.") == ""
    s = at_dob()
    s, _ = run([{"t": 50, "in": "prompt", "text": "Hey.", "last": True}], until=55, session=s)
    assert s.call.name == "Sam Lee" and s.call.stage == "dob"
