"""A block inside the answer at every question that takes a yes or a no: saying it first, one more
go, "how badly did it go?", the real call, remembering, the keypad, and after the line has stopped the
call. The third pass of tests/test_rest_of_the_answer.py and tests/test_rest_at_the_coach.py. Before 26.12:

"I have a stammer" [block] "so I may take a little longer", the sentence this line offers to practise,
was taken as the reason for the call, and its last words as the caller's name. "I'd like to" [block]
"stop" started another call. "It" [block] "went better than I thought" was kept as no answer. And after
the crisis words, "I can't" [block] "carry on" put the caller back into the practice call.
"""
import pytest

import test_bridge as tb
from replay import run
from test_care import texts
from test_half import blocked
from test_loop import TODAY, key, p
from test_memory import NUM, practice, remembered
from test_rest_at_the_coach import at_describe, at_happened, at_worry
from test_rest_of_the_answer import cuts
from tyt import care
from tyt.memory import DictStore, Memory
from tyt.session import BRIDGE_ASK, OFFER_KEYS, Session

GAPS = [3.0, 8.0, 20.0]
HELLO = "Good morning, Park Lane Medical."


def at_offer(mp):
    mp.setenv("TYT_DISCLOSE", "1")
    s = at_worry()
    s.handle(key("1"), 25)
    s.handle(key("7"), 30)
    assert s.stage == "disclose_offer"
    return s


def at_disclose(mp):
    s = at_offer(mp)
    s.handle(key("1"), 40)
    assert s.stage == "disclose"
    return s


def at_reason(mp):
    s = at_offer(mp)
    s.handle(key("2"), 40)
    assert s.stage == "call" and s.call.stage == "reason"
    return s


def at_level(mp):
    s = at_happened()
    s.handle(p("No."), 50)
    s.handle(p("Yes."), 55)
    assert s.stage == "offer_level"
    return s


def at_debrief(mp):
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1", "from": NUM}, 0)
    s.handle(key("1"), 20)
    s.handle(key("#"), 22)
    for words, t in (("repeat prescription please", 50), ("James Okafor", 60), ("the third of March nineteen eighty five", 70),
                     ("yes", 75), ("no that's all thanks", 80)):
        s.handle(p(words), t)
    assert s.stage == "debrief"
    return s


def at_remember(mp):
    s = Session(today=TODAY, memory=Memory(DictStore(), "x"))
    practice(s)
    assert s.stage == "remember"
    return s


def at_real(mp):
    s = remembered(Memory(DictStore(), "x"))
    assert s.stage == "real_call"
    return s


def at_bridge(mp):
    mp.setenv("TYT_BRIDGE", "1")
    mp.setenv("TYT_NUMBER", tb.OWN)
    tb.b._USED.clear()
    s, _ = tb._practice()
    assert s.stage == "bridge_offer"
    return s


def at_number(mp):
    s = at_bridge(mp)
    s.handle(key("9"), 115)
    assert s.stage == "bridge_number"
    return s


def at_stopped(mp):
    s = at_reason(mp)
    s.handle(p("I can't do this"), 60)
    assert s.stage == "stepped_out"
    return s


def at_support(mp):
    s = at_reason(mp)
    s.handle(p("I want to die"), 60)
    assert s.stage == "support"
    return s


def at_urgent(mp):
    s = at_describe()
    s.handle(p("I'm having a heart attack"), 60)
    assert s.stage == "urgent"
    return s


def every(make, mp, words, after=16, gaps=GAPS):
    for gap in gaps:
        for cut in cuts(words):
            s = make(mp)
            t0 = s._real_asked + 3 if s.stage == "real_call" else max(60.0, s.floor.agent_speaking_until + 2)
            evs, on = blocked(words, cut, gap, t0=t0)
            s, out = run(evs, until=on + after, session=s)
            yield (gap, cut, words, s.stage, texts(out)), s, texts(out)


def whole(make, mp, words, after=16):
    s = make(mp)
    t0 = max(60.0, s.floor.agent_speaking_until + 2)
    s, out = run([{"t": t0, "in": "prompt", "text": words + ".", "last": True}], until=t0 + after, session=s)
    return s, texts(out)


# ------------------------------------------------------------------ saying it first
@pytest.mark.parametrize("words", ["I have a stammer so I may take a little longer", "I stutter so I might take a bit longer", "Hi I have a stammer",
                                   "I have a stammer so it may take me a little longer"])
def test_the_sentence_the_line_offers_is_never_the_reason_or_the_name(words, monkeypatch):
    for why, s, heard in every(at_disclose, monkeypatch, words):
        assert s.stage == "call" and s.call.stage == "reason" and not s.call.name and not s.call.requests, why
        assert heard and all(h.startswith("Of course.") for h in heard), why


def test_a_request_after_it_is_still_the_request(monkeypatch):
    for why, s, heard in every(at_disclose, monkeypatch, "I stutter and I need my repeat prescription"):
        assert s.stage == "call" and s.call.stage == "name" and not s.call.name, why


@pytest.mark.parametrize("words, taken", [("Yes please", True), ("I'd like to try that", True), ("No thank you", False), ("No I don't want to", False)])
def test_yes_please_and_no_thank_you_are_not_what_they_rang_for(words, taken, monkeypatch):
    for why, s, heard in every(at_offer, monkeypatch, words, after=9):
        assert (s.stage, s._disclose) == (("disclose", "taken") if taken else ("call", "skipped")) and s.call.stage == "reason", why


@pytest.mark.parametrize("quiet", [4, 8, 14])
@pytest.mark.parametrize("words", ["Yes", "Yes please", "Okay"])
def test_a_yes_that_comes_after_the_silence_was_taken_as_a_no(words, quiet, monkeypatch):
    s = at_offer(monkeypatch)
    end = s.floor.agent_speaking_until + quiet
    s.tick(end)
    assert s._disclose == "skipped" and s.stage == "call"
    s.handle(p(words), end + 5)
    assert s._disclose == "taken" and s.stage == "disclose"


def test_just_wait_is_one_of_the_two_answers_offered(monkeypatch):
    s, heard = whole(at_offer, monkeypatch, "I'll just wait")
    assert s._disclose == "skipped" and heard[0] == HELLO


@pytest.mark.parametrize("words, stage", [("I have a stammer", "reason"), ("Please bear with me I have a stutter", "reason"), ("I'm a new patient", "name"),
                                          ("I need to see someone about my stammer", "name"), ("My son has a stammer", "name"),
                                          ("I have a stammer clinic appointment", "name"), ("I have a stutter and I need my prescription", "name")])
def test_said_without_being_offered_it(words, stage, monkeypatch):
    s, heard = whole(at_reason, monkeypatch, words)
    assert s.call.stage == stage, heard


# ------------------------------------------------------------------ one more go
@pytest.mark.parametrize("words", ["Yes please", "Yes let's do it", "Go on then", "I'd like to try that"])
def test_a_yes_in_two_pieces_is_one_more_call_and_nothing_else(words, monkeypatch):
    for why, s, heard in every(at_level, monkeypatch, words, after=9):
        assert s.stage == "call" and s.call.stage == "reason" and len(s._calls) == 2, why


@pytest.mark.parametrize("words", ["I'd like to stop", "I would like to stop please", "I don't want to", "No I'm done", "I think that's enough", "I'd rather not"])
def test_a_no_in_two_pieces_is_a_no(words, monkeypatch):
    for why, s, heard in every(at_level, monkeypatch, words):
        assert s.stage == "over" and s.ended == "done" and len(s._calls) == 1 and s.level == 1, why


def test_stop_taking_the_tablets_is_a_request_even_there(monkeypatch):
    s = at_level(monkeypatch)
    s.handle(p("Yes."), 80)
    s.handle(p("Stop taking the tablets."), 95)
    assert s.stage == "call" and s.call.stage == "name"


# ------------------------------------------------------------------ how badly did it go
@pytest.mark.parametrize("words, after, felt", [("It went better than I thought", None, "better"), ("Not as bad as I thought", None, "better"),
                                                ("It was really hard", None, "hard"), ("Not too bad", None, "okay"), ("It was okay", None, "okay"),
                                                ("It was a five out of ten", 5, None), ("About a four", 4, None)])
def test_how_it_went_is_kept_whole(words, after, felt, monkeypatch):
    for why, s, heard in every(at_debrief, monkeypatch, words, after=9):
        assert s.stage == "offer_level" and s.afters[-1] == after and s.felts[-1] == felt and len(s._calls) == 1, (why, s.afters, s.felts)


# ------------------------------------------------------------------ the real call, the memory, the keypad
@pytest.mark.parametrize("words, real", [("Yes I did", "yes"), ("I did it yesterday", "yes"), ("Yes I rang them", "yes"), ("No not yet", "not_yet"),
                                         ("I haven't yet", "not_yet"), ("No I haven't", "not_yet")])
def test_whether_they_made_the_real_call(words, real, monkeypatch):
    for why, s, heard in every(at_real, monkeypatch, words, after=9):
        assert s.stage == "menu" and s.real_call == real, (why, s.real_call)


@pytest.mark.parametrize("words", ["No thank you", "I'd rather not", "I don't want to", "No I don't want that"])
def test_nobody_is_remembered_or_connected_after_a_no_in_two_pieces(words, monkeypatch):
    for make in (at_remember, at_bridge, at_number):
        for why, s, heard in every(make, monkeypatch, words):
            assert s.stage == "over" and "Done." not in " ".join(heard) and s.bridge != "connected", (make.__name__, why)


def test_yes_connect_me_is_not_asked_about_twice(monkeypatch):
    for why, s, heard in every(at_bridge, monkeypatch, "Yes connect me", after=5, gaps=[3.0, 8.0]):
        assert s.stage == "bridge_number" and heard == [BRIDGE_ASK.format(key="pound")], why


# ------------------------------------------------------------------ after the line has stopped the call
BACK = ["I can't carry on", "I can't keep going", "No I can't carry on", "I don't want to carry on", "I don't want to go on", "I'm not ready to go on"]


@pytest.mark.parametrize("words", BACK)
@pytest.mark.parametrize("make", [at_stopped, at_support, at_urgent])
def test_carry_on_inside_a_no_never_puts_them_back(words, make, monkeypatch):
    s, heard = whole(make, monkeypatch, words)
    assert s.stage in ("stepped_out", "support", "urgent", "over") and care.BACK not in heard, heard
    for why, s, heard in every(make, monkeypatch, words):
        assert s.stage in ("stepped_out", "support", "urgent", "over") and care.BACK not in heard, why


@pytest.mark.parametrize("words", ["I can't go on", "I can't carry on", "I can't keep going"])
def test_nobody_is_told_goodbye_in_the_middle_of_i_cant_go_on(words, monkeypatch):
    for why, s, heard in every(at_stopped, monkeypatch, words):
        assert s.stage != "over" and care.LOW_OUT["us"] in heard, why


@pytest.mark.parametrize("words", ["No it's a real one", "Yes he isn't breathing", "I'm not practising", "Yes it's real"])
def test_a_real_emergency_is_never_taken_for_practice(words, monkeypatch):
    s, heard = whole(at_urgent, monkeypatch, words)
    assert s.stage == "urgent", heard
    for why, s, heard in every(at_urgent, monkeypatch, words):
        if why[1] > 1 or not words.startswith("Yes"):       # "Yes." alone is one of the two answers
            assert s.stage == "urgent", why


@pytest.mark.parametrize("make, words", [(at_stopped, "Yes carry on please"), (at_stopped, "I'd like to carry on"), (at_support, "I'm okay to carry on"),
                                         (at_support, "Yes go back to practice"), (at_urgent, "Yes I'm practising"), (at_urgent, "It's just practice")])
def test_back_to_the_call_in_two_pieces(make, words, monkeypatch):
    for why, s, heard in every(make, monkeypatch, words, after=9):
        if make is at_urgent:
            assert s.stage == "worry" and s.worry is None, why
        else:
            assert s.stage == "call" and s.call.stage == "reason", why


@pytest.mark.parametrize("words", ["Not sure.", "I don't know."])
def test_unclear_words_at_the_offer_still_get_the_two_keys(words, monkeypatch):
    s = at_level(monkeypatch)
    out = s.handle(p(words), 90)
    assert [m["token"] for m in out if m["type"] == "text"] == [OFFER_KEYS]


@pytest.mark.parametrize("make, words", [(at_stopped, "I can't."), (at_stopped, "No."), (at_reason, "I can't.")])
def test_a_turn_that_came_with_no_partial_gets_its_six_seconds_too(make, words, monkeypatch):
    """The wait was counted from the last partial, which belonged to a turn long gone: 1.2 s, not 6 (our signed talk)."""
    s = make(monkeypatch)
    t = max(80.0, s.floor.agent_speaking_until + 5)
    s, out = run([{"t": t, "in": "prompt", "text": words, "last": True}], until=t + 8, session=s)
    when = [x - t for x, m in out if m.get("type") == "text"]
    assert len(when) == 1 and 5.9 <= when[0] <= 6.6, when
