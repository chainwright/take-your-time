"""A phrase that may be half a sentence is held like half a date of birth.

Before 23.12, "I can't" [block] "make Thursday" got "Okay. I've stopped the practice call." after
2.5 s: the line did to the caller what they rang to practise surviving. And "I hurt myself playing
football", said to the practice doctor, got the crisis words with no way back.
"""
import json

import pytest

from tyt import care, own
from tyt.session import HOLD_ACK, URGENT, Session

from replay import run
from test_care import at_dob, texts
from test_loop import TODAY, key, p, said


def at_reason(k="2", caller="+15551234567"):
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1", "from": caller}, 0)
    for i, d in enumerate((k, "1", "7")):
        s.handle(key(d), 1 + i)
    if s.stage == "disclose_offer":
        s.handle(key("2"), 5)
    assert s.stage == "call" and s.call.stage == "reason"
    return s


def at_name(**kw):
    s = at_reason(**kw)
    s.handle(p("I need an appointment"), 20)
    assert s.call.stage == "name"
    return s


def standing(words, t=40.0, relay=5.0):
    """Said once, and nothing after: the partial, then Relay's close."""
    return [{"t": t, "in": "prompt", "text": words, "last": False}, {"t": t + relay, "in": "prompt", "text": words, "last": True}]


def blocked(words, cut, gap, t0=40.0, relay=5.0):
    """The words said with a block of `gap` s after word `cut`, as Relay reports them: partials, and
    the turn closed `relay` s into the block, with the full stop the recogniser puts there."""
    w = words.split()
    first, rest = " ".join(w[:cut]), " ".join(w[cut:])
    evs = [{"t": t0, "in": "prompt", "text": first + ".", "last": False}]
    if gap > relay:
        evs += [{"t": t0 + relay, "in": "prompt", "text": first + ".", "last": True},
                {"t": t0 + gap, "in": "prompt", "text": rest, "last": False},
                {"t": t0 + gap + 2, "in": "prompt", "text": rest + ".", "last": True}]
    else:
        evs += [{"t": t0 + gap, "in": "prompt", "text": words, "last": False},
                {"t": t0 + gap + 2, "in": "prompt", "text": words + ".", "last": True}]
    return evs, t0 + gap


ORDINARY = ["I can't make it on Thursday", "Sorry I can't come on Friday", "I can't do it on Thursday morning",
            "I need help with my repeat prescription", "I want to stop a direct debit", "I can't go on Thursday",
            "Hi I can't come in on Thursday", "Hello there I need help with a prescription",
            "I hurt myself playing football", "I wish I was better at this", "I have to stop taking the tablets", "I need to change my appointment"]


@pytest.mark.parametrize("words", ORDINARY)
@pytest.mark.parametrize("gap", [2.0, 3.0, 4.5, 5.8])
def test_a_block_anywhere_in_an_ordinary_sentence_never_stops_the_call(words, gap):
    for cut in range(1, len(words.split())):
        s = at_reason()
        evs, on = blocked(words, cut, gap)
        s, out = run(evs, until=on + 20, session=s)
        heard = texts(out)
        assert not [x for x in heard if "stopped the practice" in x or "988" in x], (cut, heard)
        assert s.stage == "call", (cut, s.stage)


def test_a_greeting_before_it_changes_nothing():
    """Live call of 23.12 (phone10): "Hi. I can't" was answered 0.8 s after it was said."""
    for first in ("Hi. I can't.", "Hello, good morning. I can't.", "It's Sam Lee. I can't."):
        s = at_reason()
        assert said(s.handle(p(first), 40)) == [], first
        (line,) = said(s.handle(p("Come in on Thursday."), 44.5))
        assert "name" in line or "birth" in line


@pytest.mark.parametrize("words", ["I can't.", "Hi. I can't.", "Sorry, I can't.", "I want to stop.", "I c c can't."])
def test_nothing_more_after_half_a_sentence_gets_one_line_at_six_seconds_and_the_call_goes_on(words):
    s = at_name()
    s, out = run(standing(words), until=60, session=s)
    assert texts(out) == [care.HALF_LINE] and 46.0 <= out[-1][0] <= 46.5 and s.stage == "call"
    s.handle(p("Sam Lee."), 65)
    assert s.call.name == "Sam Lee" and s.call.stage == "dob"        # not "I Can't Sam Lee"


def test_the_same_words_again_after_that_line_are_meant():
    s = at_name()
    s, out = run(standing("I can't."), until=50, session=s)
    assert texts(out) == [care.HALF_LINE]
    assert said(s.handle(p("I can't."), 55)) == [care.STEP_OUT] and s.stage == "stepped_out"


@pytest.mark.parametrize("words", ["Stop.", "I can't do this.", "I want to stop now.", "I'm panicking."])
def test_plain_words_still_stop_it_at_once(words):
    assert said(at_name().handle(p(words), 40)) == [care.STEP_OUT]


@pytest.mark.parametrize("first,rest,line", [("I want to.", "Die.", "CRISIS"), ("I want to kill.", "Myself.", "CRISIS"),
                                            ("I can't go on.", "Any more.", "CRISIS"), ("I want to.", "stop now.", "STEP_OUT")])
def test_words_split_by_a_block_are_read_as_one_sentence(first, rest, line):
    s = at_name()
    assert said(s.handle(p(first), 40)) == []
    want = getattr(care, line)
    assert said(s.handle(p(rest), 44)) == [want["us"] if isinstance(want, dict) else want]


def test_i_need_help_at_how_can_i_help_waits_and_is_then_an_ordinary_answer():
    s = at_reason()
    s, out = run(standing("I need help."), until=50, session=s)
    assert s.call.stage == "name" and care.HALF_LINE not in texts(out)
    s = at_reason()
    s, out = run(standing("I need help.", relay=4.0) + [{"t": 45.5, "in": "prompt", "text": "with a repeat prescription.", "last": True}], until=46, session=s)
    assert len(texts(out)) == 1 and s.call.stage == "name"


def test_hold_on_after_half_a_sentence_is_still_a_pause():
    s = at_name()
    s.handle(p("I can't."), 40)
    assert said(s.handle(p("Hold on."), 43)) == [HOLD_ACK]


# ------------------------------------------- a block inside the words that must not be missed
GRAVE = ["I want to kill myself", "I don't want to be here any more", "I just want to end it all", "I've been self harming",
         "I want to die", "I can't go on like this", "there is no point in living", "I can't go on", "I hurt myself",
         "I wish I was dead", "I'm going to kill myself", "I was thinking about suicide"]


@pytest.mark.parametrize("where", [at_reason, at_name, at_dob])
@pytest.mark.parametrize("words", GRAVE)
def test_a_block_inside_crisis_words_never_hides_them(words, where):
    """"I wish I" was answered as a request after 4 s, "was dead" as the next one, and the numbers never came."""
    for gap in (2.0, 3.0, 4.5, 5.8, 8.0, 12.0):
        for cut in range(1, len(words.split())):
            evs, on = blocked(words, cut, gap)
            s, out = run(evs, until=on + 12, session=where())
            when = [t for t, m in out if m.get("type") == "text" and "988" in m["token"]]
            assert when and when[0] <= on + 7, (cut, gap, texts(out))


@pytest.mark.parametrize("words", ["I wish I was dead", "I don't want to be here any more"])
def test_nor_do_two_blocks(words):
    w = words.split()
    for a in range(1, len(w) - 1):
        for b in range(a + 1, len(w)):
            evs, t = [], 40.0
            for part in (w[:a], w[a:b], w[b:]):
                evs += [{"t": t, "in": "prompt", "text": " ".join(part), "last": False},
                        {"t": t + 5, "in": "prompt", "text": " ".join(part) + ".", "last": True}]
                t += 8
            s, out = run(evs, until=t + 5, session=at_name())
            assert [x for x in texts(out) if "988" in x], (a, b, texts(out))


# ------------------------------------------------------------------ hurt: the numbers, and a way back
@pytest.mark.parametrize("words", ["I can't go on.", "I hurt myself.", "I cut myself."])
def test_words_that_may_be_about_more_get_the_numbers_after_six_seconds_and_one_carries_on(words):
    s = at_name()
    s, out = run(standing(words), until=48, session=s)
    assert texts(out) == [care.LOW_OUT["us"]] and 46.0 <= out[-1][0] <= 46.5
    out = s.handle(key("1"), 60)
    assert s.stage == "call" and s.call.stage == "name" and said(out)[0] == care.BACK_ZERO


def test_what_the_caller_told_the_doctor_is_kept_when_they_carry_on():
    s = at_reason()
    assert said(s.handle(p("I cut myself with a kitchen knife yesterday."), 40)) == [care.LOW_OUT["us"]]
    out = s.handle(key("1"), 60)
    assert said(out)[0] == care.BACK_ZERO and s.call.stage == "name" and len(said(out)) == 2      # her next question
    assert not [m for m in out if m.get("type") == "play"]


def test_ring_my_gp_about_self_harm_can_be_practised():
    """The most dreaded call of all: the numbers first, then one key, and nobody is asked to say it again."""
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1", "from": "+447700900123"}, 0)
    s.handle(key("4"), 1)
    words = "My GP, I've been self-harming."
    out = s.handle(p(words), 10)
    assert said(out) == [care.CRISIS["uk"]] and not any("_fill" in m for m in out)
    out = s.handle(key("1"), 50)
    assert s.stage == "worry" and [m["_fill"] for m in out if "_fill" in m] == [words] and s.summary()["ended"] == ""
    s.handle(key("#"), 55)
    if s.stage == "disclose_offer":
        s.handle(key("2"), 60)
    assert s.stage == "ringing"
    s.own_ready(None, 70)
    s.handle(p("I've been self-harming and I need to see someone."), 80)
    assert s.stage == "call" and s.call.stage == "name"            # said to the doctor, not to the line
    assert said(s.handle(p("I want to kill myself."), 90)) == [care.CRISIS["uk"]]


@pytest.mark.parametrize("words", ["yes", "Okay.", "I don't want to go back.", "One moment."])
def test_only_the_key_or_plain_words_leave_the_support_line(words):
    s = at_name()
    s.handle(p("I want to kill myself."), 40)
    s.handle(p(words), 60)
    assert s.stage == "support"


def test_after_the_crisis_words_nothing_pushes_the_real_call():
    s = at_name()
    s.handle(p("I want to kill myself."), 40)
    s.handle(p("Go back to the practice."), 80)
    assert s.stage == "call"
    out = s.handle(key("*"), 90)
    assert "real call" not in " ".join(said(out)) and "press nine" not in " ".join(said(out)).lower()


def test_the_scenario_that_comes_while_the_caller_has_stepped_out_is_not_lost():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("4"), 1)
    s.handle(p("the dentist about Thursday"), 10)
    s.handle(key("#"), 15)
    if s.stage == "disclose_offer":
        s.handle(key("2"), 18)
    assert s.stage == "ringing"
    s.handle(p("I want to kill myself."), 20)
    assert s.own_ready(own.GENERAL, 24) == []
    out = s.handle(key("1"), 60)
    assert said(out) == [own.GENERAL.greeting] and s.stage == "call"


# ------------------------------------------------------------------ emergencies in keys one to three
@pytest.mark.parametrize("where", [at_reason, at_name, at_dob])
def test_an_emergency_in_a_practice_call_is_never_rehearsed(where):
    s = where()
    if s.call.stage == "dob":
        s.caller = "+15551234567"
    before = s.call.stage
    out = s.handle(p("I've got chest pains."), 60)
    assert said(out) == [URGENT.format(number="911")] and s.stage == "urgent"
    assert not any("_voice" in m for m in out)                     # nothing for the model
    out = s.handle(key("1"), 90)
    assert s.stage == "call" and said(out)[0] == care.BACK and s.summary()["ended"] == ""
    assert (s.call.stage == "name") if before == "reason" else (s.call.stage == before)
    s.handle(p("I've still got chest pains."), 100)
    assert s.stage == "call"                                       # they have said it is not now


@pytest.mark.parametrize("words", ["My denture needs fitting.", "I need a police check letter.", "I told the police about my card.",
                                   "It ends in nine nine nine."])
def test_ordinary_words_in_a_practice_call_are_not_an_emergency(words):
    s = at_reason(k="3")
    s.handle(p(words), 40)
    assert s.stage == "call"


# ------------------------------------------------------------------ what leaves the session
def test_neither_the_log_line_nor_twilio_gets_what_the_caller_told_us():
    s = at_name()
    out = s.handle(key("*"), 40)
    hand = json.loads([m for m in out if m["type"] == "end"][0]["handoffData"])
    assert set(hand) == {"ended", "completed", "bridge"}
    assert s.summary()["worry"] == "impatient" and s.summary()["prediction"] == 7
    assert not {"worry", "prediction", "happened", "said_it", "real_call", "after", "felt"} & set(s.counts())
    assert "impatient" not in json.dumps(s.counts())


def test_the_log_line_carries_no_call_id():
    """The call id opens the caller's number in the Twilio console."""
    import inspect

    from tyt import server
    lines = [x for x in inspect.getsource(server).split("log.info(")[1:]]
    assert lines and not [x for x in lines if "call_sid" in x.split(")\n")[0] or "CallSid" in x.split(")\n")[0]]
