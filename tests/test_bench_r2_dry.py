"""The dry run: the whole bench against a fake Relay, and each way it must refuse to
give a verdict."""
import copy

import pytest

from bench.r2 import dry, fake
from bench.r2.analyse import analyse_row, lost_words, mcnemar, report, summarise
from bench.r2.stimuli import F_TEXTS, TAIL_S, build_plan, cost


@pytest.fixture(scope="module")
def full():
    return dry.run()


@pytest.fixture(scope="module")
def scripts():
    return fake.dry_scripts(12, 4)


def one(arm, script, **kw):
    kw.setdefault("tail_s", TAIL_S[script.set])
    sim = fake.simulate(arm, script, "r1", **kw)
    row = analyse_row(sim.row, sim.events, (fake.RATE, sim.channels), (fake.RATE, fake.clip_audio(script)), script.stimulus())
    return sim, row


def gates(row):
    return sorted({d.split(" ")[0] for d in row["drop"]})


# ------------------------------------------------------------- the run as planned
def test_every_row_of_the_plan_is_analysed_and_counts(full):
    rows, s = full
    assert len(rows) == 450
    assert all(r["valid"] for r in rows), [(r["clip"], r["arm"], r["drop"]) for r in rows if not r["valid"]][:3]
    assert s["caller_channel"] == 0


def test_the_layer_is_exercised_where_the_plan_says_it_must_be(full):
    rows, s = full
    assert s["layer"]["d_long_rows"] == 60
    assert s["layer"]["held_a_turn"] >= 30
    # only arm D ever holds a turn, and every prompt of every call arrived in the practice call
    assert all(r["held"] == 0 for r in rows if r["arm"] != "D")
    assert all(not any(d.startswith("4") for d in r["drop"]) for r in rows)


def test_on_long_blocks_d_is_cut_into_less_often_than_c(full):
    _, s = full
    m = s["main"]
    assert m["pairs"] == 60 and m["only_b"] == 0
    assert m["a_rate"] > m["b_rate"] + 50 and m["p"] < 0.001
    assert s["verdict"] == "better"


def test_the_bench_can_show_where_the_layer_does_nothing(full):
    rows, s = full
    # natural 3-s blocks: Twilio's own 5-s limit covers nearly all of them. D is never cut into where C
    # is not; twice it holds a sentence C answered into
    assert s["S_C_vs_D"]["only_b"] == 0 and s["S_C_vs_D"]["only_a"] == 2
    # a block after words that look finished: D replies into it exactly as C does
    cut_d = [r for r in rows if r["arm"] == "D" and r["set"] in ("L6", "L10") and r["cut_reply"]]
    assert cut_d and all(r["held"] == 0 for r in cut_d)


def test_the_cost_on_fluent_speech_is_measured(full):
    rows, s = full
    c = s["cells"]
    assert c["F/B"]["gap_median_s"] < c["F/C"]["gap_median_s"]          # patience costs seconds
    assert abs(c["F/C"]["gap_median_s"] - c["F/D"]["gap_median_s"]) < 0.2
    # "... I'm not sure who it's for" ends on a function word: D holds a finished answer
    held = [r for r in rows if r["set"] == "F" and r["false_hold"]]
    assert {r["arm"] for r in held} == {"D"} and {r["clip"][:4] for r in held} == {"F-07"}
    assert s["cost"]["d_holds_where_c_replied"] == 2
    assert {w["why"] for r in held for w in r["lost"]} == {"transcribed, not answered by us"}


def test_report_reads_as_a_table(full):
    text = report(full[1], "Bench R v2, dry run")
    assert "Verdict: better" in text and "| L10 | D ours | 30 | 30 |" in text


# ------------------------------------------------------------ v1's mistake, on purpose
def test_clip_in_the_menu_gives_no_verdict():
    rows, s = dry.run(12, 4, mutate="clip-in-menu")
    assert all(not r["valid"] and "4" in gates(r) for r in rows)
    assert s["verdict"] == "no verdict"
    assert all(c["valid"] == 0 and c["dropped_by_gate"]["4"] == c["rows"] for c in s["cells"].values())
    # second lock: even with every gate ignored, a run where the layer never held a turn gets no claim
    # (since 26.12 the menu holds an unfinished sentence, so "never held" is set here by hand)
    forced = copy.deepcopy(rows)
    for r in forced:
        r["valid"], r["drop"], r["held"], r["exercised"] = True, [], 0, False
    assert summarise(forced)["verdict"] == "not tested"


def test_layer_switched_off_is_reported_as_not_tested():
    rows, s = dry.run(12, 4, mutate="layer-off")
    assert all(r["valid"] for r in rows)
    assert s["layer"]["held_a_turn"] == 0 and s["verdict"] == "not tested"


def test_lost_audio_and_a_busy_machine_give_no_verdict():
    for m, gate in (("half-clip", "2"), ("busy-machine", "6")):
        rows, s = dry.run(6, 2, mutate=m)
        assert all(gate in gates(r) for r in rows), m
        assert s["verdict"] == "no verdict", m


# --------------------------------------------------------------- one gate at a time
def test_each_gate_drops_its_own_fault(scripts):
    sc = scripts["L6-01"]
    _, good = one("D", sc)
    assert good["valid"] and good["exercised"] and not good["cut_reply"]

    _, r = one("D", sc, faults=fake.Faults(drop_audio=(1.0, 2.0)))
    assert gates(r) == ["2"] and "second 1s" in r["drop"][0]
    _, r = one("D", sc, faults=fake.Faults(wrong_echo=True))
    assert gates(r) == ["5"]
    _, r = one("D", sc, faults=fake.Faults(load_per_core=1.4))
    assert gates(r) == ["6"]
    _, r = one("D", sc, faults=fake.Faults(relay_error=True))
    assert "8" in gates(r)
    _, r = one("D", sc, faults=fake.Faults(cut_recording_s=12.0))
    assert "2" in gates(r)
    _, r = one("D", sc, lead_s=1.0)                              # the clip starts over the greeting
    assert "3" in gates(r)
    _, r = one("D", scripts["F-01a"], faults=fake.Faults(cut_recording_s=14.0))
    assert "1" in gates(r)                                       # no room to see whether a reply came


def test_a_slow_server_and_a_failed_call_do_not_count(scripts):
    sc = scripts["S-02"]
    sim = fake.simulate("C", sc, "r1")
    clip = (fake.RATE, fake.clip_audio(sc))
    ev = copy.deepcopy(sim.events)
    next(e for e in ev if e.get("in") == "prompt" and e.get("last"))["ms"] = 900.0
    assert gates(analyse_row(sim.row, ev, (fake.RATE, sim.channels), clip, sc.stimulus())) == ["7"]
    assert gates(analyse_row(dict(sim.row, status="busy"), sim.events, (fake.RATE, sim.channels), clip, sc.stimulus())) == ["8"]
    assert gates(analyse_row(dict(sim.row, load_end=None), sim.events, (fake.RATE, sim.channels), clip, sc.stimulus())) == ["6"]
    assert gates(analyse_row(sim.row, sim.events, None, clip, sc.stimulus())) == ["1"]
    assert gates(analyse_row(sim.row, sim.events, (fake.RATE, sim.channels[:1]), clip, sc.stimulus())) == ["1"]


def test_caller_channel_is_found_not_assumed(scripts):
    rows = []
    for i, key in enumerate(["S-01", "S-02", "L6-01", "L10-01", "F-01a"]):
        sim, r = one("C", scripts[key], faults=fake.Faults(swap_channels=True))
        rows.append(r)
    assert all(r["caller_channel"] == 1 and r["valid"] for r in rows)
    # one call whose clip turns up in the other channel is not the caller speaking
    _, odd = one("C", scripts["S-03"])
    rows.append(odd)
    s = summarise(rows)
    assert s["caller_channel"] == 1 and not odd["valid"] and gates(odd) == ["2"]


# ---------------------------------------------- lost words: where they went missing
def test_lost_words_say_where_they_were_lost(scripts):
    sc = scripts["F-01a"]
    n = len(sc.words)
    # 1. the audio of the opening second never reached Twilio
    _, r = one("C", sc, faults=fake.Faults(drop_audio=(0.0, 1.0)))
    assert r["lost"] and {w["why"] for w in r["lost"]} == {"did not reach Twilio"}
    assert not r["valid"]                                         # and the row does not count
    # 2. the audio is whole in the recording, Twilio's transcript skips two words
    _, r = one("C", sc, faults=fake.Faults(stt_drop=frozenset({0, 1})))
    assert r["valid"] and [w["why"] for w in r["lost"]] == ["reached Twilio, not transcribed"] * 2
    # 3. nothing lost
    _, r = one("C", sc)
    assert r["valid"] and r["lost"] == [] and r["words"] == n


def test_the_four_places_a_word_can_go_missing():
    text = "hello I need my tablets today please"
    spans = [(0.0, 7.0)]                                   # one word a second
    slices = [(float(i), 0.9) for i in range(7)]
    slices[0] = (0.0, 0.1)                                 # second 0 is not in the recording
    lost = lost_words(text, answered="I need", finals="I need my", partials="I need my tablets today",
                      slices=slices, clip_spans=spans, min_slice=0.6)
    assert {w["word"]: w["why"] for w in lost} == {
        "hello": "did not reach Twilio",
        "my": "transcribed, not answered by us",
        "tablets": "in a partial prompt only",
        "today": "in a partial prompt only",
        "please": "reached Twilio, not transcribed"}


def test_a_reply_into_the_block_is_timed_from_the_recording(scripts):
    sc = scripts["S-01"]
    _, r = one("A", sc)                                    # arm A answers after a second of silence
    pause_at = max(b.t0 - a.t1 for a, b in zip(sc.words, sc.words[1:]))
    start = next(a.t1 for a, b in zip(sc.words, sc.words[1:]) if b.t0 - a.t1 == pause_at)
    assert r["valid"] and r["cut_reply"] and start < r["cut_at_s"] < start + pause_at


# --------------------------------------------------------------------- arithmetic
def test_mcnemar_exact():
    assert mcnemar(0, 0) == 1.0
    assert mcnemar(5, 0) == pytest.approx(1 / 32)
    assert mcnemar(3, 3) == pytest.approx(42 / 64)
    assert mcnemar(12, 2) < 0.01


def test_verdict_rules_follow_the_plan(full):
    rows, _ = full
    # no benefit: make D as bad as C on the long blocks
    worse = copy.deepcopy(rows)
    for r in worse:
        if r["arm"] == "D" and r["set"] in ("L6", "L10"):
            r["cut_reply"] = r["cut_any"] = True
    s = summarise(worse)
    assert s["verdict"] == "not better" and s["why"][0].startswith("no benefit")
    # too costly: D answers fluent callers a second later than C
    slow = copy.deepcopy(rows)
    for r in slow:
        if r["arm"] == "D" and r["set"] == "F" and r["gap_s"] is not None:
            r["gap_s"] += 1.0
    s = summarise(slow)
    assert s["verdict"] == "not better" and "too costly" in s["why"][0]
    # too many rows dropped in one cell: no verdict at all
    thin = copy.deepcopy(rows)
    for r in [r for r in thin if r["arm"] == "C" and r["set"] == "L10"][:8]:
        r["valid"] = False
        r["drop"] = ["6 load_start 1.50 per core"]
    assert summarise(thin)["verdict"] == "no verdict"


# --------------------------------------------------------------- plan and its price
def test_plan_is_the_matrix_from_the_plan_file():
    st = [s.stimulus() for s in fake.dry_scripts().values()]
    plan = build_plan(st)
    assert len(plan) == 450 and plan == build_plan(st)
    assert plan != build_plan(st, seed=29)
    count = lambda s, a, rep=0: sum(1 for p in plan if p["set"] == s and p["arm"] == a and p["rep"] == rep)
    assert [count("S", a) for a in "ABCD"] == [30] * 4
    assert [count("L2", a) for a in "ABCD"] == [0, 0, 30, 30]
    assert [count("L6", a) for a in "ABCD"] == [0, 30, 30, 30]
    assert [count("L10", a) for a in "ABCD"] == [0, 0, 30, 30]
    assert [count("F", a) for a in "ABCD"] == [20] * 4
    assert count("L6", "C", 1) == count("L6", "D", 2) == 10
    assert len({p["run"] for p in plan}) == 450
    # the arms of one clip run back to back
    first = [p for p in plan if p["rep"] == 0]
    seen = []
    for p in first:
        if not seen or seen[-1] != p["clip"]:
            seen.append(p["clip"])
    assert len(seen) == len(set(seen))


def test_pilot_plan_and_cost():
    st = [s.stimulus() for s in fake.dry_scripts().values()]
    full, pilot = build_plan(st), build_plan(st, pilot=True)
    assert len(pilot) == 45
    assert {p["clip"].split("-")[1] for p in pilot if p["set"] != "F"} == {"01", "02", "03"}
    c = cost(full, st)
    assert c["calls"] == 450
    assert c["usd_per_started_minute"] == pytest.approx(450 * 0.095, abs=0.01)     # every call is under a minute
    assert 10 < c["usd_per_second"] < c["usd_per_started_minute"]
    assert 2 < c["hours"] < 6


def test_fluent_texts_are_complete_sentences():
    assert len(F_TEXTS) == 10 and all(t[-1] in ".?" for t in F_TEXTS)
