"""Answers whose first word points the other way. "No, I did it! Can you believe it?" was "not yet", "No worries,
fire away." a goodbye, "It's not them hanging up, it's my own name." the fear of being hung up on, and "I don't
want to say." a worry. tests/fixtures/answers_unseen.json: 1200 answers from a model that had not seen the rules.
On the last 600, before they were read, a wrong reading was taken 178 times by the old rules and 86 by these.
"""
import json
from pathlib import Path

import pytest

from test_loop import p
from test_rest_at_the_coach import at_menu, at_worry
from tyt import meant
from tyt import session as S

LISTS = json.loads((Path(__file__).parent / "fixtures" / "answers_unseen.json").read_text(encoding="utf-8"))


def offer(said):
    plain = meant.settle(meant.words(said))
    a = meant.last_word(said) or meant.again(plain + "?" * said.rstrip().endswith("?"))
    return None if a == "ask" else a or ("no" if S._no(plain) else "yes" if S._yes(plain) else None)


READ = {"worry": S._worry, "sure": lambda t: None if S._number(t) is None else str(S._number(t)), "happened": lambda t: S._happened(t, "hang_up"),
        "said_it": S._said_it, "offer": offer, "real_call": S._real}


@pytest.mark.parametrize("question, most", [("worry", 0.28), ("sure", 0.02), ("happened", 0.08), ("said_it", 0.09), ("offer", 0.05), ("real_call", 0.06)])
def test_a_wrong_reading_is_rare(question, most):
    """Asking again is no wrong reading. For the worry, most of what is left is "other" for one of the three."""
    wrong = [t for t, want in LISTS[question] if (READ[question](t) or "none") not in (want, "none")]
    assert len(wrong) <= most * len(LISTS[question]), wrong


def test_a_worry_is_hardly_ever_taken_for_another_one():
    kinds = {"name", "hang_up", "impatient"}
    wrong = [t for t, want in LISTS["worry"] if S._worry(t) in kinds - {want}]
    assert len(wrong) <= 8, wrong


@pytest.mark.parametrize("said, want", [
    ("No, I did it! Can you believe it?", "yes"), ("No problem at all, got it sorted.", "yes"), ("Yes, I rang them.", "yes"), ("I haven't yet.", "not_yet"), ("Yeah, no, not yet.", "not_yet"),
    ("It wasn't as bad as I thought it'd be.", "yes"), ("I didn't chicken out this time.", "yes"), ("Can't say I haven't.", "yes"), ("Yeah, about that...", None), ("What happens if I say not yet?", None)])
def test_did_you_make_the_real_call(said, want):
    assert S._real(said) == want


@pytest.mark.parametrize("said, want", [("No worries, fire away.", "yes"), ("I was going to stop, but go ahead, one more.", "yes"), ("Star... no, sorry, one.", "yes"), ("One... actually no, star.", "no"),
                                        ("One was enough for me.", "no"), ("Okay, I'm gonna head out.", "no"), ("I'm good to go.", "yes"), ("I'm good, thanks.", "no"), ("Stop.", "no"), ("Please stop.", "no"),
                                        ("I'd like to stop now.", "no"), ("Yes and no, really.", None), ("Yes please.", "yes"), ("One.", "yes")])
def test_want_the_same_call_again(said, want):
    assert offer(said) == want


@pytest.mark.parametrize("said, want", [("I didn't hang up, and I said every bit of it.", "yes"), ("No, wait, actually yes, I did get it out in the end.", "yes"), ("Yes, well, no, not really. I bottled it.", "no"),
                                        ("No.", "no"), ("Yes, I did.", "yes"), ("I didn't.", "no")])
def test_did_you_say_it(said, want):
    assert S._said_it(said) == want


@pytest.mark.parametrize("said, want", [
    ("It's not so much them hanging up, it's getting stuck on my own name.", "name"), ("I won't get my name out.", "name"), ("They won't be patient, they'll hang up.", "hang_up"), ("Hash, please.", "skip"),
    ("I don't want to say.", "skip"), ("Two. No, wait. Three.", "hang_up"), ("Do I have to answer this one?", None), ("What do you mean by impatient, like rude?", None), ("What if I can't start?", "other"),
    ("Being laughed at.", "other"), ("I'm not bothered about them hanging up, it's the huffing I can't stand.", "impatient")])
def test_the_worry(said, want):
    assert S._worry(said) == want


@pytest.mark.parametrize("said, want", [("One hundred percent.", 10), ("One sec, let me think.", None), ("Not a ten, I'll tell you that much.", None), ("Seven. Actually, scratch that, I've no idea.", None),
                                        ("About a seven.", 7), ("Ten.", 10), ("Zero.", 0), ("It's not a ten, more like a six.", 6)])
def test_how_sure(said, want):
    assert S._number(said) == want


def test_a_question_back_at_the_worry_is_not_written_down_as_one():
    s = at_worry()
    s.handle(p("Do I have to answer this one?"), 40)
    assert s.stage == "worry" and s.worry is None


def test_not_wanting_to_say_skips_it():
    s = at_worry()
    s.handle(p("I'd rather not say."), 40)
    assert s.worry is None and s.stage not in ("worry", "predict")


def test_having_done_it_is_not_met_with_not_yet():
    s = at_menu()
    s.stage = "real_call"
    s.handle(p("No, I did it! Can you believe it?"), 30)
    assert s.real_call == "yes"
