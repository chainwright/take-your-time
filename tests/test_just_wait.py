"""Key 0: only the date of birth, with a stop in it, for someone who wants to hear the line wait first."""
import pytest

from tyt.floor import NUDGE_1
from tyt.receptionist import check_wording
from tyt.session import INTRO, JUST_WAIT, JUST_WAIT_ASK, JUST_WAIT_NEXT, MENU_PROMPT, Session

from replay import run
from test_care import texts
from test_loop import TODAY, key, p, said


def pressed(caller="+15551234567"):
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1", "from": caller}, 0)
    out = s.handle(key("0"), 1)
    assert said(out) == [JUST_WAIT, JUST_WAIT_ASK] and s.stage == "call"
    return s


def date_with_a_stop(stop, relay=5.0, t=10.0):
    evs = [{"t": t, "in": "prompt", "text": "The third of March, nineteen", "last": False}]
    if stop > relay:
        evs.append({"t": t + relay, "in": "prompt", "text": "The third of March, nineteen.", "last": True})
        evs += [{"t": t + stop, "in": "prompt", "text": "Eighty five", "last": False},
                {"t": t + stop + 2, "in": "prompt", "text": "Eighty five.", "last": True}]
    else:
        evs += [{"t": t + stop, "in": "prompt", "text": "The third of March, nineteen eighty five", "last": False},
                {"t": t + stop + 2, "in": "prompt", "text": "The third of March, nineteen eighty five.", "last": True}]
    return evs, t + stop + 3


@pytest.mark.parametrize("stop,relay,line", [
    (12.0, 5.0, "You stopped for 12 seconds. After 5, Twilio's Relay said your turn was over."),
    (20.0, 2.1, "You stopped for 20 seconds. After 2, Twilio's Relay said your turn was over."),
    (4.0, 5.0, "You stopped for 4 seconds, and nobody cut in."),
])
def test_the_line_waits_and_then_says_what_it_measured(stop, relay, line):
    s = pressed()
    evs, end = date_with_a_stop(stop, relay)
    s, out = run(evs, until=end, session=s)
    heard = texts(out)
    assert heard == ([NUDGE_1] if stop > 6 else []) + ["Thank you. That's March 3rd, 1985?"]
    if stop > 6:
        assert 16.0 <= out[0][0] <= 16.5
    (after,) = said(s.handle(p("Yes."), end + 3))
    assert after.startswith(line) and after.endswith(JUST_WAIT_NEXT) and not check_wording(after)
    assert s.stage == "menu"


def test_a_date_in_one_go_gets_no_figure_and_the_menu_works_after_it():
    s = pressed()
    s.handle({"type": "prompt", "voicePrompt": "The third of March 1985", "last": False}, 10)
    s.handle(p("The third of March 1985."), 12)
    (after,) = said(s.handle(p("Yes."), 16))
    assert after.startswith("You said it in one go.") and "seconds" not in after
    assert said(s.handle(key("0"), 25)) == [JUST_WAIT, JUST_WAIT_ASK]
    s = pressed()
    evs, end = date_with_a_stop(8.0)
    s, _ = run(evs, until=end, session=s)
    s.handle(p("Yes."), end + 3)
    s.handle(key("1"), end + 20)
    assert s.stage == "worry" and s.scenario_key == "pharmacy" and not s.just_wait


def test_the_first_wait_can_be_heard_by_the_twentieth_second():
    """Before, a caller who followed the page first felt the wait at second 82."""
    from tyt.floor import WORDS_PER_SECOND
    asked = 1 + (len(JUST_WAIT.split()) + len(JUST_WAIT_ASK.split())) / WORDS_PER_SECOND
    assert asked + 1.5 + 2.5 + 6.0 <= 20                # the ring, half a date, six seconds of quiet


def test_nobody_else_is_told_how_long_they_stopped():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    for i, k in enumerate(("1", "1", "7")):
        s.handle(key(k), 1 + i)
    s.handle(p("repeat prescription"), 10)
    s.handle(p("Sam Lee"), 20)
    evs, end = date_with_a_stop(12.0, t=30.0)
    s, out = run(evs, until=end, session=s)
    said_after = said(s.handle(p("Yes."), end + 3))
    assert "seconds" not in " ".join(texts(out) + said_after)
    assert "zero" not in (INTRO + MENU_PROMPT).lower()


def test_star_and_an_emergency_work_there_too():
    s = pressed()
    out = s.handle(key("*"), 12)
    assert out[-1]["type"] == "end"
    s = pressed()
    s.handle(p("I've got chest pains."), 12)
    assert s.stage == "urgent"
    s.handle(key("1"), 30)
    assert s.stage == "call" and s.call.stage == "dob"
