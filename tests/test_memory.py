"""Remembering the caller, only if they ask (tyt/memory.py, the end and the start of Session)."""
import json
from datetime import date, timedelta

import pytest

from tyt import memory as mem
from tyt.memory import DictStore, FileStore, Memory, welcome_back
from tyt.other_end import OtherEnd
from tyt.receptionist import check_wording
from tyt.session import INTRO, MENU_PROMPT, REMEMBER_WAIT_S, Session

TODAY = date(2026, 12, 11)
NUM = "+447700900123"
OTHER = "+447700900456"
SECRET = "test-secret"


def p(text, last=True):
    return {"type": "prompt", "voicePrompt": text, "last": last, "lang": "en-US"}


def said(out):
    return [m["token"] for m in out if m["type"] == "text"]


def key(d):
    return {"type": "dtmf", "digit": d}


def practice(s, number=NUM, guess="seven", after="three"):
    """One pharmacy call to the end of the debrief; returns what the caller hears after "no thanks"."""
    s.handle({"type": "setup", "callSid": "CA1", "from": number}, 0)
    s.handle(key("1"), 20)
    s.handle(p(guess), 40)
    s.handle(p("repeat prescription please"), 50)
    s.handle(p("Ja Ja James Okafor"), 60)
    s.handle(p("the third of March nineteen eighty five"), 70)
    s.handle(p("yes"), 75)
    s.handle(p("no that's all thanks"), 80)
    s.handle(p(after), 90)
    return s.handle(p("no thanks"), 100)


@pytest.fixture
def memory():
    return Memory(DictStore(), SECRET)


def test_no_key_no_offer(monkeypatch):
    monkeypatch.delenv("TYT_MEMORY_KEY", raising=False)
    s = Session(today=TODAY)
    assert s.memory is None
    out = practice(s)
    assert out[-1]["type"] == "end"
    assert not any("remember" in t for t in said(out))
    assert s.intro() == INTRO


def test_key_from_env_turns_it_on(monkeypatch):
    monkeypatch.setenv("TYT_MEMORY_KEY", SECRET)
    monkeypatch.delenv("TYT_MEMORY_DIR", raising=False)
    monkeypatch.setattr(mem, "_STORE", None)
    s = Session(today=TODAY)
    assert isinstance(s.memory, Memory) and isinstance(s.memory.store, DictStore)
    assert mem.OFFER in said(practice(s))[-1]


def test_offer_once_after_the_rating_then_press_1_keeps_only_the_fields(memory):
    s = Session(today=TODAY, memory=memory)
    out = practice(s)
    line = said(out)[-1]
    assert line.endswith(mem.OFFER) and "Bye for now" not in line     # the goodbye waits for the answer
    assert "make the real call" in line                                 # the pointer to the real call stays
    assert not any(m["type"] == "end" for m in out) and s.stage == "remember"
    assert len(mem.OFFER.split()) <= 20
    out = s.handle(key("1"), 110)
    assert said(out) == [mem.KEPT] and out[-1]["type"] == "end"
    (k, rec), = memory.store.data.items()
    assert rec == {"scenario": "pharmacy", "before": 7, "after": 3, "felt": "better",
                   "day": "2026-12-11", "practices": 1}
    blob = k + json.dumps(rec)
    for word in ("James", "Okafor", "prescription", "March", "1985", "three", "seven"):
        assert word.lower() not in blob.lower()
    assert NUM not in blob and NUM[1:] not in blob and "900123" not in blob


def test_spoken_yes_also_keeps_and_no_keeps_nothing(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s)
    assert said(s.handle(p("Yes please."), 130)) == [mem.KEPT]
    other = Memory(DictStore(), SECRET)
    s = Session(today=TODAY, memory=other)
    practice(s)
    out = s.handle(p("No, it's fine."), 130)
    assert said(out) == [mem.NOT_KEPT] and out[-1]["type"] == "end"
    assert other.store.data == {}


def test_silence_or_star_at_the_offer_keeps_nothing(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s)
    assert s.tick(105) == []                       # no "I'm still here" over a goodbye
    out = s.tick(100 + 60)
    assert said(out) == [mem.NOT_KEPT] and out[-1]["type"] == "end"
    s = Session(today=TODAY, memory=memory)
    practice(s)
    out = s.handle(key("*"), 105)
    assert said(out) == [mem.NOT_KEPT] and out[-1]["type"] == "end"
    assert memory.store.data == {}


def test_star_after_the_call_still_gets_the_offer(memory):
    """"Press one to try it, or star to stop." Star stops the practising; hanging up stays the way out."""
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "from": NUM}, 0)
    for t, step in [(20, key("1")), (40, p("seven")), (50, p("repeat prescription please")), (60, p("Sam Lee")),
                    (70, p("the third of March nineteen eighty five")), (75, p("yes")),
                    (80, p("no that's all thanks")), (90, p("three"))]:
        s.handle(step, t)
    out = s.handle(key("*"), 100)
    assert said(out)[-1].endswith(mem.OFFER) and s.stage == "remember"


def test_no_offer_before_anything_was_rated(memory):
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "from": NUM}, 0)
    s.handle(key("1"), 20)
    s.handle(p("seven"), 40)
    out = s.handle(key("*"), 50)                   # stopped in the middle of the first call
    assert out[-1]["type"] == "end" and not any(mem.OFFER in t for t in said(out))


@pytest.mark.parametrize("number", ["", "anonymous", "+266696687", "client:tester", "12345"])
def test_no_offer_without_a_real_number(memory, number):
    s = Session(today=TODAY, memory=memory)
    out = practice(s, number=number)
    assert out[-1]["type"] == "end" and not any(mem.OFFER in t for t in said(out))
    assert memory.store.data == {}


def test_welcome_back_on_the_next_call_from_the_same_number_only(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s)
    s.handle(key("1"), 110)
    again = Session(today=TODAY + timedelta(days=3), memory=memory)
    again.handle({"type": "setup", "from": NUM}, 0)
    intro = again.intro()
    assert intro.startswith("An AI practice line for people who stammer. Welcome back.")
    assert "Last time, on the pharmacy call, you said 7 before and 3 after." in intro
    assert "Press 9 and I'll forget it." in intro
    assert intro.endswith("One: pharmacy. Two: doctor. Three: bank. Four: your own call.")
    assert check_wording(intro) == []
    stranger = Session(today=TODAY, memory=memory)
    stranger.handle({"type": "setup", "from": OTHER}, 0)
    assert stranger.intro() == INTRO and stranger.recalled is None
    # the menu goes on as before after the welcome-back
    assert "how badly might it go" in said(again.handle(key("2"), 30))[0]


def test_press_9_forgets_and_the_next_call_is_a_first_call(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s)
    s.handle(key("1"), 110)
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "from": NUM}, 0)
    out = s.handle(key("9"), 5)                    # pressed over the welcome
    assert said(out) == [f"{mem.FORGOTTEN} {MENU_PROMPT}"]
    assert memory.store.data == {} and s.stage == "menu"
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "from": NUM}, 0)
    assert s.intro() == INTRO


def test_saying_forget_works_too_and_9_without_a_memory_is_just_the_menu(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s)
    s.handle(key("1"), 110)
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "from": NUM}, 0)
    assert said(s.handle(p("Forget me, please."), 30)) == [f"{mem.FORGOTTEN} {MENU_PROMPT}"]
    s = Session(today=TODAY, memory=memory)
    s.handle({"type": "setup", "from": NUM}, 0)
    assert said(s.handle(key("9"), 30)) == [MENU_PROMPT]


def test_practices_count_up_and_the_latest_call_wins(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s)
    s.handle(key("1"), 110)
    s = Session(today=TODAY + timedelta(days=7), memory=memory)
    practice(s, guess="six", after="two")
    s.handle(key("1"), 110)
    (rec,) = memory.store.data.values()
    assert rec == {"scenario": "pharmacy", "before": 6, "after": 2, "felt": "better",
                   "day": "2026-12-18", "practices": 2}


def test_records_expire(memory):
    memory.keep(NUM, TODAY, "bank", 8, 4, "better", 1)
    assert memory.recall(NUM, TODAY + timedelta(days=90)) is not None
    assert memory.recall(NUM, TODAY + timedelta(days=91)) is None
    assert memory.store.data == {}                 # dropped, not just hidden
    memory.keep(OTHER, TODAY, "bank", 8, 4, "better", 1)
    memory.keep(NUM, TODAY + timedelta(days=200), "doctor", 5, 5, "same", 1)   # anyone saving sweeps
    assert len(memory.store.data) == 1


def test_a_hard_or_worse_last_time_is_not_told_as_a_failure(memory):
    s = Session(today=TODAY, memory=memory)
    practice(s, guess="three", after="nine")      # went worse than the guess
    s.handle(key("1"), 110)
    (rec,) = memory.store.data.values()
    assert rec["felt"] == "worse"
    line = welcome_back(rec)
    assert line == ("Welcome back. Last time you practised the pharmacy call. "
                    "One hard practice is not a forecast. Press 9 and I'll forget it.")
    hard = welcome_back({**rec, "before": None, "after": None, "felt": "hard"})
    for l in (line, hard):
        assert not any(w in l.lower() for w in ("worse", "harder", "than you", "9 after", "failed", "badly"))


@pytest.mark.parametrize("before,after,felt", [
    (7, 3, "better"), (5, 5, "same"), (3, 8, "worse"), (None, 4, None), (None, None, "better"),
    (None, None, "same"), (None, None, "okay"), (None, None, "hard"), (6, None, None)])
def test_every_welcome_back_passes_the_wording_check(before, after, felt):
    for scenario in ("pharmacy", "doctor", "bank"):
        line = welcome_back({"scenario": scenario, "before": before, "after": after, "felt": felt,
                             "day": "2026-12-11", "practices": 1})
        assert check_wording(line) == [] and line.startswith("Welcome back.") and line.endswith(mem.FORGET_HINT)
        assert len(line.split()) <= 25
    for line in (mem.OFFER, mem.OFFER_KEYS, mem.KEPT, mem.NOT_KEPT, mem.FORGOTTEN):
        assert check_wording(line) == []


def test_the_number_is_never_stored_on_disk(tmp_path):
    commits = []
    m = Memory(FileStore(str(tmp_path / "mem"), after_write=lambda: commits.append(1)), SECRET)
    s = Session(today=TODAY, memory=m)
    practice(s)
    s.handle(key("1"), 110)
    files = list((tmp_path / "mem").iterdir())
    assert len(files) == 1 and commits == [1]
    raw = files[0].name + files[0].read_text()
    assert "900123" not in raw and "447700" not in raw and "Okafor" not in raw
    assert json.loads(files[0].read_text())["before"] == 7
    assert m.recall(NUM, TODAY)["after"] == 3
    assert Memory(m.store, "another-secret").recall(NUM, TODAY) is None     # the key needs the secret
    m.forget(NUM)
    assert list((tmp_path / "mem").iterdir()) == [] and commits == [1, 1]


def test_a_record_with_anything_extra_is_not_trusted(memory):
    k = memory.key(NUM)
    memory.store.put(k, {"scenario": "pharmacy", "before": 7, "after": 3, "felt": "better",
                         "day": "2026-12-11", "practices": 1, "said": "my name is"})
    assert memory.recall(NUM, TODAY) is None and memory.store.data == {}


def test_the_twiml_welcome_carries_the_welcome_back(monkeypatch):
    from tyt import server
    monkeypatch.setenv("TYT_MEMORY_KEY", SECRET)
    monkeypatch.delenv("TYT_MEMORY_DIR", raising=False)
    monkeypatch.setattr(mem, "_STORE", None)
    mem.line_memory().keep(NUM, date.today(), "doctor", 8, 4, "better", 1)
    assert "Welcome back. Last time, on the doctor's call, you said 8 before and 4 after." in server.twiml("h.example", NUM)
    assert "Welcome back" not in server.twiml("h.example", OTHER)
    assert "Welcome back" not in server.twiml("h.example")


def test_the_other_end_hands_over_with_the_welcome_back(memory):
    memory.keep(NUM, TODAY, "bank", 6, 2, "better", 1)
    inner = Session(today=TODAY, memory=memory)
    o = OtherEnd([], "https://h.example", inner, today=TODAY)
    o.handle({"type": "setup", "callSid": "CA1", "from": NUM}, 0)
    out = said(o.handle(key("1"), 3))
    assert out and "Welcome back. Last time, on the bank call, you said 6 before and 2 after." in out[0]
    assert said(o.handle(key("9"), 8)) == [f"{mem.FORGOTTEN} {MENU_PROMPT}"]


def test_a_guess_ahead_never_saves_or_forgets(tmp_path):
    """foresee() works on a copy of the session while the caller's words settle. With records on
    disk a copy shares them, so a half-said "yes" must not save and a half-said "forget" not delete."""
    m = Memory(FileStore(str(tmp_path / "mem")), SECRET)
    s = Session(today=TODAY, memory=m)
    practice(s)
    s.handle(p("Yes", last=False), 120)
    assert s.foresee(121) is None and list((tmp_path / "mem").glob("*.json")) == []
    s.handle(p("No, it's fine."), 125)
    assert list((tmp_path / "mem").glob("*.json")) == []
    m.keep(NUM, TODAY, "bank", 6, 2, "better", 1)
    s = Session(today=TODAY, memory=m)
    s.handle({"type": "setup", "from": NUM}, 0)
    s.handle(p("forget", last=False), 30)
    s.foresee(31)
    assert m.recall(NUM, TODAY) is not None and s.recalled is not None


def test_your_own_call_is_remembered_as_that_and_nothing_more():
    from tyt import memory as mem
    m = mem.Memory(mem.DictStore(), "k")
    rec = m.keep("+447700900001", date(2026, 12, 21), "own", 6, 3, "better", 1)
    assert rec is not None and rec["scenario"] == "own"
    assert mem.welcome_back(rec) == ("Welcome back. Last time, on your own call, you said 6 before and 3 after. "
                                     "Press 9 and I'll forget it.")


def test_a_real_name_said_on_the_call_is_in_nothing_the_line_keeps_or_logs(memory):
    """README: "Use your real name if you'd like to practise it; the line never saves it"."""
    s = Session(today=TODAY, memory=memory)
    practice(s)                                                    # the caller says "Ja Ja James Okafor"
    out = s.handle(key("1"), 105)
    assert said(out) == [mem.KEPT] and memory.store.data           # a record was kept
    kept = json.dumps(memory.store.data) + json.dumps(s.summary())  # what is saved, and the call's log line
    assert "James" not in kept and "Okafor" not in kept
