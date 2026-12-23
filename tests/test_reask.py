"""A question the caller did not get to hear is asked again, once.

Any sound from the caller stops the line mid-sentence (Relay does that, and it should).
If the sound was a cough or the start of a block, both sides then wait for each other:
the caller for the rest of the question, the line for an answer. Rule:

  the question itself was cut off (not just the words after it)
  + no words from the caller since
  + REASK_S of silence
  -> the line says what it was asking, once, and the waiting starts again from there.

A question that was heard is never repeated: silence after it is the caller's time.
"""
import pytest

from tyt.floor import FIRST_NUDGE_S, NUDGE_1, REASK_S
from tyt.receptionist import check_wording
from tyt.session import Session

from replay import STEP, run
from test_loop import TODAY, key, p, said

DOB_Q = "Thanks. And your date of birth? Say it, or type it on the keypad: day, month, year, then hash."


def at_dob():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 1.5)                    # the worry
    s.handle(key("7"), 2)
    s.handle(p("repeat prescription"), 10)
    out = s.handle(p("Sam Lee"), 20)
    assert said(out) == [DOB_Q]
    return s, 20.0


def cut(t, played):
    return {"t": t, "in": "interrupt", "utterance": played}


def test_a_question_cut_off_before_it_was_asked_is_asked_again_after_reask_s():
    s, t = at_dob()
    s, out = run([cut(t + 0.8, "Thanks. And your")], until=t + 0.8 + REASK_S + FIRST_NUDGE_S + 12, session=s)
    (at, again), (at2, nudge) = [(a, x) for a, x in out_text(out)]
    assert "date of birth" in again and "keypad" in again and again.startswith("I'm still here.")
    assert t + 0.8 + REASK_S <= at <= t + 0.8 + REASK_S + STEP
    assert nudge == NUDGE_1 and at2 - at >= FIRST_NUDGE_S           # then the usual waiting, from the start
    assert s.call.stage == "dob"


def out_text(out):
    return [(t, m["token"]) for t, m in out if m.get("type") == "text"]


def test_a_question_that_was_heard_is_not_repeated():
    """Cut in the keypad sentence, after "date of birth?": the caller knows what was asked."""
    s, t = at_dob()
    s, out = run([cut(t + 2.5, "Thanks. And your date of birth? Say it, or")], until=t + 14, session=s)
    assert out_text(out) == []


def test_words_from_the_caller_cancel_the_repeat_and_the_block_is_held():
    s, t = at_dob()
    evs = [cut(t + 0.8, "Thanks. And"), {"t": t + 1.4, "in": "prompt", "text": "The th", "last": False},
           {"t": t + 6.5, "in": "prompt", "text": "The th", "last": True}]
    s, out = run(evs, until=t + 14, session=s)
    assert out_text(out) == []


def test_without_the_played_text_the_clock_decides():
    s, t = at_dob()
    s, out = run([cut(t + 0.5, "")], until=t + 7, session=s)
    assert len(out_text(out)) == 1 and "date of birth" in out_text(out)[0][1]
    s, t = at_dob()
    s, out = run([cut(t + 4.0, "")], until=t + 14, session=s)     # "…date of birth?" takes about 2.5 s to say
    assert out_text(out) == []


def test_a_cut_nudge_is_not_a_question_and_silence_alone_never_repeats_one():
    s, t = at_dob()
    s, out = run([], until=t + 24, session=s)
    assert [x for _, x in out_text(out)] == [NUDGE_1]
    s, out = run([cut(t + 24.5, "I'm still")], until=t + 38, session=s)
    assert out_text(out) == []


def test_another_sound_moves_the_repeat_back_and_the_repeat_is_said_once():
    s, t = at_dob()
    s, out = run([cut(t + 0.8, "Thanks."), cut(t + 4.0, "")], until=t + 4.0 + REASK_S - STEP, session=s)
    assert out_text(out) == []
    s, out = run([], until=t + 4.0 + REASK_S + STEP, session=s)
    assert len(out_text(out)) == 1
    again_at = out_text(out)[0][0]
    s, out = run([cut(again_at + 0.5, "I'm still")], until=again_at + 13, session=s)   # the repeat cut too
    assert out_text(out) == []


def test_two_two_holds_the_repeat_as_well():
    s, t = at_dob()
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Thanks."}, t + 0.8)
    # (keys are the date while the date of birth is open, so the hold is tested one question earlier)
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 1.5)                    # the worry
    s.handle(key("7"), 2)
    out = s.handle(p("repeat prescription"), 10)
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Sure."}, 10.4)
    assert said(s.handle(key("2"), 11)) == ["Of course. I'll wait."]
    assert said(s.handle(key("2"), 12)) == []
    s, out = run([], until=100, session=s)
    assert out_text(out) == []


CALL = ["repeat prescription", "Sam Lee", "the first of May 1990", "yes"]
STAGES = {
    "worry": [],
    "predict": ["[key] 1"],
    "reason": ["[key] 1", "[key] 7"],
    "name": ["[key] 1", "[key] 7"] + CALL[:1],
    "dob": ["[key] 1", "[key] 7"] + CALL[:2],
    "confirm": ["[key] 1", "[key] 7"] + CALL[:3],
    "anything else": ["[key] 1", "[key] 7"] + CALL,
    "happened": ["[key] 1", "[key] 7"] + CALL + ["no thanks"],
    "said_it": ["[key] 1", "[key] 7"] + CALL + ["no thanks", "No."],
    "after the call": ["[key] #"] + CALL + ["no thanks"],            # the worry skipped: the 0-10 question
    "offer": ["[key] #"] + CALL + ["no thanks", "about a three"],
}
EXPECT = {"worry": "most worried", "predict": "zero to ten", "reason": "how I can help", "name": "your name",
          "dob": "date of birth", "confirm": "the 1st of May, 1990", "anything else": "anything else",
          "happened": "if that happened", "said_it": "if you said what you rang for",
          "after the call": "how badly", "offer": "Press one"}


@pytest.mark.parametrize("stage", list(STAGES))
def test_every_question_has_its_own_short_repeat(stage):
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    out = s.handle(key("1"), 1)
    t = 2.0
    for line in STAGES[stage]:
        out = s.handle(key(line[-1]) if line.startswith("[key]") else p(line), t)
        t += 10
    asked = said(out)[-1]
    asked_at = t - 10 if STAGES[stage] else 1.0
    s, out = run([cut(asked_at + 0.3, asked.split()[0])], until=asked_at + 0.3 + REASK_S + STEP, session=s)
    (again,) = [x for _, x in out_text(out)]
    assert EXPECT[stage] in again and not check_wording(again)
    assert len(again.split()) <= 22 and "as I said" not in again


# 23.12, a call on the real phone network: a key pressed over the greeting reaches us as `dtmf`, and Relay's
# `interrupt` for the sentence it cut comes a few ms later, when the next question has already been sent.
@pytest.mark.parametrize("keys", [["1"], ["1", "1"], ["1", "1", "7"]])
def test_a_key_over_the_line_does_not_make_it_repeat_the_next_question(keys):
    s, t = Session(today=TODAY), 3.0
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    for k in keys:
        asked = said(s.handle(key(k), t))
        assert asked
        s.handle({"type": "interrupt", "utteranceUntilInterrupt": "An AI practice line for"}, t + 0.002)
        t += 3.0                                # the next key comes over the question too
    t -= 3.0
    end = s.floor.agent_speaking_until
    assert end > t + 0.5                        # the question is still being said
    x = t
    while x < end + FIRST_NUDGE_S - 0.5:
        x += 0.25
        out = said(s.tick(x))
        assert not any("still here" in line for line in out), (x - t, out)


def test_a_cough_later_in_that_question_still_gets_it_said_again():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 3.0)
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": "An AI practice line for"}, 3.002)
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": "What are you"}, 4.0)
    out = []
    for i in range(1, 30):
        out += said(s.tick(4.0 + i * 0.25))
    assert any("I was asking" in line for line in out)


def test_a_sound_right_after_a_spoken_answer_is_not_taken_for_a_key():
    s, t = at_dob()                             # keys 1, 1, 7, then two spoken answers
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": ""}, t + 0.3)
    s, out = run([], until=t + 0.3 + REASK_S + STEP, session=s)
    assert len(out_text(out)) == 1 and "date of birth" in out_text(out)[0][1]


def test_a_key_over_the_offer_does_not_repeat_the_receptionists_hello(monkeypatch):
    """The key brings two sentences, the coach's tip and then her hello: the question starts later than the key."""
    monkeypatch.setenv("TYT_DISCLOSE", "1")
    monkeypatch.setenv("TYT_KEYPAD_PLAN", "1")
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    for t, k in ((3.0, "1"), (6.0, "1"), (8.0, "7")):
        s.handle(key(k), t)
    assert s.stage == "disclose_offer"
    out = said(s.handle(key("#"), 10.0))
    assert "how can I help" in out[-1] and len(out) == 2
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Some people start by"}, 10.001)
    x, end = 10.0, s.floor.agent_speaking_until
    while x < end + FIRST_NUDGE_S - 0.5:
        x += 0.25
        assert said(s.tick(x)) == [], x
