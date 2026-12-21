"""How long a caller waits for the line after a sentence that is finished.

Relay's end-of-turn model was unsure after one finished sentence in four on the calls of
20.12 and ran into its 5 s speechTimeout; with the reply on top the caller heard 5-7 s of
nothing. The line now answers a finished-looking, still partial transcript itself. These
tests fix what "finished" means and what a block inside a sentence still gets.
"""
import pytest

from tyt.floor import NUDGE_1, PARTIAL_FINAL_S
from tyt.session import FINISHED_S, UNMARKED_S, Session

from replay import STEP, inbound, run, spoken
from test_loop import TODAY, key, p, said


def waits(evs, out):
    """[(caller's words, seconds from the last partial to the line's next words, Relay's own wait)]"""
    rows, turn = [], []
    for e in evs:
        if e["in"] != "prompt":
            continue
        if not e["last"]:
            turn.append(e)
            continue
        if turn:
            heard = turn[-1]["t"]
            first = min(t for t, m in out if m.get("type") == "text" and t >= heard)
            rows.append((e["text"], round(first - heard, 2), round(e["t"] - heard, 2)))
        turn = []
    return rows


def test_recorded_call_no_finished_sentence_waits_five_seconds_any_more():
    evs = inbound("selfcall5_ecaf12.jsonl")
    s, out = run(evs)
    rows = waits(evs, out)
    assert max(relay for _, _, relay in rows) > 5.0           # what the caller sat through on the day
    assert sum(relay > 4.5 for _, _, relay in rows) == 4
    assert max(ours for _, ours, _ in rows) <= FINISHED_S + STEP
    assert all(ours <= relay for _, ours, relay in rows)      # never later than Relay
    # the call itself is the same call: every step taken once, in order
    assert s.stage == "over" and s.afters == [3] and s.call.requests == ["can it be delivered to your house"]
    lines = [x for _, x in spoken(out)]
    assert len(lines) == len(set(lines))


def test_with_early_close_off_relay_alone_decides():
    evs = inbound("selfcall5_ecaf12.jsonl")
    s, out = run(evs, session=Session(today=TODAY, early_close=False))
    assert [ours for _, ours, relay in waits(evs, out) if ours != relay] == []
    assert s.stage == "over" and s.afters == [3]


def in_call(stage_lines=()):
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    s.handle(key("1"), 1)
    s.handle(key("1"), 1.5)                    # the worry
    s.handle(key("7"), 2)
    for i, line in enumerate(stage_lines):
        s.handle(p(line), 10 + 10 * i)
    return s, 10.0 + 10 * len(stage_lines)


def partials(t, *texts, gap=0.3):
    return [{"t": round(t + gap * i, 2), "in": "prompt", "text": x, "last": False} for i, x in enumerate(texts)]


def test_a_sentence_closed_with_a_full_stop_is_answered_after_finished_s():
    s, t = in_call()
    evs = partials(t, "I'd like", "I'd like to order my repeat", "I'd like to order my repeat prescription.")
    s, out = run(evs, until=t + 9, session=s)
    (at, line), = spoken(out, since=t)
    assert line == "Sure. Can I take your name, please?"
    assert t + 0.6 + FINISHED_S <= at <= t + 0.6 + FINISHED_S + STEP
    # Relay's own final for the same words, seconds later, is not a new turn
    assert s.handle(p("I'd like to order my repeat prescription."), t + 5.7) == []
    assert s.call.stage == "name"


def test_a_block_after_an_unfinished_word_is_held_however_long_it_lasts():
    """The product: "I'd like to order my", a 25 s block, "repeat prescription"."""
    s, t = in_call()
    evs = partials(t, "I'd like", "I'd like to order my")
    evs.append({"t": t + 5.3, "in": "prompt", "text": "I'd like to order my", "last": True})   # Relay gives up
    s, out = run(evs, until=t + 24, session=s)
    assert [x for _, x in spoken(out, since=t)] == [NUDGE_1]           # 15 s in: still here, no answer
    assert s.call.stage == "reason"
    evs = partials(t + 25, "repeat", "repeat prescription.") + \
        [{"t": t + 27.5, "in": "prompt", "text": "repeat prescription.", "last": True}]
    s, out = run(evs, until=t + 29, session=s)
    assert [x for _, x in spoken(out, since=t + 25)] == ["Sure. Can I take your name, please?"]
    assert s.transcript[-2]["caller"] == "I'd like to order my repeat prescription."


def test_a_block_in_the_middle_of_a_sentence_that_reads_finished_keeps_its_time():
    """"Can it be delivered", 3.5 s block, "to my house?": no full stop yet, so the line waits
    UNMARKED_S, not FINISHED_S, and hears the sentence whole."""
    s, t = in_call(["repeat prescription", "Sam Lee", "the first of May 1990", "yes"])
    evs = partials(t, "Can it", "Can it be delivered")
    evs += partials(t + 0.3 + 3.5, "Can it be delivered to my", "Can it be delivered to my house?")
    evs.append({"t": t + 6.3, "in": "prompt", "text": "Can it be delivered to my house?", "last": True})
    s, out = run(evs, until=t + 8, session=s)
    assert [x for _, x in spoken(out, since=t)] == \
        ["You asked: can it be delivered to your house. I've noted that, and it'll be checked for you. Anything else?"]
    assert 3.5 < UNMARKED_S < PARTIAL_FINAL_S


def test_a_pause_after_a_full_stop_shorter_than_finished_s_does_not_split_the_turn():
    s, t = in_call()
    evs = partials(t, "I need my repeat prescription.")
    evs += partials(t + 2.0, "I need my repeat prescription. It's for", "I need my repeat prescription. It's for my mother.")
    s, out = run(evs, until=t + 2.3 + FINISHED_S - STEP, session=s)
    assert spoken(out, since=t) == []
    s, out = run([], until=t + 6, session=s)
    assert s.transcript[-2]["caller"] == "I need my repeat prescription. It's for my mother."


def test_the_cost_a_block_longer_than_finished_s_after_a_closed_sentence_is_answered():
    """Stated, not hidden: after a sentence the recogniser has closed, a block longer than
    FINISHED_S is answered, where Relay alone would have waited 5 s one time in four."""
    s, t = in_call()
    s, out = run(partials(t, "I need my repeat prescription."), until=t + 3, session=s)
    assert [x for _, x in spoken(out, since=t)] == ["Sure. Can I take your name, please?"]


@pytest.mark.parametrize("lines,partial", [
    ((), "I'd like to order my"),                                   # reason: cut on "my"
    (("repeat prescription",), "My name is"),                       # name: not said yet
    (("repeat prescription", "Sam Lee"), "The 3rd of"),             # date of birth: begun
    (("repeat prescription", "Sam Lee"), "The March 3."),           # a date with no year, full stop or not
    (("repeat prescription", "Sam Lee"), "nineteen"),
])
def test_nothing_unfinished_is_answered_early(lines, partial):
    s, t = in_call(lines)
    s, out = run(partials(t, partial), until=t + PARTIAL_FINAL_S + 3, session=s)
    # A date held mid-way hears "I'm still here" soon (Roma 20547); nothing is answered.
    assert [x for _, x in spoken(out, since=t) if x != NUDGE_1] == []
    assert len(spoken(out, since=t)) <= (1 if len(lines) == 2 else 0)


def test_yes_no_questions_are_left_to_relay_which_ends_them_in_about_a_second():
    s, t = in_call(["repeat prescription", "Sam Lee", "the first of May 1990"])
    assert s.patience == "quick" and s._settle("Yes. It is.") is None


def test_words_that_do_not_answer_the_question_are_not_answered_early():
    s = Session(today=TODAY)
    s.handle({"type": "setup", "callSid": "CA1"}, 0)
    assert s._settle("Hello?") is None and s._settle("I need the pharmacy.") == FINISHED_S
    s.handle(key("1"), 1)
    assert s.stage == "worry"                  # a bare number names none of the three worries
    assert s._settle("About a 7.") is None and s._settle("They'll hang up.") == FINISHED_S
    s.handle(key("1"), 2)
    assert s.stage == "predict"
    assert s._settle("Let me think.") is None and s._settle("About a 7.") == FINISHED_S
