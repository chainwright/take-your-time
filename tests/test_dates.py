"""A block inside the date of birth ("…March nineteen" + block was once read back as 2019)."""
from datetime import date

import pytest

from tyt.normalize import parse_date, date_started
from tyt.floor import NUDGE_1
from tyt.session import YEAR_ASK, Session

TODAY = date(2026, 12, 11)


def p(text, last=True):
    return {"type": "prompt", "voicePrompt": text, "last": last, "lang": "en-US"}


def said(out):
    return [m["token"] for m in out if m["type"] == "text"]


def at_dob(scen="1"):
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle({"type": "dtmf", "digit": scen}, 1)
    s.handle({"type": "dtmf", "digit": "1"}, 1.5)       # the worry
    s.handle({"type": "dtmf", "digit": "4"}, 2)
    s.handle(p("repeat prescription"), 10)
    s.handle(p("Sam Lee"), 20)
    return s


def vals(text):
    return [r.value for r in parse_date(text, TODAY)]


def test_a_century_word_alone_is_the_start_of_a_year_not_a_year():
    for cut in ["the third of March nineteen", "three three nineteen", "The 3rd of March 19",
                "March third nineteen", "the third of March twenty"]:
        assert vals(cut) == [], cut
    # two-digit years that are a whole year still work, and so do real repeats
    assert date(1985, 3, 3) in vals("three three eighty five")
    assert vals("the third of March twenty twenty")[0] == date(2020, 3, 3)
    assert vals("the third of March nineteen nineteen")[0] == date(1919, 3, 3)
    assert vals("the third of March twenty nineteen")[0] == date(2019, 3, 3)
    assert vals("the third of March nineteen twenty")[0] == date(1920, 3, 3)


def test_a_date_that_has_begun_is_told_apart_from_no_date():
    for begun in ["the third of March nineteen", "the third of March", "it's the third", "March",
                  "my date of birth is the third of March", "03/03", "three three nineteen", "March 3."]:
        assert date_started(begun, TODAY), begun
    for other in ["the third of March nineteen eighty five", "I don't know", "can I type it",
                  "one more time please", "eighty five", "give me two seconds", ""]:
        assert not date_started(other, TODAY), other


def test_block_after_nineteen_is_held_and_the_year_is_read_back_right():
    s = at_dob()
    assert s.handle(p("the third of March nineteen"), 30) == []      # Relay ended the turn inside the block
    heard = [x for t in range(31, 44) for x in said(s.tick(float(t)))]
    assert heard == [NUDGE_1]          # no "2019?", no "I missed that": "I'm still here" soon, once
    assert said(s.handle(p("eighty five"), 44)) == ["Thank you. That's the 3rd of March, 1985?"]


def test_block_before_the_year_or_the_month_is_held_too():
    s = at_dob()
    assert s.handle(p("the third of March"), 30) == []
    assert said(s.handle(p("nineteen eighty five"), 41)) == ["Thank you. That's the 3rd of March, 1985?"]
    s = at_dob()
    assert s.handle(p("It's the third"), 30) == []
    assert said(s.handle(p("of March 1985"), 39)) == ["Thank you. That's the 3rd of March, 1985?"]


def test_saying_the_date_again_from_the_start_after_a_block():
    assert vals("the third of Mar the third of March nineteen eighty five") == [date(1985, 3, 3)]
    assert vals("the third of March the third of March nineteen eighty five") == [date(1985, 3, 3)]
    assert vals("three three nineteen three three nineteen eighty five") == [date(1985, 3, 3)]
    assert vals("March the third of March 1985") == [date(1985, 3, 3)]
    assert vals("three three nineteen twenty nineteen") == [date(2019, 3, 3)]   # a child's year, after our hold
    assert vals("thirty first of February 1990") == []                          # not a restart: no guessing
    s = at_dob()
    assert s.handle(p("the third of March nineteen"), 30) == []
    out = said(s.handle(p("the third of March nineteen eighty five"), 45))
    assert out == ["Thank you. That's the 3rd of March, 1985?"]


def test_something_that_is_not_a_date_is_answered_not_held():
    s = at_dob()
    out = said(s.handle(p("sorry, what was that?"), 30))
    assert out and "date of birth" in out[0]           # the question again (read-through, 20.12), not "I missed part of that"
    s = at_dob()
    out = said(s.handle(p("I was born in eighty five"), 30))                    # a year alone cannot grow into a date
    assert out and "day, month and year" in out[0]


def test_the_year_finished_after_a_block_is_one_year():
    """"nineteen eighty" + block + "five" used to confirm 1980, and until 27.12 was read back as 1980 first."""
    s = at_dob()
    assert s.handle(p("the third of March nineteen eighty"), 30) == []
    assert said(s.handle(p("five"), 33)) == ["Thank you. That's the 3rd of March, 1985?"]
    assert "ready to collect" in said(s.handle(p("yes"), 38))[0]
    assert s.call.dob == date(1985, 3, 3)


def test_no_with_the_right_part_corrects_the_read_back():
    s = at_dob()
    s.handle(p("the third of March nineteen eighty six"), 30)
    assert said(s.handle(p("No, eighty five"), 34)) == ["Sorry about that. Is it the 3rd of March, 1985?"]
    s = at_dob()
    s.handle(p("the third of March nineteen eighty five"), 30)
    assert said(s.handle(p("no, the fourth of March nineteen eighty five"), 36)) == \
        ["Sorry about that. Is it the 4th of March, 1985?"]
    assert s.summary()["readback_corrections"] == 1
    assert "ready to collect" in said(s.handle(p("yes, 1985"), 40))[0]


def test_year_end_with_apostrophe_after_a_block():
    # self-call gap20, 21.12: "The 3rd of March 19." then 20 s, then "'85." — the apostrophe made
    # "'85" a cut-off sound, the turn stayed held and the receptionist never read the date back
    from tyt.normalize import looks_unfinished, parse_date
    whole = "The 3rd of March 19. '85."
    assert not looks_unfinished(whole)
    assert parse_date(whole, today=date(2026, 12, 21))[0].value == date(1985, 3, 3)



def _spoken_after(evs, until, s):
    from replay import run, spoken
    s, out = run(evs, until=until, session=s)
    return [x for _, x in spoken(out, since=evs[0]["t"])]


def _ev(t, x, last):
    return {"t": t, "in": "prompt", "text": x, "last": last}


def test_a_repeated_century_word_waits_for_the_rest_of_the_year():
    # our test call 21.12: "The March 3. 19" [block 6 s] "19" was read back as "March 3rd, 1919?"
    evs = [_ev(30, "The March 3. 19", False), _ev(32, "The March 3. 19", True),
           _ev(38, "19", False), _ev(39.5, "19", True),
           _ev(46, "85.", False), _ev(47, "85.", True)]
    assert _spoken_after(evs, 50, at_dob()) == [NUDGE_1, "Thank you. That's the 3rd of March, 1985?"]   # once, after the first close


def test_a_repeated_century_word_is_asked_about_and_never_read_back_on_silence():
    """Until 27.12 ten seconds of quiet made it 1919: a longer block than that is an ordinary one here."""
    evs = [_ev(30, "the third of March nineteen nineteen", False),
           _ev(31.5, "the third of March nineteen nineteen", True)]
    s = at_dob()
    from replay import run, spoken
    s, out = run(evs, until=60, session=s)
    got = spoken(out, since=30)
    assert [x for _, x in got] == [YEAR_ASK] and 36 <= got[0][0] <= 36.5
    assert said(s.handle(p("Yes."), 62)) == ["Thank you. That's the 3rd of March, 1919?"]


@pytest.mark.parametrize("broken,again", [
    ("The third of March, nineteen.", "The third of March 1985."),
    ("The third of March, nineteen.", "It's the third of March, nineteen eighty five."),
    ("The third of March, nineteen.", "March 1985."),
    ("The third of March, nineteen eighty.", "March nineteen eighty five."),
    ("The third of March, nineteen.", "Nineteen eighty five."),
    ("The third of", "The third of March 1985."),
])
def test_a_date_started_over_after_a_block_in_the_year_is_heard(broken, again):
    """The year is where people block, and many go back to the start. The recogniser writes the
    broken year "nineteen" and the whole one "1985": the line said "Sorry, I missed part of that"."""
    from tyt.normalize import joined
    assert vals(f"{broken} {again}")[:1] == [date(1985, 3, 3)] == vals(joined([broken, again]))[:1]


@pytest.mark.parametrize("text", ["The third of March, nineteen. The fourth of March", "The third of March, nineteen. The third of March",
                                  "The third of March, nineteen. The fourth of April 1985"])
def test_only_the_same_date_again_is_a_date_started_over(text):
    assert vals(text) == []


def read_back(us=False):
    from tyt.receptionist import Call, scenario_for
    c = Call(scenario_for("pharmacy", us), today=date(2026, 12, 20), us=us, keypad_ask=False)
    for t in ("my prescription please", "Sam Lee", "the third of March 1985"):
        out = c.hear(t)
    assert c.stage == "confirm_dob" and "1985" in out
    return c


@pytest.mark.parametrize("text", ["No.", "That's wrong.", "That's not right.", "It isn't.", "That is not my birthday.", "Um, no.",
                                  "I said no.", "Oh, it's wrong."])
def test_a_wrong_date_turned_down_in_any_words_is_not_confirmed(text):
    """"That's wrong." was taken as a yes."""
    c = read_back()
    assert "once more" in c.hear(text) and c.stage == "dob" and c.dob is None


@pytest.mark.parametrize("text", ["Yes.", "That's right.", "It is.", "Correct.", "Yes, that's not a problem.", "Yeah, that's it."])
def test_and_a_yes_is_still_a_yes(text):
    c = read_back()
    c.hear(text)
    assert c.dob == date(1985, 3, 3)


@pytest.mark.parametrize("text", ["I said no.", "That's not my birthday.", "Can it be delivered?"])
def test_a_date_turned_down_is_not_offered_again(text):
    c = read_back()
    c.hear("No.")
    assert "3rd" not in c.hear(text) and c.stage == "dob"


@pytest.mark.parametrize("text,want", [("eighty six", date(1986, 3, 3)), ("the fourth", date(1985, 3, 4)),
                                       ("the fourth of April", date(1985, 4, 4)), ("The third of March 1985", date(1985, 3, 3))])
def test_but_the_part_that_was_wrong_is_enough(text, want):
    c = read_back()
    c.hear("No.")
    c.hear(text)
    assert c.stage == "confirm_dob" and c.dob_options[0].value == want


@pytest.mark.parametrize("words", ["22/11/1973", "18-07-1955"])
def test_a_date_written_with_strokes_does_not_confirm_itself(words):
    """Relay's final transcript of a date already read back was taken for new words, and so for a yes (27.12)."""
    from replay import run, spoken
    s, out = run([_ev(30, words, False), _ev(35, words, True)], until=45, session=at_dob())
    assert len(spoken(out, since=30)) == 1 and s.call.stage == "confirm_dob" and s.call.dob is None
