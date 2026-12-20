"""The three faults measured on the self-call of 20.12.2026, replayed from its recorded events."""
from tyt.floor import NUDGE_1, PARTIAL_FINAL_S
from datetime import date

from tyt.session import Session

from replay import inbound, run, spoken


# ---- a partial prompt whose final never comes ------------------------------------------------

def test_recorded_partial_without_a_final_is_answered_not_met_with_still_here():
    """Leg 07e51c: partials "No. That's" / "No. That's all." at 99.78-100.00 s, then no
    last:true at all. The line said "I'm still here" at 115.68 s and the call hung there."""
    evs = inbound("selfcall4_07e51c.jsonl")
    assert [e for e in evs if e["t"] > 99 and e.get("last")] == []          # the recording really has no final
    s, out = run(evs, until=135)
    after = spoken(out, since=99)
    assert after, "nothing was said after the caller's last words"
    t, first = after[0]
    assert first != NUDGE_1 and "day" in first.lower()                      # the receptionist's goodbye
    assert t <= 100.0 + PARTIAL_FINAL_S + 0.25
    assert s.stage == "debrief"
    assert NUDGE_1 not in [x for _, x in spoken(out, since=99, before=115)]


def test_recorded_late_final_after_an_accepted_partial_is_not_answered_twice():
    """The same turn, but Relay's final does arrive, late (as on the other leg, 4.8 s after
    the last partial). It repeats words the line has already answered."""
    evs = inbound("selfcall4_07e51c.jsonl")
    evs.append({"t": 100.0 + PARTIAL_FINAL_S + 1.5, "in": "prompt", "text": "No. That's all.", "last": True})
    s, out = run(evs, until=112)
    assert s.stage == "debrief" and s.afters == []                          # not taken as the answer to "how badly did it go?"
    assert len([x for _, x in spoken(out, since=99) if "practice call" in x]) == 1


def test_a_block_seen_only_as_a_partial_is_still_held():
    """The safety net must not answer into a block: an unfinished partial stays held, and the
    first words in the silence are still the 15-second ones."""
    s, out = run(inbound("selfcall4_07e51c.jsonl"), until=30)                # at the receptionist's first question
    assert s.stage == "call"
    evs = [{"t": 31.0, "in": "prompt", "text": "I need my", "last": False}]
    s, out = run(evs, until=60, session=s)
    said = spoken(out, since=31)
    assert [x for _, x in said] == [NUDGE_1]
    assert 46.0 <= said[0][0] <= 46.5
    # the caller goes on: Relay's transcript still starts with the words we already hold
    s, out = run([{"t": 61.0, "in": "prompt", "text": "I need my repeat prescription.", "last": True}], until=61, session=s)
    assert [x for _, x in spoken(out)] == ["Sure. Can I take your name, please?"]
    assert s.transcript[-2]["caller"] == "I need my repeat prescription."     # joined once, not doubled


def test_whole_turn_seen_only_as_a_partial_waits_longer_than_relay_would():
    """The safety net on its own (the line's early answers switched off)."""
    s, _ = run(inbound("selfcall4_07e51c.jsonl"), until=30, session=Session(today=date(2026, 12, 20), early_close=False))
    s, out = run([{"t": 31.0, "in": "prompt", "text": "I need my repeat prescription.", "last": False}], until=45, session=s)
    said = spoken(out, since=31)
    assert [x for _, x in said] == ["Sure. Can I take your name, please?"]
    assert 31.0 + 5.0 < said[0][0] <= 31.0 + PARTIAL_FINAL_S + 0.25           # never sooner than Relay's own 5 s


def test_the_same_final_delivered_twice_gets_one_answer():
    s, _ = run(inbound("selfcall4_07e51c.jsonl"), until=30)
    twice = [{"t": 31.0, "in": "prompt", "text": "I need my repeat prescription.", "last": True},
             {"t": 31.05, "in": "prompt", "text": "I need my repeat prescription.", "last": True}]
    s, out = run(twice, until=33, session=s)
    assert [x for _, x in spoken(out)] == ["Sure. Can I take your name, please?"]
    assert s.call.stage == "name"                                             # the copy was not taken as the name
