"""The disk is full, or will not be written, in the middle of somebody's call. The call goes on, and the
line never says it kept or forgot something it did not. (On 25 December 2026 the Mac this line runs on had 0 bytes free.)"""
import errno
import json
import random
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from tyt import memory as mem
from tyt import server
from tyt.memory import FileStore, Memory
from tyt.receptionist import check_wording
from tyt.session import Session

from test_memory import NUM, SECRET, TODAY, key, p, practice, said

KEPT = {"scenario": "pharmacy", "before": None, "after": None, "felt": None, "day": TODAY.isoformat(), "practices": 1,
        "worry": "impatient", "sure": 7, "happened": "partly"}


def full(*a, **k):
    raise OSError(errno.ENOSPC, "No space left on device")


@pytest.fixture
def store(tmp_path):
    return FileStore(str(tmp_path))


def test_a_record_that_cannot_be_kept_is_not_said_to_be_kept(store, monkeypatch):
    s = Session(today=TODAY, memory=Memory(store, SECRET))
    practice(s)
    monkeypatch.setattr(mem.os, "replace", full)
    out = s.handle(key("1"), 130)
    assert said(out) == [mem.NOT_SAVED] and out[-1]["type"] == "end"
    assert list(store.root.iterdir()) == []            # nor is half of it left lying there


def test_an_old_record_survives_a_failed_write(store, monkeypatch):
    m = Memory(store, SECRET)
    store.put(m.key(NUM), KEPT)
    monkeypatch.setattr(mem.Path, "write_text", full)
    assert m.keep(NUM, TODAY, "bank", None, 3, "better", 2) is None and m.recall(NUM, TODAY) == KEPT


def test_a_yes_to_the_real_call_goes_on_without_the_count(store, monkeypatch):
    m = Memory(store, SECRET)
    store.put(m.key(NUM), KEPT)
    s = Session(today=TODAY, memory=m)
    s.handle({"type": "setup", "callSid": "CA1", "from": NUM}, 0)
    monkeypatch.setattr(mem.os, "replace", full)
    out = said(s.handle(key("1"), 20))
    assert out and out[0].startswith(mem.REAL_YES) and s.stage == "menu"


def test_forget_is_only_said_when_it_is_gone(store, monkeypatch):
    m = Memory(store, SECRET)
    store.put(m.key(NUM), KEPT)
    for stage in ("real_call", "menu"):
        s = Session(today=TODAY, memory=m)
        s.handle({"type": "setup", "callSid": "CA1", "from": NUM}, 0)
        if stage == "menu":
            s.handle(key("2"), 20)
        with monkeypatch.context() as c:
            c.setattr(mem.os, "remove", full)
            out = said(s.handle(key("9"), 30))
        assert mem.FORGOTTEN not in out[0] and out[0].startswith(mem.NOT_FORGOTTEN) and s.stage == "menu"
        assert m.recall(NUM, TODAY) == KEPT
    out = said(s.handle(key("9"), 60))         # the disk is back: the same key works in the same call
    assert out[0].startswith(mem.FORGOTTEN) and m.recall(NUM, TODAY) is None


def test_an_expired_record_that_cannot_be_removed_is_still_not_recalled(store, monkeypatch):
    m = Memory(store, SECRET)
    store.put(m.key(NUM), KEPT)
    monkeypatch.setattr(mem.os, "remove", full)
    assert m.recall(NUM, TODAY + timedelta(days=200)) is None and m.sweep(TODAY + timedelta(days=200)) == 0


def test_two_calls_at_once_count_one_real_call_once(store):
    m = Memory(store, SECRET)
    store.put(m.key(NUM), KEPT)
    calls = [Session(today=TODAY, memory=m) for _ in range(2)]
    for s in calls:
        s.handle({"type": "setup", "callSid": "CA1", "from": NUM}, 0)
    for s in calls:
        s.handle(key("1"), 20)
    assert m.recall(NUM, TODAY)["reals"] == 1


def test_the_timing_log_cannot_end_a_call(tmp_path, monkeypatch):
    """Every message of a call is logged. A log that cannot be written must cost the caller nothing."""
    monkeypatch.setenv("TYT_DEV", "1")
    monkeypatch.setattr(server, "BENCH_LOG", str(tmp_path))          # a directory: open() fails as a full disk does
    with TestClient(server.app).websocket_connect("/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CAdisk", "from": NUM}))
        ws.send_text(json.dumps({"type": "dtmf", "digit": "1"}))
        assert json.loads(ws.receive_text())["type"] in ("text", "config", "play")


def test_the_new_lines_pass_the_same_check():
    for line in (mem.NOT_SAVED, mem.NOT_FORGOTTEN):
        assert check_wording(line) == []


SAY = ["yes", "no", "partly", "seven", "skip", "forget me", "one", "two", "repeat prescription please", "my d d date of birth is",
       "the third of March nineteen eighty five", "James Okafor", "actually it's Jane", "sorry?", "that's all thanks", "stop",
       "I have chest pain", "it was awful", "", "   ", "31 February 1990"]


@pytest.mark.parametrize("seed", range(40))
def test_any_keys_and_words_on_a_disk_that_comes_and_goes(store, monkeypatch, seed):
    """One or two calls at once from a phone the line remembers, any key or words at any step, one write in
    four refused. Nothing ends a call but the call, and kept, not saved and forgotten are said only when true."""
    r, m, bad = random.Random(seed), Memory(store, SECRET), [False]
    put, forget = store.put, store.forget
    monkeypatch.setattr(store, "put", lambda *a: full() if bad[0] else put(*a))
    monkeypatch.setattr(store, "forget", lambda *a: full() if bad[0] else forget(*a))
    put(m.key(NUM), KEPT)
    calls = [[Session(today=TODAY, memory=m), 0.0] for _ in range(r.choice([1, 2]))]
    for s, _ in calls:
        s.handle({"type": "setup", "callSid": "CA1", "from": NUM}, 0)
    for _ in range(80):
        c = r.choice(calls)
        if c[0].stage == "over":
            continue
        c[1] += r.choice([0.1, 1, 3, 12, 20])
        bad[0] = r.random() < 0.25
        before, k = store.get(m.key(NUM)), r.random()
        out = (c[0].handle(key(r.choice("0123456789#1191*")), c[1]) if k < 0.5 else
               c[0].handle(p(r.choice(SAY), r.random() < 0.7), c[1]) if k < 0.9 else c[0].tick(c[1]))
        line, now = " ".join(said(out)), store.get(m.key(NUM))
        assert mem.KEPT[:-13] not in line or (now and not bad[0])
        assert mem.NOT_SAVED[:30] not in line or now == before
        assert mem.FORGOTTEN not in line or now is None
        assert mem.NOT_FORGOTTEN not in line or now is not None or len(calls) > 1      # the other call forgot it
        assert c[0].stage != "over" or out[-1]["type"] == "end"
