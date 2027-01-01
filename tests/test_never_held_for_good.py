"""Whatever a caller has said before, a plain answer moves the call on.

Random callers (01.01.2027) found the one way to be held for good: "nineteen eighty", "Is that the whole year?",
"The eleventh of May 1985." Read together the two are no date, so the line went on waiting, and every further answer
met "I'm here. If that was everything, say: that's it." The same for a caller really born in 1980 who just said the
date again, and for a name said over a year.
"""
import random
from datetime import date

import pytest

from tyt.session import Session

FULL = "the eleventh of May nineteen eighty"


def caller(upto="dob"):
    """-> (session, say, lines): a pharmacy call, standing at the name or the date of birth."""
    s, lines, clock = Session(today=date(2027, 1, 1), memory=None), [], [0.0]

    def wait(seconds):
        end = clock[0] + seconds
        while clock[0] < end:
            clock[0] += 0.25
            lines.extend(m["token"] for m in s.tick(clock[0]) if m["type"] == "text")

    def say(words, after=10.0):
        wait(after)
        msg = {"type": "dtmf", "digit": words} if len(words) == 1 else {"type": "prompt", "voicePrompt": words, "last": True}
        lines.extend(m["token"] for m in s.handle(msg, clock[0]) if m["type"] == "text")

    s.handle({"type": "setup", "callSid": "CA1", "from": "+12025550143"}, 0.0)
    for answer in ("1", "#", "#", "repeat prescription") + (("Sam Lee",) if upto == "dob" else ()):
        say(answer, 18.0)
    assert s.call.stage == upto
    return s, say, lines


@pytest.mark.parametrize("began", ["nineteen eighty", FULL, "May eleventh nineteen eighty", "the eleventh of May two thousand"])
@pytest.mark.parametrize("then", ["The eleventh of May 1985.", "the eleventh of May nineteen eighty five", "May 11th, 1985.", "No, May 11th, 1985."])
def test_the_date_said_whole_takes_the_place_of_the_half(began, then):
    s, say, lines = caller()
    say(began)
    say(then)
    assert s.call.stage == "confirm_dob" and lines[-1].endswith("That's May 11th, 1985?")


@pytest.mark.parametrize("then", ["nineteen eighty five", "No, 1985.", "It's 1985"])
def test_a_new_year_keeps_the_day_and_the_month(then):
    s, say, lines = caller()
    say("the eleventh of May two thousand")
    say(then)
    assert s.call.stage == "confirm_dob" and lines[-1].endswith("That's May 11th, 1985?")


@pytest.mark.parametrize("began, then, times", [("nineteen eighty", "The eleventh of May 1980.", 1), (FULL, FULL, 1), (FULL, "May 11th, 1980.", 1),
                                                (FULL, "1980", 2), (FULL, "nineteen eighty", 2)])
def test_born_in_1980_and_saying_so_is_enough(began, then, times):
    s, say, lines = caller()
    say(began)
    for _ in range(times):
        say(then)
    assert s.call.stage == "confirm_dob" and lines[-1].endswith("That's May 11th, 1980?")


def test_the_rest_of_the_year_after_a_block_is_still_the_rest_of_it():
    s, say, lines = caller()
    say(FULL)
    say("five")
    assert lines[-1].endswith("That's May 11th, 1985?")


def test_a_day_in_two_pieces_is_not_cut_to_its_second_piece():
    s, say, lines = caller()
    say("twenty")
    say("first of May 1991", 4.0)
    assert lines[-1].endswith("That's May 21st, 1991?")


def test_a_name_said_twice_over_a_year_is_the_name():
    s, say, lines = caller("name")
    say("nineteen eighty")
    say("Sam Lee.")
    say("Sam Lee.")
    assert s.call.stage == "dob" and s.call.name == "Sam Lee"


NOISE = ["um", "I", "and", "nineteen eighty", "1991", "the first of", "Ten out of ten.", "Sofia Rossi", "are you there?", "hold on", "my name is", "no", "yes", "what?",
         "it's", "nineteen", "the third of March", "HMRC.", "", "b- b- b-", "repeat prescription"]
PLAIN = {"name": "Sam Lee.", "dob": "The first of May 1991.", "confirm_dob": "Yes.", "done": "No, that's all, thanks."}


@pytest.mark.parametrize("seed", range(60))
def test_after_any_noise_plain_answers_end_the_call(seed):
    r = random.Random(seed)
    s, say, lines = caller(r.choice(["name", "dob"]))
    for _ in range(r.randint(1, 8)):
        if s.stage == "call":
            say(r.choice(NOISE), r.choice([1.0, 4.0, 8.0]))
    for _ in range(16):
        if s.stage == "stepped_out":
            say("1")
        elif s.stage == "call" and s.call.stage in PLAIN:
            say(PLAIN[s.call.stage])
    assert s.stage not in ("call", "stepped_out"), lines[-3:]


@pytest.mark.parametrize("dropped", ["nineteen", "May nineteen", "the first of", "it's the", "nineteen ninety"])
@pytest.mark.parametrize("answer", ["Yes.", "Yeah.", "yes"])
def test_half_a_word_at_the_read_back_does_not_swallow_the_yes(dropped, answer):
    s, say, lines = caller()
    say("the first of May 1991")
    assert s.call.stage == "confirm_dob"
    say(dropped, 5.0)
    for _ in range(3):
        if s.call.stage == "confirm_dob":
            say(answer)
    assert s.call.stage == "done"


def test_a_no_that_has_begun_is_not_turned_into_a_yes_at_once():
    s, say, lines = caller()
    say("the first of May 1991")
    say("No, nineteen", 5.0)
    say("Yes.")
    assert s.call.stage == "confirm_dob"
    say("Yes.")
    assert s.call.stage == "done"


def test_the_correction_still_comes_together_over_a_block():
    s, say, lines = caller()
    say("the first of May 1991")
    say("No, nineteen", 5.0)
    say("eighty six", 8.0)
    assert lines[-1].endswith("1986?")


def test_two_yeses_end_the_wait_even_after_she_asked_for_more_time():
    s, say, lines = caller()
    say("the first of May 1991")
    say("2", 3.0)                              # "two" buys two minutes without a question from the line
    say("nineteen eighty", 3.0)
    say("Yes.")
    say("Yes.")
    assert lines[-1].endswith("1980?")
