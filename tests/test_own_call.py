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


# ---------------------------------------------------------------- tyt/own.py: rails, words, fallbacks
import asyncio  # noqa: E402
import copy  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402

import pytest  # noqa: E402

from tyt import own  # noqa: E402

DENTIST = {
    "ok": True, "place": "Smile Dental", "needs_dob": True,
    "greeting": "Good morning, Smile Dental. How can I help?",
    "ask_name": "I can help with that. What's your name, please?",
    "ask_dob": "Thanks. And your date of birth?",
    "done": "Done. I've moved you to Friday at ten with Doctor Ahmed.",
    "task": "You moved your dentist appointment.",
    "busy": {"greeting": "Smile Dental, go ahead.", "ask_name": "Name, please?",
             "ask_dob": "Date of birth?", "done": "Moved. Friday at ten."},
}


def _with(**kw):
    d = copy.deepcopy(DENTIST)
    for k, v in kw.items():
        if k.startswith("busy_"):
            d["busy"][k[5:]] = v
        else:
            d[k] = v
    return d


def test_a_good_scenario_is_taken_as_written():
    s = own.parse(json.dumps(DENTIST))
    assert s.key == "own" and s.place == "Smile Dental" and s.needs_dob
    assert s.greeting == DENTIST["greeting"] and s.done == DENTIST["done"]
    assert s.task == "you moved your dentist appointment"          # said after "That's the end of…"
    assert s.busy["greeting"] == "Smile Dental, go ahead."


def test_no_date_of_birth_place_may_leave_that_line_empty():
    d = _with(needs_dob=False, ask_dob="", busy_ask_dob="", place="Oak Lettings",
              greeting="Oak Lettings, how can I help?", task="you got the boiler fixed")
    s = own.scenario_from(d)
    assert s and not s.needs_dob and "ask_dob" not in s.busy


@pytest.mark.parametrize("bad", [
    _with(greeting="word " * 21),                                         # over 20 words
    _with(ask_name="No rush, just relax. What's your name?"),             # banned wording
    _with(busy_done="Well done, all sorted."),                            # banned wording, level 2 too
    _with(ask_name="What's your name and address?"),                      # the rails can't hear an address
    _with(ask_dob="And your date of birth and phone number?"),
    _with(greeting="Smile Dental, can I take your name?"),                # the name comes after the reason
    _with(done="All moved. Is there anything else?"),                     # the line adds "Anything else?"
    _with(done="Moved, and I guarantee a refund if Doctor Ahmed is late."),   # nothing past the call
    _with(task="moved the appointment"),                                  # not "you ..."
    _with(ask_dob="Thanks."),                                             # asks no date of birth
    _with(greeting="Smile Dental \U0001F600 how can I help?"),           # not plain spoken English
    _with(greeting="Smile Dental. *How* can I help?"),
    _with(place="The Very Long Name Of A Dental Practice Here"),
    _with(ok=False),
    _with(needs_dob="yes"),
    {k: v for k, v in DENTIST.items() if k != "busy"},
    _with(extra="field"),
])
def test_anything_that_breaks_a_rail_is_refused(bad):
    assert own.scenario_from(bad) is None


def test_text_that_is_not_json_is_refused():
    assert own.parse("Sure! Here is your scenario: {") is None
    assert own.parse("") is None
    assert own.parse("[1, 2]") is None


def test_refusal_reason_is_logged_but_never_the_words(caplog):
    caplog.set_level(logging.WARNING, "tyt.own")
    own.scenario_from(_with(ask_name="What is your name and postcode, Mrs Okafor?"))
    assert "ask_name" in caplog.text and "Okafor" not in caplog.text


@pytest.mark.parametrize("said,key", [
    ("the dentist to move Thursday's appointment", "doctor"),
    ("my GP surgery about test results", "doctor"),
    ("the chemist about my prescription", "pharmacy"),
    ("the bank, my card was swallowed", "bank"),
    ("the council about my bin", "general"),
    ("my landlord about the boiler", "general"),
])
def test_the_nearest_built_in_call_comes_from_the_callers_own_words(said, key):
    assert own.nearest(said).key == key
    assert own.nearest(said).needs_dob is (key != "general")


def test_the_general_front_desk_takes_a_message_and_asks_no_date_of_birth():
    g = own.GENERAL
    assert g.greeting == "Hello, how can I help?" and not g.needs_dob
    assert g.done == "Okay, I've passed that on. Someone will get back to you today."
    for line in [g.greeting, g.ask_name, g.done, g.task, *g.busy.values()]:
        assert not own.check_wording(line)


@pytest.mark.parametrize("said", [
    "I need an ambulance", "my dad's collapsed", "my dad collapsed", "nine nine nine", "999",
    "call 911", "the police, someone broke in", "there's a fire in the kitchen", "someone is hurt",
    "my friend took an overdose", "he's not breathing", "it's an emergency", "s s someone is b badly hurt",
    "my sister is talking about suicide", "my son is self-harming",
])
def test_emergencies_are_caught_by_plain_words(said):
    assert own.urgent(said)


@pytest.mark.parametrize("said", [
    "the dentist to move Thursday's appointment", "an emergency appointment at the dentist",
    "my gums are bleeding, the dentist", "the landlord, the ceiling collapsed", "the police on 101 about noise",
    "the council about a fire alarm service", "my landlord about the boiler", "the GP about my hurt knee",
])
def test_ordinary_calls_are_not_taken_for_emergencies(said):
    assert not own.urgent(said)


def test_words_that_name_no_call_are_not_usable():
    for said in ["um", "I I don't know", "someone", "my own call", "not sure", ""]:
        assert not own.usable(said), said
    for said in ["the dentist", "council", "my landlord about the boiler"]:
        assert own.usable(said), said


# ---------------------------------------------------------------- the model call, without the network

@pytest.fixture
def filler(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-used")
    return own.ClaudeFiller(timeout_s=0.05)


def test_filler_returns_the_validated_scenario(filler):
    async def ask(said):
        return json.dumps(DENTIST)
    filler._ask = ask
    s = asyncio.run(filler.fill("the dentist to move Thursday's appointment"))
    assert s.place == "Smile Dental"


def test_filler_timeout_gives_none(filler):
    async def ask(said):
        await asyncio.sleep(1)
        return json.dumps(DENTIST)
    filler._ask = ask
    assert asyncio.run(filler.fill("the dentist")) is None


def test_filler_api_error_and_any_other_error_give_none(filler):
    import anthropic
    import httpx2

    async def api_error(said):
        raise anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.invalid"))

    async def broken(said):
        raise KeyError("x")
    for ask in (api_error, broken):
        filler._ask = ask
        assert asyncio.run(filler.fill("the dentist")) is None


def test_filler_invalid_json_or_failed_rail_gives_none(filler):
    for raw in ("not json", json.dumps(_with(ask_name="Relax. Name?"))):
        async def ask(said, raw=raw):
            return raw
        filler._ask = ask
        assert asyncio.run(filler.fill("the dentist")) is None


def test_the_request_asks_for_json_in_the_schema_and_a_refusal_is_no_scenario(filler):
    seen = {}

    class Block:
        type, text = "text", json.dumps(DENTIST)

    class Reply:
        stop_reason, content = "end_turn", [Block()]

    class Messages:
        async def create(self, **kw):
            seen.update(kw)
            return Reply()

    filler.client = type("C", (), {"beta": type("B", (), {"messages": Messages()})()})()
    filler.timeout_s = 5.0
    s = asyncio.run(filler.fill("the dentist to move Thursday's appointment"))
    assert s and s.place == "Smile Dental"
    assert seen["output_config"]["format"] == {"type": "json_schema", "schema": own.SCHEMA}
    assert "the dentist to move Thursday's appointment" in seen["messages"][0]["content"]
    Reply.stop_reason = "refusal"
    assert asyncio.run(filler.fill("the dentist")) is None
