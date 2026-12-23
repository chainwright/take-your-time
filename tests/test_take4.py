"""What Roma's take 4 on the public line found (21.12.2026, call CAd19284…, trace end frame).

The date of birth was said in pieces over several turns, with a block on "nineteen" that the
recogniser wrote as "9 19"; the line answered "Sorry, I missed part of that" six times in a row
and never heard "I told you.". Before that, the rest of his reason said over the name question
("my checkup on Thursday, please") was taken as his name.
"""
from datetime import date

import pytest

from tyt.normalize import date_started, day_and_month, looks_unfinished, parse_date, year_only
from tyt.receptionist import Call, scenario_for
from test_loop import TODAY, p, said
from test_read_through import at, cut

DEC21 = date(2026, 12, 21)


def at_dob(us=True):
    c = Call(scenario_for("pharmacy", us), today=DEC21, us=us)
    c.hear("I'd like to order my repeat prescription, please.")
    c.hear("Roman.")
    assert c.stage == "dob"
    return c


def test_a_block_on_nineteen_written_9_19_is_a_date_begun_not_a_wrong_date():
    t = "The the 3rd of March, 9 19"
    assert parse_date(t, DEC21, True) == []
    assert date_started(t, DEC21, True)                 # the floor holds it for the year
    assert parse_date(t + " '85.", DEC21, True)[0].value == date(1985, 3, 3)
    assert parse_date("the third of March nine nineteen eighty five", DEC21)[0].value == date(1985, 3, 3)


def test_day_and_month_and_a_year_alone():
    assert day_and_month("The the 3rd of March, 9 19", us=True) == (3, 3)
    assert day_and_month("March the third", us=True) == (3, 3)
    assert day_and_month("No. I told you.") is None
    assert year_only("'85.", DEC21) == 1985
    assert year_only("nineteen eighty five", DEC21) == 1985
    assert year_only("I told you.", DEC21) is None


def test_a_word_said_twice_does_not_end_the_sentence():
    assert looks_unfinished("Hi. I need to to move")
    assert looks_unfinished("I need to move")
    assert not looks_unfinished("I need to move my checkup on Thursday.")


def test_the_year_said_in_the_next_turn_completes_the_date():
    c = at_dob()
    assert c.hear("The the 3rd of March, 9 19") == "Thanks, I've got March 3rd. And the year?"
    assert c.hear("'85.") == "Thank you. That's March 3rd, 1985?"
    assert c.stage == "confirm_dob"


def test_the_year_alone_after_the_day_and_month_alone():
    c = at_dob(us=False)
    assert c.hear("The 3rd of March.") == "Thanks, I've got the 3rd of March. And the year?"
    assert c.hear("Nineteen eighty five.") == "Thank you. That's the 3rd of March, 1985?"


def test_i_told_you_is_answered_with_what_was_heard():
    c = at_dob()
    c.hear("The the 3rd of March, 9 19")
    assert c.hear("I told you.") == "Sorry, you did. I've got March 3rd. It's just the year I missed."
    assert c.hear("1985.") == "Thank you. That's March 3rd, 1985?"


def test_never_the_same_question_round_and_round():
    c = at_dob()
    out = [c.hear(t) for t in ["Um.", "No. No.", "No."]]
    assert out[0].startswith("Sorry, I missed part of that.")
    assert "keypad" in out[1] and out[1] != out[0]
    assert out[2].startswith("That's fine, I can find you by your name.")
    assert c.stage in ("detail", "done") and c.dob is None


def test_i_told_you_with_nothing_heard_offers_the_keypad_then_goes_on():
    c = at_dob()
    out = [c.hear(t) for t in ["Mm.", "I told you.", "I told you."]]
    assert "keypad" in out[1]
    assert out[2].startswith("Sorry, you did. That's fine") and c.stage in ("detail", "done")


def test_a_missed_date_then_understood_starts_the_count_again():
    c = at_dob()
    c.hear("Mm.")
    c.hear("The third of March nineteen eighty five.")
    assert c.stage == "confirm_dob" and c.misses == 0


@pytest.mark.parametrize("more", ["my checkup on Thursday, please.", "the one on Thursday, please."])
def test_the_rest_of_the_reason_over_the_name_question_is_not_the_name(more):
    s, _ = at("reason")
    asked = said(s.handle(p("I'd like to order my repeat prescription, please."), 30.0))
    cut(s, 31.0, "Sure. Can I")
    out = s.handle(p(more), 33.5)
    assert said(out) == asked and s.call.name is None
    assert said(s.handle(p("Roman."), 45.0))[0].startswith("Thanks")
    assert s.call.name == "Roman"


def test_a_date_held_mid_year_hears_im_still_here_soon_not_after_15_s():
    # Roma 20542/20547: 17 s of silence on the year was far too long.
    from tyt.floor import NUDGE_1
    s, t = at("dob")
    assert s.handle(p("The the 3rd of March, 9 19."), t) == []          # held, not answered
    assert s.tick(t + 0.5) == []
    out = s.tick(t + 1.25)
    assert said(out) == [NUDGE_1]
    assert said(s.handle(p("'85."), t + 6.0)) == ["Thank you. That's the 3rd of March, 1985?"]


def test_the_name_held_after_my_name_is_still_waits_the_full_15_s():
    from tyt.floor import NUDGE_1
    s, t = at("name")
    assert s.handle(p("My name is"), t) == []
    assert all(s.tick(t + k) == [] for k in (1.5, 5.0, 10.0, 14.0))
    assert said(s.tick(t + 15.5)) == [NUDGE_1]


@pytest.mark.parametrize("close", [2.2, 5.1])
def test_the_date_prompt_comes_six_seconds_after_the_last_word_whenever_relay_closes(close):
    from tyt.floor import NUDGE_1
    s, t = at("dob")
    s.handle(p("The third of March, nineteen", last=False), t)
    assert s.handle(p("The third of March, nineteen"), t + close) == []
    assert all(s.tick(t + k / 4) == [] for k in range(int(close * 4) + 1, 24))
    assert said(s.tick(t + 6.25)) == [NUDGE_1]


def test_words_after_its_that_carry_the_request_on_are_not_the_name():
    for words in ("It's for the blue inhaler.", "It's the blue inhaler.", "It is for my mother."):
        s, t = at("dob")
        s.call.stage, s._went_on_at = "name", None
        s.floor.question_out = lambda at, strict=False: False      # said over the question, before it was asked
        s._line = ("Can I take your name, please?", "receptionist")
        assert s._went_on(words, t), words
        assert not s._went_on("It's Daniel Harper.", t)
