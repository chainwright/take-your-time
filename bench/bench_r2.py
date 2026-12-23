"""Bench R v2: does the line talk over a caller who blocks less often than Twilio's own
turn detection, and what does a fluent caller pay for it? Plan: bench/PLAN_R2.md.
Run from the repository root:

    python -m bench.bench_r2 dry                      # no phone, no network: fake Relay, real analysis
    python -m bench.bench_r2 dry --mutate clip-in-menu
    python -m bench.bench_r2 stimuli --sep DIR --out DIR
    python -m bench.bench_r2 plan --stimuli DIR [--pilot]
    python -m bench.bench_r2 run --stimuli DIR --out DIR --to +1XXXXXXXXXX --public-host HOST --budget 5 --pilot
    python -m bench.bench_r2 analyse --stimuli DIR --out DIR
    python -m bench.bench_r2 diagnose RECORDING.wav CLIP.wav [CLIP.wav ...]

`run` places real calls and costs money. It reads Twilio credentials from the
environment (TWILIO_ACCOUNT_SID with TWILIO_AUTH_TOKEN, or with TWILIO_API_KEY and
TWILIO_API_SECRET) and never prints or stores them. --to is a number or SIP address
kept for the bench, never the practice line itself.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("TYT_VOICE", "scripted")        # wording is scripted; arm D asks Claude one question (r2/server.py)

from bench.r2 import audio as A                        # noqa: E402
from bench.r2 import dry as D                          # noqa: E402
from bench.r2 import stimuli as S                      # noqa: E402
from bench.r2.analyse import report                    # noqa: E402


def _stimuli(folder: str):
    path = Path(folder) / "manifest.json"
    if not path.is_file():
        sys.exit(f"no manifest.json in {folder}; build the clips first: bench_r2.py stimuli --sep DIR --out {folder}")
    return json.loads(path.read_text())


def _price(c: dict) -> str:
    return (f"{c['calls']} calls of {c['call_s_min']:.0f}-{c['call_s_max']:.0f} s, about {c['hours']} h one after another.\n"
            f"Twilio: ${c['usd_per_minute_all_parts']:.3f} a minute for both legs, ConversationRelay and the recording.\n"
            f"  billed by the started minute: ${c['usd_per_started_minute']:.2f}\n"
            f"  billed by the second:         ${c['usd_per_second']:.2f}\n"
            f"Plus the bench number, ${S.NUMBER_PER_MONTH:.2f} a month. Recordings on disk: about {c['recordings_mb']} MB.")


def cmd_plan(a) -> None:
    st = _stimuli(a.stimuli)
    plan = S.build_plan(st, seed=a.seed, pilot=a.pilot)
    cells = {}
    for p in plan:
        cells[(p["set"], p["arm"])] = cells.get((p["set"], p["arm"]), 0) + 1
    print(("Pilot. " if a.pilot else "") + ", ".join(f"{s}/{arm}: {n}" for (s, arm), n in sorted(cells.items())))
    print(_price(S.cost(plan, st)))


def cmd_stimuli(a) -> None:
    out = Path(a.out)
    st = S.build_blocks(Path(a.sep), out, n=a.n, seed=a.seed) + S.build_fluent(out)
    (out / "manifest.json").write_text(json.dumps(st, indent=1))
    print(f"{len(st)} clips in {out}: " + ", ".join(f"{k} {sum(1 for s in st if s['set'] == k)}" for k in S.SETS))


def cmd_dry(a) -> None:
    n_blocks, n_fluent = (6, 3) if a.small else (30, 10)
    rows, summary = D.run(n_blocks, n_fluent, seed=a.seed, mutate=a.mutate)
    note = ("Fake Relay, no phone call. The numbers describe the fake's end-of-turn model, not Twilio; "
            "this run shows only that the bench measures what it says."
            + (f" Broken on purpose: {D.MUTATIONS[a.mutate]}." if a.mutate else ""))
    text = report(summary, "Bench R v2, dry run", note)
    print(text)
    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "DRY.md").write_text(text)
        (out / "dry_rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def cmd_analyse(a) -> None:
    from bench.r2.live import analyse_run, read_jsonl
    out, st = Path(a.out), _stimuli(a.stimuli)
    rows, summary = analyse_run(out, st, Path(a.stimuli))
    plan = read_jsonl(out / "plan.jsonl")
    note = "Real calls. Every time is read from Twilio's two-channel recording."
    if len(plan) < len(S.build_plan(st)):
        summary["why"] = [f"this was {summary['verdict']} on a part of the plan ({len(plan)} calls); "
                          "a part checks the gates and thresholds, it cannot carry the claim"]
        summary["verdict"] = "no verdict (pilot)"
    text = report(summary, "Bench R v2", note)
    (out / "RESULTS.md").write_text(text)
    (out / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(text)
    dropped = [r for r in rows if not r["valid"]]
    for r in dropped[:20]:
        print(f"  {r['run']} {r['clip']} {r['arm']}: " + "; ".join(r["drop"]))


def cmd_diagnose(a) -> None:
    rate, channels = A.read_wav(a.recording)
    envs = [A.envelope(c, rate) for c in channels]
    print(f"{a.recording}: {len(channels)} channel(s), {len(channels[0]) / rate:.1f} s")
    for i, e in enumerate(envs):
        print(f"  channel {i} sound: " + ", ".join(f"{s:.1f}-{t:.1f}" for s, t in A.spans(e)))
    for path in a.clips:
        r, ch = A.read_wav(path)
        cenv = A.envelope(ch[0], r)
        sp = A.spans(cenv)
        print(f"{Path(path).name} ({len(ch[0]) / r:.1f} s)")
        for i, e in enumerate(envs):
            at, score = A.find_clip(e, cenv)
            per = " ".join(f"{sc:.2f}" for _, sc in A.slice_scores(e, cenv, at, sp))
            print(f"  channel {i}: best match {score:.2f} at {at:.2f} s; by second: {per}")


# ------------------------------------------------------------------- live run
def _twilio():
    from twilio.rest import Client
    sid = os.environ.get("TWILIO_ACCOUNT_SID")
    token, key, secret = (os.environ.get(k) for k in ("TWILIO_AUTH_TOKEN", "TWILIO_API_KEY", "TWILIO_API_SECRET"))
    if not sid or not (token or (key and secret)):
        sys.exit("set TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN (or TWILIO_API_KEY and TWILIO_API_SECRET) in the environment")
    client = Client(key, secret, sid) if key and secret else Client(sid, token)
    user, password = (key, secret) if key and secret else (sid, token)

    def fetch(url: str) -> bytes:
        import requests
        r = requests.get(url, auth=(user, password), timeout=60)
        r.raise_for_status()
        return r.content
    return client, fetch, token or ""


def _get(url: str, timeout: float = 20) -> bytes:
    import requests
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.content


def _tunnel(port: int):
    """A cloudflared quick tunnel to the bench server; returns (process, host)."""
    import re
    import subprocess
    proc = subprocess.Popen(["cloudflared", "tunnel", "--url", f"http://127.0.0.1:{port}"],
                            stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True)
    deadline = time.time() + 40
    while time.time() < deadline:
        line = proc.stderr.readline()
        m = re.search(r"https://([a-z0-9-]+\.trycloudflare\.com)", line or "")
        if m:
            host = m.group(1)
            # the address is printed before the tunnel is connected; asking it earlier fails and
            # the failed DNS answer is cached, so wait for the first registered connection
            while time.time() < deadline + 30:
                line = proc.stderr.readline()
                if not line or "Registered tunnel connection" in line:
                    break
            threading.Thread(target=lambda: [None for _ in proc.stderr], daemon=True).start()
            return proc, host
    proc.terminate()
    sys.exit("cloudflared gave no address in 40 s")


def cmd_run(a) -> None:
    import hashlib

    import uvicorn

    from bench.r2.live import Runner
    from bench.r2.server import Bench, make_app
    st, clips, out = _stimuli(a.stimuli), Path(a.stimuli), Path(a.out)
    plan = S.build_plan(st, seed=a.seed, pilot=a.pilot)
    c = S.cost(plan[:a.limit] if a.limit else plan, st)
    print(_price(c))
    if c["usd_per_started_minute"] > a.budget:
        sys.exit(f"this run can cost ${c['usd_per_started_minute']:.2f}; --budget is ${a.budget:.2f}. Nothing was called.")
    max_calls = int(a.budget / c["usd_per_minute_all_parts"] + 1e-9)      # every call is under a minute; redials count
    print(f"The budget of ${a.budget:.2f} covers {max_calls} calls, redials included; the run stops there.")
    live = os.environ.get("TYT_NUMBER", "")
    if not a.to.startswith("sip:") and a.to == live:
        sys.exit("--to is the practice line (TYT_NUMBER). The bench needs a number or SIP address of its own.")
    if a.to.startswith("sip:") and "{run}" not in a.to:
        sys.exit("a SIP address carries the run: sip:{run}@your-domain.sip.twilio.com")
    client, fetch, auth_token = _twilio()
    if not auth_token:
        print("No TWILIO_AUTH_TOKEN: requests to /r2/voice are not signature-checked in this run.")
    out.mkdir(parents=True, exist_ok=True)

    proc, host = None, a.public_host
    if a.tunnel:
        proc, host = _tunnel(a.port)
    if not host:
        sys.exit("give --public-host HOST (a tunnel to this machine's --port) or --tunnel")
    bench = Bench(host=host, token=secrets.token_urlsafe(16), clips=clips, log_path=out / "events.jsonl", auth_token=auth_token)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("set ANTHROPIC_API_KEY: arm D is the shipped line, and that asks Claude whether a sentence stops halfway")
    from tyt.voice import ClaudeVoice
    bench.voice = ClaudeVoice()
    server = uvicorn.Server(uvicorn.Config(make_app(bench), host="127.0.0.1", port=a.port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    clip_url = (lambda name: f"{a.clip_base.rstrip('/')}/{name}") if a.clip_base else \
        (lambda name: f"https://{host}/r2/clip/{name}?k={bench.token}")
    restore = None
    try:
        # everything that can be checked without a call is checked before the first one
        for _ in range(60):
            try:
                if _get(f"https://{host}/r2/health") == b"ok":
                    break
            except Exception:
                pass
            time.sleep(1.5)
        else:
            sys.exit(f"https://{host}/r2/health does not answer: the tunnel does not reach port {a.port}. Nothing was called.")
        probe = st[0]
        body = b""
        for _ in range(3):                             # a fresh quick tunnel can stall on its first file
            try:
                body = _get(clip_url(probe["file"]), timeout=60)
                break
            except Exception:
                time.sleep(3.0)
        if hashlib.sha256(body).hexdigest()[:16] != probe["sha"]:
            sys.exit("the clip fetched through the public address is not the clip on disk. Nothing was called.")
        if not a.to.startswith("sip:"):
            numbers = client.incoming_phone_numbers.list(phone_number=a.to, limit=1)
            if not numbers:
                sys.exit("--to is not a number of this Twilio account. Nothing was called.")
            want = f"https://{host}/r2/voice"
            if numbers[0].voice_application_sid:
                sys.exit("the bench number is tied to a TwiML app; untie it first. Nothing was called.")
            if numbers[0].voice_url != want:
                if not a.set_voice_url:
                    sys.exit(f"the bench number's Voice URL is not {want} (POST). Set it, or pass --set-voice-url "
                             "to have this run set it and put the old one back. Nothing was called.")
                restore = (numbers[0].sid, numbers[0].voice_url, numbers[0].voice_method)
                client.incoming_phone_numbers(numbers[0].sid).update(voice_url=want, voice_method="POST")
        runner = Runner(client, bench, out, st, to=a.to, from_=a.from_ or a.to, clip_url=clip_url, fetch=fetch,
                        record=a.record, max_load=a.max_load, max_calls=max_calls)
        try:
            runner.run(plan, clips, resume=a.resume, limit=a.limit, redo_dropped=a.redo_dropped)
        except RuntimeError as e:
            print(f"Stopped: {e}")
    finally:
        if restore:
            client.incoming_phone_numbers(restore[0]).update(voice_url=restore[1] or "", voice_method=restore[2] or "POST")
        server.should_exit = True
        if proc:
            proc.terminate()
    print(f"Calls are in {out}. Next: python -m bench.bench_r2 analyse --stimuli {a.stimuli} --out {a.out}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("dry", help="the whole bench against a fake Relay")
    p.add_argument("--mutate", choices=sorted(D.MUTATIONS))
    p.add_argument("--small", action="store_true")
    p.add_argument("--seed", type=int, default=28)
    p.add_argument("--out")
    p.set_defaults(fn=cmd_dry)
    p = sub.add_parser("stimuli", help="build the clips (outside the repository)")
    p.add_argument("--sep", required=True, help="folder with manifest.json and clips_8k/")
    p.add_argument("--out", required=True)
    p.add_argument("--n", type=int, default=30)
    p.add_argument("--seed", type=int, default=28)
    p.set_defaults(fn=cmd_stimuli)
    p = sub.add_parser("plan", help="the calls of a run and their price")
    p.add_argument("--stimuli", required=True)
    p.add_argument("--pilot", action="store_true")
    p.add_argument("--seed", type=int, default=28)
    p.set_defaults(fn=cmd_plan)
    p = sub.add_parser("run", help="place the calls (costs money)")
    p.add_argument("--stimuli", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--to", required=True, help="the bench number, or sip:{run}@domain")
    p.add_argument("--from", dest="from_", help="caller id; default: the bench number")
    p.add_argument("--budget", type=float, required=True, help="most this run may cost, USD")
    p.add_argument("--public-host")
    p.add_argument("--tunnel", action="store_true", help="open a cloudflared quick tunnel")
    p.add_argument("--port", type=int, default=8090)
    p.add_argument("--clip-base", help="clips are already hosted here (default: served by this run)")
    p.add_argument("--record", choices=("caller", "answering"), default="caller", help="which leg Twilio records")
    p.add_argument("--set-voice-url", action="store_true", help="point the bench number at this run, restore after")
    p.add_argument("--pilot", action="store_true")
    p.add_argument("--limit", type=int, help="place at most this many calls")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--redo-dropped", action="store_true", help="with --resume: dial dropped rows once more")
    p.add_argument("--max-load", type=float, default=1.0, help="load per core above which no call is placed")
    p.add_argument("--seed", type=int, default=28)
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("analyse", help="read a run and write RESULTS.md next to it")
    p.add_argument("--stimuli", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_analyse)
    p = sub.add_parser("diagnose", help="where is a clip in a recording, second by second")
    p.add_argument("recording")
    p.add_argument("clips", nargs="+")
    p.set_defaults(fn=cmd_diagnose)
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
