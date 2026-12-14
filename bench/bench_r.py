"""Bench R: real stammered speech through a real phone call into ConversationRelay.

For each SEP-28k block window (8 kHz mu-law, cut by sep28k/prep.py) the runner
places one call from our Twilio number to our Twilio number. The calling leg
waits 12 s, plays the clip, waits 8 s and hangs up. The answering leg is the
normal Take Your Time line, with TYT_BENCH_LOG set, so every Relay prompt and
every reply we send is logged with a timestamp.

Analysis (no new calls): the clip starts ~12 s after the call's `setup`
(alignment error about +-0.5 s). For the labelled block span
[block_at_s, block_at_s + 3 s] we count
  * Relay alone ended the turn during the block (a `prompt` with last=true)
  * we spoke during the block (any `text` we sent)
The first number is what a plain Relay agent would have answered mid-block;
the second is ours. Results go to bench/RESULTS_R.md.

Two runs are compared: baseline (server with TYT_RELAY_DEFAULTS=1: Relay's own turn-taking, the
reply rule "answer every finished turn") and ours (normal server). Same clips, same order.

Usage
  python bench/bench_r.py plan                      # count, minutes, cost; no network
  python bench/bench_r.py run --limit 20            # needs TWILIO_* env, server running with bench env
  python bench/bench_r.py analyse <bench_log.jsonl> <runs.jsonl>

Env for run: TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TYT_NUMBER (E.164),
PUBLIC_HOST, TYT_BENCH_TOKEN (same as the server's).
Only calls our own number: no open outbound endpoint (Twilio's $982 case).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEP = HERE.parents[1] / "sep28k"
LEAD_S, TAIL_S = 12, 8
RELAY_PER_MIN, VOICE_PER_MIN = 0.07, 0.014   # USD; two legs of voice, one Relay session


def manifest():
    return json.loads((SEP / "manifest.json").read_text())


def plan() -> None:
    m = manifest()
    secs = sum(e["window_s"] + LEAD_S + TAIL_S for e in m)
    mins = secs / 60
    cost = mins * (RELAY_PER_MIN + 2 * VOICE_PER_MIN)
    print(f"{len(m)} clips, about {mins:.0f} call-minutes, about ${cost:.2f} "
          f"(Relay ${RELAY_PER_MIN}/min + 2 legs x ${VOICE_PER_MIN}/min)")


def run(limit: int, out_name: str = "runs_r.jsonl", stride: int = 1) -> None:
    from twilio.rest import Client
    num, host, tok = os.environ["TYT_NUMBER"], os.environ["PUBLIC_HOST"], os.environ["TYT_BENCH_TOKEN"]
    c = Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"])
    out = HERE / out_name
    for e in manifest()[::stride][:limit]:   # stride spreads a small sample over all episodes
        url = f"https://{host}/bench/clip/{e['file']}?t={tok}"
        twiml = (f'<Response><Pause length="{LEAD_S}"/><Play>{url}</Play>'
                 f'<Pause length="{TAIL_S}"/><Hangup/></Response>')
        call = c.calls.create(to=num, from_=num, twiml=twiml)
        t0 = time.time()
        while c.calls(call.sid).fetch().status in ("queued", "ringing", "in-progress"):
            time.sleep(2)
        with out.open("a") as f:
            f.write(json.dumps({"clip": e["file"], "caller_leg": call.sid, "t_create": t0,
                                "block_at_s": e["block_at_s"]}) + "\n")
        time.sleep(3)


def analyse(log_path: str, runs_path: str) -> None:
    events = [json.loads(l) for l in open(log_path)]
    runs = [json.loads(l) for l in open(runs_path)]
    setups = sorted((e["t"], e["call"]) for e in events if e.get("in") == "setup")
    rows, relay_cut, we_spoke = [], 0, 0
    for r in runs:
        # the answering leg whose setup is the first one after this run's call was created
        s = next(((t, cid) for t, cid in setups if t >= r["t_create"]), None)
        if not s:
            continue
        t_setup, cid = s
        b0 = t_setup + LEAD_S + r["block_at_s"]
        b1 = b0 + 3.0
        evs = [e for e in events if e["call"] == cid and b0 <= e["t"] <= b1]
        cut = any(e.get("in") == "prompt" and e.get("last") for e in evs)
        spoke = any(e.get("out") == "text" for e in evs)
        relay_cut += cut
        we_spoke += spoke
        rows.append((r["clip"], cut, spoke))
    n = len(rows)
    lines = [f"# Bench R: {n} real stammer clips through a real phone call",
             "", f"- Relay alone ended the caller's turn inside the labelled block: {relay_cut}/{n}",
             f"- Take Your Time spoke inside the block: {we_spoke}/{n}", "",
             "Alignment: clip start = setup + 12 s (+-0.5 s). Block span = SEP-28k 3-s clip labelled Block by 2 of 3 annotators.",
             "", "| clip | Relay turn end in block | we spoke in block |", "|---|---|---|"]
    lines += [f"| {c} | {'yes' if a else 'no'} | {'yes' if b else 'no'} |" for c, a, b in rows]
    (HERE / "RESULTS_R.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:5]))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "plan"
    if cmd == "plan":
        plan()
    elif cmd == "run":
        run(int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 10**6,
            sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else "runs_r.jsonl",
            int(sys.argv[sys.argv.index("--stride") + 1]) if "--stride" in sys.argv else 1)
    elif cmd == "analyse":
        analyse(sys.argv[2], sys.argv[3])
