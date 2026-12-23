"""The keypad for the date of birth, said by the coach before the ring (session.KEYPAD_PLAN,
review): a planned accommodation, not an escape the receptionist cues
on every call. The keys still answer her question; she never mentions them, and neither do
the silences after it. Once a session; never to a caller the line remembers."""
import pytest

from tyt.floor import NUDGE_1, NUDGE_2, NUDGE_2_TYPING, WORDS_PER_SECOND
from tyt.ring import RING_S
from tyt.session import INTRO, KEYPAD_PLAN, RINGING, Session

from test_own_call import DENTIST, DENTIST_SCN, _to_ringing
from test_session import TODAY, p, said


@pytest.fixture(autouse=True)
def _plan_on(monkeypatch):
    monkeypatch.setenv("TYT_KEYPAD_PLAN", "1")


def _first_ring(scen="1"):
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle({"type": "dtmf", "digit": scen}, 1)
    return s, s.handle({"type": "dtmf", "digit": "#"}, 3)


def test_the_coach_says_it_before_the_ring_and_she_only_asks():
    s, out = _first_ring()
    kinds, words = [m["type"] for m in out], said(out)
    assert words[0] == KEYPAD_PLAN and "Riverside Pharmacy" in words[1]
    assert kinds.index("play") > kinds.index("text")             # the coach's line, then the ring
    s.handle(p("repeat prescription"), 10)
    ask = said(s.handle(p("Sam Lee"), 20))
    assert "date of birth" in ask[0] and "keypad" not in ask[0].lower() and "type" not in ask[0].lower()
    for d in "21031990":
        s.handle({"type": "dtmf", "digit": d}, 25)
    assert said(s.handle({"type": "dtmf", "digit": "#"}, 26)) == ["Thank you. That's the 21st of March, 1990?"]
    assert s.summary()["keypad_id"] is True


def test_silence_at_her_question_never_mentions_the_keys():
    s, _ = _first_ring()
    s.handle(p("repeat prescription"), 10)
    s.handle(p("Sam Lee"), 20)
    nudges = said([m for t in range(21, 200) for m in s.tick(float(t))])
    assert nudges[:2] == [NUDGE_1, NUDGE_2_TYPING] and NUDGE_2 not in nudges
    assert not any(w in n.lower() for n in nudges for w in ("keypad", "type", "press"))


def test_still_here_at_the_date_of_birth_names_the_question_only():
    s, _ = _first_ring()
    s.handle(p("repeat prescription"), 10)
    s.handle(p("Sam Lee"), 20)
    line = s._asking()
    assert line == "I'm still here. I was asking for your date of birth, whenever you're ready."


def test_once_a_session_the_same_call_again_does_not_repeat_it():
    s, _ = _first_ring()
    for t, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1990", "yes", "no thanks"]):
        s.handle(p(line), 10 + t * 10)
    out = s._again(80)                                   # the same call once more
    assert KEYPAD_PLAN not in said(out) and not s.call.keypad_ask


def test_a_caller_the_line_remembers_does_not_hear_it():
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.recalled = {"day": "2026-12-01"}
    s.handle({"type": "dtmf", "digit": "1"}, 1)
    out = s.handle({"type": "dtmf", "digit": "#"}, 3)
    assert KEYPAD_PLAN not in said(out) and "Riverside Pharmacy" in said(out)[0]


def test_your_own_call_hears_it_with_ringing_them_now():
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    _, out = _to_ringing(s)
    assert said(out) == [KEYPAD_PLAN + " " + RINGING]
    s.own_ready(DENTIST_SCN, 16.0)
    s.handle(p("I need to move my appointment on Thursday"), 30)
    ask = said(s.handle(p("Sam Lee"), 40))
    assert s.call.stage == "dob" and ask == [DENTIST["ask_dob"]]


def test_a_us_caller_hears_the_same_short_line_with_the_key_they_call_pound():
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    s.handle({"type": "setup", "callSid": "CA1", "from": "+12125550100"}, 0)
    s.handle({"type": "dtmf", "digit": "1"}, 1)
    out = s.handle({"type": "dtmf", "digit": "#"}, 3)
    assert said(out)[0] == KEYPAD_PLAN.replace("hash", "pound")


def test_off_the_receptionist_offers_it_as_before(monkeypatch):
    monkeypatch.setenv("TYT_KEYPAD_PLAN", "0")
    s, out = _first_ring()
    assert KEYPAD_PLAN not in said(out)
    s.handle(p("repeat prescription"), 10)
    assert "keypad" in said(s.handle(p("Sam Lee"), 20))[0]


def test_the_first_call_costs_about_five_seconds_more_and_no_more():
    """Thirteen words at the floor's 2.4 words/s: 5.4 s, once a session. The worry-skipped
    entry was 25.5 s (tests/test_session.py); with the line it stays under 31 s."""
    assert len(KEYPAD_PLAN.split()) == 13
    s = Session(today=TODAY, ring_url="https://h/ring.wav")
    t = len(INTRO.split()) / WORDS_PER_SECOND
    s.handle({"type": "setup"}, 0)
    out = s.handle({"type": "dtmf", "digit": "1"}, t)
    t += len(said(out)[-1].split()) / WORDS_PER_SECOND
    out = s.handle({"type": "dtmf", "digit": "#"}, t)
    assert said(out)[0] == KEYPAD_PLAN
    assert t + len(KEYPAD_PLAN.split()) / WORDS_PER_SECOND + RING_S <= 31.0


def test_a_caller_on_a_us_number_hears_pound_everywhere():
    """Heard on a live call of 23.12: "or pound to skip" about the worry, then "then hash" about the date."""
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1", "from": "+15551234567"}, 0)
    heard, t = [], 1
    for k in ("1", "1", "7"):
        heard += said(s.handle({"type": "dtmf", "digit": k}, t))
        t += 1
    for k in range(5, 40):
        heard += said(s.tick(float(k)))
        if s.stage == "call":
            break
    for i, words in enumerate(("a refill please", "Sam Lee", "something", "something else", "I told you")):
        heard += said(s.handle(p(words), 50 + 10 * i))
    assert "pound" in " ".join(heard) and "hash" not in " ".join(heard).lower()
