"""The trace of a held turn: one caller row through Relay's close and "I'm still here".

The timings are the self-call of 21.12.2026 (gap20d): "My name is" … "Daniel Harper." and a date
of birth with a 20 s block inside it, "The March 3. 19." … "'85." (Relay's own transcript).
"""
from datetime import date

import pytest

from tyt import trace
from tyt.floor import FIRST_NUDGE_S, NUDGE_1
from tyt.session import DATE_HOLD_NUDGE_S, FINISHED_S, LEARNED_FINISHED_S
from tyt.session import Session

STEP = 0.25
T_NAME = 82.43       # "My name is": the partial last changed
# After "My name is" [block] the line gives this caller LEARNED_FINISHED_S instead of FINISHED_S, so its
# next question comes 1.5 s later than on the day, and so does everything the caller says to it.
LATER = LEARNED_FINISHED_S - FINISHED_S
T_19 = 96.5 + LATER  # "The March 3. 19.": the partial last changed
T_CLOSE = 98.75 + LATER      # Relay closed that turn
T_85 = 117.37 + LATER        # "'85."

CALL = [
    (60.0, "I need", False), (60.4, "I need to order my repeat prescription.", False),
    (62.6, "I need to order my repeat prescription.", True),
    (82.33, "My name", False), (T_NAME, "My name is", False), (84.54, "My name is", True),
    (87.64, "Daniel Harper.", False), (89.8, "Daniel Harper.", True),
    (95.04 + LATER, "The 3rd", False), (95.25 + LATER, "The 3rd of", False), (95.58 + LATER, "The March 3.", False),
    (T_19, "The March 3. 19.", False), (T_CLOSE, "The March 3. 19.", True),
    (T_85, "'85.", False), (119.83 + LATER, "'85.", True),
]


@pytest.fixture()
def call(monkeypatch):
    """-> (events of the trace, session) for the pharmacy call above, on the recorded clock."""
    monkeypatch.setenv("TYT_TRACE_KEY", "k")
    trace.CALLS.clear()
    s = Session(today=date(2026, 12, 21))
    w = trace.watch(s)

    def step(now, msg=None):
        w.before(now)
        out = s.handle(msg, now) if msg else s.tick(now)
        w.after(now, msg)
        for m in out:
            for k in ("_fill", "_own_wait", "_voice"):
                m.pop(k, None)
            w.sent(m, now)

    step(0.0, {"type": "setup", "callSid": "CAheld", "from": "+15125550147"})
    for i, d in enumerate("114"):                  # the pharmacy, the worry, how sure
        step(1.0 + i, {"type": "dtmf", "digit": d})
    todo, now = list(CALL), 4.0
    while now <= 124.0 + LATER:
        while todo and todo[0][0] <= now + 1e-9:
            t, text, last = todo.pop(0)
            step(t, {"type": "prompt", "voicePrompt": text, "last": last})
        step(now)
        now = round(now + STEP, 2)
    assert not w.failed
    assert "1985" in s.transcript[-1].get("agent", ""), s.transcript[-1]      # the line read the whole date back
    yield list(trace.CALLS["CAheld"].events), s
    trace.CALLS.clear()


def _between(evs, a, b, kind=None):
    return [e for e in evs if a <= e["t"] <= b and (kind is None or e["k"] == kind)]


def test_still_here_inside_a_held_turn_is_part_of_the_callers_row(call):
    evs, _ = call
    said = [e for e in _between(evs, T_CLOSE, T_85, "said")]
    assert [e["text"] for e in said] == [NUDGE_1]
    nudge = said[0]
    assert nudge["held"] is True and nudge["who"] == "line"
    # nothing between Relay's close and the words that follow ends the caller's turn
    assert [e["verdict"] for e in _between(evs, T_CLOSE, T_85, "decide")] == ["held"]
    assert _between(evs, T_CLOSE, T_85, "stage") == []
    answered = [e for e in _between(evs, T_85, 121 + LATER, "decide") if e["verdict"] == "answered"]
    assert answered and answered[0]["text"] == "The March 3. 19. '85."


def test_the_nudge_says_how_long_since_the_callers_last_word(call):
    evs, _ = call
    nudge = _between(evs, T_CLOSE, T_85, "said")[0]
    assert nudge["t"] == pytest.approx(T_19 + DATE_HOLD_NUDGE_S, abs=STEP)   # a date held mid-year, from the last word
    assert nudge["quiet"] == pytest.approx(nudge["t"] - T_19, abs=0.01)
    assert nudge["why"] == "6 s of quiet"


def test_a_line_message_outside_a_held_turn_is_its_own_row(call):
    evs, _ = call
    others = [e for e in evs if e["k"] == "said" and e["text"] != NUDGE_1]
    assert len(others) >= 4 and not any(e.get("held") for e in others)


def test_a_nudge_into_plain_silence_is_not_inline(monkeypatch):
    """Nothing held: the caller has not started. The nudge is a row of the line's own, as before."""
    monkeypatch.setenv("TYT_TRACE_KEY", "k")
    trace.CALLS.clear()
    s = Session(today=date(2026, 12, 21))
    w = trace.watch(s)
    now = 0.0
    w.before(now); s.handle({"type": "setup", "callSid": "CAquiet", "from": "+15125550147"}, now); w.after(now, {"type": "setup"})
    while now < 60 and NUDGE_1 not in [e.get("text") for e in trace.CALLS["CAquiet"].events]:
        now = round(now + STEP, 2)
        w.before(now); out = s.tick(now); w.after(now)
        for m in out:
            w.sent(m, now)
    nudge = [e for e in trace.CALLS["CAquiet"].events if e.get("text") == NUDGE_1]
    assert nudge and "held" not in nudge[0] and "quiet" not in nudge[0]
    assert nudge[0]["why"] == "15 s of quiet"
    trace.CALLS.clear()


def test_the_pause_before_words_that_continue_a_held_turn_is_from_the_last_word(call):
    evs, _ = call
    w85 = [e for e in evs if e["k"] == "words" and e["text"] == "'85." and not e.get("final")][0]
    assert w85["gap"] == pytest.approx(T_85 - T_19, abs=0.01) and w85["gap"] > 20      # 20.87 s, not 0 from the line's voice
    assert w85["est"] is False
    harper = [e for e in evs if e["k"] == "words" and e["text"] == "Daniel Harper." and not e.get("final")][0]
    assert harper["gap"] == pytest.approx(87.64 - T_NAME, abs=0.01) and harper["est"] is False


def test_the_pause_before_the_first_words_of_a_turn_is_still_an_estimate(call):
    evs, _ = call
    first = [e for e in evs if e["k"] == "words" and e["text"] == "The 3rd"][0]
    assert first["est"] is True


def test_the_counter_runs_from_the_last_word_through_relays_close_and_the_nudge(call):
    evs, _ = call
    nows = _between(evs, T_19, T_85 - 0.01, "now")
    assert len(nows) >= 3                                     # the last partial, Relay's close, the nudge
    assert {e["mode"] for e in nows} == {"words"}             # never "the line is talking", never a fresh quiet
    assert {e["since"] for e in nows} == {T_19}
    held = [e for e in nows if e.get("held")]
    assert held[0]["t"] == T_CLOSE and "Holding" in held[0]["rule"]


def test_the_still_here_mark_is_where_the_floor_really_fires_it(call):
    evs, _ = call
    nows = _between(evs, T_CLOSE, T_85 - 0.01, "now")
    nudge = _between(evs, T_CLOSE, T_85, "said")[0]
    before = [e for e in nows if e["t"] < nudge["t"]]
    assert {e["nudge"] for e in before} == {T_19 + DATE_HOLD_NUDGE_S}
    assert before[-1]["nudge"] - before[-1]["since"] == pytest.approx(DATE_HOLD_NUDGE_S)
    assert abs(nudge["t"] - before[-1]["nudge"]) <= STEP
    after = [e for e in nows if e["t"] >= nudge["t"]]
    assert after and all(e["nudged"] == nudge["t"] and e["since"] == T_19 for e in after)   # the mark stays where it was said
    assert all(e["nudge"] > nudge["t"] + 20 for e in after)                # the next one is far off


def test_the_name_held_for_five_seconds_counts_once_too(call):
    evs, _ = call
    nows = _between(evs, T_NAME, 87.63, "now")
    assert {e["since"] for e in nows} == {T_NAME} and {e["mode"] for e in nows} == {"words"}
    assert _between(evs, T_NAME, 87.63, "said") == []


def test_the_page_draws_a_held_nudge_inside_the_row_and_lets_long_pauses_grow():
    from pathlib import Path
    html = (Path(trace.__file__).parent / "trace.html").read_text()
    assert 'ev.k === "said" && ev.held && turn' in html       # the row stays open
    assert "Math.min(260" not in html                         # the 260 px cap on a pause is gone
    assert "s.nudged" in html


def test_no_still_here_mark_before_relay_closes_the_turn(call):
    evs, _ = call
    early = [e for e in _between(evs, T_19, T_CLOSE - 0.01, "now") if e["mode"] == "words"]
    assert early and all("nudge" not in e for e in early)   # the 15 s count has not started: no mark to jump later
