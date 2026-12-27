"""The bridge dials a number a stranger typed: every hostile target must be refused."""
import json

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


# --- the server's side: Connect action and /after ---------------------------------------

def _client(monkeypatch, on=True):
    monkeypatch.setenv("TYT_DEV", "1")
    from fastapi.testclient import TestClient
    from tyt.server import app
    if on:
        monkeypatch.setenv("TYT_BRIDGE", "1")
    else:
        monkeypatch.delenv("TYT_BRIDGE", raising=False)
    monkeypatch.setenv("TYT_NUMBER", OWN)
    b._USED.clear()
    return TestClient(app)


def test_connect_has_no_action_while_bridge_off(monkeypatch):
    c = _client(monkeypatch, on=False)
    r = c.post("/voice", headers={"host": "tyt.test"})
    assert "<Connect>" in r.text and "action=" not in r.text


def test_connect_points_to_after_when_bridge_on(monkeypatch):
    c = _client(monkeypatch)
    r = c.post("/voice", headers={"host": "tyt.test"})
    assert '<Connect action="https://tyt.test/after">' in r.text


def test_after_dials_an_allowed_number(monkeypatch):
    c = _client(monkeypatch)
    r = c.post("/after", data={"From": US, "HandoffData": json.dumps({"bridge_number": "2127361234", "stage": "done"})})
    assert "<Dial" in r.text and "<Number>+12127361234</Number>" in r.text and f'callerId="{US}"' in r.text



def test_after_log_says_what_happened_and_never_who(monkeypatch, caplog):
    c = _client(monkeypatch)
    with caplog.at_level("INFO", logger="tyt"):
        c.post("/after", data={"From": US, "CallSid": "CA" + "0" * 32,
                               "HandoffData": json.dumps({"bridge_number": "2127361234"})})
    line = [r.getMessage() for r in caplog.records if r.getMessage().startswith("bridge ")]
    assert line and line[0].startswith("bridge ok to ") and "CA0" not in line[0]      # the id leads to the number
    assert "2127361234" not in line[0] and US not in line[0] and US[2:] not in line[0]

@pytest.mark.parametrize("hand", [
    "", "not json", json.dumps([1]), json.dumps({"stage": "done"}), json.dumps({"bridge_number": 2127361234}),
    json.dumps({"bridge_number": "9005551234"}), json.dumps({"bridge_number": "911"}), json.dumps({"bridge_number": "2792563226"}),
])
def test_after_hangs_up_on_anything_else(monkeypatch, hand):
    c = _client(monkeypatch)
    r = c.post("/after", data={"From": US, "HandoffData": hand})
    assert r.text.endswith("<Response><Hangup/></Response>") and "<Dial" not in r.text


def test_after_hangs_up_when_bridge_off_even_if_asked(monkeypatch):
    c = _client(monkeypatch, on=False)
    r = c.post("/after", data={"From": US, "HandoffData": json.dumps({"bridge_number": "2127361234"})})
    assert "<Dial" not in r.text


def test_after_hangs_up_for_an_anonymous_caller(monkeypatch):
    c = _client(monkeypatch)
    r = c.post("/after", data={"From": "anonymous", "HandoffData": json.dumps({"bridge_number": "2127361234"})})
    assert "<Dial" not in r.text


def test_after_second_bridge_same_day_hangs_up(monkeypatch):
    c = _client(monkeypatch)
    monkeypatch.setattr(b, "PER_CALLER_DAY", 1)
    d = {"From": US, "HandoffData": json.dumps({"bridge_number": "2127361234"})}
    assert "<Dial" in c.post("/after", data=d).text
    assert "<Dial" not in c.post("/after", data=d).text


def test_after_needs_a_twilio_signature(monkeypatch):
    c = _client(monkeypatch)
    monkeypatch.setenv("TYT_DEV", "0")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "x" * 32)
    r = c.post("/after", data={"From": US, "HandoffData": json.dumps({"bridge_number": "2127361234"})})
    assert r.status_code == 403


# --- the session's side: the offer, the typed number, what leaves -----------------------

from tyt import memory as mem                                   # noqa: E402
from tyt.memory import DictStore, Memory                        # noqa: E402
from tyt.session import (BRIDGE_ASK, BRIDGE_GIVE_UP, BRIDGE_GO, BRIDGE_NO, BRIDGE_OFFER,  # noqa: E402
                         BRIDGE_WAIT_S, Session)

CALLER_US = "+12127361234"
CALLER_UK = "+447700900123"
REAL = "2125550199"[:3] + "7365678"        # 212 736 5678: an ordinary New York number


def _p(text):
    return {"type": "prompt", "voicePrompt": text, "last": True, "lang": "en-US"}


def _k(d):
    return {"type": "dtmf", "digit": d}


def _said(out):
    return [m["token"] for m in out if m["type"] == "text"]


def _end(out):
    ends = [m for m in out if m["type"] == "end"]
    return json.loads(ends[-1]["handoffData"]) if ends else None


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("TYT_BRIDGE", "1")
    monkeypatch.setenv("TYT_NUMBER", OWN)
    monkeypatch.delenv("TYT_MEMORY_KEY", raising=False)
    b._USED.clear()


def _practice(number=CALLER_US, worry="1", guess="seven", happened="Partly.", said_it="Yes.", after="three",
              memory=None):
    """A pharmacy call to "no thanks" at the one-more-go offer. With worry "#" (skipped) the old
    after question takes `after`; otherwise "Did that happen?" takes `happened` and "Did you
    still say what you rang for?" `said_it` (None: not asked, the first answer settled it)."""
    s = Session(memory=memory)
    s.handle({"type": "setup", "callSid": "CA1", "from": number}, 0)
    s.handle(_k("1"), 20)
    s.handle(_k(worry), 22)
    if s.stage == "predict":
        s.handle(_p(guess), 40)
    s.handle(_p("repeat prescription please"), 50)
    s.handle(_p("Ja Ja James Okafor"), 60)
    s.handle(_p("the third of March nineteen eighty five"), 70)
    s.handle(_p("yes"), 75)
    s.handle(_p("no that's all thanks"), 80)
    if worry == "#":
        s.handle(_p(after), 90)
    else:
        s.handle(happened if isinstance(happened, dict) else _p(happened), 90)
        if said_it is not None:
            s.handle(said_it if isinstance(said_it, dict) else _p(said_it), 95)
    assert s.stage == "offer_level"
    return s, s.handle(_p("no thanks"), 100)


def _type(s, digits, t=120.0):
    out = []
    for d in digits:
        out += s.handle(_k(d), t)
        t += 0.5
    return out, t


def test_off_by_default_the_call_ends_as_before(monkeypatch):
    monkeypatch.delenv("TYT_BRIDGE", raising=False)
    monkeypatch.delenv("TYT_MEMORY_KEY", raising=False)
    s, out = _practice()
    assert out[-1]["type"] == "end" and not any("nine" in t for t in _said(out))
    assert _end(out)["bridge"] is None


def test_offer_after_a_finished_call_keeps_the_real_call_line(on):
    s, out = _practice()
    line = _said(out)[-1]
    assert line.endswith(BRIDGE_OFFER) and "make the real call today" in line and "Bye for now" not in line
    assert s.stage == "bridge_offer" and _end(out) is None
    assert "won't listen" in BRIDGE_OFFER and "won't record" in BRIDGE_OFFER


def test_nine_then_the_number_then_pound_connects_and_only_the_handoff_carries_it(on):
    s, _ = _practice()
    out = s.handle(_k("9"), 115)
    assert _said(out) == [BRIDGE_ASK.format(key="pound")] and s.stage == "bridge_number"
    out, t = _type(s, REAL)
    assert out == []                                   # typing is silent
    out = s.handle(_k("#"), t)
    assert _said(out) == ["That's 2 1 2, 7 3 6, 5 6 7 8. Press one to connect, or two to type it again."] and _end(out) is None
    assert [m for m in out if m["type"] == "text"][0]["_private"] is True
    out = s.handle(_k("1"), t + 8)
    assert _said(out) == [BRIDGE_GO]
    hand = _end(out)
    assert hand["bridge_number"] == REAL and hand["bridge"] == "connected"
    assert REAL not in json.dumps(s.summary()) and REAL not in json.dumps(s.transcript)
    assert "7365678" not in json.dumps(s.summary())


def test_uk_caller_hears_hash(on):
    s, _ = _practice(number=UK)
    assert _said(s.handle(_k("9"), 115)) == [BRIDGE_ASK.format(key="hash")]


@pytest.mark.parametrize("typed,reason", [("911", "emergency"), ("9005551234", "premium"),
                                          ("011442071234567", "foreign"), ("2792563226", "self")])
def test_refused_numbers_end_the_call_and_never_leave(on, typed, reason):
    s, _ = _practice()
    s.handle(_k("9"), 115)
    out, t = _type(s, typed)
    out = s.handle(_k("#"), t)
    hand = _end(out)
    assert hand is not None and "bridge_number" not in hand and hand["bridge"] == reason
    if reason == "emergency":
        assert "dial 911 yourself" in _said(out)[-1]


def test_an_incomplete_number_gets_one_retry_then_a_goodbye(on):
    s, _ = _practice()
    s.handle(_k("9"), 115)
    out, t = _type(s, "21273")
    out = s.handle(_k("#"), t)
    assert _said(out) == [BRIDGE_NO["format"].format(key="pound")] and _end(out) is None
    out, t = _type(s, "555", t + 1)
    out = s.handle(_k("#"), t)
    assert _said(out) == [BRIDGE_GIVE_UP] and "bridge_number" not in _end(out)


def test_a_retry_that_is_right_still_connects(on):
    s, _ = _practice()
    s.handle(_k("9"), 115)
    _, t = _type(s, "21273")
    s.handle(_k("#"), t)
    _, t = _type(s, REAL, t + 1)
    s.handle(_k("#"), t)
    assert _end(s.handle(_k("1"), t + 8))["bridge_number"] == REAL


def test_silence_after_the_offer_is_a_no(on):
    s, _ = _practice()
    assert s.tick(105) == []
    out = s.tick(100 + 40 + BRIDGE_WAIT_S)
    assert _said(out) == [mem.NOT_KEPT] and _end(out)["bridge"] == "declined"


def test_silence_while_typing_asks_once_then_ends_without_dialling(on):
    s, _ = _practice()
    s.handle(_k("9"), 115)
    _type(s, "212")
    out = s.tick(200)
    assert "keypad" in _said(out)[0] and _end(out) is None
    out = s.tick(300)
    assert _said(out) == [mem.NOT_KEPT] and "bridge_number" not in _end(out)


def test_star_while_typing_stops_and_dials_nothing(on):
    s, _ = _practice()
    s.handle(_k("9"), 115)
    _, t = _type(s, REAL)
    out = s.handle(_k("*"), t)
    assert _said(out) == [mem.NOT_KEPT] and "bridge_number" not in _end(out)


def test_spoken_yes_asks_for_the_keypad_and_spoken_digits_are_never_dialled(on):
    s, _ = _practice()
    assert _said(s.handle(_p("yes please"), 115)) == [BRIDGE_ASK.format(key="pound")]
    out = s.handle(_p("two one two seven three six five six seven eight"), 125)
    assert "keypad" in _said(out)[0] and _end(out) is None and s._typed == ""


def test_spoken_no_ends(on):
    s, _ = _practice()
    out = s.handle(_p("no thanks"), 115)
    assert _said(out) == [mem.NOT_KEPT] and _end(out)["bridge"] == "declined"


def test_a_nine_before_the_offer_is_said_is_not_an_answer(on):
    s, out = _practice()
    lead = _said(out)[-1][:-len(BRIDGE_OFFER)]
    assert lead.strip()
    assert s.handle(_k("9"), 100.1) == [] and s.stage == "bridge_offer"


@pytest.mark.parametrize("happened, said_it", [("No.", "Yes."), ("Partly.", "Yes."), ("Yes, they did.", "Yes."),
                                               ("Yes.", "Mostly."), (_k("3"), _k("1"))])
def test_offer_after_a_call_that_did_not_go_hard(on, happened, said_it):
    """The worry may have happened: if the caller still said what they rang for, the call was
    not hard, and the bridge is offered."""
    s, out = _practice(happened=happened, said_it=said_it)
    assert _said(out)[-1].endswith(BRIDGE_OFFER) and s.felts[-1] in ("better", "same")


@pytest.mark.parametrize("happened, said_it", [("Yes.", "No."), ("Partly.", "Not yet."), ("No.", "No."),
                                               ("It was too much.", None), ("Yes, it was awful.", "Yes.")])
def test_no_offer_after_a_hard_call(on, happened, said_it):
    s, out = _practice(guess="three", happened=happened, said_it=said_it)
    assert s.felts[-1] == "hard"
    assert not any("press nine" in t for t in _said(out)) and _end(out) is not None
    assert _end(out)["bridge"] is None


def test_with_the_worry_skipped_the_old_rule_holds(on):
    s, out = _practice(worry="#", after="three")
    assert _said(out)[-1].endswith(BRIDGE_OFFER)
    s, out = _practice(worry="#", after="awful")
    assert not any("press nine" in t for t in _said(out)) and _end(out) is not None


@pytest.mark.parametrize("number", ["anonymous", "", "+33612345678"])
def test_no_offer_when_the_line_cannot_tell_the_country(on, number):
    s, out = _practice(number=number)
    assert not any("press nine" in t for t in _said(out))


def test_no_offer_once_the_caller_has_had_today_s_bridge(on):
    b.allow(CALLER_US, REAL, OWN)
    s, out = _practice()
    assert not any("press nine" in t for t in _said(out))


def test_star_mid_practice_gets_no_offer(on):
    s = Session(memory=None)
    s.handle({"type": "setup", "from": CALLER_US}, 0)
    s.handle(_k("1"), 20)
    s.handle(_k("1"), 22)
    s.handle(_p("seven"), 40)
    assert s.stage == "call"
    out = s.handle(_k("*"), 45)
    assert not any("press nine" in t for t in _said(out))


def test_after_the_remember_offer_comes_the_bridge(on):
    memory = Memory(DictStore(), "k")
    s, out = _practice(memory=memory)
    assert _said(out)[-1].endswith(mem.OFFER)
    out = s.handle(_k("1"), 110)
    line = _said(out)[-1]
    assert line.startswith(mem.KEPT[:-len(" Bye for now.")]) and line.endswith(BRIDGE_OFFER)


def test_star_at_the_remember_offer_gets_no_bridge(on):
    s, _ = _practice(memory=Memory(DictStore(), "k"))
    out = s.handle(_k("*"), 105)
    assert _said(out) == [mem.NOT_KEPT] and _end(out) is not None


def test_the_session_handoff_dials_through_after(monkeypatch, on):
    s, _ = _practice()
    s.handle(_k("9"), 115)
    _, t = _type(s, REAL)
    s.handle(_k("#"), t)
    hand = [m for m in s.handle(_k("1"), t + 8) if m["type"] == "end"][0]["handoffData"]
    c = _client(monkeypatch)
    r = c.post("/after", data={"From": CALLER_US, "HandoffData": hand})
    assert "<Number>+12127365678</Number>" in r.text and "record" not in r.text.lower()


def test_after_end_the_line_waits_for_relay_to_close_the_socket():
    """21.12 live: the line closed the socket right after "end"; Twilio logged 64105 and posted no HandoffData."""
    import asyncio
    from fastapi import WebSocketDisconnect
    from tyt.server import drain

    class Relay:
        def __init__(self, before_close):
            self.left, self.reads = before_close, 0
        async def receive_text(self):
            self.reads += 1
            if self.left is None:
                await asyncio.sleep(10)
            if self.left == 0:
                raise WebSocketDisconnect(1000)
            self.left -= 1
            return "{}"

    r = Relay(2)
    asyncio.run(drain(r, 1.0))
    assert r.reads == 3                       # read until Relay closed it
    t0 = __import__("time").monotonic()
    asyncio.run(drain(Relay(None), 0.2))      # Relay never closes: the line gives up after the grace
    assert __import__("time").monotonic() - t0 < 1.0


def test_log_tag_needs_the_secret(monkeypatch):
    """An unkeyed hash of a phone number is reversed by trying every number."""
    import hashlib
    n = "+12127361234"
    monkeypatch.setenv("TYT_MEMORY_KEY", "one")
    one = b.tag(n)
    monkeypatch.setenv("TYT_MEMORY_KEY", "two")
    assert b.tag(n) != one
    assert one != hashlib.sha256(("tyt-bridge:" + n).encode()).hexdigest()[:10]


# --- the number is heard before it is dialled, and an unanswered call is not a dead line ------

def _read_back(on_number=REAL, number=CALLER_US):
    s, _ = _practice(number=number)
    s.handle(_k("9"), 115)
    _, t = _type(s, on_number)
    return s, _said(s.handle(_k("#"), t)), t


def test_two_types_it_again_and_silence_never_rings_anyone(on):
    s, _, t = _read_back()
    assert _said(s.handle(_k("2"), t + 8)) == [BRIDGE_ASK.format(key="pound")]
    _, t2 = _type(s, "2127361234", t + 15)
    s.handle(_k("#"), t2)
    assert _end(s.handle(_k("1"), t2 + 8))["bridge_number"] == "2127361234"
    s, _, t = _read_back()
    heard, end = [], None
    for k in range(1, 120):
        out = s.tick(t + k)
        heard += _said(out)
        end = end or _end(out)
    assert heard[0].startswith("That's 2 1 2") and len(heard) == 2 and "bridge_number" not in end and end["bridge"] == "declined"


@pytest.mark.parametrize("words,rings", [("Yes.", True), ("No.", False), ("Um, that was my number", None)])
def test_words_at_the_read_back(on, words, rings):
    s, _, t = _read_back()
    out = s.handle(_p(words), t + 8)
    assert (rings is None and _end(out) is None and s.stage == "bridge_number") or \
        (rings is not None and ("bridge_number" in _end(out)) is rings)


def test_a_uk_number_is_read_the_way_it_is_said():
    assert b.aloud("+441214960123") == "0 1 2 1 4, 9 6 0, 1 2 3"


def test_the_number_read_back_stays_out_of_the_log_and_the_transcript(on):
    from tyt import server
    s, _, t = _read_back()
    m = [x for x in s._bridge_check(t + 5) if x["type"] == "text"][0]
    assert "2 1 2" in m["token"] and "2 1 2" not in server.loggable(m)
    assert "2 1 2" not in json.dumps(s.transcript) and "2 1 2" not in json.dumps(s.floor.log)


@pytest.mark.parametrize("caller,typed", [(US, "988"), (US, "211"), (CALLER_UK, "111"), (CALLER_UK, "116123"), (CALLER_UK, "08001111")])
def test_helplines_are_for_the_caller_to_dial(caller, typed):
    assert b.check(caller, typed, OWN).reason == "yourself"


@pytest.mark.parametrize("status,words", [("busy", "busy right now"), ("no-answer", "Nobody picked up"), ("failed", "didn't go through"),
                                          ("completed", ""), ("canceled", "")])
def test_a_real_call_that_never_began_is_said_and_not_counted(monkeypatch, status, words):
    """Before, nothing followed <Dial>: a busy surgery sounded like being hung up on."""
    c = _client(monkeypatch)
    r = c.post("/after", headers={"host": "tyt.test"}, data={"From": US, "HandoffData": json.dumps({"bridge_number": "2127361234"})})
    assert 'action="https://tyt.test/rang"' in r.text and 'timeLimit="7200"' in r.text
    assert not b.offerable(US)
    r = c.post("/rang", data={"From": US, "DialCallStatus": status})
    assert r.text.endswith("<Hangup/></Response>") and (words in r.text if words else "<Say" not in r.text)
    assert b.offerable(US) is bool(words)


def test_rang_wants_twilios_signature(monkeypatch):
    c = _client(monkeypatch)
    monkeypatch.delenv("TYT_DEV", raising=False)
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "x")
    assert c.post("/rang", data={"From": US, "DialCallStatus": "busy"}).status_code == 403


def test_the_daily_count_keeps_no_number(monkeypatch):
    monkeypatch.setenv("TYT_BRIDGE", "1")
    b._USED.clear()
    assert b.allow("+12064430100", "2064430123").ok
    assert len(b._USED) == 2 and "4430100" not in str(b._USED) and not b.offerable("+12064430100") and b.offerable("+12064430101")
    b.give_back("+12064430100")
    assert not any(b._USED.values()) and b.offerable("+12064430100")
    b._USED.clear()
