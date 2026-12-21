"""After "Anything else?": a closing is answered soon, and "No… actually, one more thing" is not cut off.

Relay's patience stays long on this question, because the caller may be about to make a
request and block inside it. The short wait comes from the line's own rule, on the partial
prompts: an unambiguous closing needs CLOSE_S of silence, a bare "No." needs BARE_NO_S.
"""
import pytest

from tyt.normalize import collapse, looks_unfinished
from tyt.receptionist import _as_request, _is_done
from tyt.session import BARE_NO_S, CLOSE_S, PATIENCE, Session

from replay import inbound, run, spoken
from test_loop import TODAY, key, p, said

GO_AHEAD = "Sure, go ahead. What else do you need?"
BYE = "No problem. Have a good day."


def at_anything_else(t=0.0, worry="#"):
    """The worry skipped by default ("#"): after the call comes the 0-10 question, stage "debrief"."""
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, t)
    s.handle(key("1"), t + 1)
    s.handle(key(worry), t + 1.5)
    if s.stage == "predict":
        s.handle(key("7"), t + 2)
    for i, line in enumerate(["repeat prescription", "Sam Lee", "the first of May 1990", "yes"]):
        out = s.handle(p(line), t + 10 + 10 * i)
    assert said(out)[-1].endswith("Anything else?") and s.patience == "long"
    return s, t + 50


def test_recorded_closing_is_answered_within_two_seconds_not_five():
    """Leg 59147e: last partial "No. That's all. Thank you." at 89.36 s, Relay's final at 94.19 s."""
    evs = inbound("selfcall4_59147e.jsonl")
    s, out = run(evs, until=96)
    byes = [(t, x) for t, x in spoken(out, since=85) if x == BYE]
    assert len(byes) == 1
    assert 89.36 + CLOSE_S <= byes[0][0] <= 89.36 + CLOSE_S + 0.25
    assert s.stage == "debrief" and s.afters == []        # the final at 94.19 s is not a second answer
    s, out = run(evs)                                     # and the rest of the recorded call still works
    assert s.stage == "over" and s.afters == [3] and s.felts == ["better"]


def test_anything_else_keeps_relay_patience_long():
    s, _ = at_anything_else()
    assert s.patience == "long" and PATIENCE["long"]["speechTimeout"] == 5000


@pytest.mark.parametrize("relay_final_at", [None, 2.0])
def test_no_pause_actually_one_more_thing_is_not_cut_off(relay_final_at):
    """A bare "No.", a pause of 2.6 s, then the caller goes on. Relay may or may not have
    ended the turn in the pause (with long patience it does so after 2 s when it is sure)."""
    s, t = at_anything_else()
    evs = [{"t": t, "in": "prompt", "text": "No.", "last": False}]
    if relay_final_at:
        evs.append({"t": t + relay_final_at, "in": "prompt", "text": "No.", "last": True})
        more = ["Actually,", "Actually, one more", "Actually, one more thing."]
    else:
        more = ["No. Actually,", "No. Actually, one more", "No. Actually, one more thing."]
    evs += [{"t": t + 2.6 + 0.3 * i, "in": "prompt", "text": x, "last": False} for i, x in enumerate(more)]
    evs.append({"t": t + 5.6, "in": "prompt", "text": more[-1], "last": True})
    s, out = run(evs, until=t + 8, session=s)
    assert [x for _, x in spoken(out, since=t)] == [GO_AHEAD]
    assert s.stage == "call" and s.call.stage == "done"
    out = said(s.handle(p("can it be delivered to my house"), t + 12))
    assert out == ["You asked: can it be delivered to your house. I've noted that, and it'll be checked for you. Anything else?"]


@pytest.mark.parametrize("relay_final_at", [None, 2.0])
def test_bare_no_and_silence_closes_after_three_seconds(relay_final_at):
    s, t = at_anything_else()
    evs = [{"t": t, "in": "prompt", "text": "No.", "last": False}]
    if relay_final_at:
        evs.append({"t": t + relay_final_at, "in": "prompt", "text": "No.", "last": True})
    s, out = run(evs, until=t + 6, session=s)
    first = spoken(out, since=t)[0]
    assert first[1] == BYE and t + BARE_NO_S <= first[0] <= t + BARE_NO_S + 0.25


@pytest.mark.parametrize("worry,after_stage", [("#", "debrief"), ("1", "happened")])
def test_long_block_after_no_reopens_the_call_when_the_caller_speaks_over_the_goodbye(worry, after_stage):
    """The pause was longer than any wait: the line has said goodbye and begun the question
    after the call. Words said over that belong to the practice call, not to the question."""
    s, t = at_anything_else(worry=worry)
    s, out = run([{"t": t, "in": "prompt", "text": "No.", "last": False}], until=t + 4, session=s)
    assert s.stage == after_stage and s.calls_done == 1
    evs = [{"t": t + 6, "in": "interrupt"},
           {"t": t + 6, "in": "prompt", "text": "Actually, can it be", "last": False},
           {"t": t + 9, "in": "prompt", "text": "Actually, can it be delivered?", "last": True}]
    s, out = run(evs, until=t + 10, session=s)
    assert [x for _, x in spoken(out, since=t + 5)] == \
        ["You asked: can it be delivered. I've noted that, and it'll be checked for you. Anything else?"]
    assert s.stage == "call" and s.calls_done == 0 and s.speaker == "receptionist"
    assert not [m for _, m in out if m.get("type") == "play"]            # no second ring
    out = s.handle(p("no that's all"), t + 20)
    assert s.stage == after_stage and s.calls_done == 1
    if worry == "#":
        assert "how badly did it go" in said(out)[-1]
    else:
        assert said(out)[-1] == ("That's the end of the practice call. You ordered your repeat prescription. "
                                 "You were 7 out of ten sure they'd get impatient. Did that happen? Yes, no, or partly.")


@pytest.mark.parametrize("worry,after_stage", [("#", "debrief"), ("1", "happened")])
def test_thank_you_said_over_the_question_after_the_call_is_not_its_answer(worry, after_stage):
    s, t = at_anything_else(worry=worry)
    out = s.handle(p("No, that's all."), t)
    assert s.stage == after_stage
    assert s.handle({"type": "interrupt", "utteranceUntilInterrupt": "No problem. Have"}, t + 0.8) == []
    assert s.handle(p("Thank you."), t + 1.6) == []
    assert s.stage == after_stage and s.afters == [] and s.happeneds == []


@pytest.mark.parametrize("text,done", [
    ("no", True), ("no thanks", True), ("No, that's all, thank you.", True), ("no I don't think so", True),
    ("nothing else thanks", True), ("that's it for today", True), ("no I'm good thank you very much", True),
    ("thanks, bye", True), ("no that's everything", True),
    ("no actually one more thing", False), ("No. Actually, one more thing.", False), ("no can I ask something", False),
    ("no wait", False), ("no but can it be delivered", False), ("no, when will it be ready", False),
    ("can it be delivered", False),
    # starters, and "No" heard as "Oh" (self-call 21.12: said back as a request)
    ("Oh, that's all. Thank you.", True), ("Um, no, that's it.", True), ("Right, that's everything.", True),
    ("Yeah, that's it, thanks.", True), ("oh", False), ("so", False), ("yes", False), ("yes please", False),
    ("Oh, can it be delivered?", False), ("So actually, one more thing.", False),
])
def test_what_counts_as_nothing_else(text, done):
    assert _is_done(collapse(text)) is done


@pytest.mark.parametrize("text", ["no actually one more thing", "actually, one more thing", "yes there is one more thing",
                                  "can I ask you something", "oh wait, something else", "yes"])
def test_an_opener_without_the_request_gets_go_ahead(text):
    assert _as_request(collapse(text)) == ""


@pytest.mark.parametrize("text", ["Yes. It is.", "yes that's right", "That's correct.", "Yeah, it is.", "It is.", "It was."])
def test_a_late_confirmation_of_the_date_is_not_a_request(text):
    """Live self-call 21.12: "Yes. It is." to the read-back landed after "Anything else?" and was
    said back as "You asked: it is."."""
    assert _as_request(collapse(text)) == ""


@pytest.mark.parametrize("text", ["It is.", "That is.", "It was.", "Uh, it is."])
def test_a_bare_it_is_to_the_read_back_confirms_the_date(text):
    """Self-call 21.12 05:12: "Yes. It is." reached us as "It is.". The line held it as the start of
    a sentence, said "I'm still here" and never confirmed: the call stalled at the read-back."""
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("#"), 1.5)
    if s.stage == "predict":
        s.handle(key("7"), 2)
    s.handle(p("repeat prescription"), 10)
    s.handle(p("Sam Lee"), 20)
    out = s.handle(p("the first of May 1990"), 30)
    assert said(out)[-1].endswith("1990?")
    out = s.handle(p(text), 40)
    assert said(out) and said(out)[-1].endswith("Anything else?")


def test_a_bare_it_is_still_waits_outside_the_read_back():
    """Elsewhere "it is" may begin a sentence ("it is… for my mum") and is held as before."""
    assert looks_unfinished("It is.")


@pytest.mark.parametrize("text, req", [("Yes, is it ready today?", "is it ready today"),
                                       ("yes it is for my mum", "it is for your mum")])
def test_a_yes_followed_by_a_real_request_is_still_a_request(text, req):
    assert _as_request(collapse(text)) == req


def test_no_followed_by_a_cut_off_request_is_held():
    for t in ["No, can I", "no I need", "No, I", "yes can you"]:
        assert looks_unfinished(t), t
    for t in ["No.", "Yes, it is.", "No, I can't.", "no that's all I need", "No, thanks."]:
        assert not looks_unfinished(t), t
