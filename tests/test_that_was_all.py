"""A whole sentence the line took for half of one, and what the caller can do about it.

Rules cannot hear every sentence that ends on a small word: "Has the gas man been in?" and "Whose name is
the tenancy in?" were held without end. "Hello?" and "That's it." were then glued to the question ("You
asked: has the gas man been in hello"), "Are you there?" lost it, and asking again changed nothing. Now
the caller can say that it was everything, and hears how to. Nothing is said into a block for this.
"""
import json
from pathlib import Path

import pytest

from replay import run
from test_care import texts
from test_half import at_name, at_reason
from test_rest_of_the_answer import at_anything_else, at_landlord_name
from tyt.floor import ALL_OF_IT, NUDGE_1, NUDGE_2_ALL
from tyt.session import _closes

HELD = ["Has the gas man been in?", "Whose name is the tenancy in?", "Honestly, it's nothing to worry about.", "Is it too late to sign up for?"]
ALL = ["That's it.", "That's all.", "Yes, that's it.", "That's my question.", "That was the question.", "I'm done.", "I've finished.", "No, that's everything.", "That's all, thanks.", "That's all I wanted.", "Sorry, that's it."]
THERE = ["Hello?", "Hello? Hello?", "Are you there?", "Are you still there?", "Can you hear me?", "Did you hear me?", "Did you get that?", "Hello, is anyone there?", "Sorry, did you hear that?"]


def say(t, text):
    return {"t": t, "in": "prompt", "text": text, "last": True}


def play(make, *said, until):
    return run([say(t, x) for t, x in said], until=until, session=make())


def answered(q):
    return f"You asked: {q[0].lower()}{q[1:-1]}.".replace(",", "")


@pytest.mark.parametrize("words", ALL)
@pytest.mark.parametrize("q", HELD)
def test_that_was_all_of_it(q, words):
    s, out = play(at_anything_else, (40, q), (60, words), until=66)
    assert texts(out)[0] == NUDGE_1 and texts(out)[1].startswith(answered(q)), texts(out)
    s, out = play(at_reason, (40, q), (46, words), until=52)        # before any "I'm still here"
    assert s.call.stage == "name", texts(out)


@pytest.mark.parametrize("words", THERE)
@pytest.mark.parametrize("q", HELD)
def test_is_anyone_there(q, words):
    for yes in ("That's it.", "Yes.", "Yes, it was."):
        s, out = play(at_anything_else, (40, q), (60, words), (66, yes), until=70)
        assert texts(out)[:2] == [NUDGE_1, ALL_OF_IT] and texts(out)[2].startswith(answered(q)), texts(out)


@pytest.mark.parametrize("q", HELD)
def test_the_same_words_again_are_not_spoken_into(q):
    s, out = play(at_anything_else, (40, q), (50, q), until=64)
    assert texts(out) == [], "a stammered restart may be going on"
    s, out = play(at_anything_else, (40, q), (50, q), (72, "Yes."), until=76)
    assert texts(out)[0] == ALL_OF_IT and texts(out)[1].startswith(answered(q)), texts(out)


def test_long_quiet_says_how_to_finish():
    s, out = play(at_anything_else, (40, HELD[0]), until=100)
    assert texts(out) == [NUDGE_1, NUDGE_2_ALL]
    s, out = play(at_anything_else, (40, HELD[0]), (100, "Yes."), until=104)
    assert texts(out)[2].startswith(answered(HELD[0])), texts(out)


@pytest.mark.parametrize("sound", ["Well.", "So.", "Yes.", "Yeah.", "Um.", "I need an appointment for"])
def test_a_sound_on_the_way_to_the_next_word(sound):
    s, out = play(at_anything_else, (40, "I need an appointment for"), (50, sound), (60, "my son."), until=66)
    assert len(texts(out)) == 1 and "appointment for your son" in texts(out)[0], texts(out)


def test_no_means_wait_and_the_rest_joins():
    s, out = play(at_anything_else, (40, "I need an appointment for"), (60, "Hello?"), (66, "No."), (74, "my son."), until=80)
    assert texts(out)[:2] == [NUDGE_1, ALL_OF_IT] and "appointment for your son" in texts(out)[2] and len(texts(out)) == 3, texts(out)


@pytest.mark.parametrize("first,rest,want", [("The pharmacy is on the", "right", "right"), ("I'd like a word with whoever said", "hello to my son", "hello to your son"),
                                             ("I need it on Friday and", "that's all I can do", "all you can do")])
def test_these_words_can_also_be_the_rest(first, rest, want):
    s, out = play(at_anything_else, (40, first), (50, rest), until=60)
    assert want in " ".join(texts(out)), texts(out)


@pytest.mark.parametrize("words", ["Hello?", "That's it.", "Are you there?"])
def test_a_name_and_a_date_keep_their_own_ways(words):
    s, out = play(at_name, (40, "It's for my"), (50, words), until=58)
    assert ALL_OF_IT not in texts(out)


def test_care_words_come_first():
    s, out = play(at_reason, (40, "I wish I"), (50, "was dead"), (54, "that's it"), until=60)
    assert ALL_OF_IT not in texts(out) and s.stage != "call", (s.stage, texts(out))
    s, out = play(at_reason, (40, "I can't"), (44, "Hello?"), until=60)
    assert ALL_OF_IT not in texts(out), texts(out)


@pytest.mark.parametrize("words", ["hey", "a", "that", "it", "is it", "that is", "well I", "so I can", "yes it's for my son", "can you hear", "that's the one", "that's it's", "there"])
def test_more_words_are_more_words(words):
    assert _closes(words) in (None, "yes")


# 120 whole sentences and 120 beginnings, every one ending on a small word, written by a model that had not
# seen the rules. The rules alone leave 31 of the 120 whole ones waiting; saying so ends the wait for all.
UNSEEN = json.loads((Path(__file__).parents[1] / "bench/small_word_endings_unseen.json").read_text())


@pytest.mark.parametrize("part", range(6))
def test_no_whole_sentence_waits_for_ever(part):
    for q in UNSEEN["whole"][part::6]:
        s, out = play(at_reason, (40, q), (62, "That's it."), until=70)
        assert s.call.stage != "reason" or s.stage != "call", (q, texts(out))


@pytest.mark.parametrize("part", range(6))
def test_no_beginning_is_spoken_into(part):
    spoken = []
    for q in UNSEEN["half"][part::6]:
        s, out = play(at_anything_else, (40, q), (50, q), until=64)
        spoken += [q] if texts(out) else []
    assert len(spoken) <= 4, spoken
