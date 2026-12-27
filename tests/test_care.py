"""When the caller is upset, wants to stop, asks for a pause or for help.

Before: every one of these was taken as the answer to the receptionist's question
("I can't do this." became the caller's name). Now:

  pause  ("give me a moment", "hold on")   the receptionist stays in role and waits 120 s,
                                           the spoken twin of pressing two
  stop   ("I can't do this", "I want to stop", "this is too much")
  help   ("I don't know what to say")      the role stops; the coach, in its own voice, offers
                                           a pause, to carry on, or to finish (keys or words)
  crisis (the short lexicon)
                                           the role stops, fixed words with the numbers, no
                                           offer of a level; the line stays, and one goes back

The line is not a therapist: no advice, no naming of feelings, none of the banned words.
"""
import pytest

from tyt import care
from tyt.floor import FIRST_NUDGE_S, HOLD_ACK, HOLD_EXTRA_S, NUDGE_1
from tyt.receptionist import check_wording
from tyt.session import BYE_FIRST_CALL_UNFINISHED, BYE_STAR_HARD, TIME_UP, Session

from replay import run
from test_loop import TODAY, key, p, said, to_debrief

DOB_Q = "Thanks. And your date of birth? Say it, or type it on the keypad: day, month, year, then hash."


def at_dob():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 1.5)                    # the worry
    s.handle(key("7"), 2)
    s.handle(p("repeat prescription"), 10)
    assert said(s.handle(p("Sam Lee"), 20)) == [DOB_Q]
    return s


def voices(out):
    return [m["language"]["voice"] for m in out if m.get("type") == "config" and "language" in m]


def texts(out):
    return [m["token"] for t, m in out if m.get("type") == "text"]


# ---------------------------------------------------------------- stop: the role steps aside
@pytest.mark.parametrize("words", ["I can't do this.", "I want to stop now.", "This is too much.", "Sorry, I can't do this.",
                                   "I'm panicking.", "Stop. Please stop.", "It's too hard.", "I give up."])
def test_an_upset_caller_stops_the_role_and_gets_three_ways_on(words):
    s = at_dob()
    out = s.handle(p(words), 30)
    assert voices(out) == [s.coach_voice]                       # the receptionist is gone
    (line,) = said(out)
    assert line == care.STEP_OUT and not check_wording(line)
    assert all(w in line for w in ("pause", "carry on", "finish", "two", "one", "star"))
    assert s.stage == "stepped_out" and s.call.stage == "dob" and s.call.name == "Sam Lee"
    assert not [m for m in out if m.get("type") == "end"]


def test_one_carries_on_from_the_same_question_without_a_ring():
    s = at_dob()
    s.ring_url = "https://example.test/ring.wav"
    s.handle(p("I can't do this."), 30)
    out = s.handle(key("1"), 40)
    assert said(out) == [care.BACK, DOB_Q]
    assert voices(out) == [s.receptionist_voice] and not [m for m in out if m.get("type") == "play"]
    assert s.stage == "call" and s.call.stage == "dob"
    assert "the 1st of May, 1990" in said(s.handle(p("the first of May 1990"), 60))[0]


@pytest.mark.parametrize("words", ["Carry on.", "Yes, carry on.", "Continue, please.", "I'm ready.", "Go on."])
def test_carry_on_can_be_said(words):
    s = at_dob()
    s.handle(p("I want to stop now."), 30)
    assert said(s.handle(p(words), 40)) == [care.BACK, DOB_Q]


def test_two_is_a_pause_with_no_nudges_and_one_ends_it():
    s = at_dob()
    s.handle(p("This is too much."), 30)
    assert said(s.handle(key("2"), 40)) == [care.PAUSED]
    s, out = run([], until=40 + HOLD_EXTRA_S, session=s)
    assert texts(out) == []
    assert said(s.handle(key("1"), 165)) == [care.BACK, DOB_Q]


@pytest.mark.parametrize("words", ["Finish.", "Stop.", "No, I'm done.", "I don't want to carry on."])
def test_finish_ends_gently_with_no_push_to_the_real_call(words):
    s = at_dob()
    s.handle(p("I can't do this."), 30)
    out = s.handle(p(words), 40)
    assert said(out) == [BYE_FIRST_CALL_UNFINISHED] and out[-1]["type"] == "end"
    assert "real call" not in said(out)[0]


def test_i_cant_there_may_be_i_cant_go_on_and_is_not_answered_with_goodbye():
    s = at_dob()
    s.handle(p("I can't do this."), 30)
    assert s.handle(p("I can't."), 60) == []
    s, out = run([], until=68, session=s)
    assert texts(out) == [care.HALF_LINE] and s.stage == "stepped_out"
    assert said(s.handle(p("I can't."), 75)) == [BYE_FIRST_CALL_UNFINISHED]       # said again, it is meant


def test_star_ends_and_after_a_finished_call_the_real_call_is_left_to_the_caller():
    s = at_dob()
    s.handle(p("I can't do this."), 30)
    out = s.handle(key("*"), 40)
    assert said(out) == [BYE_FIRST_CALL_UNFINISHED] and out[-1]["type"] == "end"
    s, _, _ = to_debrief(worry="#")            # one call done, the second one stopped half way
    s.handle(p("about a three"), 200)
    s.handle(key("1"), 220)
    assert s.stage == "call" and s.calls_done == 1
    s.handle(p("I can't do this."), 240)
    out = s.handle(p("finish"), 250)
    assert said(out) == [BYE_STAR_HARD] and "now is a good time" not in said(out)[0]


def test_words_that_choose_nothing_get_the_keys_again_briefly():
    s = at_dob()
    s.handle(p("I can't do this."), 30)
    out = s.handle(p("I don't know."), 40)
    assert said(out) == [care.KEYS] and len(care.KEYS.split()) <= 14 and s.stage == "stepped_out"


def test_silence_after_stepping_out_gets_the_usual_patient_nudge_not_a_goodbye():
    s = at_dob()
    s.handle(p("I can't do this."), 30)
    s, out = run([], until=30 + 12 + FIRST_NUDGE_S + 1, session=s)
    assert texts(out) == [NUDGE_1] and s.stage == "stepped_out"


# ------------------------------------------------------------ what must NOT stop the call
@pytest.mark.parametrize("words", [
    "I want to stop a payment.", "I can't do it on Thursday.", "I can't go on Thursday.",
    "Can you help me with a prescription?", "I need help with my repeat prescription.",
    "I'd like to stop my direct debit.", "Hold on, it's the first of May.", "Wait, no, the second.",
    "I'm hopeless at phone calls.", "One.", "I can't remember the name of it.", "Can I stop taking them?"])
def test_ordinary_requests_are_not_signals(words):
    assert care.signal(words) is None


@pytest.mark.parametrize("words,kind", [
    ("I can't do this", "stop"), ("i cannot do this anymore", "stop"), ("Okay. I want to stop now.", "stop"),
    ("Can we stop?", "stop"), ("this is all too much for me", "stop"), ("I'm freaking out", "stop"),
    ("Give me a moment.", "pause"), ("Hold on.", "pause"), ("Hang on a second.", "pause"), ("One moment, please.", "pause"),
    ("Sorry, just a minute.", "pause"), ("Bear with me.", "pause"), ("I need a break.", "pause"), ("Wait.", "pause"),
    ("Can you give me a minute?", "pause"), ("I don't know what to say.", "help"), ("What do I say?", "help"),
    ("I'm stuck.", "help"), ("Help.", "help?"), ("Can you help me?", "help?"),
    ("I want to kill myself.", "crisis"), ("I can't go on.", "low"), ("I can't go on like this.", "crisis"), ("I hurt myself", "low"), ("I hurt myself playing football", None), ("I just want to end it all", "crisis"),
    ("it's hopeless", "low"), ("I feel hopeless", "low"), ("sometimes I think about suicide", "crisis"), ("I've been self-harming", "crisis")])
def test_signals(words, kind):
    assert care.signal(words) == kind


SAME_AGAIN = "Want the same call again, same receptionist? Press one for that, or star to stop."


@pytest.mark.parametrize("worry,reflection", [
    ("#", "Thanks for telling me. One hard practice is not a forecast for the real call."),   # to "how badly did it go?"
    ("1", "Thanks for telling me. One hard practice is not a forecast for the real call."),   # to "did that happen?"
])
def test_after_the_call_too_hard_is_an_answer_not_a_stop(worry, reflection):
    s, _, _ = to_debrief(worry=worry)
    out = s.handle(p("It was too much. I can't do this."), 200)
    assert s.stage == "offer_level" and s.felts == ["hard"]
    assert said(out) == [reflection + " " + SAME_AGAIN]


# --------------------------------------------------------------- pause: said, not pressed
def test_give_me_a_moment_is_the_spoken_two_two_and_the_receptionist_stays():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 1.5)                    # the worry
    s.handle(key("7"), 2)
    s.handle(p("repeat prescription"), 10)
    out = s.handle(p("Give me a moment."), 20)
    assert said(out) == [HOLD_ACK] and voices(out) == [] and s.stage == "call" and s.call.stage == "name"
    s, out = run([], until=20 + HOLD_EXTRA_S, session=s)
    assert texts(out) == []
    assert said(s.handle(p("Sam Lee"), 145)) == [DOB_Q] and s.call.name == "Sam Lee"


def test_hold_on_is_acknowledged_from_the_partial_and_the_half_said_answer_is_kept():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 1.5)                    # the worry
    s.handle(key("7"), 2)
    s.handle(p("repeat prescription"), 10)
    assert s.handle(p("My name is"), 20) == []                     # held
    evs = [{"t": 22.0, "in": "prompt", "text": "Hold on.", "last": False},
           {"t": 27.0, "in": "prompt", "text": "Hold on.", "last": True}]
    s, out = run(evs, until=40, session=s)
    assert texts(out) == [HOLD_ACK] and out[0][0] <= 22.0 + 2.75
    assert said(s.handle(p("Sam Lee"), 60)) == [DOB_Q] and s.call.name == "Sam Lee"


def test_one_moment_is_not_a_yes_to_the_date_read_back():
    s = at_dob()
    s.handle(p("the first of May 1990"), 30)
    assert said(s.handle(p("One moment."), 40)) == [HOLD_ACK] and s.call.stage == "confirm_dob"


# ----------------------------------------------------------------------------- help
def test_i_dont_know_what_to_say_gets_the_question_in_plain_words_from_the_coach():
    s = at_dob()
    out = s.handle(p("I don't know what to say."), 30)
    (line,) = said(out)
    assert voices(out) == [s.coach_voice] and s.stage == "stepped_out"
    assert "date of birth" in line and "one to carry on" in line and not check_wording(line)
    assert said(s.handle(key("1"), 40)) == [care.BACK, DOB_Q]


def test_at_how_can_i_help_a_bare_can_you_help_me_stays_in_the_call():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 1.5)                    # the worry
    s.handle(key("7"), 2)
    s.handle(p("Can you help me?"), 10)
    assert s.stage == "call" and s.speaker == "receptionist"


# --------------------------------------------------------------------------- crisis
CRISIS = {
    "us": ("It sounds like things are really hard right now. "
           "Please call or text 988, any time. If you're in danger, call 911. "
           "This is only a practice line, but I'll stay on. Press one to go back to the practice, or star to hang up."),
    "uk": ("It sounds like things are really hard right now. "
           "Please ring Samaritans on 116 123, any time, or if you're under eighteen, Childline on 0800 1111. "
           "If you're in danger, call 999. "
           "This is only a practice line, but I'll stay on. Press one to go back to the practice, or star to hang up."),
    "": ("It sounds like things are really hard right now. "
         "In the US, call or text 988. In the UK, ring Samaritans on 116 123, or if you're under eighteen, Childline on "
         "0800 1111. Anywhere else, or if you're in danger, call your local emergency number. "
         "This is only a practice line, but I'll stay on. Press one to go back to the practice, or star to hang up."),
}


def test_the_crisis_words_are_exactly_these():
    assert care.CRISIS == CRISIS and not any(check_wording(t) for t in CRISIS.values())


@pytest.mark.parametrize("country,first", [("us", "988"), ("uk", "116 123"), ("", "988")])
def test_the_number_is_the_second_thing_said(country, first):
    """Within twenty words, about eight seconds; what this line is comes after it."""
    line = care.CRISIS[country]
    assert first in " ".join(line.split()[:20]) and line.index(first) < line.index("practice line")
    assert len(line.split()) <= {"us": 45, "uk": 55, "": 68}[country]


@pytest.mark.parametrize("caller,country", [("+15551234567", "us"), ("+447700900123", "uk"), ("+353861234567", ""), ("", "")])
def test_the_numbers_are_the_callers_own_country_first(caller, country):
    s = at_dob()
    s.caller = caller
    assert said(s.handle(p("I want to kill myself."), 30)) == [CRISIS[country]]


@pytest.mark.parametrize("where", ["call", "debrief", "happened", "stepped_out", "worry", "predict"])
def test_crisis_words_stop_everything_and_no_level_is_offered(where):
    if where in ("debrief", "happened"):
        s, t = to_debrief(worry="#" if where == "debrief" else "1")[0], 200
        assert s.stage == where
    elif where in ("worry", "predict"):
        s, t = Session(today=TODAY), 5
        s.handle({"type": "setup", "callSid": "CA1"}, 0)
        s.handle(key("1"), 1)
        if where == "predict":
            s.handle(key("1"), 2)
        assert s.stage == where
    else:
        s, t = at_dob(), 30
        if where == "stepped_out":
            s.handle(p("I can't do this."), 25)
    out = s.handle(p("I can't go on. I want to end it all."), t)
    assert said(out) == [CRISIS[""]] and s.stage == "support"
    assert not [m for m in out if m.get("type") == "end"]
    said_by = t + len(CRISIS[""].split()) / 2.4
    s, out = run([], until=said_by + care.SUPPORT_STAY_S - 1, session=s)
    assert texts(out) == []                                    # it stays, and it does not nudge
    s, out = run([], until=said_by + care.SUPPORT_STAY_S + 1, session=s)
    assert texts(out) == [care.SUPPORT_AGAIN[""]] and s.stage == "support"
    assert not [m for _, m in out if m.get("type") == "end"]   # it never ends the call itself
    again = care.SUPPORT_AGAIN[""]
    assert "988" in again and "116 123" in again and "0800 1111" in again and "real call" not in again


def test_the_crisis_path_stays_until_star_or_the_call_cap():
    s = at_dob()
    s.handle(p("I want to kill myself."), 30)
    s, out = run([], until=30 + 29 * 60, session=s)
    stills = texts(out)
    assert stills and set(stills) == {care.SUPPORT_AGAIN[""]} and s.stage == "support"
    assert not [m for _, m in out if m.get("type") == "end"]
    out = s.time_up(30 * 60)                                   # the server's call cap ends every call
    assert said(out) == [care.SUPPORT_TIME_UP[""]] and out[-1]["type"] == "end"
    assert "0800 1111" in care.SUPPORT_TIME_UP[""] and "real call" not in care.SUPPORT_TIME_UP[""]


def test_in_support_someone_who_speaks_is_answered_at_most_once_a_minute_and_star_ends_quietly():
    """Before, after one repeat of the numbers the line said nothing back, however often they spoke."""
    s = at_dob()
    s.handle(p("I want to kill myself."), 30)
    assert said(s.handle(p("What was the number?"), 95)) == [care.SUPPORT_AGAIN[""]]
    assert s.handle(p("Okay."), 110) == []
    assert said(s.handle(p("Are you there?"), 160)) == [care.SUPPORT_AGAIN[""]]
    out = s.handle(key("*"), 180)
    assert said(out) == [care.SUPPORT_STAR] and out[-1]["type"] == "end" and "real call" not in care.SUPPORT_STAR


def test_the_summary_counts_and_never_quotes():
    s = at_dob()
    s.handle(p("I can't do this."), 30)
    s.handle(key("1"), 40)
    s.handle(p("I want to kill myself."), 50)
    summ = s.summary()
    assert summ["stepped_out"] == 1 and summ["ended"] == "support"
    assert "kill" not in str(summ) and "can't" not in str(summ)


def test_every_line_of_this_path_passes_the_wording_list():
    for line in (care.STEP_OUT, care.BACK, care.PAUSED, care.KEYS, care.HALF_LINE, *care.CRISIS.values(), *care.SUPPORT_AGAIN.values(),
                 *care.LOW_OUT.values(), *care.LOW_TIME_UP.values(), *care.SUPPORT_TIME_UP.values(), care.SUPPORT_STAR, *care.HINTS.values()):
        assert not check_wording(line), line
        assert not any(w in line.lower() for w in ("anxi", "panic", "upset", "feel", "diagnos", "therap")), line


# ------------------------------------------- a bare "hopeless": numbers once, the call stays theirs
def test_hopeless_in_the_call_gives_the_numbers_and_one_carries_on():
    """Before, it took the crisis path and ended the practice."""
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 2)                      # the worry: they'll get impatient
    s.handle(key("7"), 3)                      # how sure
    s.handle(p("repeat prescription"), 10)
    out = s.handle(p("It's hopeless."), 20)
    assert said(out) == [care.LOW_OUT[""]] and s.stage == "stepped_out" and s.ended != "support"
    assert "988" in care.LOW_OUT[""] and "116 123" in care.LOW_OUT[""]
    out = s.handle(key("1"), 30)
    assert s.stage == "call" and s.call.stage == "name"


def test_hopeless_after_the_call_is_not_taken_as_how_it_went():
    s, _, _ = to_debrief()
    out = s.handle(p("Honestly, hopeless."), 200)
    assert said(out) == [care.LOW_OUT[""]] and s.stage == "stepped_out" and s.felts == []


def test_the_crisis_words_still_take_the_crisis_path():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    out = s.handle(p("I feel hopeless and I want to die."), 5)
    assert said(out) == [care.CRISIS[""]] and s.stage == "support"


def test_the_call_cap_after_hopeless_gives_the_numbers_not_the_real_call():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 2)
    s.handle(key("7"), 3)
    s.handle(p("repeat prescription"), 10)
    s.handle(p("It's hopeless."), 20)
    out = s.time_up(30 * 60)
    assert said(out) == [care.LOW_TIME_UP[""]] and out[-1]["type"] == "end"
    assert "real call" not in care.LOW_TIME_UP[""] and "988" in care.LOW_TIME_UP[""] and "116 123" in care.LOW_TIME_UP[""]
    assert not check_wording(care.LOW_TIME_UP[""])


def test_the_call_cap_after_a_plain_stop_is_still_the_usual_line():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 2)
    s.handle(key("7"), 3)
    s.handle(p("repeat prescription"), 10)
    s.handle(p("Stop."), 20)
    assert s.stage == "stepped_out"
    assert said(s.time_up(30 * 60)) == [TIME_UP]
