"""The live run: one real call per row of the plan.

Both legs of every call are at Twilio. The calling leg is a REST call whose TwiML waits,
plays the clip and hangs up; the answering leg is the bench number (or SIP address),
which asks this machine for the arm's TwiML. This machine never plays or times audio:
the clip is played by Twilio and every time in the result is read from Twilio's
two-channel recording.

Nothing here knows a credential: the caller passes a Twilio client and a download
function.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional
from xml.sax.saxutils import escape

from . import audio as A
from .analyse import Rules, analyse_row, summarise
from .server import Bench

LIVE = ("queued", "initiated", "ringing", "in-progress")
API = "https://api.twilio.com"


def caller_twiml(clip_url: str, lead_s: float, tail_s: float) -> str:
    return (f'<Response><Pause length="{int(round(lead_s))}"/><Play>{escape(clip_url)}</Play>'
            f'<Pause length="{int(round(tail_s))}"/><Hangup/></Response>')


def read_jsonl(path: Path) -> List[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def last_attempts(out: Path) -> Dict[str, dict]:
    """plan row -> its latest call."""
    return {a["row"]: a for a in read_jsonl(out / "attempts.jsonl")}


def analyse_attempt(out: Path, attempt: dict, stim: dict, clips: Path, events: Optional[List[dict]] = None,
                    rules: Optional[Rules] = None) -> dict:
    evs = [e for e in (events if events is not None else read_jsonl(out / "events.jsonl")) if e.get("run") == attempt["run"]]
    rec = A.read_wav(str(out / "rec" / attempt["rec"])) if attempt.get("rec") else None
    rate, ch = A.read_wav(str(clips / stim["file"]))
    row = analyse_row(attempt, evs, rec, (rate, ch[0]), stim, rules)
    row.update({"row": attempt["row"], "attempt": attempt["attempt"]})
    return row


def analyse_run(out: Path, stimuli: List[dict], clips: Path, rules: Optional[Rules] = None):
    plan, events = read_jsonl(out / "plan.jsonl"), read_jsonl(out / "events.jsonl")
    by_id = {s["id"]: s for s in stimuli}
    last = last_attempts(out)
    rows = []
    for p in plan:
        a = last.get(p["run"])
        if a is None:
            rows.append({**{k: p[k] for k in ("run", "clip", "set", "arm", "rep")}, "valid": False,
                         "drop": ["8 call not made"], "held": 0, "prompts": 0})
            continue
        r = analyse_attempt(out, a, by_id[p["clip"]], clips, events, rules)
        r["run"] = p["run"]
        rows.append(r)
    return rows, summarise(rows, rules)


class Runner:
    def __init__(self, client, bench: Bench, out: Path, stimuli: List[dict], *, to: str, from_: str,
                 clip_url: Callable[[str], str], fetch: Callable[[str], bytes], record: str = "caller",
                 max_load: float = 1.0, load_wait_s: float = 900.0, tries: int = 2, stop_after: int = 5,
                 max_calls: Optional[int] = None,
                 rules: Optional[Rules] = None, say: Callable[[str], None] = print,
                 sleep: Callable[[float], None] = time.sleep, load: Callable[[], float] = lambda: os.getloadavg()[0]):
        if record not in ("caller", "answering"):
            raise ValueError("record is caller or answering")
        self.client, self.bench, self.out = client, bench, out
        self.stimuli = {s["id"]: s for s in stimuli}
        self.to, self.from_, self.clip_url, self.fetch, self.record = to, from_, clip_url, fetch, record
        self.max_load, self.load_wait_s, self.tries, self.stop_after = max_load, load_wait_s, tries, stop_after
        self.rules, self.say, self.sleep, self.load = rules, say, sleep, load
        self.max_calls, self.dialled = max_calls, 0      # redials count: this is the money limit
        self.cores = os.cpu_count() or 1
        (out / "rec").mkdir(parents=True, exist_ok=True)

    # ---- pieces
    def _wait_for_quiet(self) -> float:
        waited = 0.0
        while self.load() / self.cores > self.max_load:
            if waited >= self.load_wait_s:
                raise RuntimeError(f"machine load stayed above {self.max_load} per core for {int(waited)} s; "
                                   "run again with --resume when it is quiet")
            if waited % 60 == 0:
                self.say(f"  load {self.load() / self.cores:.2f} per core, waiting")
            self.sleep(5.0)
            waited += 5.0
        return self.load()

    def _recording(self, call_sid: str) -> Optional[bytes]:
        for _ in range(45):
            recs = self.client.recordings.list(call_sid=call_sid, limit=5)
            done = [r for r in recs if r.status == "completed"]
            if done:
                return self.fetch(API + done[0].uri.replace(".json", ".wav") + "?RequestedChannels=2")
            if recs and all(r.status in ("absent", "failed", "deleted") for r in recs):
                return None
            self.sleep(1.0)
        return None

    def call(self, p: dict, attempt: int) -> dict:
        aid = p["run"] if attempt == 1 else f'{p["run"]}x{attempt}'
        stim = self.stimuli[p["clip"]]
        if self.max_calls is not None and self.dialled >= self.max_calls:
            raise RuntimeError(f"the budget covers {self.max_calls} calls and they are made; "
                               "run again with --resume and a new --budget to carry on")
        load_start = self._wait_for_quiet()
        self.dialled += 1
        self.bench.runs[aid] = {"arm": p["arm"], "clip": p["clip"]}
        self.bench.current = aid
        kw = {"record": True, "recording_channels": "dual", "trim": "do-not-trim"} if self.record == "caller" else {}
        limit = int(p["lead_s"] + stim["dur_s"] + p["tail_s"] + 20)          # a stuck call cannot run on
        call = self.client.calls.create(to=self.to.replace("{run}", aid), from_=self.from_, time_limit=limit,
                                        twiml=caller_twiml(self.clip_url(stim["file"]), p["lead_s"], p["tail_s"]), **kw)
        leg, status = call.sid, "queued"
        for _ in range(limit + 60):
            if self.record == "answering" and leg == call.sid and aid in self.bench.legs:
                leg = self.bench.legs[aid]                                    # Relay is up: record that leg
                self.client.calls(leg).recordings.create(recording_channels="dual", trim="do-not-trim")
            status = self.client.calls(call.sid).fetch().status
            if status not in LIVE:
                break
            self.sleep(1.0)
        load_end = self.load()
        self.bench.current = None
        audio = self._recording(leg) if status == "completed" else None
        rec = None
        if audio:
            rec = f"{aid}.wav"
            (self.out / "rec" / rec).write_bytes(audio)
        a = {**{k: p[k] for k in ("clip", "set", "arm", "rep", "lead_s", "tail_s")}, "run": aid, "row": p["run"],
             "attempt": attempt, "status": status, "call": call.sid, "rec": rec, "recorded_leg": self.record,
             "cores": self.cores, "load_start": round(load_start, 2), "load_end": round(load_end, 2),
             "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        with open(self.out / "attempts.jsonl", "a") as f:
            f.write(json.dumps(a) + "\n")
        return a

    # ---- the run
    def run(self, plan: List[dict], clips: Path, resume: bool = False, limit: Optional[int] = None,
            redo_dropped: bool = False) -> List[dict]:
        """resume: skip rows that already have a call. redo_dropped: with resume, dial
        once more the rows whose last call does not count (at most tries + 1 calls a row)."""
        plan_path = self.out / "plan.jsonl"
        if plan_path.is_file():
            if read_jsonl(plan_path) != plan:
                raise RuntimeError(f"{plan_path} holds a different plan; use a new folder")
            if not resume and last_attempts(self.out):
                raise RuntimeError("this folder already has calls; pass --resume to carry on")
        else:
            plan_path.write_text("".join(json.dumps(p) + "\n" for p in plan))
        done = last_attempts(self.out) if resume else {}
        rows, bad_in_a_row, made = [], 0, 0
        for i, p in enumerate(plan, 1):
            first = 1
            if p["run"] in done:
                before = done[p["run"]]
                if not redo_dropped or before["attempt"] > self.tries:
                    continue
                if analyse_attempt(self.out, before, self.stimuli[p["clip"]], clips, rules=self.rules)["valid"]:
                    continue
                first = before["attempt"] + 1
            if limit is not None and made >= limit:
                break
            made += 1
            for attempt in range(first, max(first, self.tries) + 1):
                a = self.call(p, attempt)
                self.sleep(1.0)                                               # let the Relay socket close and log
                row = analyse_attempt(self.out, a, self.stimuli[p["clip"]], clips, rules=self.rules)
                if row["valid"]:
                    extra = (f"gap {row['gap_s']} s" if row.get("gap_s") is not None else "no reply in 8 s") if p["set"] == "F" else \
                        ("line spoke over the caller" if row["cut_reply"] else "caller not cut")
                    self.say(f"{i}/{len(plan)} {a['run']} {p['clip']} {p['arm']}: counts; {extra}; held turns {row['held']}")
                    bad_in_a_row = 0
                    break
                self.say(f"{i}/{len(plan)} {a['run']} {p['clip']} {p['arm']}: does not count; " + "; ".join(row["drop"]))
                bad_in_a_row += 1
                if bad_in_a_row >= self.stop_after:
                    raise RuntimeError(f"{bad_in_a_row} calls in a row did not count; stopped before spending more. "
                                       "Look at the reasons above, then run again with --resume")
            rows.append(row)
        return rows
