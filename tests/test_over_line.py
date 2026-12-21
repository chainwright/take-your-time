"""Words said while the line itself is talking.

With Relay's default (`reportInputDuringAgentSpeech="none"`) they are lost: on the self-call
of 20.12 "Yes, it is." was on the recording at 56.8-57.9 s, under the line's own read-back,
and neither a prompt nor an interrupt reached us; "Can it be delivered to my house?" arrived
as "house?". With "speech" Relay reports them. Then four things have to hold:

  * the phrase is one turn, answered once, also if Relay reports its tail a second time;
  * the line's own words coming back from a loudspeaker are not the caller;
  * a word over the welcome is not answered with the menu on top of the welcome;
  * a sound or an "okay" while the coach is still talking is not the answer to a question
    that has not been asked yet: the coach picks up from the sentence that was cut.
"""
from datetime import date

import pytest

from tyt.floor import FIRST_NUDGE_S, NUDGE_1, REASK_S, Floor
from tyt.server import twiml
from tyt.session import ASK_WORRY, INTRO, MENU_PROMPT, Session

from replay import inbound, run, spoken
from test_loop import TODAY, key, p, said, to_debrief
from test_reask import DOB_Q, at_dob


def test_twiml_asks_relay_to_report_speech_said_over_the_line(monkeypatch):
    monkeypatch.delenv("TYT_REPORT_INPUT", raising=False)
    assert 'reportInputDuringAgentSpeech="speech"' in twiml("h")
    monkeypatch.setenv("TYT_REPORT_INPUT", "none")
    assert 'reportInputDuringAgentSpeech="none"' in twiml("h")
    monkeypatch.setenv("TYT_REPORT_INPUT", "nonsense")
    assert 'reportInputDuringAgentSpeech="speech"' in twiml("h")
    monkeypatch.setenv("TYT_RELAY_DEFAULTS", "1")         # the bench baseline is Relay as it comes
    assert "reportInputDuringAgentSpeech" not in twiml("h")


# ------------------------------------------------- one phrase, one answer
def test_recorded_request_said_over_the_line_is_answered_whole_and_once():
    """Leg 07e51c got only "house?". With reporting on, its Relay would have sent what the
    other leg received for the same words; the tail may then come a second time."""
    first = [e for e in inbound("selfcall4_07e51c.jsonl") if e["t"] < 78]
    s, _ = run(first, until=78)
    assert s.call.stage == "done"
    s.floor.agent_speaking_until = 83.0                       # the line is still talking
    whole = [e for e in inbound("selfcall4_59147e.jsonl") if 78.5 < e["t"] < 82.5]
    tail = [{"t": 82.14, "in": "prompt", "text": "house?", "last": True}]
    s, out = run(whole + tail, until=90, session=s)
    replies = [x for _, x in spoken(out)]
    assert len(replies) == 1 and "delivered to your house" in replies[0]
    assert s.diagnostics()["over_line"] == 1 and s.diagnostics()["repeats_dropped"] == 1


def test_yes_said_under_the_read_back_confirms_the_date_once():
    s, t = at_dob()
    out = s.handle(p("the first of May 1990"), t + 10)
    assert "1st of May, 1990?" in said(out)[0] and s.floor.agent_speaking_until > t + 12
    s.handle(p("Yes. It", last=False), t + 11.0)
    s.handle(p("Yes. It is.", last=False), t + 11.2)
    out = s.handle(p("Yes. It is."), t + 12.0)
    assert len(said(out)) == 1 and "Anything else?" in said(out)[0] and s.call.stage == "done"
    assert s.handle(p("Yes. It is."), t + 12.3) == []          # reported again: still one answer
    assert s.diagnostics()["over_line"] == 1


def test_a_second_final_later_than_relays_shortest_wait_is_the_caller_again():
    s, t = at_dob()
    s.handle(p("the first of May 1990"), t + 10)
    s.handle(p("Yes."), t + 14)
    assert s.call.stage == "done"
    out = s.handle(p("Yes."), t + 15.5)                        # 1.5 s on: a person, not a repeat
    assert said(out) and s.diagnostics()["repeats_dropped"] == 0


# ------------------------------------------------------- the line's own words
def test_the_lines_own_words_coming_back_are_not_the_caller():
    s, t = at_dob()                                            # the date-of-birth question is playing
    assert s.handle(p("your date of", last=False), t + 1.5) == []
    assert s.handle(p("And your date of birth"), t + 2.5) == []
    assert s.call.stage == "dob" and s.floor.partial == "" and not s.floor.buffer
    assert s.diagnostics()["echoes_dropped"] == 1                 # counted per phrase, not per partial
    # ... and they do not count as the caller's sound: the first nudge comes when it would have
    ends = s.floor.agent_speaking_until
    s, out = run([], until=ends + FIRST_NUDGE_S + 1, session=s)
    assert [x for _, x in spoken(out)] == [NUDGE_1]


def test_what_is_not_an_echo():
    f = Floor()
    f.agent_said("Thank you. That's the 3rd of March, 1985?", 0.0)
    assert f.echo("the 3rd of March", 1.0) and f.echo("That's the 3rd of March 1985", 2.0)
    assert not f.echo("March", 1.0) and not f.echo("of March", 1.0)   # short answers are the caller's
    assert not f.echo("the 3rd of March 1985 yes", 2.0)       # the caller went on
    assert not f.echo("no the 4th of March", 2.0)
    assert not f.echo("the 3rd of March", 6.0)                # the line stopped a while ago: the caller repeats it


def test_the_words_claude_actually_spoke_are_what_counts():
    """The receptionist's line is re-worded before it is spoken, and spoken later than it was written."""
    s, t = at_dob()
    spoke = "Lovely, thanks. And what's your date of birth? Say it or type it on the keypad."
    s.spoke(DOB_Q, spoke, t + 1.0)
    assert s.floor.asked == spoke and s.floor.asked_at == t + 1.0
    assert s.handle(p("what's your date of birth"), t + 3.0) == []          # echo of the spoken words
    # a cough after the spoken question was out: it was heard, nothing is asked again
    s.handle({"type": "interrupt", "utteranceUntilInterrupt": "Lovely, thanks. And what's your date of birth? Say it"}, t + 4.0)
    s, out = run([], until=t + 4.0 + REASK_S + 2, session=s)
    assert spoken(out) == []


# ---------------------------------------------------------------- the welcome
def test_a_word_over_the_welcome_is_not_answered_with_the_menu_on_top_of_it():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    assert s.handle(p("Hello?"), 3.0) == [] and s.stage == "menu"
    late = len(INTRO.split()) / 2.4 + 2
    assert said(s.handle(p("Hello?"), late)) == [MENU_PROMPT]   # after it, as before


def test_after_a_word_over_the_welcome_and_then_silence_the_choices_are_said_once():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(p("Hello?"), 3.0)
    ends = s.floor.agent_speaking_until
    s, out = run([], until=ends + REASK_S + 1, session=s)
    (at, again), = spoken(out)
    assert ends + REASK_S <= at <= ends + REASK_S + 0.5
    assert again.startswith("I'm still here.") and "one for pharmacy" in again and len(again.split()) <= 22


def test_a_choice_said_over_the_welcome_is_taken():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    out = s.handle(p("The pharmacy, please."), 6.0)
    assert s.stage == "worry" and said(out) == [ASK_WORRY]


# ------------------------------------- an "okay" before the question was asked
def cut(played):
    return {"type": "interrupt", "utteranceUntilInterrupt": played}


REFLECT_3 = "You say 3 out of ten. Before the real call, try naming what worries you most, then see if it happens."


def test_okay_under_the_coachs_summary_is_not_the_rating():
    s, out, t = to_debrief(worry="#")                         # the worry skipped: the 0-10 question
    q = said(out)[-1]
    start = s.floor.asked_at
    s.handle(cut("No problem. Have a good day. That's the end of the practice call. You ordered"), start + 2.0)
    out = s.handle(p("Okay."), start + 2.8)
    assert s.stage == "debrief" and s.afters == [] and s.felts == []
    again = said(out)
    assert len(again) == 1 and again[0].startswith("You ordered your repeat prescription.")
    assert again[0].endswith("how badly did it go?") and "end of the practice call" not in again[0]
    assert again[0] in q
    out = s.handle(p("About a three."), start + 20)            # now it is an answer
    assert s.afters == [3] and said(out)[0].startswith(REFLECT_3 + " Want the same call again with a busier")


def test_okay_under_the_coachs_summary_is_not_did_that_happen():
    s, out, t = to_debrief(worry="1")
    q = said(out)[-1]
    start = s.floor.asked_at
    s.handle(cut("No problem. Have a good day. That's the end of the practice call. You ordered"), start + 2.0)
    out = s.handle(p("Okay."), start + 2.8)
    assert s.stage == "happened" and s.happeneds == [] and s.felts == []
    assert said(out) == ["You ordered your repeat prescription. You were 7 out of ten sure they'd get impatient. "
                         "Did that happen? Yes, no, or partly."]
    assert said(out)[0] in q
    out = s.handle(p("No, they didn't."), start + 20)          # now it is an answer
    assert s.happeneds == ["no"] and said(out) == ["And did you say what you rang for? One yes, two no."]


def test_a_number_before_the_question_is_still_an_answer():
    """Someone who knows what is coming, and got the word out, is not made to say it twice."""
    s, _, t = to_debrief(worry="#")
    start = s.floor.asked_at
    s.handle(cut("That's the end of the practice call."), start + 1.5)
    s.handle(p("About a three."), start + 2.5)
    assert s.afters == [3] and s.stage == "offer_level"


def offered(answer="about a three"):
    s, _, t = to_debrief(worry="#")
    out = s.handle(p(answer), t)
    assert s.stage == "offer_level"
    return s, said(out)[0], s.floor.asked_at


def test_yeah_under_the_reflection_is_not_consent_to_a_busier_receptionist():
    s, offer, start = offered()
    s.handle(cut("You say 3 out of ten. Before the"), start + 2.0)
    out = s.handle(p("Yeah."), start + 2.6)
    assert s.stage == "offer_level" and s.level == 1
    again = said(out)
    assert len(again) == 1 and again[0].startswith("Before the real call, try naming what worries you most")
    assert "Press one to try it" in again[0] and "You say 3" not in again[0]
    out = s.handle(p("Yes."), s.floor.asked_at + 30)            # after the offer: consent
    assert s.stage == "call" and s.level == 2


def test_words_under_the_reflection_that_did_not_stop_it_change_nothing():
    s, offer, start = offered()
    assert s.handle(p("Mhmm. Okay."), start + 1.5) == []        # reported, the coach is still talking
    assert s.stage == "offer_level" and s.level == 1


def test_no_thanks_ends_the_call_whenever_it_is_said():
    s, offer, start = offered()
    s.handle(cut("You say 3 out of ten."), start + 1.2)
    out = s.handle(p("No. Thanks."), start + 2.0)
    assert s.stage == "over" and out[-1]["type"] == "end"


def test_more_about_the_call_after_the_rating_does_not_end_the_call():
    """"About a three." is answered after 2.5 s; "but the date was hard" then lands on the offer."""
    s, offer, start = offered()
    s.handle(cut("You say 3 out of ten. Before the real call, try naming what worries you"), start + 4.0)
    out = s.handle(p("But the date was hard."), start + 5.5)
    assert s.stage == "offer_level" and s.level == 1
    assert "Press one to try it" in said(out)[0]


def test_after_the_offer_unclear_words_get_the_two_keys_and_okay_is_yes():
    s, offer, start = offered()
    out = s.handle(p("Maybe."), start + 40)
    assert s.stage == "offer_level" and said(out) == ["Press one for the call again, or star to stop."]
    s.handle(p("Okay."), start + 50)
    assert s.stage == "call" and s.level == 2


def test_a_key_is_an_answer_at_any_moment():
    s, offer, start = offered()
    s.handle(key("1"), start + 0.5)
    assert s.stage == "call" and s.level == 2
