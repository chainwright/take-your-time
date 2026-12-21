"""Saying it first (judge_r1 ADV-DISC-7): before the first practice call the coach offers, once,
"Some people start by saying: I have a stammer, so I may take a little longer." The caller can
take it (one, or yes) and say it to the receptionist, who answers "Of course. Take the time you
need. I'm listening." Silence or any other key puts the call through as before."""
import asyncio
import json
import logging
from datetime import date

import pytest

from tyt import care, own
from tyt import memory as mem
from tyt.floor import HOLD_ACK, NUDGE_1, WORDS_PER_SECOND
from tyt.memory import DictStore, Memory
from tyt.other_end import OtherEnd, Voice
from tyt.receptionist import Call, check_wording, scenario_for
from tyt.session import (ASK_SURE, ASK_WORRY, DISCLOSE_ACK, DISCLOSE_ACK_SHORT, DISCLOSE_LINE, DISCLOSE_OFFER,
                         DISCLOSE_RINGING, DISCLOSE_TAKE, DISCLOSE_WAIT_S, LEVEL_UP, OWN_ASK, PATIENCE, RINGING,
                         Session)

TODAY = date(2026, 12, 11)
UK, US = "+447700900011", "+15005550006"
OFFER_UK = DISCLOSE_OFFER.format(line=DISCLOSE_LINE[False])
OFFER_US = DISCLOSE_OFFER.format(line=DISCLOSE_LINE[True])
OPENING = Call(scenario_for("pharmacy", False), today=TODAY).opening()
ASK_NAME = "Sure. Can I take your name, please?"
SAID_IT = "I have a stammer, so I may take a little longer."


@pytest.fixture(autouse=True)
def _offer_on(monkeypatch):
    monkeypatch.setenv("TYT_DISCLOSE", "1")       # tests/conftest.py turns it off for the older tests


def p(text, last=True):
    return {"type": "prompt", "voicePrompt": text, "last": last}


def key(d):
    return {"type": "dtmf", "digit": d}


def said(out):
    return [m["token"] for m in out if m["type"] == "text"]


def offered(number=UK, scen="1", pred="5", worry="1", **kw):
    """The call up to the offer; returns (session, what the caller heard after the prediction).
    worry="#" skips the worry and the sureness: the offer comes straight after it."""
    s = Session(today=TODAY, ring_url="https://h/ring.wav", **kw)
    s.handle({"type": "setup", "callSid": "CA1", "from": number}, 0.0)
    ask = ASK_WORRY.replace("hash", "pound") if number.startswith("+1") else ASK_WORRY
    assert said(s.handle(key(scen), 1.0)) == [ask]
    if worry == "#":
        return s, s.handle(key("#"), 2.0)
    assert said(s.handle(key(worry), 1.5)) == [ASK_SURE]
    out = s.handle(key(pred), 2.0)
    return s, out


def end_of(text, at):
    return at + max(1.0, len(text.split()) / WORDS_PER_SECOND)


def taken(number=UK, worry="1"):
    s, _ = offered(number, worry=worry)
    out = s.handle(key("1"), 13.0)
    return s, out


# ---------------------------------------------------------------- the words
def test_every_line_passes_the_wording_rail_and_is_short():
    for line in (OFFER_UK, OFFER_US, DISCLOSE_TAKE, DISCLOSE_RINGING, DISCLOSE_ACK, DISCLOSE_ACK_SHORT,
                 care.HINTS["disclose_offer"], care.HINTS["disclose"]):
        assert check_wording(line) == [], line
        low = line.lower()
        assert not any(w in low for w in ("slow down", "relax", "breath", "calm", "don't worry", "brave"))
    assert len(OFFER_UK.split()) <= 26 and len(DISCLOSE_ACK.split()) <= 9


def test_the_offer_is_said_once_after_the_prediction_in_the_callers_english():
    s, out = offered(UK)
    assert said(out) == [OFFER_UK] and "I have a stammer" in OFFER_UK and s.stage == "disclose_offer"
    assert s.worry == "impatient" and s.prediction == 5 and s.call is None   # nobody has rung yet
    assert {"type": "config", "session": PATIENCE["quick"]} in out    # a yes-or-no question
    u, out = offered(US)
    assert said(out) == [OFFER_US] and "I stutter" in OFFER_US
    assert "practise" not in OFFER_UK + OFFER_US             # one spelling fits both


def test_switched_off_the_prediction_goes_straight_to_the_receptionist():
    s, out = offered(disclose_offer=False)
    assert said(out) == [OPENING] and s.stage == "call"


# ---------------------------------------------------------------- skipping costs a couple of seconds
def test_silence_puts_the_call_through_a_couple_of_seconds_after_the_offer():
    s, out = offered()
    done = end_of(OFFER_UK, 2.0)
    t, heard = 2.0, []
    while not heard:
        t += 0.25
        heard = s.tick(t)
    assert said(heard) == [OPENING] and s.stage == "call"
    assert done + DISCLOSE_WAIT_S <= t <= done + DISCLOSE_WAIT_S + 0.25
    assert any(m["type"] == "play" for m in heard)            # the ring, as before
    assert said(s.handle(p("repeat prescription please"), t + 8)) == [ASK_NAME]   # no acknowledgement


@pytest.mark.parametrize("d", ["#", "2", "5", "9", "0"])
def test_any_other_key_puts_the_call_through_at_once(d):
    s, _ = offered()
    out = s.handle(key(d), 4.0)
    assert said(out) == [OPENING] and s.stage == "call"
    later = said([m for k in range(1, 120) for m in s.tick(4.0 + k * 0.25)])
    assert OPENING not in later and OFFER_UK not in later     # the offer's timer does not fire into the call


@pytest.mark.parametrize("words", ["No thanks.", "No.", "Not now.", "I don't think so.", "Just put me through."])
def test_no_in_words_puts_the_call_through_and_does_not_end_the_practice(words):
    s, _ = offered()
    out = s.handle(p(words), 13.0)
    assert said(out) == [OPENING] and s.stage == "call"


def test_goodbye_at_the_offer_ends_the_call_and_star_too():
    s, _ = offered()
    out = s.handle(p("Bye."), 13.0)
    assert out[-1]["type"] == "end" and s.stage == "over"
    s, _ = offered()
    out = s.handle(key("*"), 5.0)
    assert out[-1]["type"] == "end" and s.stage == "over"


# ---------------------------------------------------------------- taking it
def test_one_takes_it_she_answers_and_waits_for_it():
    s, out = taken()
    assert said(out) == [DISCLOSE_TAKE, OPENING] and s.stage == "disclose"
    assert any(m["type"] == "play" for m in out)              # the ring between the coach and her
    assert {"type": "config", "session": PATIENCE["long"]} in out     # open words from here: the most patience
    out = s.handle(p(SAID_IT), 30.0)
    assert said(out) == [DISCLOSE_ACK] and s.stage == "call" and s.call.stage == "reason"
    assert not any("_voice" in m for m in out)                # fixed words: never re-worded, never sent out
    assert said(s.handle(p("repeat prescription please"), 40.0)) == [ASK_NAME]


@pytest.mark.parametrize("words", ["Yes please.", "Yeah, okay.", "I'll try.", "I have a stammer, so I may take a little longer."])
def test_yes_in_words_takes_it(words):
    s, _ = offered()
    first = " ".join(words.split()[:2])
    s.handle(p(first, last=False), 14.0)                      # words coming: the silence timer waits
    assert [m for k in range(1, 17) for m in s.tick(14.0 + k * 0.25)] == []
    out = s.handle(p(words), 18.0)
    assert said(out) == [DISCLOSE_TAKE, OPENING] and s.stage == "disclose"


def test_okay_said_over_the_offer_is_not_a_yes():
    s, _ = offered()
    assert said(s.handle(p("Okay."), 3.0)) == []              # three words in: nobody knows what is offered yet
    assert s.stage == "disclose_offer"


def test_us_caller_takes_it_and_hears_the_same_answer():
    s, out = taken(US)
    assert said(out)[0] == DISCLOSE_TAKE and s.us
    assert said(s.handle(p("I stutter, so I may take a little longer."), 30.0)) == [DISCLOSE_ACK]


def test_a_block_in_the_disclosure_is_held_and_never_cut_off():
    s, _ = taken()
    assert s.handle(p("I have a"), 30.0) == []                # stopped inside a block: held
    heard = [m for t in range(31, 45) for m in s.tick(float(t))]
    assert heard == []                                        # no answer and no nudge for 14 s
    nudges = said([m for t in range(45, 50) for m in s.tick(float(t))])
    assert nudges == [NUDGE_1]                                # the usual ladder, nothing more
    out = s.handle(p("stammer, so I may take a little longer."), 55.0)
    assert said(out) == [DISCLOSE_ACK]


def test_a_partial_that_stops_in_a_block_is_never_answered_early():
    s, _ = taken()
    s.handle(p("I have a", last=False), 30.0)
    out = [m for k in range(1, 40) for m in s.tick(30.0 + k * 0.25)]
    assert said(out) == []                                    # ten seconds of a standing "I have a": nothing


@pytest.mark.parametrize("words", ["I have a hammer.", "Um, I, I, sorry, it's hard to say.", "Please bear with me, I st-stammer."])
def test_whatever_they_managed_to_say_is_answered_the_same(words):
    s, _ = taken()
    assert said(s.handle(p(words), 30.0)) == [DISCLOSE_ACK]
    assert s.call.stage == "reason"


def test_the_request_in_the_same_breath_is_answered_after_the_acknowledgement():
    s, _ = taken()
    out = s.handle(p(SAID_IT + " I need my repeat prescription."), 30.0)
    assert said(out) == [DISCLOSE_ACK_SHORT, ASK_NAME]
    assert "_voice" in out[-1] and out[-1]["_voice"]["caller"] == "I need my repeat prescription."   # only the request goes to the model


def test_a_name_said_with_the_disclosure_is_not_asked_for_again():
    s, _ = taken()
    out = s.handle(p("Hi, my name is Daniel Harper. I have a stammer, so I may take a little longer."), 30.0)
    assert said(out) == [DISCLOSE_ACK] and s.call.name == "Daniel Harper"
    out = s.handle(p("I'd like my repeat prescription."), 40.0)
    assert "date of birth" in said(out)[0]


def test_going_straight_to_the_request_after_taking_it_is_just_the_call():
    s, _ = taken()
    out = s.handle(p("I'd like to order my repeat prescription, please."), 30.0)
    assert said(out) == [ASK_NAME]


def test_hello_alone_is_not_the_disclosure():
    s, _ = taken()
    assert s.handle(p("Hi."), 30.0) == [] and s.stage == "disclose"
    assert said(s.handle(p(SAID_IT), 34.0)) == [DISCLOSE_ACK]


# ---------------------------------------------------------------- the line's other paths at the offer
def test_pardon_at_the_offer_says_it_again_and_waits_again():
    s, _ = offered()
    out = s.handle(p("Sorry, what was that?"), 13.0)
    assert said(out) == [OFFER_UK]
    assert s.tick(end_of(OFFER_UK, 13.0) + DISCLOSE_WAIT_S - 0.3) == []
    assert said(s.tick(end_of(OFFER_UK, 13.0) + DISCLOSE_WAIT_S + 0.1)) == [OPENING]


def test_hold_on_at_the_offer_waits_for_the_caller_not_the_clock():
    s, _ = offered()
    assert said(s.handle(p("Hold on."), 13.0)) == [HOLD_ACK]
    assert said([m for t in range(14, 60) for m in s.tick(float(t))]) in ([], [NUDGE_1])
    assert s.stage == "disclose_offer"
    assert said(s.handle(key("1"), 61.0)) == [DISCLOSE_TAKE, OPENING]


def test_stop_at_the_offer_steps_out_and_carry_on_asks_again():
    s, _ = offered()
    out = s.handle(p("I want to stop."), 13.0)
    assert said(out) == [care.STEP_OUT] and s.stage == "stepped_out"
    out = s.handle(key("1"), 20.0)
    assert said(out) == [f"Okay. {OFFER_UK}"] and s.stage == "disclose_offer"
    assert said(s.tick(end_of(f"Okay. {OFFER_UK}", 20.0) + DISCLOSE_WAIT_S + 0.1)) == [OPENING]


def test_help_at_the_disclosure_explains_without_naming_the_speech():
    s, _ = taken()
    out = s.handle(p("What do I say?"), 30.0)
    assert said(out) == [care.HELP_OUT.format(hint=care.HINTS["disclose"])]
    out = s.handle(key("1"), 40.0)
    assert said(out) == [care.BACK, OPENING] and s.stage == "disclose"


def test_crisis_words_at_the_disclosure_get_the_support_line():
    s, _ = taken()
    out = s.handle(p("I want to kill myself"), 30.0)
    assert said(out) == [care.CRISIS] and s.stage == "support"


def test_a_sound_that_cuts_the_offer_gets_it_asked_again_not_the_ring():
    s, _ = offered()
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Some people start by"}, 3.5)   # a cough
    heard = {}
    for k in range(1, 120):
        out = s.tick(3.5 + k * 0.25)
        if said(out):
            heard[3.5 + k * 0.25] = said(out)[-1]
    (t1, again), (t2, opening) = heard.items()
    assert t1 == 8.5 and again.startswith("I'm still here. I was asking if you'd like to start the call")
    assert opening == OPENING and t2 <= end_of(again, t1) + DISCLOSE_WAIT_S + 0.25   # then the usual wait


def test_um_at_the_offer_gets_the_usual_patience_not_the_ring():
    s, _ = offered()
    assert s.handle(p("um"), 14.0) == []                      # a start: held, like any block
    out = said([m for k in range(1, 80) for m in s.tick(14.0 + k * 0.25)])
    assert OPENING not in out and s.stage == "disclose_offer"
    assert said(s.handle(p("yes"), 35.0)) == [DISCLOSE_TAKE, OPENING]


# ---------------------------------------------------------------- once, and nothing kept
def test_not_offered_again_on_the_busier_call():
    s, out = taken(worry="#")                                 # the worry skipped: the after question of before
    s.handle(p(SAID_IT), 30.0)
    for i, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1990", "yes"]):
        s.handle(p(line), 40.0 + 10 * i)
    s.handle(p("no that's all thanks"), 80.0)
    assert s.stage == "debrief"
    out = s.handle(p("two"), 100.0)
    assert s.stage == "offer_level" and s.offer == "busier"
    out = s.handle(key("1"), 130.0)
    assert said(out)[0] == LEVEL_UP and s.stage == "call"
    assert sum(1 for e in s.transcript if e.get("agent") == OFFER_UK) == 1


def test_nothing_about_it_is_kept_or_logged():
    store = DictStore()
    s, _ = offered(memory=Memory(store, "k"))
    s.handle(key("1"), 13.0)
    s.handle(p(SAID_IT), 30.0)
    for i, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1990", "yes"]):
        s.handle(p(line), 40.0 + 10 * i)
    s.handle(p("no that's all thanks"), 80.0)
    assert s.stage == "happened"
    s.handle(p("No, it didn't."), 100.0)                     # the worry did not happen
    s.handle(key("1"), 110.0)                                 # and they said what they rang for
    s.handle(p("no thanks"), 130.0)
    assert s.stage == "remember"
    s.handle(key("1"), 140.0)
    (rec,) = store.data.values()
    assert set(rec) == {"scenario", "before", "after", "felt", "day", "practices", "worry", "sure", "happened"}
    assert (rec["worry"], rec["sure"], rec["happened"], rec["felt"]) == ("impatient", 5, "no", "better")
    blob = json.dumps(rec) + json.dumps(s.summary()) + json.dumps(s.diagnostics())
    assert "stammer" not in blob and "disclos" not in blob


def test_foresee_never_asks_the_model_for_the_acknowledgement():
    s, _ = taken()
    s.handle(p(SAID_IT, last=False), 30.0)
    assert s.foresee(31.0) is None


# ---------------------------------------------------------------- your own call (key 4)
DENTIST = {                                                   # as in tests/test_own_call.py
    "ok": True, "place": "Smile Dental", "needs_dob": True,
    "greeting": "Good morning, Smile Dental. How can I help?",
    "ask_name": "I can help with that. What's your name, please?",
    "ask_dob": "Thanks. And your date of birth?",
    "done": "Done. I've moved you to Friday at ten with Doctor Ahmed.",
    "task": "You moved your dentist appointment.",
    "busy": {"greeting": "Smile Dental, go ahead.", "ask_name": "Name, please?",
             "ask_dob": "Date of birth?", "done": "Moved. Friday at ten."},
}
DENTIST_SCN = own.scenario_from(DENTIST)


def own_offered(s):
    s.handle({"type": "setup", "callSid": "CA1"}, 0.0)
    assert said(s.handle(key("4"), 1.0)) == [OWN_ASK]
    out = s.handle(p("the dentist to move Thursday's appointment"), 10.0)
    assert said(out) == [ASK_WORRY] and out[-1]["_fill"]     # the model starts writing now: the offer gives it time
    assert said(s.handle(key("1"), 12.0)) == [ASK_SURE]
    return s.handle(key("6"), 15.0)


def test_own_call_takes_it_rings_and_she_waits_for_it():
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    assert said(own_offered(s)) == [OFFER_UK]
    out = s.handle(key("1"), 25.0)
    assert said(out) == [DISCLOSE_RINGING] and s.stage == "ringing" and "_own_wait" in out[-1]
    assert [m["type"] for m in out][-1] == "play"
    out = s.own_ready(DENTIST_SCN, 28.0)
    assert said(out) == [DENTIST_SCN.greeting] and s.stage == "disclose"
    assert said(s.handle(p(SAID_IT), 40.0)) == [DISCLOSE_ACK]


def test_own_call_skipped_rings_as_before():
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    own_offered(s)
    out = s.handle(key("#"), 20.0)
    assert said(out) == [RINGING] and "_own_wait" in out[-1]
    assert said(s.own_ready(None, 25.0)) and s.stage == "call"


# ---------------------------------------------------------------- behind the other end
def test_behind_the_other_end_the_offer_works_the_same():
    s = OtherEnd([Voice("j", "Jamie", 3.0)], "https://h", Session(today=TODAY), today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1", "from": UK}, 0.0)
    s.handle(key("1"), 1.0)                                    # practise, not the other end
    assert said(s.handle(key("1"), 2.0)) == [ASK_WORRY]
    assert said(s.handle(key("1"), 2.5)) == [ASK_SURE]
    assert said(s.handle(key("5"), 3.0)) == [OFFER_UK]
    out = s.handle(key("1"), 14.0)
    assert said(out)[0] == DISCLOSE_TAKE and s.stage == "practice"
    assert said(s.handle(p(SAID_IT), 30.0)) == [DISCLOSE_ACK]


# ---------------------------------------------------------------- the server, the live line's way
def test_server_takes_it_behind_the_other_end_with_voices_on(monkeypatch, caplog):
    from fastapi.testclient import TestClient

    from tyt import server

    class Model:
        """The receptionist's wording model: records what it is asked to word."""
        async def say(self, ctx):
            asked.append((ctx.line, ctx.caller))
            return ctx.line

    class Clock:
        """The server's clock, moved on by hand: the caller speaks after the greeting, not over it."""
        def __init__(self, real):
            self.real, self.ahead = real, 0.0

        def monotonic(self):
            return self.real.monotonic() + self.ahead

        def __getattr__(self, name):
            return getattr(self.real, name)

    asked, clock = [], Clock(server.time)
    monkeypatch.setattr(server, "time", clock)
    monkeypatch.setenv("TYT_DEV", "1")
    monkeypatch.setenv("PUBLIC_HOST", "tyt.test")
    monkeypatch.setattr(server, "line_voices", lambda: [Voice("j", "Jamie", 3.0)])
    monkeypatch.setattr(server.app.state, "voice", Model(), raising=False)
    caplog.set_level(logging.INFO, "tyt")
    got = []
    with TestClient(server.app).websocket_connect("/relay") as ws:
        def until(pred):
            for _ in range(30):
                m = ws.receive_json()
                got.append(m)
                if pred(m):
                    return m
            raise AssertionError("not received")
        ws.send_json({"type": "setup", "callSid": "CAdisc", "from": UK})
        ws.send_json({"type": "dtmf", "digit": "1"})          # practise, not the other end
        until(lambda m: "AI practice line" in (m.get("token") or ""))
        ws.send_json({"type": "prompt", "voicePrompt": "The pharmacy, please.", "last": True})
        until(lambda m: m.get("token") == ASK_WORRY)
        ws.send_json({"type": "prompt", "voicePrompt": "That they'll get impatient.", "last": True})
        until(lambda m: m.get("token") == ASK_SURE)
        ws.send_json({"type": "prompt", "voicePrompt": "Five.", "last": True})
        until(lambda m: m.get("token") == OFFER_UK)
        ws.send_json({"type": "dtmf", "digit": "1"})
        until(lambda m: m.get("token") == DISCLOSE_TAKE)
        until(lambda m: m.get("type") == "play")
        until(lambda m: m.get("token") == OPENING)
        clock.ahead += 9.0                                    # the ring and her greeting have played
        ws.send_json({"type": "prompt", "voicePrompt": SAID_IT, "last": True})
        until(lambda m: m.get("token") == DISCLOSE_ACK)
        ws.send_json({"type": "prompt", "voicePrompt": "Can I order a repeat prescription please?", "last": True})
        until(lambda m: "name" in (m.get("token") or ""))
        ws.send_json({"type": "dtmf", "digit": "*"})
        until(lambda m: m.get("type") == "end")
    assert not any(k.startswith("_") for m in got for k in m)              # markers never reach Twilio
    assert asked and all("stammer" not in line + caller for line, caller in asked)   # never sent to the model
    assert "stammer" not in caplog.text                                     # nor in the call log
