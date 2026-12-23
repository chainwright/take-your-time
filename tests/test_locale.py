"""A caller on a US number: month before day, said and typed, and US words for the calls."""
from datetime import date

from tyt.normalize import date_started, parse_date
from tyt.receptionist import SCENARIOS, Call, scenario_for
from tyt.session import Session

TODAY = date(2026, 12, 21)


def test_typed_digits_follow_the_callers_order():
    assert [r.value for r in parse_date("03041990", TODAY)] == [date(1990, 4, 3)]
    assert [r.value for r in parse_date("03041990", TODAY, us=True)] == [date(1990, 3, 4)]
    # 13 can only be a day: a US caller typing 04131990 means April 13th
    assert [r.value for r in parse_date("04131990", TODAY, us=True)] == [date(1990, 4, 13)]
    assert parse_date("04131990", TODAY) == []


def test_numbers_said_aloud_follow_the_callers_order():
    assert [r.value for r in parse_date("three four nineteen ninety", TODAY, us=True)] == [date(1990, 3, 4)]
    assert [r.value for r in parse_date("three four nineteen ninety", TODAY)] == [date(1990, 4, 3)]


def test_a_month_name_reads_the_same_either_way():
    for us in (False, True):
        assert [r.value for r in parse_date("March fourth nineteen ninety", TODAY, us=us)] == [date(1990, 3, 4)]
        assert [r.value for r in parse_date("the fourth of March nineteen ninety", TODAY, us=us)] == [date(1990, 3, 4)]


def test_read_back_in_the_callers_english():
    assert parse_date("03041990", TODAY, us=True)[0].text == "March 4th, 1990"
    assert parse_date("03041990", TODAY)[0].text == "the 3rd of April, 1990"


def test_a_us_date_still_being_said_is_heard_as_unfinished():
    assert date_started("four thirteen nineteen", TODAY, us=True)
    assert not date_started("four thirteen nineteen ninety", TODAY, us=True)


def test_us_words_for_the_calls():
    ph, dr = scenario_for("pharmacy", us=True), scenario_for("doctor", us=True)
    assert "refill" in ph.task and "pick up" in ph.done and "collect" not in ph.done
    assert dr.place == "Park Lane Medical" and "Surgery" not in dr.greeting + dr.busy["greeting"]
    assert dr.busy["ask_name"] == SCENARIOS["doctor"].busy["ask_name"]   # only the words that differ change
    assert scenario_for("bank", us=True) == SCENARIOS["bank"]
    assert scenario_for("doctor") is SCENARIOS["doctor"]


def test_keypad_offer_and_missed_line_name_the_us_order():
    c = Call(scenario_for("pharmacy", us=True), today=TODAY, us=True)
    c.hear("I'd like to order my refill")
    ask = c.hear("Dana Harper")
    assert "month, day, year, then pound" in ask
    assert "month, day and year" in c.hear("[keypad] 12")
    assert c.hear("[keypad] 03041990") == "Thank you. That's March 4th, 1990?"
    for level in (1, 2):
        uk = Call(SCENARIOS["pharmacy"], today=TODAY, level=level)
        uk.hear("I'd like to order my prescription")
        assert "day, month, year" in uk.hear("Dana Harper")


def test_session_takes_the_locale_from_the_callers_number():
    us, uk, unknown = Session(), Session(), Session()
    us.handle({"type": "setup", "callSid": "CA1", "from": "+12795550100"}, 0)
    uk.handle({"type": "setup", "callSid": "CA2", "from": "+447700900100"}, 0)
    unknown.handle({"type": "setup", "callSid": "CA3", "from": "client:web"}, 0)
    assert us.us and not uk.us and not unknown.us


def test_own_call_falls_back_to_the_built_in_call_in_the_callers_english():
    from tyt import own
    assert own.nearest("the doctor about my results", us=True).place == "Park Lane Medical"
    assert own.nearest("the doctor about my results").place == "Park Lane Surgery"


def _receptionist_voice(caller):
    s = Session(today=TODAY, caller=caller)
    s.handle({"type": "setup", "callSid": "CAv", "from": caller}, 0)
    out = s.handle({"type": "dtmf", "digit": "1"}, 1)
    out += s.handle({"type": "dtmf", "digit": "1"}, 1.5)    # the worry
    out += s.handle({"type": "dtmf", "digit": "5"}, 2)
    return [m["language"]["voice"] for m in out if m.get("type") == "config" and "language" in m]


def test_a_us_caller_hears_an_american_receptionist_and_everyone_else_the_british_one():
    from tyt.session import RECEPTIONIST_VOICE, US_RECEPTIONIST_VOICE
    assert _receptionist_voice("+13125550100") == [US_RECEPTIONIST_VOICE]
    assert _receptionist_voice("+447700900123") == [RECEPTIONIST_VOICE]


def test_a_us_caller_is_told_pound_for_the_skip_key_and_everyone_else_hash():
    from tyt.session import ASK_WORRY, WORRY_KEYS
    for caller, word in (("+13125550100", "pound"), ("+447700900123", "hash")):
        s = Session(today=TODAY, caller=caller)
        s.handle({"type": "setup", "callSid": "CAw", "from": caller}, 0)
        out = s.handle({"type": "dtmf", "digit": "1"}, 1)
        assert [m["token"] for m in out if m["type"] == "text"] == [ASK_WORRY.replace("hash", word)]
        out = s.handle({"type": "prompt", "voicePrompt": "Hmm, seven.", "last": True}, 10)
        assert [m["token"] for m in out if m["type"] == "text"] == [WORRY_KEYS.replace("hash", word)]
        assert s.stage == "worry"
