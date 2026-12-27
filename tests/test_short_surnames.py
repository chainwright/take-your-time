"""A name with no vowel in it is a name (judge, 27.12). "My name is Daniel Ng." ended on two letters without a
vowel, was taken for a stammered sound, and was held without end; "That's it" did not help at that question."""
import pytest

from replay import run
from test_care import texts
from test_half import at_name, standing
from test_loop import p
from tyt.floor import NUDGE_2_ALL


@pytest.mark.parametrize("words,name", [("My name is Daniel Ng.", "Daniel Ng"), ("It's Mei Ng", "Mei Ng"), ("Daniel Srb.", "Daniel Srb"), ("Jan Krk", "Jan Krk"),
                                        ("My name is Ng.", "Ng"), ("Ng.", "Ng"), ("It's TJ.", "Tj"), ("N N Ng", "Ng"), ("Daniel Ng, N G.", "Daniel Ng")])
def test_it_is_answered(words, name):
    s, out = run(standing(words, 40), until=48, session=at_name())
    assert s.call.name == name and s.call.stage == "dob" and len(texts(out)) == 1, (s.call.name, texts(out))


def test_the_surname_after_the_next_question():
    s = at_name()
    s, out = run(standing("Daniel.", 40, 2) + standing("Ng.", 55, 2), until=66, session=s)
    assert s.call.name == "Daniel Ng" and s.call.stage == "dob" and "missed" not in " ".join(texts(out)), texts(out)


@pytest.mark.parametrize("words", ["My name is D", "My name is Daniel Sm", "My name is Daniel H", "The th", "Daniel Br", "It's Str", "My name is Kh", "My name is Daniel Mmm", "My name is"])
def test_the_first_sound_of_a_name_is_still_held(words):
    s, out = run(standing(words, 40), until=54, session=at_name())
    assert texts(out) == [] and s.call.stage == "name"


def test_and_there_is_a_way_out_of_that_wait():
    s, out = run(standing("My name is Daniel S.", 40), until=92, session=at_name())
    assert texts(out)[-1] == NUDGE_2_ALL
    s, out = run(standing("That's it.", 95, 2), until=100, session=s)
    assert s.call.name == "Daniel S" and s.call.stage == "dob"
    s, out = run(standing("My name is", 40) + standing("That's it.", 50, 2), until=54, session=at_name())
    assert s.call.name != "My Name Is"
