"""The first answer of the call. Until 27.12 the first listed word won: "The second one." rang the pharmacy,
"Not the bank, the doctor." the bank, "I don't know which one to pick." the pharmacy. On 480 phrases from a
model that had not seen the rules, the wrong call started 90 times and a call nobody had chosen 72 times.
"""
import json
from pathlib import Path

import pytest

from test_loop import key, p
from test_rest_at_the_coach import TODAY, at_menu, go
from tyt import own
from tyt.menu import choose
from tyt.session import MENU_PROMPT, Session

LISTS = json.loads((Path(__file__).parent / "fixtures" / "at_the_menu.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("words, want", LISTS["seen"] + LISTS["held_back"])
def test_no_call_starts_that_was_not_asked_for(words, want):
    """Asking again is allowed; the wrong call is not."""
    assert (choose(words).key or "none") in (want, "none")


def test_most_choices_are_taken_the_first_time():
    chosen = [(w, k) for w, k in LISTS["seen"] + LISTS["held_back"] if k != "none"]
    assert sum(choose(w).key == k for w, k in chosen) >= 0.88 * len(chosen)


@pytest.mark.parametrize("words, want", [
    ("The second one.", "doctor"), ("The third one.", "bank"), ("The last one.", "own"), ("The first one.", "pharmacy"), ("The one for doctors.", "doctor"),
    ("The doctor's.", "doctor"), ("The GP's.", "doctor"), ("The surgery.", "doctor"), ("Drugstore.", "pharmacy"), ("One.", "pharmacy"), ("Two, please.", "doctor"), ("Three.", "bank"), ("Four.", "own"),
    ("One, please.", "pharmacy"), ("Number two.", "doctor"), ("Something else.", "own"), ("My own call.", "own"), ("Not the bank, the doctor.", "doctor"), ("Bank, no, sorry, doctor.", "doctor"),
    ("I have an appointment with my landlord.", "own"), ("I need to phone my brother-in-law.", "own"), ("I need to ring my doctor.", "doctor"), ("I don't know, the doctor, I suppose.", "doctor"),
    ("Can we do the bank?", "bank"), ("I need an appointment.", "doctor"), ("My prescription.", "pharmacy"),
    ("I don't know which one to pick.", None), ("Which one is the shortest?", None), ("One moment.", None), ("Give me one second.", None), ("No one.", None), ("What was number three?", None),
    ("What happens if I press four?", None), ("I can't choose one.", None), ("The doctor or the bank.", None), ("Not the bank or the doctor.", None), ("Is this a real person?", None), ("", None)])
def test_what_was_asked_for(words, want):
    assert choose(words).key == want


def test_a_place_named_at_the_menu_is_the_callers_own_call_already_described():
    s = at_menu()
    out = s.handle(p("My landlord, about the boiler."), 20)
    assert s.stage == "worry" and s.scenario_key == "own"
    assert out[-1]["_fill"] == "My landlord, about the boiler."


def test_and_its_second_half_after_a_block_reaches_the_model_too():
    s = at_menu()
    s.handle(p("My landlord."), 20)
    out = s.handle(p("About the boiler."), 34)
    assert s.stage == "worry" and s.worry is None and out[-1]["_fill"] == "My landlord About the boiler."


@pytest.mark.parametrize("first", [p("The bank."), key("3")])
@pytest.mark.parametrize("then, want", [("No, sorry, the doctor.", "doctor"), ("Sorry, I meant the pharmacy.", "pharmacy"), ("Wait, not the bank, the doctor.", "doctor")])
def test_a_choice_can_be_taken_back(first, then, want):
    s = at_menu()
    s.handle(first, 20)
    s.handle(p(then), 32)
    assert s.stage == "worry" and s.scenario_key == want and s.worry is None


def test_a_worry_after_the_menu_is_still_a_worry():
    s = at_menu()
    s.handle(p("The bank."), 20)
    s.handle(p("No idea, that the bank will hang up on me."), 32)
    assert s.stage == "predict" and s.scenario_key == "bank" and s.worry == "hang_up"


@pytest.mark.parametrize("gap", [3.0, 8.0, 14.0])
def test_not_the_bank_waits_for_what_it_is_instead(gap):
    s, heard, _, _ = go(at_menu, "Not the bank the doctor", 3, gap)
    assert s.scenario_key == "doctor" and not [h for h in heard if h == MENU_PROMPT]


@pytest.mark.parametrize("words, place", [("My landlord about my bank details", "general"), ("No, not the bank, I want to call my insurance company", "general"),
                                          ("the dentist to move Thursday's appointment", "doctor"), ("my bank about the insurance", "bank")])
def test_without_the_model_the_nearest_call_is_not_one_they_turned_down(words, place):
    assert own.nearest(words).key == place


def test_having_rung_the_doctor_is_not_asking_to_practise_it():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1", "from": "+15551234567"}, 0)
    s.stage = "real_call"
    s.handle(p("Yes, I rang the doctor yesterday."), 20)
    assert s.real_call == "yes" and s.stage == "menu" and s.scenario_key != "doctor"
