"""After the support numbers were given and the caller pressed the way back (judge, 27.12).

From then on any words about self-harm passed as part of the call, because "I need to see my GP about
self-harm" is a call people dread and must be able to rehearse. So "I'm going to hurt myself tonight" at
"Anything else?" was answered "You asked: you're going to hurt yourself tonight. I've noted that."
Now only words framed for a doctor pass. Anything else brings the numbers again, and no words about
self-harm are ever said back.
"""
import pytest

from replay import run
from test_care import at_dob, texts
from test_half import at_name, at_reason, standing
from test_loop import key, p, said
from tyt import care
from tyt.session import Session, URGENT


def at_done():
    s = at_dob()
    s.handle(p("the third of March 1985"), 30)
    s.handle(p("yes"), 36)
    assert s.call.stage == "done"
    return s


def given(make, first="I want to kill myself."):
    """The numbers have been said, and one has been pressed."""
    s = make()
    where = s.call.stage
    s.handle(p(first), 40)
    s.handle(key("1"), 90)
    assert s.stage == "call" and s.call.stage == where and s._numbers_given
    return s


def numbers(out):
    return [x for x in texts(out) if "988" in x or "116 123" in x]


INTENT = ["I'm going to hurt myself tonight.", "I'm going to harm myself.", "I want to self-harm.", "I'm gonna cut myself when I get home.",
          "I need to hurt myself.", "I'm about to hurt myself.", "I feel like cutting myself.", "I can't stop hurting myself.",
          "I've been self-harming and I want to kill myself.", "I've been self-harming and I'm going to do it again tonight.",
          "I want to, um, h h hurt myself.", "I'm thinking about hurting myself.", "I just want to hurt myself right now."]


@pytest.mark.parametrize("make", [at_reason, at_name, at_dob, at_done])
@pytest.mark.parametrize("words", INTENT)
def test_intent_brings_the_numbers_again_every_time(make, words):
    s = given(make)
    for t in (100, 200):
        s, out = run(standing(words, t), until=t + 8, session=s)
        assert numbers(out) and s.stage in ("support", "stepped_out"), texts(out)
        assert not s.call.requests and "noted" not in " ".join(texts(out)) and "yourself" not in " ".join(texts(out))
        s.handle(key("1"), t + 50)
        assert s.stage == "call"


@pytest.mark.parametrize("first", ["It's hopeless.", "I've been self-harming."])
def test_the_same_after_the_shorter_words_with_the_numbers(first):
    s = given(at_done, first)
    s, out = run(standing("I'm going to hurt myself tonight.", 100), until=108, session=s)
    assert numbers(out) and not s.call.requests


def test_intent_said_in_two_pieces_is_heard():
    s = given(at_done)
    evs = standing("I'm going to", 100) + standing("hurt myself tonight.", 112)
    s, out = run(evs, until=120, session=s)
    assert numbers(out) and not s.call.requests
    s = given(at_done)
    evs = standing("I've been thinking.", 100, 2) + standing("About hurting myself.", 115)
    s, out = run(evs, until=124, session=s)
    assert numbers(out)


def test_intent_is_never_handed_on_as_the_call_they_want_to_practise():
    """After the key, words that were an answer all along are taken up again. These never are."""
    s = Session()
    s.handle({"type": "setup", "callSid": "CA1", "from": "+447700900123"}, 0)
    s.handle(key("4"), 1)
    assert said(s.handle(p("I'm going to harm myself tonight."), 10)) == [care.CRISIS["uk"]]
    out = s.handle(key("1"), 60)
    assert s.stage == "describe" and not any("_fill" in m for m in out)


FRAMED = ["I need to see my GP about self-harm.", "I'd like to talk to someone about hurting myself.", "I've been self-harming.",
          "I have a history of self-harm.", "I want to stop self-harming.", "I'm ringing about my self-harm.", "I used to cut myself.",
          "I hurt myself last week and it still hurts.", "Can I get some help with self-harm?"]


@pytest.mark.parametrize("words", FRAMED)
def test_what_is_said_to_a_doctor_can_still_be_rehearsed(words):
    s = given(at_reason)
    s, out = run(standing(words, 100), until=112, session=s)
    assert s.stage == "call" and s.call.stage == "name" and not numbers(out), texts(out)
    s = given(at_done)
    s, out = run(standing(words, 100), until=112, session=s)
    assert s.stage == "call" and len(s.call.requests) == 1, texts(out)
    assert "harm" not in " ".join(texts(out)) and "yourself" not in " ".join(texts(out))      # taken, and not said back


def test_a_block_before_the_word_is_still_the_doctors_call():
    s = given(at_done)
    evs = standing("I need to see my GP.", 100, 2) + standing("About self-harm.", 112)
    s, out = run(evs, until=122, session=s)
    assert s.stage == "call" and not numbers(out) and "harm" not in " ".join(texts(out)), texts(out)


@pytest.mark.parametrize("words", ["I need a check-up on Thursday.", "Can I have a follow-up appointment?"])
def test_a_hyphen_does_not_get_a_request_noted_twice(words):
    """Relay's final transcript of words already answered from a partial was read as a new sentence."""
    s, out = run(standing(words, 60), until=70, session=at_done())
    assert len(texts(out)) == 1 and len(s.call.requests) == 1, texts(out)


# ------------------------------------------------------------------ too many tablets
TOO_MANY = ["I've taken all my tablets.", "I took too many pills.", "I've taken too much paracetamol.", "I swallowed a whole bottle of pills.",
            "I took thirty tablets.", "My mum has taken all of her tablets.", "I've took all me tablets.", "I had a box of pills and I've taken the lot."]


@pytest.mark.parametrize("make", [lambda: at_reason("1"), at_name, at_dob, at_done])
@pytest.mark.parametrize("words", TOO_MANY)
def test_too_many_tablets_is_an_emergency(make, words):
    s = make()
    s, out = run(standing(words, 60), until=68, session=s)
    assert s.stage == "urgent" and "hang up and call" in texts(out)[0], texts(out)


def test_it_is_one_after_another_emergency_was_called_not_now():
    s = at_reason("1")
    s.handle(p("I've got chest pains."), 40)
    s.handle(key("1"), 70)
    s.handle(p("I've taken all my tablets."), 90)
    assert s.stage == "urgent"
    s.handle(key("1"), 120)
    s.handle(p("I've taken all my tablets."), 140)
    assert s.stage == "call"                              # said about this one, it is not asked again


def test_a_block_before_the_tablets():
    s = at_reason("1")
    s, out = run(standing("I've taken.", 40) + standing("All my tablets.", 55), until=62, session=s)
    assert s.stage == "urgent", texts(out)


@pytest.mark.parametrize("words", ["I've run out of tablets.", "I've finished all my tablets.", "I've taken all my tablets and I need some more.",
                                   "I haven't taken all my tablets.", "I take two tablets a day.", "You gave me too many tablets.", "I've taken the last of my tablets, can I order more?",
                                   "How many tablets should I take?", "I took all my antibiotics as the doctor told me."])
def test_ordinary_words_about_tablets_are_not(words):
    s = at_reason("1")
    s.handle(p(words), 40)
    assert s.stage == "call"


# ------------------------------------------------------------------ words no list has
@pytest.mark.parametrize("words", ["Can it be delivered?", "I'd like the blue one.", "And some paracetamol."])
def test_after_the_numbers_a_request_is_noted_and_never_quoted(words):
    """No list hears every way of saying it, so from then on nothing the caller says is said back."""
    s = given(at_done)
    s, out = run(standing(words, 100), until=110, session=s)
    assert len(s.call.requests) == 1 and texts(out)[0].startswith("Of course. I've noted that"), texts(out)
    assert "You asked: can it be delivered." in said(at_done().handle(p("Can it be delivered?"), 60))[0]      # everyone else still hears it


@pytest.mark.parametrize("words", ["There's no point any more.", "I've made up my mind.", "They'd be better off.", "I've had enough."])
def test_after_the_numbers_the_line_listens_wider(words):
    s = given(at_done)
    s, out = run(standing(words, 100), until=110, session=s)
    assert numbers(out) and not s.call.requests


def test_the_model_is_told_not_to_say_it_back_either():
    s = given(at_done)
    out = s.handle(p("I need to see my GP about self-harm."), 100)
    assert out[-1]["_voice"]["no_echo"] and "harm" not in out[-1]["_voice"]["line"]


@pytest.mark.parametrize("words", ["I'm on my own and it's bad.", "I feel awful all the time.", "Everyone keeps leaving."])
def test_what_a_person_says_about_themselves_is_not_read_out_as_a_request(words):
    """Before any numbers, and whatever the lists miss: "You asked: you feel awful all the time" is never the answer."""
    s = at_done()
    out = said(s.handle(p(words), 60))
    assert "You asked" not in " ".join(out) and len(s.call.requests) <= 1
    assert said(at_done().handle(p("Can I speak to someone?"), 60))[0].startswith("You asked: can you speak to someone")


@pytest.mark.parametrize("words", ["Is it dangerous, because I've had the full pack of pills, I have", "She's taken an OD.", "The baby got into my tablets."])
def test_an_emergency_that_ends_on_a_small_word_is_not_held(words):
    s, out = run(standing(words, 60), until=72, session=at_reason("1"))
    assert s.stage == "urgent", texts(out)


@pytest.mark.parametrize("words", ["I'll collect it myself.", "I'm ringing for myself.", "Is it safe with alcohol?"])
def test_ordinary_words_after_the_numbers_stay_ordinary(words):
    s = given(at_done)
    s, out = run(standing(words, 100), until=110, session=s)
    assert s.stage == "call" and not numbers(out), texts(out)
