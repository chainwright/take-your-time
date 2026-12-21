"""The live runner and the command line, with a stand-in for Twilio: no call is placed.

The stand-in answers the same client calls the runner makes (calls.create, the call's
status, recordings) and produces each call with the fake Relay, so the path through
files (plan, attempts, events, recordings) is the one a real run takes."""
import hashlib
import json
import re
from array import array
from types import SimpleNamespace

import pytest

from bench import bench_r2
from bench.r2 import audio as A
from bench.r2 import dry, fake
from bench.r2.analyse import analyse_row
from bench.r2.live import Runner, analyse_run, caller_twiml, read_jsonl
from bench.r2.server import Bench
from bench.r2.stimuli import TAIL_S, build_plan


class FakeTwilio:
    """What the runner uses of twilio.rest.Client."""

    def __init__(self, bench, scripts, tmp, faults=lambda aid: None, status=lambda aid: "completed"):
        self.bench, self.scripts, self.tmp, self.faults, self.status = bench, scripts, tmp, faults, status
        self.created, self.leg_recordings, self.fetched = [], [], []
        self.audio, self.state = {}, {}
        self.calls = self._Calls(self)
        self.recordings = SimpleNamespace(list=self._list)

    class _Calls:
        def __init__(self, tw):
            self.tw = tw

        def create(self, **kw):
            tw = self.tw
            aid = tw.bench.current
            sid, leg = f"CAcaller{aid}", f"CAleg{aid}"
            tw.created.append({**kw, "aid": aid})
            tw.state[sid] = tw.status(aid)
            if tw.state[sid] == "completed":
                p = tw.bench.runs[aid]
                sc = tw.scripts[p["clip"]]
                sim = fake.simulate(p["arm"], sc, aid, lead_s=7.0, tail_s=TAIL_S[sc.set],
                                    faults=tw.faults(aid) or fake.Faults())
                tw.bench.legs[aid] = leg
                for e in sim.events:
                    tw.bench.log(e)
                path = tw.tmp / "twilio_side.wav"
                A.write_wav(str(path), fake.RATE, sim.channels)
                tw.audio[sid if kw.get("record") else None] = path.read_bytes()
                tw.pending = path.read_bytes()
            return SimpleNamespace(sid=sid)

        def __call__(self, sid):
            tw = self.tw

            def start(**kw):
                tw.leg_recordings.append({"leg": sid, **kw})
                tw.audio[sid] = tw.pending
            return SimpleNamespace(fetch=lambda: SimpleNamespace(status=tw.state[sid]),
                                   recordings=SimpleNamespace(create=start))

    def _list(self, call_sid, limit):
        if call_sid not in self.audio:
            return []
        return [SimpleNamespace(status="completed", uri=f"/2010-04-01/Accounts/ACx/Recordings/RE{call_sid}.json")]

    def fetch(self, url):
        self.fetched.append(url)
        return self.audio[url.split("/Recordings/RE")[1].split(".wav")[0]]


@pytest.fixture()
def rig(tmp_path):
    scripts = fake.dry_scripts(3, 2)
    clips = tmp_path / "clips"
    clips.mkdir()
    stimuli = []
    for s in scripts.values():
        A.write_wav(str(clips / f"{s.id}.wav"), fake.RATE, [fake.clip_audio(s)])
        stimuli.append({**s.stimulus(), "file": f"{s.id}.wav",
                        "sha": hashlib.sha256((clips / f"{s.id}.wav").read_bytes()).hexdigest()[:16]})
    (clips / "manifest.json").write_text(json.dumps(stimuli))
    out = tmp_path / "run"
    out.mkdir()
    bench = Bench(host="bench.example", token="tok", clips=clips, log_path=out / "events.jsonl")

    def make(tw=None, **kw):
        tw = tw or FakeTwilio(bench, scripts, tmp_path)
        said = []
        kw.setdefault("load", lambda: 0.5)
        r = Runner(tw, bench, out, stimuli, to="+447700900001", from_="+447700900001",
                   clip_url=lambda name: f"https://bench.example/r2/clip/{name}?k=tok&v=1", fetch=tw.fetch,
                   say=said.append, sleep=lambda s: None, **kw)
        return r, tw, said
    return SimpleNamespace(scripts=scripts, clips=clips, stimuli=stimuli, out=out, bench=bench, make=make,
                           plan=build_plan(stimuli), tmp=tmp_path)


def gates(row):
    return sorted({d.split(" ")[0] for d in row["drop"]})


# ------------------------------------------------------------------ the whole path
def test_a_run_through_files_gives_the_rows_of_the_dry_run(rig):
    runner, tw, said = rig.make()
    runner.run(rig.plan, rig.clips)
    assert read_jsonl(rig.out / "plan.jsonl") == rig.plan
    attempts = read_jsonl(rig.out / "attempts.jsonl")
    assert [a["run"] for a in attempts] == [p["run"] for p in rig.plan]          # plan order, one call a row
    assert all((rig.out / "rec" / a["rec"]).is_file() for a in attempts)
    rows, summary = analyse_run(rig.out, rig.stimuli, rig.clips)
    assert all(r["valid"] for r in rows), [(r["run"], r["drop"]) for r in rows if not r["valid"]][:3]
    want, _ = dry.run(3, 2)
    for r, w in zip(rows, want):
        assert (r["run"], r["arm"], r["cut_reply"], r["held"], r.get("gap_s")) == \
               (w["run"], w["arm"], w["cut_reply"], w["held"], w.get("gap_s"))
    assert summary["layer"]["held_a_turn"] > 0 and summary["verdict"] == "better"
    assert len(said) == len(rig.plan) and "counts" in said[0]


def test_twilio_plays_the_clip_and_records_both_channels_untrimmed(rig):
    runner, tw, _ = rig.make()
    runner.run(rig.plan, rig.clips, limit=1)
    c, p = tw.created[0], rig.plan[0]
    assert (c["record"], c["recording_channels"], c["trim"]) == (True, "dual", "do-not-trim")
    assert c["to"] == c["from_"] == "+447700900001"
    # the caller leg is TwiML at Twilio: wait, play the clip, wait, hang up. Nothing is timed here.
    assert c["twiml"] == ('<Response><Pause length="7"/><Play>https://bench.example/r2/clip/'
                          f'{p["clip"]}.wav?k=tok&amp;v=1</Play><Pause length="{int(p["tail_s"])}"/><Hangup/></Response>')
    assert c["time_limit"] < 60
    assert tw.fetched[0].startswith("https://api.twilio.com/2010-04-01/") and tw.fetched[0].endswith(".wav?RequestedChannels=2")
    assert tw.leg_recordings == []
    assert len(read_jsonl(rig.out / "attempts.jsonl")) == 1                      # --limit
    rows, summary = analyse_run(rig.out, rig.stimuli, rig.clips)
    assert sum(r["drop"] == ["8 call not made"] for r in rows) == len(rig.plan) - 1
    assert summary["verdict"] == "no verdict"


def test_a_sip_address_carries_the_run(rig):
    runner, tw, _ = rig.make()
    runner.to = "sip:{run}@bench.sip.example"
    runner.run(rig.plan, rig.clips, limit=1)
    assert tw.created[0]["to"] == "sip:r0001@bench.sip.example"


def test_the_answering_leg_can_be_recorded_instead(rig):
    runner, tw, _ = rig.make(record="answering")
    runner.run(rig.plan, rig.clips, limit=2)
    assert all("record" not in c and "trim" not in c for c in tw.created)
    assert tw.leg_recordings == [{"leg": f"CAleg{r}", "recording_channels": "dual", "trim": "do-not-trim"}
                                 for r in ("r0001", "r0002")]
    assert "RECAlegr0001" in tw.fetched[0]
    rows, _ = analyse_run(rig.out, rig.stimuli, rig.clips)
    assert rows[0]["valid"] and rows[1]["valid"]


# ---------------------------------------------------------------- calls that do not count
def test_a_call_that_does_not_count_is_dialled_once_more(rig):
    lost = fake.Faults(drop_audio=(1.0, 2.0))
    tw = FakeTwilio(rig.bench, rig.scripts, rig.tmp, faults=lambda aid: lost if aid == "r0002" else None)
    runner, tw, said = rig.make(tw)
    runner.run(rig.plan, rig.clips, limit=3)
    attempts = read_jsonl(rig.out / "attempts.jsonl")
    assert [a["run"] for a in attempts] == ["r0001", "r0002", "r0002x2", "r0003"]
    assert "does not count; 2 clip not whole" in said[1] and "counts" in said[2]
    rows, _ = analyse_run(rig.out, rig.stimuli, rig.clips)
    assert rows[1]["run"] == "r0002" and rows[1]["attempt"] == 2 and rows[1]["valid"]
    # the redial is decided by the gates alone: the row's outcome is not looked at
    assert set(rows[1]["drop"]) == set()


def test_five_bad_calls_in_a_row_stop_the_run_and_resume_carries_on(rig):
    lost = fake.Faults(drop_audio=(0.0, 30.0))
    bad = FakeTwilio(rig.bench, rig.scripts, rig.tmp, faults=lambda aid: lost)
    runner, _, _ = rig.make(bad)
    with pytest.raises(RuntimeError, match="5 calls in a row did not count"):
        runner.run(rig.plan, rig.clips)
    assert [a["run"] for a in read_jsonl(rig.out / "attempts.jsonl")] == ["r0001", "r0001x2", "r0002", "r0002x2", "r0003"]

    runner, tw, _ = rig.make()
    with pytest.raises(RuntimeError, match="already has calls"):
        runner.run(rig.plan, rig.clips)
    with pytest.raises(RuntimeError, match="different plan"):
        runner.run(rig.plan[:-1], rig.clips, resume=True)
    assert tw.created == []

    runner.run(rig.plan, rig.clips, resume=True, limit=2)                        # rows 4 and 5
    assert [c["aid"] for c in tw.created] == ["r0004", "r0005"]
    runner.run(rig.plan, rig.clips, resume=True, redo_dropped=True, limit=3)     # the three that did not count
    assert [c["aid"] for c in tw.created[2:]] == ["r0001x3", "r0002x3", "r0003x2"]
    rows, _ = analyse_run(rig.out, rig.stimuli, rig.clips)
    assert all(r["valid"] for r in rows[:5]) and rows[5]["drop"] == ["8 call not made"]
    runner.run(rig.plan, rig.clips, resume=True, redo_dropped=True, limit=1)     # nothing left to redo
    assert tw.created[-1]["aid"] == "r0006"


def test_the_budget_counts_redials_and_stops_the_run(rig):
    lost = fake.Faults(drop_audio=(1.0, 2.0))
    tw = FakeTwilio(rig.bench, rig.scripts, rig.tmp, faults=lambda aid: lost if aid == "r0002" else None)
    runner, tw, _ = rig.make(tw, max_calls=3)
    with pytest.raises(RuntimeError, match="budget covers 3 calls"):
        runner.run(rig.plan, rig.clips)
    assert [c["aid"] for c in tw.created] == ["r0001", "r0002", "r0002x2"]


def test_no_call_is_placed_while_the_machine_is_busy(rig):
    runner, tw, said = rig.make(load=lambda: 29.0, load_wait_s=20)
    with pytest.raises(RuntimeError, match="load stayed above"):
        runner.run(rig.plan, rig.clips)
    assert tw.created == [] and "waiting" in said[0]


def test_load_that_rises_during_the_call_drops_the_row(rig):
    readings = iter([0.5, 0.5, 400.0, 0.5, 0.5, 0.5, 0.5, 0.5])
    runner, tw, said = rig.make(load=lambda: next(readings))
    runner.run(rig.plan, rig.clips, limit=1)
    attempts = read_jsonl(rig.out / "attempts.jsonl")
    assert [a["run"] for a in attempts] == ["r0001", "r0001x2"] and attempts[0]["load_end"] == 400.0
    assert "does not count; 6 " in said[0] and "counts" in said[1]


def test_a_call_that_was_not_answered_has_no_recording_and_does_not_count(rig):
    tw = FakeTwilio(rig.bench, rig.scripts, rig.tmp, status=lambda aid: "busy")
    runner, tw, said = rig.make(tw)
    runner.run(rig.plan, rig.clips, limit=1)
    a = read_jsonl(rig.out / "attempts.jsonl")
    assert [x["status"] for x in a] == ["busy", "busy"] and a[0]["rec"] is None
    rows, _ = analyse_run(rig.out, rig.stimuli, rig.clips)
    assert "8" in gates(rows[0]) and not rows[0]["valid"]


def test_caller_twiml_has_whole_seconds_and_an_escaped_url():
    t = caller_twiml("https://h/c.wav?a=1&b=2", 7.0, 12.0)
    assert t == '<Response><Pause length="7"/><Play>https://h/c.wav?a=1&amp;b=2</Play><Pause length="12"/><Hangup/></Response>'


# ------------------------------------------------------- sound that is not the clip
def test_sound_in_the_caller_channel_outside_the_clip_drops_the_row():
    # Twilio may play a "processing" sound while it fetches a clip for the first time
    sc = fake.dry_scripts(3, 2)["S-01"]
    sim = fake.simulate("C", sc, "r1")
    clip, stim = (fake.RATE, fake.clip_audio(sc)), sc.stimulus()
    assert analyse_row(sim.row, sim.events, (fake.RATE, sim.channels), clip, stim)["valid"]
    caller = array("h", sim.channels[0])
    beep = fake.clip_audio(sc)[:int(0.6 * fake.RATE)]
    at = int(4.0 * fake.RATE)
    caller[at:at + len(beep)] = beep
    row = analyse_row(sim.row, sim.events, (fake.RATE, [caller, sim.channels[1]]), clip, stim)
    assert gates(row) == ["2"] and "outside the clip, at 4." in row["drop"][0]


# ------------------------------------------------------------------ command line
def test_cli_dry_run_shows_the_layer_working_and_the_v1_mistake_refused(capsys):
    bench_r2.main(["dry", "--small"])
    good = capsys.readouterr().out
    assert "**Verdict: better.**" in good and "Fake Relay, no phone call" in good
    bench_r2.main(["dry", "--small", "--mutate", "clip-in-menu"])
    bad = capsys.readouterr().out
    assert "**Verdict: no verdict.**" in bad and "gate 4" in bad


def test_cli_plan_prints_the_price_both_ways(rig, capsys):
    bench_r2.main(["plan", "--stimuli", str(rig.clips)])
    out = capsys.readouterr().out
    assert f"{len(rig.plan)} calls" in out and "by the started minute" in out and "by the second" in out


def test_cli_run_refuses_before_any_call(rig, monkeypatch):
    for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_API_KEY", "TWILIO_API_SECRET"):
        monkeypatch.delenv(k, raising=False)
    base = ["run", "--stimuli", str(rig.clips), "--out", str(rig.tmp / "live"), "--public-host", "bench.example"]
    with pytest.raises(SystemExit, match="--budget is"):                         # money first
        bench_r2.main(base + ["--to", "+447700900001", "--budget", "0.5"])
    monkeypatch.setenv("TYT_NUMBER", "+447700900009")
    with pytest.raises(SystemExit, match="practice line"):                       # never the line people call
        bench_r2.main(base + ["--to", "+447700900009", "--budget", "50"])
    with pytest.raises(SystemExit, match=r"sip:\{run\}@"):
        bench_r2.main(base + ["--to", "sip:bench@x.sip.example", "--budget", "50"])
    with pytest.raises(SystemExit, match="TWILIO_ACCOUNT_SID"):                  # credentials only from the environment
        bench_r2.main(base + ["--to", "+447700900001", "--budget", "50"])
    assert not (rig.tmp / "live").exists()


def test_cli_analyse_writes_the_report_and_a_part_of_the_plan_gives_no_verdict(rig, capsys):
    runner, _, _ = rig.make()
    runner.run(rig.plan, rig.clips)
    bench_r2.main(["analyse", "--stimuli", str(rig.clips), "--out", str(rig.out)])
    text = (rig.out / "RESULTS.md").read_text()
    assert "**Verdict: better.**" in text and "Twilio's two-channel recording" in text
    assert len(read_jsonl(rig.out / "rows.jsonl")) == len(rig.plan)
    assert json.loads((rig.out / "summary.json").read_text())["verdict"] == "better"

    pilot_out = rig.tmp / "pilot"
    pilot_out.mkdir()
    bench = Bench(host="bench.example", token="tok", clips=rig.clips, log_path=pilot_out / "events.jsonl")
    tw = FakeTwilio(bench, rig.scripts, rig.tmp)
    Runner(tw, bench, pilot_out, rig.stimuli, to="+447700900001", from_="+447700900001", clip_url=lambda n: n,
           fetch=tw.fetch, say=lambda s: None, sleep=lambda s: None, load=lambda: 0.5
           ).run(build_plan(rig.stimuli, pilot=True)[:8], rig.clips)
    capsys.readouterr()
    bench_r2.main(["analyse", "--stimuli", str(rig.clips), "--out", str(pilot_out)])
    assert "**Verdict: no verdict (pilot).**" in capsys.readouterr().out


def test_cli_diagnose_finds_the_clip_in_the_right_channel(rig, capsys):
    sc = rig.scripts["L6-01"]
    sim = fake.simulate("D", sc, "r1")
    rec = rig.tmp / "rec.wav"
    A.write_wav(str(rec), fake.RATE, sim.channels)
    bench_r2.main(["diagnose", str(rec), str(rig.clips / "L6-01.wav")])
    out = capsys.readouterr().out
    assert "2 channel(s)" in out
    found = {int(m[0]): (float(m[1]), float(m[2])) for m in re.findall(r"channel (\d): best match ([\d.]+) at ([\d.]+) s", out)}
    assert found[0][0] > 0.9 and 7.0 <= found[0][1] <= 7.5 and found[1][0] < 0.8
