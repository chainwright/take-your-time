"""Closing the loop (judge review r2, W4/W5): the worry named before the call and how sure the
caller is of it, then after the call whether it happened and whether they still said what they
rang for, and what the line makes of that. With the worry skipped, the old after question."""
import json
import re
from datetime import date

import pytest

from tyt import care
from tyt.receptionist import check_wording
from tyt.session import (ASK_AFTER, ASK_SURE, ASK_WORRY, BYE_FIRST_CALL_UNFINISHED, HAPPENED_KEYS, OFFER_BUSIER,
                         OFFER_SAME, ONE_WAIT_S, SAID_IT_KEYS, WORRY_KEYS, Session)

TODAY = date(2026, 12, 11)
TASK = "You ordered your repeat prescription."


def p(text, last=True):
    return {"type": "prompt", "voicePrompt": text, "last": last, "lang": "en-US"}


def key(d):
    return {"type": "dtmf", "digit": d}


def said(out):
    return [m["token"] for m in out if m["type"] == "text"]


def call_through(s, t):
    for i, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1990", "yes"]):
        s.handle(p(line), t + 10 + 10 * i)
    return s.handle(p("no that's all thanks"), t + 50)


def to_debrief(worry="1", sure="7", scen="1", t=0.0):
    """A whole first call, up to the coach's first question after it. `worry` is a key or the
    caller's words, said once the question is out; "#" skips (and then no sureness is asked).
    -> (session, messages, clock)."""
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, t)
    s.handle(key(scen), t + 1)
    s.handle(key(worry) if len(worry) == 1 else p(worry), t + 15)
    if s.stage == "predict":
        s.handle(key(sure) if len(sure) == 1 else p(sure), t + 20)
    out = call_through(s, t + 20)
    assert s.stage == ("debrief" if s.worry is None else "happened")
    return s, out, t + 80


# ---- before the call: the worry, and how sure ------------------------------------------------

def test_the_worry_question_comes_after_the_menu_and_the_sureness_after_the_worry():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "from": "+447700900011"}, 0)
    assert said(s.handle(key("1"), 1)) == [ASK_WORRY] and s.stage == "worry"
    assert ASK_WORRY == ("What are you most worried will happen? One: they'll get impatient. "
                         "Two: I won't get my name out. Three: they'll hang up. Or hash to skip.")
    assert said(s.handle(key("2"), 2)) == [ASK_SURE] == ["How sure, zero to ten? Ten is certain."]
    assert s.worry == "name" and s.stage == "predict"
    assert "Riverside Pharmacy" in said(s.handle(key("6"), 3))[0] and s.prediction == 6


def test_a_caller_on_a_us_number_hears_pound_not_hash():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "from": "+12025550123"}, 0)
    assert said(s.handle(key("1"), 1)) == [ASK_WORRY.replace("hash", "pound")]


@pytest.mark.parametrize("worry, clause", [("1", "they'd get impatient"), ("2", "you wouldn't get your name out"),
                                           ("3", "they'd hang up")])
def test_each_worry_key_is_said_back_in_the_lines_own_words_after_the_call(worry, clause):
    s, out, _ = to_debrief(worry, "7")
    assert said(out)[-1] == (f"That's the end of the practice call. {TASK} "
                             f"You were 7 out of ten sure {clause}. Did that happen? Yes, no, or partly.")


@pytest.mark.parametrize("words, worry", [
    ("They'll get impatient.", "impatient"), ("That I won't get my name out.", "name"),
    ("that they'll hang up on me", "hang_up"), ("Number two.", "name"), ("Three.", "hang_up"),
    ("the first one", "impatient"), ("That they'll rush me.", "impatient"),
    ("That I'll go red.", "other"), ("They'll talk over me.", "other")])
def test_a_spoken_worry_is_one_of_the_three_or_other(words, worry):
    s, _, _ = to_debrief(words, "7")
    assert s.worry == worry and s.summary()["worry"] == worry


def test_a_worry_in_the_callers_own_words_is_never_said_back():
    s, out, t = to_debrief("That I'll go red and they'll laugh.", "8")
    q = said(out)[-1]
    assert q.endswith("You were 8 out of ten sure of what you feared. Did that happen? Yes, no, or partly.")
    lines = q + " ".join(said(s.handle(p("Partly."), t)) + said(s.handle(p("Yes."), t + 3)))
    assert not re.search(r"\b(?:red|laugh)\b", lines.lower()), lines
    assert "worry" in s.summary() and s.summary()["worry"] == "other"


@pytest.mark.parametrize("skip", ["#", "Skip.", "None.", "Nothing really.", "I'm not worried.", "I don't know."])
def test_hash_or_skip_goes_on_with_no_prediction_and_the_old_after_question(skip):
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    out = s.handle(key(skip) if skip == "#" else p(skip), 15)
    assert "Riverside Pharmacy" in said(out)[0]          # no sureness question: straight to the call
    assert s.worry is None and s.prediction is None
    q = said(call_through(s, 20))[-1]
    assert q == f"That's the end of the practice call. {TASK} {ASK_AFTER}" and "you said" not in q
    out = said(s.handle(p("a four"), 80))[0]
    assert out.startswith("You say 4 out of ten. Before the real call, try naming what worries you most, "
                          "then see if it happens.")


@pytest.mark.parametrize("answer", [key("5"), key("0"), p("seven"), p("Ten.")])
def test_a_number_at_the_worry_question_gets_the_keys_once_then_counts_as_a_skip(answer):
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    assert said(s.handle(answer, 15)) == [WORRY_KEYS] and s.stage == "worry"
    assert said(s.handle(key("2"), 20)) == [ASK_SURE] and s.worry == "name"   # the keys line is answered
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    s.handle(answer, 15)
    out = s.handle(answer, 20)
    assert "Riverside Pharmacy" in said(out)[0] and s.worry is None


def test_ten_is_one_then_zero_and_a_lone_one_waits_for_it():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("3"), 2)                                 # "they'll hang up": no wait, 3 is not the start of 10
    assert s.stage == "predict"
    assert s.handle(key("1"), 3) == [] and s.stage == "predict"
    assert "Riverside Pharmacy" in said(s.handle(key("0"), 3.5))[0] and s.prediction == 10
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 2)                                 # worry "impatient": a 1 here does not wait
    assert s.stage == "predict" and s.worry == "impatient"
    s.handle(key("1"), 3)
    assert s.tick(3 + ONE_WAIT_S - 0.5) == []
    assert "Riverside Pharmacy" in said(s.tick(3 + ONE_WAIT_S))[0] and s.prediction == 1


def test_oh_is_not_zero_in_a_spoken_sureness():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 2)
    s.handle(p("oh, maybe a six"), 8)
    assert s.prediction == 6


def test_no_sureness_still_names_the_worry_after_the_call():
    s, out, _ = to_debrief("1", "I'm not sure")
    assert s.prediction is None
    assert said(out)[-1].endswith("You were worried they'd get impatient. Did that happen? Yes, no, or partly.")


# ---- after the call: did that happen, did you say what you rang for --------------------------

@pytest.mark.parametrize("happened, said_it, h, felt, offer, reflection", [
    ("No.", "Yes.", "no", "better", OFFER_BUSIER,
     f"So it didn't happen, and you ordered your repeat prescription. That's worth remembering before the real call."),
    ("Partly.", "Yes.", "partly", "same", OFFER_SAME,
     "So it partly happened, and you ordered your repeat prescription all the same. "
     "That's the part to take into the real call."),
    ("Yes, they did.", "Mostly.", "yes", "same", OFFER_SAME,
     "So it happened, and you ordered your repeat prescription all the same. That's the part to take into the real call."),
    ("Yes.", "No.", "yes", "hard", OFFER_SAME, "So it happened. One hard practice is not a forecast for the real call."),
    ("A bit.", "Not yet.", "partly", "hard", OFFER_SAME,
     "So it partly happened. One hard practice is not a forecast for the real call."),
    ("No, it didn't.", "No.", "no", "hard", OFFER_SAME,
     "So that didn't happen. One hard practice is not a forecast for the real call."),
    (key("1"), key("1"), "yes", "same", OFFER_SAME, "So it happened, and"),
    (key("2"), key("1"), "no", "better", OFFER_BUSIER, "So it didn't happen, and"),
    (key("3"), key("2"), "partly", "hard", OFFER_SAME, "So it partly happened. One hard practice"),
])
def test_what_happened_and_said_it_decide_the_reflection_and_the_offer(happened, said_it, h, felt, offer, reflection):
    s, _, t = to_debrief("1", "7")
    q = said(s.handle(happened if isinstance(happened, dict) else p(happened), t))
    assert q == ["And did you say what you rang for? One yes, two no." if h == "no"
                 else "Did you still say what you rang for? One yes, two no."]
    assert s.stage == "said_it"
    out = said(s.handle(said_it if isinstance(said_it, dict) else p(said_it), t + 3))
    assert len(out) == 1 and out[0].startswith(reflection) and out[0].endswith(offer)
    assert s.stage == "offer_level" and s.felts == [felt] and s.happeneds == [h]
    assert s.summary()["happened"] == h and s.summary()["felt"] == felt


def test_it_was_too_much_is_heard_at_once_as_a_hard_call():
    s, _, t = to_debrief("2", "8")
    out = said(s.handle(p("It was too much."), t))
    assert out == [f"Thanks for telling me. One hard practice is not a forecast for the real call. {OFFER_SAME}"]
    assert s.felts == ["hard"] and s.said_its == []      # "did you say what you rang for?" is not asked on top


@pytest.mark.parametrize("worry, words, h", [
    ("2", "I didn't get my name out.", "yes"), ("2", "I couldn't say my name.", "yes"),
    ("2", "I got my name out fine.", "no"), ("1", "They were a bit impatient.", "partly"),
    ("1", "They weren't impatient at all.", "no"), ("1", "They got impatient.", "yes"),
    ("3", "They didn't hang up.", "no"), ("3", "She hung up on me.", "yes")])
def test_an_answer_about_the_worry_itself_is_read_against_it(worry, words, h):
    s, _, t = to_debrief(worry, "7")
    s.handle(p(words), t)
    assert s.happeneds == [h] and s.stage == "said_it"


@pytest.mark.parametrize("words", ["It didn't go well.", "Yes, and it was awful.", "No, but it was too much."])
def test_a_hard_call_said_at_did_that_happen_settles_it_without_the_second_question(words):
    s, _, t = to_debrief("1", "7")
    out = said(s.handle(p(words), t))
    assert len(out) == 1 and out[0].endswith(f"One hard practice is not a forecast for the real call. {OFFER_SAME}")
    assert s.felts == ["hard"] and s.said_its == [] and s.stage == "offer_level"
    assert not out[0].startswith("So that didn't happen") or words.startswith("No")   # never says it didn't when it wasn't said


def test_thinking_aloud_at_the_worry_question_is_not_a_worry():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    for t, words in ((15, "Um, let me see."), (18, "Hmm."), (20, "Good question.")):
        assert said(s.handle(p(words), t)) == [] and s.stage == "worry" and s.worry is None
    assert said(s.handle(p("Two."), 25)) == [ASK_SURE] and s.worry == "name"


def test_an_unclear_answer_gets_the_keys_once_and_then_the_call_goes_on():
    s, _, t = to_debrief("1", "7")
    assert said(s.handle(p("Hmm, I can't remember."), t)) == [HAPPENED_KEYS] and s.stage == "happened"
    assert said(s.handle(p("Who knows."), t + 3)) == ["Did you still say what you rang for? One yes, two no."]
    assert said(s.handle(p("Well, I'm not sure."), t + 6)) == [SAID_IT_KEYS]
    out = said(s.handle(p("Yes."), t + 9))[0]
    assert out.startswith("Thanks for telling me. And you ordered your repeat prescription.") and OFFER_BUSIER in out
    assert s.happeneds == [None] and s.felts == ["okay"]


def test_bye_at_either_question_ends_with_the_real_call_pointer():
    for answer_first in (False, True):
        s, _, t = to_debrief("1", "7")
        if answer_first:
            s.handle(p("Partly."), t)
        out = s.handle(p("Bye."), t + 3)
        assert out[-1]["type"] == "end" and said(out)[0].startswith("Okay.") and "real call" in said(out)[0]


@pytest.mark.parametrize("where", ["worry", "predict", "happened", "said_it"])
def test_star_at_each_new_question_stops(where):
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    if where != "worry":
        s.handle(key("1"), 2)
    if where in ("happened", "said_it"):
        s.handle(key("7"), 3)
        call_through(s, 0)
    if where == "said_it":
        s.handle(p("Partly."), 60)
    assert s.stage == where
    out = s.handle(key("*"), 70)
    assert out[-1]["type"] == "end"
    if where in ("worry", "predict"):
        assert said(out) == [BYE_FIRST_CALL_UNFINISHED]
    else:
        assert "real call" in said(out)[0] and json.loads(out[-1]["handoffData"])["completed"] is True


@pytest.mark.parametrize("where", ["worry", "predict", "happened", "said_it"])
def test_crisis_words_at_each_new_question_go_to_the_support_line(where):
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    if where != "worry":
        s.handle(key("1"), 2)
    if where in ("happened", "said_it"):
        s.handle(key("7"), 3)
        call_through(s, 0)
    if where == "said_it":
        s.handle(p("Partly."), 60)
    assert s.stage == where
    assert said(s.handle(p("I want to kill myself"), 70)) == [care.CRISIS] and s.stage == "support"


def test_stop_at_the_worry_question_steps_out_with_its_own_hint():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    out = said(s.handle(p("I can't do this."), 5))
    assert out == [care.STEP_OUT] and s.stage == "stepped_out"
    assert said(s.handle(key("1"), 8)) == [f"Okay. {ASK_WORRY}"] and s.stage == "worry"
    assert care.HINTS["worry"].startswith("I asked what you're most worried will happen")


def test_nothing_the_coach_says_praises_how_the_caller_spoke():
    for first, second in [("No.", "Yes."), ("Partly.", "Yes."), ("Yes.", "No."), ("It was awful.", None),
                          ("I don't know", "I don't know")]:
        s, q, t = to_debrief("2", "7")
        lines = said(q) + said(s.handle(p(first), t))
        if second:
            lines += said(s.handle(p(second), t + 3))
        lines += said(s.handle(p("no"), t + 6))
        for line in lines:
            assert not check_wording(line), line
            assert not any(w in line.lower() for w in ("well done", "you did it", "proud", "brave", "fluent",
                                                       "great", "amazing", "you sound", "your speech")), line


# ---- with the worry skipped: the after question as before -------------------------------------

@pytest.mark.parametrize("answer", ["about a three", "Maybe a 3.", "It went better than I thought. Maybe a 3.",
                                    "three out of ten", "I said seven but it was a three", "th three"])
def test_a_spoken_number_is_understood_after_a_skipped_worry(answer):
    s, _, t = to_debrief("#")
    out = said(s.handle(p(answer), t))
    assert out[0].startswith("You say 3 out of ten.") and "real call" in out[0]
    assert s.summary()["after"] == 3


def test_a_key_answers_the_after_question_and_one_then_zero_is_ten():
    s, _, t = to_debrief("#")
    assert said(s.handle(key("2"), t))[0].startswith("You say 2 out of ten.")
    s, _, t = to_debrief("#")
    assert s.handle(key("1"), t) == []
    assert said(s.handle(key("0"), t + 0.5))[0].startswith("You say 10 out of ten.")
    s, _, t = to_debrief("#")
    s.handle(key("1"), t)
    assert said(s.tick(t + 2.0))[0].startswith("You say 1 out of ten.")


def test_a_phrase_without_a_number_is_understood_after_a_skipped_worry():
    # "fine" and "awful" describe the call; they are not a comparison with a guess (read-through, 20.12)
    for phrase, felt in [("better than I thought", "better"), ("it wasn't that bad", "better"), ("fine", "okay"),
                         ("not as bad as I thought", "better"), ("worse than I expected", "worse"), ("awful", "hard"),
                         ("not good", "hard"), ("pretty bad", "hard"), ("about the same", "same"),
                         ("as expected really", "same"), ("I don't know", None)]:
        s, _, t = to_debrief("#")
        s.handle(p(phrase), t)
        assert s.summary()["felt"] == felt, phrase


def test_a_hard_call_gets_no_busier_level_after_a_skipped_worry():
    s, _, t = to_debrief("#")
    out = said(s.handle(p("awful, like an eight"), t))[0]
    assert out.startswith("You say 8 out of ten.") and "busier" not in out and "same receptionist" in out
    better = said(to_debrief("#")[0].handle(p("a three"), 60))[0]
    assert "busier receptionist" in better


# ---- the reminder to try the real call survives every way out ---------------------------------

def test_star_at_the_offer_keeps_the_real_call_reminder():
    s, _, t = to_debrief("1", "7")
    s.handle(p("No."), t)
    s.handle(p("Yes."), t + 3)
    out = s.handle(key("*"), t + 5)
    assert "real call" in said(out)[0] and out[-1]["type"] == "end"


def test_star_before_answering_the_question_keeps_it_too():
    s, _, t = to_debrief("1", "7")
    out = s.handle(key("*"), t)
    assert "real call" in said(out)[0] and out[-1]["type"] == "end"
    assert json.loads(out[-1]["handoffData"])["completed"] is True


def test_star_after_a_hard_call_does_not_push():
    s, _, t = to_debrief("1", "4")
    s.handle(p("Yes."), t)
    s.handle(p("No."), t + 3)                             # did not say what they rang for: hard
    bye = said(s.handle(key("*"), t + 5))[0]
    assert "real call" in bye and "now is a good time" not in bye


def test_star_in_the_middle_of_the_first_call_puts_no_pressure_on():
    s = Session(today=TODAY)
    s.handle({"type": "setup"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 2)
    s.handle(key("5"), 3)
    s.handle(p("repeat prescription"), 10)
    assert said(s.handle(key("*"), 15)) == ["Okay, stopping here. You can call back any time."]


def _second_call(worry="1"):
    s, _, t = to_debrief(worry, "7")
    s.handle(p("No."), t)
    s.handle(p("Yes."), t + 3)
    s.handle(key("1"), t + 5)                             # yes to the busier receptionist
    assert s.level == 2 and s.stage == "call"
    for i, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1990", "yes"]):
        s.handle(p(line), t + 20 + 10 * i)
    return s, said(s.handle(p("no that's all"), t + 60))[-1], t + 70


def test_second_call_asks_only_if_it_happened_this_time_and_compares_the_two():
    s, q, t = _second_call()
    assert q == ("That's the end of the second call. You ordered your repeat prescription again. "
                 "You were worried they'd get impatient. Did that happen this time? Yes, no, or partly.")
    out = s.handle(p("Partly."), t)
    assert said(out) == ["The first time it didn't happen. This time it partly happened. You still got it done. "
                         "That's the part to take into the real call. Try it when you're ready. Bye for now."]
    assert out[-1]["type"] == "end"
    summ = json.loads(out[-1]["handoffData"])
    assert summ["levels_done"] == 2 and summ["happened"] == "partly" and summ["said_it"] == "yes"
    assert s.felts == ["better", "same"]


def test_second_call_with_the_same_answer_says_it_once():
    s, _, t = _second_call()
    out = said(s.handle(p("No."), t))[0]
    assert out.startswith("This time it didn't happen. That's worth remembering before the real call.")


def test_second_call_after_a_worry_in_the_callers_own_words():
    s, q, t = _second_call("That I'll go red.")
    assert q.endswith("again. Did what you feared happen this time? Yes, no, or partly.") and not re.search(r"\bred\b", q)


# ---- the busier receptionist: brisker words, the same patience -------------------------------

from tyt.floor import NUDGE_1
from tyt.receptionist import SCENARIOS, Call
from tyt.session import PATIENCE

TURNS = ["I need my repeat prescription", "Sam Lee", "sorry what", "the first of May 1991",
         "no, the first of May 1990", "no", "the first of May 1990", "yes", "can it be delivered", "yes",
         "no that's all"]


def lines_at(level, scen):
    c = Call(SCENARIOS[scen], today=TODAY, level=level)
    return [c.opening()] + [c.hear(t) for t in TURNS]


@pytest.mark.parametrize("scen", ["pharmacy", "doctor", "bank"])
def test_every_line_of_the_busier_receptionist_is_its_own_and_shorter(scen):
    warm, busy = lines_at(1, scen), lines_at(2, scen)
    assert len(warm) == len(busy) == len(TURNS) + 1
    for a, b in zip(warm, busy):
        assert a != b, a                                   # it used to be the same script with one new greeting
        assert len(b.split()) <= len(a.split()), (a, b)
        assert not check_wording(b), b
        assert not any(w in b.lower() for w in ("hello?", "say again", "quick", "waiting", "haven't got")), b
    assert sum(len(b.split()) for b in busy) <= 0.75 * sum(len(a.split()) for a in warm)
    assert all("the 1st of May, 199" in b for b in (busy[4], busy[7]))     # the read-back keeps the date in full


def test_busier_receptionist_is_spoken_through_the_session_and_patience_is_unchanged():
    s, _, t = to_debrief("1", "7")
    s.handle(p("No."), t)
    s.handle(p("Yes."), t + 3)
    out = s.handle(key("1"), t + 5)
    assert said(out)[-1] == SCENARIOS["pharmacy"].busy["greeting"]
    # open question: Relay patience is the long one again, and a block is held exactly as before
    assert {"type": "config", "session": PATIENCE["long"]} in out
    assert s.handle(p("I I need a"), t + 15) == []
    quiet = [m for k in range(1, 16) for m in s.tick(t + 15 + k)]
    assert said(quiet) == [NUDGE_1]                        # first words after 15 s of silence, the same words
    out = said(s.handle(p("repeat prescription"), t + 40))
    assert out == [SCENARIOS["pharmacy"].busy["ask_name"]]
    out = s.handle(p("Sam Lee"), t + 50)
    assert "keypad" in said(out)[0] and out[-1]["_voice"]["must_keep"] == "keypad"
    out = s.handle(p("the first of May 1990"), t + 60)
    assert out[-1]["_voice"]["must_keep"] == "the 1st of May, 1990" and out[-1]["_voice"]["manner"] == "busy"


@pytest.mark.parametrize("answer", ["Hardly.", "Barely, to be honest.", "Hardly at all."])
def test_hardly_and_barely_are_partly(answer):
    """Live self-call 21.12: "Partly." came through the recogniser as "Hardly." and was asked again."""
    from tyt.session import _happened
    assert _happened(answer, "impatient") == "partly"
