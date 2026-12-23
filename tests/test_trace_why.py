"""The trace says why a turn waits after Relay has closed it, and for how long: the real reason, not
always the bare "no". Found on 23 December: every such wait was shown as "a bare no", 3 seconds."""
import pytest

from tyt import trace
from tyt.session import BARE_NO_S, FINISHED_S, HALFWAY_S, LEARNED_FINISHED_S, YEAR_REPEAT_S, Session

from test_loop import TODAY, key, p

WORDS = "My back tooth has been throbbing since last night and painkillers"


@pytest.fixture()
def line(monkeypatch):
    monkeypatch.setenv("TYT_TRACE_KEY", "k")
    trace.CALLS.clear()
    s = Session(today=TODAY)
    w = trace.watch(s)

    def step(now, msg=None):
        w.before(now)
        out = s.handle(msg, now) if msg else s.tick(now)
        w.after(now, msg)
        return out

    step(0.0, {"type": "setup", "callSid": "CAwhy", "from": "+15125550147"})
    step(1.0, key("1"))
    step(2.0, key("#"))
    assert s.stage == "call" and s.call.stage == "reason"
    yield s, step
    trace.CALLS.clear()


def shown(verdict):
    return [e["reason"] for e in trace.CALLS["CAwhy"].events if e["k"] == "decide" and e["verdict"] == verdict]


def rule():
    return [e["rule"] for e in trace.CALLS["CAwhy"].events if e["k"] == "now" and "rule" in e][-1]


def test_a_sentence_claude_calls_unfinished(line):
    s, step = line
    step(30.0, p(WORDS, last=False))
    s.judged(WORDS, True)
    step(32.0, p(WORDS + "."))
    assert shown("waiting") == [f"Stops halfway, Claude thinks. Waiting {HALFWAY_S:.0f} s in case more comes."]
    assert rule() == f"Stops halfway, Claude thinks. If nothing more comes, the line answers at {HALFWAY_S:.0f} s."
    step(30.0 + HALFWAY_S)
    assert shown("answered")[-1] == f"Nothing more came in {HALFWAY_S:.0f} s, so the line answered."


def test_while_claude_is_being_asked(line):
    s, step = line
    s.checks_halfway = True
    step(30.0, p(WORDS, last=False))
    step(31.0, p(WORDS + "."))
    assert shown("waiting") == [f"Claude is being asked whether it stops halfway. Waiting {FINISHED_S} s in case more comes."]
    s.judged(WORDS, False)                     # "no" releases it at once, and the page says after how long
    step(31.9)
    assert shown("answered")[-1] == "Nothing more came in 1.9 s, so the line answered."


def test_a_caller_who_has_stopped_halfway_before(line):
    s, step = line
    s.slower = True
    step(30.0, p("I need my repeat prescription.", last=False))
    step(32.0, p("I need my repeat prescription."))
    assert shown("waiting") == [f"Reads finished, but this caller has stopped halfway before. Waiting {LEARNED_FINISHED_S:.0f} s in case more comes."]


def test_the_first_word_of_the_year_twice(line):
    s, step = line
    step(30.0, p("I need my repeat prescription."))
    step(40.0, p("Sam Lee."))
    assert s.call.stage == "dob"
    step(50.0, p("The third of March nineteen nineteen", last=False))
    step(55.0, p("The third of March nineteen nineteen."))
    assert shown("waiting") == [f"The year's first word came twice, and the rest of the year may follow. Waiting {YEAR_REPEAT_S:.0f} s in case more comes."]


def test_a_bare_no_is_still_a_bare_no(line):
    s, step = line
    for t, words in ((30.0, "I need my repeat prescription."), (40.0, "Sam Lee."), (50.0, "The 3rd of March 1985."), (60.0, "Yes.")):
        step(t, p(words))
    assert s.call.stage == "done"
    step(70.0, p("No.", last=False))
    step(71.0, p("No."))
    assert shown("waiting") == [f"A bare “no” after “anything else?” can go on. Waiting {BARE_NO_S:.0f} s in case more comes."]


def test_no_row_about_relay_closing_a_turn_that_is_already_answered(line):
    """Both reviews of 23 December read it as noise: it says nothing about the caller or the line."""
    s, step = line
    step(30.0, p("I need my repeat prescription.", last=False))
    step(30.0 + FINISHED_S)
    assert shown("answered")
    step(33.0, p("I need my repeat prescription."))
    assert not [e for e in trace.CALLS["CAwhy"].events if e["k"] == "note"]
