"""What follows a block and starts with "and".

"I need a repeat prescription" [block] "and stamps", said after "What's the patient's name?", became the
name "And Stamps", and the date of birth was asked for next. "And this is Sofia Rossi", which is a name,
was asked for again. "Can I come in" [block] "and see the nurse" was read back as two requests.
fixtures/and_pairs.json was written by a model that had not seen the rules: 95 single requests, 95 pairs of
requests, 40 names. The shares below are what the line does on it, not what it should do.
"""
import json
import pathlib

import pytest

from replay import run
from test_care import texts
from test_half import at_name, at_reason
from test_rest_of_the_answer import at_anything_else, at_dob

PAIRS = json.loads((pathlib.Path(__file__).parent / "fixtures" / "and_pairs.json").read_text())
ASKS = ("can", "could", "would", "will", "do", "does", "is", "are", "may", "what", "how", "where", "when")
QUESTION = "Okay. What's the patient's name?"


def say(make, *words, step=12.0):
    evs = [{"t": 40 + step * i, "in": "prompt", "text": w, "last": True} for i, w in enumerate(words)]
    s, out = run(evs, until=40 + step * len(words) - 1, session=make())
    return s, texts(out)


def both(pair):
    first, then = pair
    mark = "?" if first.split()[0].lower() in ASKS else "."
    return first.rstrip(".?") + mark, then[0].upper() + then[1:].rstrip(".?") + "."


@pytest.mark.parametrize("pair", PAIRS["same"] + PAIRS["new"], ids=lambda p: p[1])
def test_what_is_added_is_never_the_name(pair):
    s, _ = say(at_reason, *both(pair))
    assert s.call.stage == "name" and not s.call.name


@pytest.mark.parametrize("said, name", PAIRS["names"])
def test_a_name_that_starts_with_and_is_asked_for_once(said, name):
    s, _ = say(at_name, said + ".")
    assert s.call.stage == "dob" and s.call.name.lower() == name.lower().replace("-", " ")


@pytest.mark.parametrize("said", ["For Omar Haddad.", "It's for Sam Lee.", "That's Sam Lee.", "And Sam Lee.", "Oh, and it's Maria de la Cruz.", "It's for Sarah Jones."])
def test_only_the_name_is_kept(said):
    s, _ = say(at_name, said)
    assert s.call.stage == "dob" and s.call.name in ("Omar Haddad", "Sam Lee", "Maria De La Cruz", "Sarah Jones")


def test_two_things_added_one_after_the_other():
    s, heard = say(at_reason, "I need a repeat prescription.", "And stamps.", "And a sick note.", "Sam Lee.")
    assert s.call.name == "Sam Lee" and heard[:3] == [QUESTION] * 3 and heard[3].startswith("And the date of birth?")


def test_the_third_one_is_taken_and_the_call_moves_on():
    s, _ = say(at_reason, "I need a repeat prescription.", "And stamps.", "And a sick note.", "And a letter.")
    assert s.call.stage == "dob"


def test_nothing_was_missed_at_the_date():
    s, heard = say(at_dob, "And stamps.", "The third of March nineteen eighty five.")
    assert heard[0].startswith("And the date of birth?") and s.call.stage == "confirm_dob"


def test_one_request_stays_one_and_two_stay_two():
    ones = [len(say(at_anything_else, *both(p))[0].call.requests) for p in PAIRS["same"]]
    twos = [len(say(at_anything_else, *both(p))[0].call.requests) for p in PAIRS["new"]]
    assert ones.count(1) >= 83 and twos.count(2) >= 89, (ones.count(1), twos.count(2))


@pytest.mark.parametrize("first, then, req", [
    ("Can I come in?", "And see the nurse.", "can you come in and see the nurse"), ("Could you ask the doctor?", "And let me know.", "could we ask the doctor and let you know"),
    ("Can you print it?", "And then post it to me.", "can we print it and then post it to you")])
def test_it_is_read_back_whole(first, then, req):
    s, heard = say(at_anything_else, first, then)
    assert s.call.requests == [req] and heard[-1].startswith(f"So you asked: {req}.")
