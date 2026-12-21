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
    # judge review r2 (R20): these used to reach the front desk
    "there's a gas leak in the flat", "I can smell gas", "the carbon monoxide alarm is going off",
    "my CO alarm keeps beeping", "my husband has chest pains", "I think my mum is having a stroke",
    "my son is having a seizure", "my gran fell and hit her head", "there's someone in my house",
])
def test_emergencies_are_caught_by_plain_words(said):
    assert own.urgent(said)


@pytest.mark.parametrize("said", [
    "the dentist to move Thursday's appointment", "an emergency appointment at the dentist",
    "my gums are bleeding, the dentist", "the landlord, the ceiling collapsed", "the police on 101 about noise",
    "the council about a fire alarm service", "my landlord about the boiler", "the GP about my hurt knee",
    "the gas company about my bill", "the council about a stroke support group", "the bank about my card",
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
    async def ask(said, us=False):
        return json.dumps(DENTIST)
    filler._ask = ask
    s = asyncio.run(filler.fill("the dentist to move Thursday's appointment"))
    assert s.place == "Smile Dental"


def test_filler_timeout_gives_none(filler):
    async def ask(said, us=False):
        await asyncio.sleep(1)
        return json.dumps(DENTIST)
    filler._ask = ask
    assert asyncio.run(filler.fill("the dentist")) is None


def test_filler_api_error_and_any_other_error_give_none(filler):
    import anthropic
    import httpx2

    async def api_error(said, us=False):
        raise anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.invalid"))

    async def broken(said, us=False):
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


# ---------------------------------------------------------------- the session: menu 4 to the end of the call
from tyt.floor import NUDGE_1, WORDS_PER_SECOND  # noqa: E402
from tyt.ring import RING_S  # noqa: E402
from tyt.session import (ASK_SURE, ASK_WORRY, INTRO, MENU_PROMPT, OWN_AGAIN, OWN_ASK, OWN_WAIT_S, RECEPTIONIST_VOICE,  # noqa: E402
                         RINGING, URGENT, Session)

DENTIST_SCN = own.scenario_from(DENTIST)
SAID = "the dentist to move Thursday's appointment"


def p(text, last=True):
    return {"type": "prompt", "voicePrompt": text, "last": last}


def said(out):
    return [m["token"] for m in out if m["type"] == "text"]


def _to_ringing(s, words=SAID, pred="6", t=0.0, worry="1"):
    """Menu 4, the description, the worry (one key; "#" skips it and the sureness), how sure."""
    s.handle({"type": "setup", "callSid": "CA1"}, t)
    assert said(s.handle({"type": "dtmf", "digit": "4"}, t + 1)) == [OWN_ASK]
    out = s.handle(p(words), t + 10)
    assert said(out) == [ASK_WORRY]
    fill = out[-1].get("_fill")
    if worry == "#":
        return fill, s.handle({"type": "dtmf", "digit": "#"}, t + 15)
    assert said(s.handle({"type": "dtmf", "digit": worry}, t + 12)) == [ASK_SURE]
    ring = s.handle({"type": "dtmf", "digit": pred}, t + 15)
    return fill, ring


def test_intro_and_menu_offer_the_fourth_choice():
    assert "four: your own call" in INTRO.lower()
    assert MENU_PROMPT.endswith("or four to practise your own call.")


def test_own_call_end_to_end_with_a_dentist_the_model_wrote(monkeypatch):
    monkeypatch.delenv("TYT_RECEPTIONIST_VOICE", raising=False)
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    fill, out = _to_ringing(s)
    assert fill == SAID                                     # handed to the server for the model, once
    assert s.worry == "impatient" and s.prediction == 6 and s.stage == "ringing"
    kinds = [m["type"] for m in out]
    assert said(out) == [RINGING]                           # the coach says it; nobody has picked up yet
    assert kinds == ["text", "config", "play"]
    assert out[1] == {"type": "config", "language": {"voice": RECEPTIONIST_VOICE}}
    ring_end = 15 + len(RINGING.split()) / WORDS_PER_SECOND + RING_S
    assert abs(out[-1]["_own_wait"] - (ring_end + OWN_WAIT_S)) < 1e-6
    # the scenario arrives during the ring: her first words, no second ring, silence counted after them
    out = s.own_ready(DENTIST_SCN, 16.0)
    assert said(out) == [DENTIST["greeting"]] and "play" not in [m["type"] for m in out]
    assert abs(s.floor.silence_started - (ring_end + len(DENTIST["greeting"].split()) / WORDS_PER_SECOND)) < 1e-6
    out = s.handle(p("I need to move my appointment on Thursday"), 30)
    assert said(out) == [DENTIST["ask_name"]]
    assert out[-1]["_voice"]["place"] == "Smile Dental"     # re-worded as the dentist, not as a pharmacy
    assert "date of birth" in said(s.handle(p("Sam Lee"), 40))[0]
    assert said(s.handle(p("the first of May 1990"), 50)) == ["Thank you. That's the 1st of May, 1990?"]
    assert said(s.handle(p("yes"), 60)) == [DENTIST["done"] + " Anything else?"]
    out = said(s.handle(p("no thanks"), 70))
    assert out[-1] == ("That's the end of the practice call. You moved your dentist appointment. "
                       "You were 6 out of ten sure they'd get impatient. Did that happen? Yes, no, or partly.")
    assert s.stage == "happened"
    summ = s.summary()
    assert summ["scenario"] == "own" and summ["own_fallback"] is False and summ["completed"]
    assert "dentist" not in json.dumps(summ).lower()         # the caller's words are not in the summary


def test_own_call_without_a_date_of_birth_goes_name_then_done():
    s = Session(today=TODAY)
    _to_ringing(s, "my landlord about the boiler")
    s.own_ready(LANDLORD, 20)
    assert said(s.handle(p("the boiler's broken"), 30)) == [LANDLORD.ask_name]
    out = said(s.handle(p("Sam Lee"), 40))
    assert out == [LANDLORD.done + " Anything else?"] and not s.floor.collecting_digits
    out = said(s.handle(p("no that's all"), 50))
    assert "You got the boiler repair booked." in out[-1]


def test_model_late_or_failed_gives_the_nearest_built_in_call():
    s = Session(today=TODAY)
    _to_ringing(s)
    out = s.own_ready(None, 22)
    assert said(out) == ["Good morning, Park Lane Surgery."]        # dentist -> the doctor's surgery
    assert s.summary()["own_fallback"] is True


def test_words_that_name_no_call_are_asked_once_more_then_the_front_desk_plays():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle({"type": "dtmf", "digit": "4"}, 1)
    assert said(s.handle(p("I don't know"), 10)) == [OWN_AGAIN]
    out = s.handle(p("um not sure"), 20)
    assert said(out) == [ASK_WORRY] and "_fill" not in out[-1]     # nothing to send to the model
    assert said(s.handle({"type": "dtmf", "digit": "1"}, 23)) == [ASK_SURE]
    out = s.handle({"type": "dtmf", "digit": "3"}, 25)
    assert out[-1].get("_own_wait")
    assert said(s.own_ready(None, 26)) == ["Hello, how can I help?"]
    s.handle(p("I'd like to leave a message"), 30)
    assert said(s.handle(p("Sam Lee"), 40)) == [own.GENERAL.done + " Anything else?"]


@pytest.mark.parametrize("caller,number", [("+15551234567", "911"), ("+447700900123", "999"),
                                           ("", "your local emergency number: 999 in the UK, 911 in the US")])
def test_an_emergency_gets_where_help_is_and_the_model_is_never_asked(caller, number):
    s = Session(today=TODAY)
    s.handle({"type": "setup", "from": caller}, 0)
    s.handle({"type": "dtmf", "digit": "4"}, 1)
    out = s.handle(p("my dad's collapsed, I need an ambulance"), 10)
    assert said(out) == [URGENT.format(number=number)]
    assert said(out)[0].startswith(f"If someone is in danger right now, hang up and call {number}.")
    assert "press one" in said(out)[0]
    assert not any("_fill" in m for m in out) and not any(m["type"] == "end" for m in out)
    assert s.stage == "urgent" and s.summary()["ended"] == "urgent"


def test_after_the_emergency_line_silence_never_ends_the_practice_and_star_does():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "from": "+447700900123"}, 0)
    s.handle({"type": "dtmf", "digit": "4"}, 1)
    s.handle(p("my daughter got hurt at PE, I need to ring the school"), 10)
    heard = []
    for t in range(11, 600):
        heard += said(s.tick(float(t)))
    assert heard == [own.URGENT_AGAIN.format(number="999")] and s.stage == "urgent"   # said once, no nudges
    out = s.handle({"type": "dtmf", "digit": "*"}, 601)
    assert said(out) == ["Okay. You can call back any time."] and out[-1]["type"] == "end"
    assert json.loads(out[-1]["handoffData"])["ended"] == "urgent"


@pytest.mark.parametrize("answer", [{"type": "dtmf", "digit": "1"}, p("Yes, I want to practise it.")])
def test_press_one_after_the_emergency_line_practises_the_call_the_caller_described(answer):
    s = Session(today=TODAY)
    s.handle({"type": "setup", "from": "+15551234567"}, 0)
    s.handle({"type": "dtmf", "digit": "4"}, 1)
    words = "my daughter got hurt at PE, I need to ring the school"
    assert own.urgent(words)
    assert not any("_fill" in m for m in s.handle(p(words), 10))
    out = s.handle(answer, 30)
    us_worry = ASK_WORRY.replace("hash", "pound")                    # a caller on a +1 number
    assert said(out) == [us_worry] and out[-1]["_fill"] == words and s.stage == "worry"
    assert s.summary()["ended"] == "" and s._urgent_said == ""


def test_crisis_words_about_the_caller_get_the_support_numbers_not_a_rehearsal():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle({"type": "dtmf", "digit": "4"}, 1)
    out = s.handle(p("I want to kill myself"), 10)
    assert "988" in said(out)[0] and s.stage == "support"
    assert not any("_fill" in m for m in out)


def test_spoken_choice_of_your_own_call():
    for words in ("my own call", "Four.", "something else please", "another call, my own"):
        s = Session(today=TODAY)
        s.handle({"type": "setup"}, 0)
        assert said(s.handle(p(words), 20)) == [OWN_ASK], words
        assert s.scenario_key == "own"


def test_a_block_in_the_description_is_held_and_silence_gets_the_usual_nudge():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle({"type": "dtmf", "digit": "4"}, 1)
    assert s.handle(p("the d"), 10) == []                           # held, not sent to the model
    nudges = said([m for t in range(11, 27) for m in s.tick(float(t))])
    assert nudges == [NUDGE_1]
    out = s.handle(p("dentist to move my appointment"), 30)
    assert said(out) == [ASK_WORRY] and out[-1]["_fill"] == "the d dentist to move my appointment"


def test_what_was_that_and_stepping_out_at_the_description():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle({"type": "dtmf", "digit": "4"}, 1)
    assert said(s.handle(p("Sorry, what was that?"), 10)) == [OWN_ASK]
    out = said(s.handle(p("what do I say?"), 20))
    assert "who you need to ring" in out[0] and s.stage == "stepped_out"
    out = said(s.handle({"type": "dtmf", "digit": "1"}, 25))
    assert out == [f"Okay. {OWN_ASK}"] and s.stage == "describe"
    assert s.handle(p("the d"), 30) == []                           # blocks are held again after stepping back


def test_star_while_it_rings_ends_the_call_and_a_late_scenario_is_dropped():
    s = Session(today=TODAY)
    _to_ringing(s)
    out = s.handle({"type": "dtmf", "digit": "*"}, 16)
    assert out[-1]["type"] == "end" and s.stage == "over"
    assert s.own_ready(DENTIST_SCN, 18) == []


def test_words_while_it_rings_are_not_an_answer_to_anything():
    s = Session(today=TODAY)
    _to_ringing(s)
    assert s.handle(p("hello?"), 16) == []
    assert said(s.own_ready(DENTIST_SCN, 18)) == [DENTIST["greeting"]]


def test_level_two_on_an_own_call_uses_the_models_busy_lines():
    s = Session(today=TODAY)
    _to_ringing(s, worry="#")                  # the worry skipped: the after question of before
    s.own_ready(DENTIST_SCN, 20)
    for t, line in enumerate(["move my appointment", "Sam Lee", "the first of May 1990", "yes", "no thanks"]):
        s.handle(p(line), 30 + t * 10)
    s.handle(p("better than I thought"), 90)
    assert s.stage == "offer_level" and s.offer == "busier"
    out = s.handle({"type": "dtmf", "digit": "1"}, 100)
    assert said(out)[-1] == "Smile Dental, go ahead." and s.level == 2
    assert said(s.handle(p("move my appointment"), 110)) == ["Name, please?"]
    assert said(s.handle(p("Sam Lee"), 120))[0].startswith("Date of birth?")


def test_the_one_to_three_path_has_no_own_call_markers():
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    s.handle({"type": "setup"}, 0)
    outs = (s.handle({"type": "dtmf", "digit": "2"}, 1) + s.handle({"type": "dtmf", "digit": "1"}, 2)
            + s.handle({"type": "dtmf", "digit": "5"}, 3))
    assert "Park Lane Surgery" in said(outs)[-1]
    assert not any(k in m for m in outs for k in ("_fill", "_own_wait"))
    assert "own_fallback" not in s.summary()


def test_own_call_behind_the_other_end():
    from tyt.other_end import OtherEnd, Voice
    s = OtherEnd([Voice("j", "Jamie", 3.0)], "https://h", Session(today=TODAY), today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle({"type": "dtmf", "digit": "1"}, 1)                     # practise, not the other end
    assert said(s.handle({"type": "dtmf", "digit": "4"}, 2)) == [OWN_ASK]
    assert s.handle(p(SAID), 10)[-1]["_fill"] == SAID
    assert said(s.handle({"type": "dtmf", "digit": "1"}, 12)) == [ASK_SURE]
    s.handle({"type": "dtmf", "digit": "5"}, 15)
    assert said(s.own_ready(DENTIST_SCN, 18)) == [DENTIST["greeting"]]


# ---------------------------------------------------------------- the server: the model's scenario over the websocket
def _relay_own_call(monkeypatch, filler, words=SAID, voices=False):
    import os
    os.environ.setdefault("TYT_DEV", "1")
    from fastapi.testclient import TestClient

    from tyt import server
    monkeypatch.setenv("TYT_DEV", "1")
    monkeypatch.setenv("PUBLIC_HOST", "tyt.test")
    if voices:      # the live line: the other end answers first, and the caller speaks the choices
        from tyt.other_end import Voice
        monkeypatch.setattr(server, "line_voices", lambda: [Voice("j", "Jamie", 3.0)])
    else:
        monkeypatch.setattr(server, "line_voices", lambda: [])
    monkeypatch.setattr(server.app.state, "filler", filler, raising=False)
    got = []
    with TestClient(server.app).websocket_connect("/relay") as ws:
        def until(pred):
            for _ in range(20):
                m = ws.receive_json()
                got.append(m)
                if pred(m):
                    return m
            raise AssertionError("not received")
        ws.send_json({"type": "setup", "callSid": "CAown"})
        if voices:      # 1 at the other end goes to the practice menu; the choice is then said
            ws.send_json({"type": "dtmf", "digit": "1"})
            until(lambda m: "your own call" in (m.get("token") or ""))
            ws.send_json({"type": "prompt", "voicePrompt": "My own call, please.", "last": True})
        else:
            ws.send_json({"type": "dtmf", "digit": "4"})
        until(lambda m: m.get("token") == OWN_ASK)
        ws.send_json({"type": "prompt", "voicePrompt": words, "last": True})
        until(lambda m: m.get("token") == ASK_WORRY)
        if voices:
            ws.send_json({"type": "prompt", "voicePrompt": "That they'll get impatient.", "last": True})
        else:
            ws.send_json({"type": "dtmf", "digit": "1"})
        until(lambda m: m.get("token") == ASK_SURE)
        if voices:
            ws.send_json({"type": "prompt", "voicePrompt": "6", "last": True})
        else:
            ws.send_json({"type": "dtmf", "digit": "6"})
        until(lambda m: m.get("token") == RINGING)
        until(lambda m: m.get("type") == "play")
        greeting = until(lambda m: m.get("type") == "text")
        ws.send_json({"type": "dtmf", "digit": "*"})
        until(lambda m: m.get("type") == "end")
    return greeting["token"], got


class FakeFiller:
    def __init__(self, scenario=None, delay=0.0):
        self.scenario, self.delay, self.asked = scenario, delay, []

    async def fill(self, said, us=False):
        self.asked.append(said)
        await asyncio.sleep(self.delay)
        return self.scenario


def test_server_plays_the_models_scenario_after_the_ring(monkeypatch, caplog):
    caplog.set_level(logging.INFO, "tyt")
    f = FakeFiller(DENTIST_SCN, delay=0.2)
    greeting, got = _relay_own_call(monkeypatch, f)
    assert greeting == DENTIST["greeting"]
    assert f.asked == [SAID]                                         # asked once, with the caller's words
    assert not any(k.startswith("_") for m in got for k in m)        # markers never reach Twilio
    assert SAID not in caplog.text and "Thursday" not in caplog.text # nor the call log
    assert '"own_fallback": false' in caplog.text


def test_server_own_call_behind_the_other_end_said_not_typed(monkeypatch):
    # 21.12: the server tests ran without voices and keys only; the live line has both
    greeting, got = _relay_own_call(monkeypatch, FakeFiller(DENTIST_SCN, delay=0.2), voices=True)
    assert greeting == DENTIST["greeting"]
    assert not any(k.startswith("_") for m in got for k in m)


def test_a_scenario_that_breaks_the_call_gives_the_built_in_one_not_silence(monkeypatch, caplog):
    from tyt import session
    real = session.Session.own_ready

    def own_ready(self, scenario, now):
        if scenario is not None:
            raise KeyError("broken")
        return real(self, scenario, now)
    monkeypatch.setattr(session.Session, "own_ready", own_ready)
    greeting, _ = _relay_own_call(monkeypatch, FakeFiller(DENTIST_SCN, delay=0.2))
    assert greeting == "Good morning, Park Lane Surgery."
    assert "built-in call used" in caplog.text


def test_server_uses_the_built_in_call_when_the_model_is_late(monkeypatch):
    from tyt import session
    monkeypatch.setattr(session, "OWN_WAIT_S", 0.1)
    f = FakeFiller(DENTIST_SCN, delay=30.0)
    greeting, _ = _relay_own_call(monkeypatch, f)
    assert greeting == "Good morning, Park Lane Surgery."


def test_server_uses_the_built_in_call_when_the_model_returns_nothing(monkeypatch):
    greeting, _ = _relay_own_call(monkeypatch, FakeFiller(None), "the council about my bin")
    assert greeting == "Hello, how can I help?"


def test_server_without_a_model_still_rings_and_answers(monkeypatch):
    greeting, _ = _relay_own_call(monkeypatch, None)
    assert greeting == "Good morning, Park Lane Surgery."


def test_server_emergency_never_reaches_the_model(monkeypatch):
    from fastapi.testclient import TestClient

    from tyt import server
    f = FakeFiller(DENTIST_SCN)
    monkeypatch.setenv("TYT_DEV", "1")
    monkeypatch.setattr(server, "line_voices", lambda: [])
    monkeypatch.setattr(server.app.state, "filler", f, raising=False)
    with TestClient(server.app).websocket_connect("/relay") as ws:
        ws.send_json({"type": "setup", "callSid": "CAurg"})
        ws.send_json({"type": "dtmf", "digit": "4"})
        ws.receive_json()
        ws.send_json({"type": "prompt", "voicePrompt": "someone is hurt, I need an ambulance", "last": True})
        first = ws.receive_json()
        ws.send_json({"type": "dtmf", "digit": "*"})
        msgs = [ws.receive_json() for _ in range(2)]
    assert first["token"] == URGENT.format(number=own.emergency_number(""))
    assert msgs[0]["token"] == "Okay. You can call back any time." and msgs[1]["type"] == "end"
    assert f.asked == []


@pytest.mark.parametrize("line", [
    "Your results came back clear.", "The results are normal, nothing to worry about.", "Your loan has been approved.",
    "Your test came back negative.", "It's all fine.", "Your application was declined.",
])
def test_the_other_end_tells_no_outcome(line):
    """Judge review r2 (R19): Claude's receptionist must not hand out results or decisions."""
    assert own._PROMISE.search(line)


@pytest.mark.parametrize("line", [
    "Is this about your blood test results?", "I'll ask the doctor to call you about your results.",
    "Has your new card been sent yet?", "What would you like to ask about the approval letter?",
])
def test_talking_about_results_is_still_fine(line):
    assert not own._PROMISE.search(line)


def test_the_call_cap_on_the_emergency_branch_says_where_help_is_not_the_real_call():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "from": "+15551234567"}, 0)
    s.handle({"type": "dtmf", "digit": "4"}, 1)
    s.handle(p("my dad's collapsed, I need an ambulance"), 10)
    out = s.time_up(30 * 60)
    assert said(out) == [own.URGENT_TIME_UP.format(number="911")] and out[-1]["type"] == "end"
    assert "real call" not in said(out)[0] and "call 911" in said(out)[0]


def test_a_final_that_only_finishes_the_answered_partial_is_not_a_new_request(monkeypatch):
    """Live 21.12 (barge2): the partial "...I don't" was answered after the quiet; the final
    "...I don't mind." came later with one word no partial had shown. It was taken as a new
    request ("You asked: mind") and the hush cut the receptionist's answer off."""
    monkeypatch.delenv("TYT_RECEPTIONIST_VOICE", raising=False)
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    _to_ringing(s)
    s.own_ready(DENTIST_SCN, 16.0)
    s.handle(p("I need to move my appointment on Thursday", last=False), 30.0)
    out, t = [], 30.0
    while not said(out) and t < 45:
        t = round(t + 0.25, 2)
        out = s.tick(t)
    assert said(out) == [DENTIST["ask_name"]]               # answered from the partial
    late = s.handle(p("I need to move my appointment on Thursday please."), t + 1.9)
    assert said(late) == [] and "play" not in [m["type"] for m in late]
    assert not any("You asked" in w for w in said(late))
    # the caller's real next turn is answered as usual
    assert "date of birth" in said(s.handle(p("Sam Lee"), t + 8))[0]
