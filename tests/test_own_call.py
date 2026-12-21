"""Your own call: menu 4, the caller's words, the model's scenario, and every way round it."""
from datetime import date

from tyt.receptionist import SCENARIOS, Call, Scenario

TODAY = date(2026, 12, 11)

LANDLORD = Scenario(
    key="own", place="Oak Lettings",
    greeting="Oak Lettings, Sam speaking. How can I help?",
    ask_name="Sure, I can sort that. What's your name?",
    ask_dob="",
    done="Okay, I've booked a plumber to look at the boiler tomorrow morning.",
    task="you got the boiler repair booked",
    busy={"greeting": "Oak Lettings, go ahead.", "ask_name": "Name?",
          "done": "Plumber booked, tomorrow morning."},
    needs_dob=False,
)


# ---------------------------------------------------------------- the receptionist without a date of birth

def test_a_place_that_needs_no_date_of_birth_goes_from_name_to_done():
    c = Call(LANDLORD, today=TODAY)
    assert c.opening() == LANDLORD.greeting
    assert c.hear("my boiler has stopped working") == LANDLORD.ask_name
    out = c.hear("Sam Lee")
    assert out == LANDLORD.done + " Anything else?" and c.stage == "done"
    assert c.name == "Sam Lee" and c.dob is None
    assert c.hear("no thanks") == "No problem. Have a good day." and c.stage == "over"


def test_without_a_date_of_birth_a_name_said_up_front_ends_the_call_at_once():
    c = Call(LANDLORD, today=TODAY)
    out = c.hear("Hi, my name is Sam Lee and my boiler is broken, born the first of May 1990")
    assert out == LANDLORD.done + " Anything else?"
    assert c.dob_options == []                      # a date nobody asked for is not read back


def test_built_in_calls_still_ask_for_the_date_of_birth():
    assert all(s.needs_dob for s in SCENARIOS.values())
    c = Call(SCENARIOS["pharmacy"], today=TODAY)
    c.hear("repeat prescription")
    assert "date of birth" in c.hear("Sam Lee") and c.stage == "dob"


def test_level_two_without_a_date_of_birth_uses_the_busy_lines():
    c = Call(LANDLORD, today=TODAY, level=2)
    assert c.opening() == "Oak Lettings, go ahead."
    assert c.hear("the boiler") == "Name?"
    assert c.hear("Sam Lee") == "Plumber booked, tomorrow morning. Anything else?"
