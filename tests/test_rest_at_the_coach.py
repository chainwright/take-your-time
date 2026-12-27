"""The same break as tests/test_rest_of_the_answer.py at the coach's questions: a block inside the
answer that outlasts the next question. Before 26.12:

"The" [block] at the menu got the whole menu again after 5 s. "Six" [block] "or seven" reached the
receptionist as what the caller had rung for. "No" [block] "it didn't", at "Did that happen?", was
heard as "I didn't say it", and someone whose call had gone well was consoled.
"""
import pytest

from replay import run
from test_care import texts
from test_half import blocked
from test_loop import TODAY, key, p, said
from test_rest_of_the_answer import at_anything_else, cuts
from tyt.session import ASK_SURE, Session

GAPS = [3.0, 8.0, 14.0, 40.0]


def at_menu():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1", "from": "+15551234567"}, 0)
    return s


def at_worry():
    s = at_menu()
    s.handle(key("2"), 20)
    assert s.stage == "worry"
    return s


def at_sure():
    s = at_worry()
    s.handle(key("1"), 25)
    assert s.stage == "predict"
    return s


def at_describe():
    s = at_menu()
    s.handle(key("4"), 20)
    assert s.stage == "describe"
    return s


def at_happened():
    s = at_anything_else()
    s.handle(p("no that's all"), 39)
    assert s.stage == "happened"
    return s


def go(make, words, cut, gap, after=5):
    s = make()
    evs, on = blocked(words, cut, gap, t0=60.0)
    s, out = run(evs, until=on + after, session=s)
    return s, texts(out), out, on


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("words, scenario", [("The doctor please", "doctor"), ("I want to ring the bank", "bank"), ("I'd like to call the pharmacy", "pharmacy")])
def test_a_choice_that_has_only_begun_is_waited_for(words, scenario, gap):
    for cut in cuts(words):
        s, heard, _, _ = go(at_menu, words, cut, gap)
        assert not [h for h in heard if h.startswith("Press one")], (cut, heard)
        assert s.stage == "worry" and s.scenario_key == scenario and s.worry is None, (cut, s.stage, heard)


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("words, worry", [("They'll hang up on me", "hang_up"), ("That I won't get my name out", "name"),
                                          ("They will get impatient with me", "impatient")])
def test_the_rest_of_the_worry_is_not_the_number(words, worry, gap):
    for cut in cuts(words):
        s, heard, _, on = go(at_worry, words, cut, gap)
        assert s.stage == "predict" and s.worry == worry, (cut, s.stage, s.worry, heard)
        s.handle(p("seven"), on + 10)
        assert s.prediction == 7 and s.stage == "call"


@pytest.mark.parametrize("words", ["I don't know", "No idea", "Not sure", "Very sure", "Pretty certain", "Skip"])
def test_no_number_is_still_an_answer_to_how_sure(words):
    s = at_worry()
    s.handle(p("They'll hang up."), 45)
    assert s.stage == "predict"
    s.handle(p(words), 60)
    assert s.stage == "call" and s.prediction is None


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("words, n", [("About seven", 7), ("I'd say an eight out of ten", 8), ("Maybe a six", 6), ("Six or seven", 6), ("I think it's a nine", 9)])
def test_the_rest_of_the_number_is_not_what_the_caller_rang_for(words, n, gap):
    for cut in cuts(words):
        s, heard, _, on = go(at_sure, words, cut, gap)
        assert s.stage == "call" and s.call.stage == "reason" and s.prediction == n, (cut, s.prediction, heard)
        s.handle(p("I need an appointment"), on + 15)
        assert s.call.stage == "name"


@pytest.mark.parametrize("gap", GAPS)
def test_nothing_really_skips_and_really_is_not_the_reason(gap):
    s, heard, _, on = go(at_worry, "Nothing really", 1, gap)
    assert s.stage == "call" and s.call.stage == "reason", heard


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("words", ["I need to ring my landlord about the boiler", "The dentist to move my checkup", "I have to call my doctor for a letter"])
def test_what_the_call_is_about_reaches_the_model_whole(words, gap):
    for cut in cuts(words):
        s, heard, out, on = go(at_describe, words, cut, gap)
        assert s.stage == "worry" and s.worry is None, (cut, s.stage, heard)
        fills = [m["_fill"] for _, m in out if m.get("_fill")]
        assert fills and fills[-1].lower().replace(".", "").split() == words.lower().split(), (cut, fills)
        s.handle(p("They'll hang up."), on + 25)
        assert s.worry == "hang_up"


@pytest.mark.parametrize("words", ["About being laughed at by them.", "To be cut off halfway."])
def test_a_worry_that_begins_like_the_rest_of_a_request_after_a_key_is_the_worry(words):
    s = at_worry()
    assert said(s.handle(p(words), 40)) == [ASK_SURE] and s.worry == "other"


@pytest.mark.parametrize("gap", GAPS)
@pytest.mark.parametrize("words, happened", [("No it didn't", "no"), ("No they were really nice", "no"), ("No they didn't", "no"), ("Yes they did", "yes"),
                                             ("Partly they were a bit quick", "partly")])
def test_the_rest_of_did_that_happen_is_not_whether_they_said_it(words, happened, gap):
    for cut in cuts(words):
        s, heard, _, on = go(at_happened, words, cut, gap)
        assert s.stage == "said_it" and s.happeneds[-1] == happened, (cut, s.stage, heard)
        assert not [h for h in heard if h.startswith("Press one for yes")], (cut, heard)
        out = said(s.handle(p("Yes I did."), on + 15))
        assert s.felts[-1] != "hard" and "One hard practice" not in out[0], (cut, out)


@pytest.mark.parametrize("words, felt", [("No I didn't", "hard"), ("I didn't", "hard"), ("Yes", "better"), ("I did", "better"), ("No not all", "better"), ("Didn't get to", "hard")])
def test_whether_they_said_it_is_still_heard(words, felt):
    s = at_happened()
    s.handle(p("No."), 60)
    s.handle(p(words), 75)
    assert s.stage == "offer_level" and s.felts[-1] == felt, (s.stage, s.felts)


@pytest.mark.parametrize("words, worry", [("They'll get impatient", "impatient"), ("I won't get my name out", "name"), ("They'll hang up", "hang_up")])
@pytest.mark.parametrize("after", [-2.0, -0.5, 0.0, 0.3, 0.9, 2.0])
@pytest.mark.parametrize("partials", [True, False])
def test_an_answer_in_the_words_just_read_out_is_an_answer(words, worry, after, partials):
    """Until 26.12, said within a second of the question, it was dropped as the line's own echo and
    the line stood silent (our signed talk with the live line)."""
    s = at_worry()
    t = s.floor.agent_speaking_until + after
    evs = [{"t": t, "in": "prompt", "text": words, "last": False}] if partials else []
    evs += [{"t": t + 0.9, "in": "prompt", "text": words + ".", "last": True}]
    s, out = run(evs, until=t + 7, session=s)
    assert s.stage == "predict" and s.worry == worry and texts(out) == [ASK_SURE], (s.stage, texts(out))


def test_the_lines_own_voice_coming_back_is_still_not_an_answer():
    s = at_worry()
    t = s.floor.agent_speaking_until
    evs = [{"t": t - 4, "in": "prompt", "text": "Three they'll hang up", "last": False},
           {"t": t - 1, "in": "prompt", "text": "Three they'll hang up. Or pound to skip", "last": False},
           {"t": t + 0.5, "in": "prompt", "text": "They'll hang up. Or pound to skip.", "last": True}]
    s, out = run(evs, until=t + 10, session=s)
    assert s.stage == "worry" and texts(out) == []
    s = at_worry()
    evs = [{"t": t - 2, "in": "prompt", "text": "they'll hang up", "last": False}, {"t": t - 0.2, "in": "prompt", "text": "they'll hang up or pound to skip", "last": True}]
    s, out = run(evs, until=t + 10, session=s)
    assert s.stage == "worry" and texts(out) == []


@pytest.mark.parametrize("after", [-0.5, 0.4, 2.0])
def test_the_offered_sentence_said_at_once_is_taken(after, monkeypatch):
    monkeypatch.setenv("TYT_DISCLOSE", "1")
    s = at_worry()
    s.handle(key("1"), 25)
    s.handle(key("7"), 30)
    assert s.stage == "disclose_offer"
    t = s.floor.agent_speaking_until + after
    run([{"t": t, "in": "prompt", "text": "I stutter, so I may take a little longer.", "last": True}], until=t + 3, session=s)
    assert s._disclose == "taken", (s.stage, s._disclose)
