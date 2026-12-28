"""What got done has to be what the caller rang for.

A real call on 27.12: "I'd like to order my repeat prescription", said to the practice doctor, ended on "I've
got you down for ten forty tomorrow". Any request did, and "my dad passed away" got a new bank card.
fixtures/rang_for.json was written by a model that had not seen the rules: 241 openings, each with what the
caller wants. On 167 of them the old ending was the wrong one. The plain ending is never counted as wrong.
"""
import json
import pathlib

import pytest

from replay import run
from test_care import texts
from test_half import at_reason, blocked
from tyt.outcome import OUTCOMES, wants
from tyt.receptionist import SCENARIOS, check_wording

SAID = json.loads((pathlib.Path(__file__).parent / "fixtures" / "rang_for.json").read_text())
OWN = {"doctor": "book", "pharmacy": "order", "bank": "card"}
KEY = {"pharmacy": "1", "doctor": "2", "bank": "3"}
APPOINTMENT = "I've got you down for ten forty tomorrow with Doctor Shah."


def ending(place, *why, caller="+447700900123", evs=None):
    """The whole call; -> (the line that says what got done, the debrief, session)"""
    s = at_reason(KEY[place], caller)
    evs = evs or [{"t": 40 + 10 * i, "in": "prompt", "text": w, "last": True} for i, w in enumerate(why)]
    t = evs[-1]["t"] + 10
    evs += [{"t": t + 10 * i, "in": "prompt", "text": w, "last": True}
            for i, w in enumerate(("Sam Lee.", "The third of March nineteen eighty five.", "Yes, it is.", "No, that's all, thank you."))]
    s, out = run(evs, until=t + 34, session=s)
    heard = texts(out)
    return next(x for x in heard if x.endswith("Anything else?")), heard[-1], s


def test_no_request_is_told_something_else_was_done():
    got = [(x["wants"], wants(x["place"], x["said"]) or OWN[x["place"]], x) for x in SAID]
    wrong = [x for want, g, x in got if g not in (want, "other")]
    assert not wrong, wrong
    assert sum(want == g for want, g, _ in got) >= 130      # and more than half are answered by name


@pytest.mark.parametrize("place, said, done, task", [
    ("doctor", "I need an appointment, please.", APPOINTMENT, "You booked an appointment."),
    ("doctor", "I need to cancel my appointment.", "That's cancelled for you.", "You cancelled your appointment."),
    ("doctor", "Can I move my appointment to next week?", "I've moved you to ten forty tomorrow with Doctor Shah.", "You moved your appointment."),
    ("doctor", "I'd like to order my repeat please.", "That's gone through. It'll be at the pharmacy on Thursday after two.", "You ordered your repeat prescription."),
    ("doctor", "I'm ringing for my test results.", "Thank you. I've passed that on, and someone will get back to you today.", "You got your request through."),
    ("pharmacy", "I'd like to order my repeat prescription.", "That's all ordered. It'll be ready to collect on Thursday after two.", "You ordered your repeat prescription."),
    ("pharmacy", "Is my prescription ready?", "Yes, that's ready. You can collect it any time before six.", "You asked about your prescription."),
    ("bank", "I've lost my card.", "Thanks, you're verified. I've ordered the new card, it'll arrive in three to five days.", "You got through security and ordered a card."),
    ("bank", "It's about my dad. He passed away in November.", "Thanks, you're verified. I've passed that on, and someone will get back to you today.",
     "You got through security and got your request through.")])
def test_the_whole_call(place, said, done, task):
    line, after, _ = ending(place, said)
    assert line == done + " Anything else?" and after.startswith(f"That's the end of the practice call. {task} ")


def test_american_words():
    assert ending("pharmacy", "Is my prescription ready?", caller="+15551234567")[0].startswith("Yes, that's ready. You can pick it up")
    assert "You ordered your prescription refill." in ending("doctor", "I need a refill on my inhaler.", caller="+15551234567")[1]


@pytest.mark.parametrize("words, done", [("I need to cancel my appointment on Thursday", "That's cancelled for you."),
                                         ("I'm ringing about my test results", "Thank you. I've passed that on")])
@pytest.mark.parametrize("gap", [3, 9, 14])
def test_a_block_after_any_word_does_not_book_anything(words, done, gap):
    for cut in range(1, len(words.split())):
        line, _, _ = ending("doctor", evs=blocked(words, cut, gap)[0])
        assert not line.startswith(APPOINTMENT), (cut, line)
        assert line.startswith((done, "Thank you. I've passed that on")), (cut, line)


@pytest.mark.parametrize("said", ["Hello.", "Hi, it's Sam Lee.", "Appointment, please.", "Doctor's appointment."])
def test_with_nothing_asked_the_menu_decides(said):
    assert wants("doctor", said) is None


def test_every_ending_is_wording_the_line_may_use():
    for place, kinds in OUTCOMES.items():
        for o in kinds.values():
            for line in (o.done, o.busy, o.us, o.task, o.us_task):
                assert not check_wording(line) and len(line.split()) <= 20, line
        assert place in SCENARIOS
