"""The bridge dials a number a stranger typed: every hostile target must be refused."""
import pytest

from tyt import bridge as b

US = "+14155550000"
UK = "+447700900123"
OWN = "+12792563226"


@pytest.mark.parametrize("typed,e164", [
    ("2125551234".replace("555", "736"), "+12127361234"),     # Manhattan, ordinary
    ("1 (212) 736-1234", "+12127361234"),                      # with the 1 and punctuation
    ("8005550199".replace("555", "642"), "+18006420199"),     # toll-free is fine to call
])
def test_us_ordinary_numbers_pass(typed, e164):
    v = b.check(US, typed, OWN)
    assert v.ok and v.e164 == e164


@pytest.mark.parametrize("typed,reason", [
    ("911", "emergency"), ("999", "emergency"), ("112", "emergency"),
    ("9005551234", "premium"), ("2129761234", "premium"),       # 900 code, 976 exchange
    ("8765551234".replace("555", "736"), "premium"),           # Jamaica on +1
    ("2845551234".replace("555", "736"), "premium"),           # BVI on +1
    ("5005551234".replace("555", "736"), "premium"),           # personal numbering
    ("011447700900123", "foreign"), ("00447700900123", "foreign"),
    ("212736123", "format"), ("21273612345", "format"), ("1127361234", "format"),
    ("2120361234", "format"),                                  # exchange can't start with 0
    ("4115551234".replace("555", "736"), "format"),           # N11 as area code
    ("2792563226", "self"),
    ("", "format"),
])
def test_us_hostile_numbers_refused(typed, reason):
    v = b.check(US, typed, OWN)
    assert not v.ok and v.reason == reason and v.e164 is None


@pytest.mark.parametrize("typed,e164", [
    ("020 7946 0018", "+442079460018"),
    ("0161 496 0000", "+441614960000"),
    ("07700 900123", "+447700900123"),
    ("0800 0123 456", "+448000123456"),
    ("0300 123 4567", "+443001234567"),
    ("44 20 7946 0018", "+442079460018"),
])
def test_uk_ordinary_numbers_pass(typed, e164):
    v = b.check(UK, typed, OWN)
    assert v.ok and v.e164 == e164


@pytest.mark.parametrize("typed,reason", [
    ("999", "emergency"), ("112", "emergency"),
    ("09012345678", "premium"), ("08712345678", "premium"), ("08451234567", "premium"),
    ("07012345678", "premium"), ("07612345678", "premium"),
    ("118118", "format"), ("0118118", "format"), ("0118 496 0000", None),
    ("0012125551234", "foreign"),
    ("2079460018", "format"),                                  # no leading 0
])
def test_uk_hostile_numbers_refused(typed, reason):
    v = b.check(UK, typed, OWN)
    if reason is None:                    # 0118 is Reading, a real geographic code: allowed
        assert v.ok
        return
    assert not v.ok and v.reason == reason


def test_cross_country_refused():
    assert b.check(UK, "2127361234", OWN).reason == "format"      # US number from a UK phone
    assert not b.check(US, "02079460018", OWN).ok


@pytest.mark.parametrize("caller", ["", "anonymous", "restricted", "+266696687", "+33612345678", "client:web"])
def test_no_bridge_without_a_real_caller_number(caller):
    v = b.check(caller, "2127361234", OWN)
    assert not v.ok and v.reason == "anonymous"


def test_emergency_beats_anonymous():
    """Even an anonymous caller who types 911 is told to call it themselves, not 'no bridge'."""
    assert b.check("", "911").reason == "emergency"


def test_daily_caps(monkeypatch):
    b._USED.clear()
    monkeypatch.setattr(b, "PER_CALLER_DAY", 1)
    monkeypatch.setattr(b, "PER_LINE_DAY", 2)
    t = 1797800000.0
    assert b.allow(US, "2127361234", OWN, now=t).ok
    assert b.allow(US, "2127361235", OWN, now=t).reason == "cap"          # same caller, same day
    assert b.allow("+13125550100", "3127361234", OWN, now=t).ok
    assert b.allow("+16175550100", "6177361234", OWN, now=t).reason == "cap"  # line cap
    assert b.allow(US, "2127361234", OWN, now=t + 86400).ok                # next day
    b._USED.clear()


def test_refused_number_does_not_use_up_the_day(monkeypatch):
    b._USED.clear()
    monkeypatch.setattr(b, "PER_CALLER_DAY", 1)
    assert b.allow(US, "9005551234", OWN).reason == "premium"
    assert b.allow(US, "2127361234", OWN).ok
    b._USED.clear()


def test_dial_twiml_steps_out_and_records_nothing():
    x = b.dial_twiml("+12127361234", US)
    assert "<Number>+12127361234</Number>" in x and f'callerId="{US}"' in x
    for word in ("record", "Record", "Stream", "Transcri", "ConversationRelay"):
        assert word not in x


def test_log_tag_hides_the_number():
    t = b.tag("+12127361234")
    assert len(t) == 10 and "2127361234" not in t and t == b.tag("+12127361234")
