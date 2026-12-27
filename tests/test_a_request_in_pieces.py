"""A block in the middle of what is asked at "Anything else?", with no model to help.

"Can they ring me before they" [block] "come" was read back as two requests: "You asked: come. I've
noted that." Claude can hold a turn for twelve seconds; a block can last longer, and Claude can be away.
"""
import pytest

from test_care import texts
from test_half import blocked
from test_loop import p, said
from test_rest_of_the_answer import at_anything_else, at_landlord_name, blocked_at, cuts
from replay import run

ASKED = [("Can it be delivered to my flat", "can it be delivered to your flat"),
         ("Could you send it to the pharmacy on Hill Street", "could you send it to the pharmacy on hill street"),
         ("I also need a repeat prescription for my inhaler", "you also need a repeat prescription for your inhaler"),
         ("Can they ring me before they come", "can they ring you before they come"),
         ("Can they ring before I leave", "can they ring before you leave"),
         ("Is there parking near the surgery", "is there parking near the surgery"),
         ("What time do you close on Friday", None), ("Do I need to bring my letter with me", None),
         ("Can someone call my mother instead", None), ("I'd like a copy of my test results", None), ("Will the doctor see my son as well", None),
         ("Could the nurse look at my foot while I'm there", None), ("I was hoping to see a woman doctor", "you were hoping to see a woman doctor")]


@pytest.mark.parametrize("gap", [3.0, 8.0, 14.0, 20.0, 60.0])
@pytest.mark.parametrize("words, req", ASKED)
def test_one_request_with_a_block_in_it_is_one_request(words, req, gap):
    for cut in cuts(words):
        s, heard, _ = blocked_at(at_anything_else, words, cut, gap)
        assert len(s.call.requests) == 1, (cut, s.call.requests)
        assert req is None or s.call.requests == [req], (cut, s.call.requests)
        assert heard[-1].startswith((f"You asked: {s.call.requests[0]}.", f"So you asked: {s.call.requests[0]}.")), (cut, heard)
        assert len([h for h in heard if "You asked" in h]) <= 1


@pytest.mark.parametrize("first, then", [
    ("Can it be delivered?", "Is there parking?"), ("Can it be delivered?", "And can they ring first?"), ("Can I park there?", "What time do you close?"),
    ("Can it be delivered?", "I need a letter too."), ("Is it open still?", "Can I bring my son?"), ("Can they ring before?", "How long will it take?"),
    ("Can it be delivered?", "Actually, can I collect it?"), ("Can it be delivered?", "Window locks."),
    ("I need a sick note.", "And a letter for work."), ("I need a sick note.", "Also a repeat prescription."), ("I need a sick note.", "Can I bring my son?")])
def test_a_second_request_stays_a_second_request(first, then):
    s = at_anything_else()
    s, _ = run([{"t": 40, "in": "prompt", "text": first, "last": True}, {"t": 70, "in": "prompt", "text": then, "last": True}], until=80, session=s)
    assert len(s.call.requests) == 2, s.call.requests


@pytest.mark.parametrize("words", ["No, that's all.", "No thank you.", "That's everything, thanks.", "Goodbye."])
def test_a_goodbye_after_a_request_is_no_part_of_it(words):
    s = at_anything_else()
    s.handle(p("Can it be delivered?"), 40)
    s, _ = run([{"t": 70, "in": "prompt", "text": words, "last": True}], until=80, session=s)
    assert s.call.requests == ["can it be delivered"] and s.stage != "call"


def test_a_please_after_a_request_reads_nothing_back():
    s = at_anything_else()
    s.handle(p("Can it be delivered?"), 40)
    assert "You asked" not in said(s.handle(p("Please."), 60))[0] and s.call.requests == ["can it be delivered"]


def test_three_pieces():
    s = at_anything_else()
    evs = [{"t": t, "in": "prompt", "text": w, "last": True} for t, w in ((40, "Can they ring me."), (60, "On Thursday."), (80, "Before they come."))]
    s, out = run(evs, until=90, session=s)
    assert s.call.requests == ["can they ring you on thursday before they come"], texts(out)


def test_a_request_that_has_only_begun_is_waited_on():
    s = at_anything_else()
    s, out = run([{"t": 40, "in": "prompt", "text": "Can they.", "last": True}], until=50, session=s)
    assert not texts(out) and not s.call.requests


def test_help_said_in_two_pieces_is_heard():
    s = at_anything_else()
    s.handle(p("Can they ring me before they come?"), 40)
    s, out = run([{"t": 60, "in": "prompt", "text": "I want to die.", "last": True}], until=70, session=s)
    assert s.call.requests == ["can they ring you before they come"] and any("988" in h or "116" in h for h in texts(out)), texts(out)


def test_the_goodbye_said_in_the_same_breath_is_not_read_back():
    s = at_anything_else()
    assert "You asked: can it be delivered. " in said(s.handle(p("Can it be delivered? No, that's all, thank you."), 40))[0]
    s = at_anything_else()
    assert "no sugar in it" in said(s.handle(p("Can I have the one with no sugar in it?"), 40))[0]


def test_the_model_that_words_the_line_gets_both_halves():
    # With the second half alone it said "they'd like a call before they come" (signed talk, 26.12).
    s = at_anything_else()
    s.handle(p("Can they ring."), 40)
    out = [m for m in s.handle(p("Me before they come."), 60) if m.get("_voice")]
    assert out[-1]["_voice"]["caller"] == "can they ring me before they come"
