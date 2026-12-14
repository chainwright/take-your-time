"""Latency + fallback rate of ClaudeVoice per model (no phone). Usage: ANTHROPIC_API_KEY=... python bench/voice_latency.py MODEL [N]"""
import asyncio, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tyt.voice import ClaudeVoice, Ctx

CASES = [
    Ctx(line="Thanks for calling Riverside Dental. How can I help you today?", place="dentist", caller=""),
    Ctx(line="Can I take your full name, please?", place="dentist", caller="I'd like to b-b-book a cleaning", manner="busy"),
    Ctx(line="So that's the 3rd of March, 1985 — is that right?", must_keep="the 3rd of March, 1985", place="dentist", caller="My birthday is the third of March eighty-five"),
    Ctx(line="We have Tuesday at ten or Thursday at two. Which works?", place="dentist", caller="Do you take walk-ins?", manner="neutral"),
    Ctx(line="Great, you're booked. Anything else?", place="pizza", caller="", manner="warm"),
]

async def main(model, n):
    os.environ["TYT_MODEL"] = model
    v = ClaudeVoice()
    rows = []
    for i in range(n):
        c = CASES[i % len(CASES)]
        t = time.perf_counter(); out = await v.say(c); dt = time.perf_counter() - t
        rows.append({"model": model, "i": i, "secs": round(dt, 2), "fallback": out == c.line, "out": out})
    lat = sorted(r["secs"] for r in rows)
    print(json.dumps({"model": model, "n": n, "p50": lat[len(lat)//2], "p90": lat[int(len(lat)*0.9)-1 if n>1 else 0],
                      "max": lat[-1], "fallbacks": sum(r["fallback"] for r in rows)}))
    with open(os.path.join(os.path.dirname(__file__), "voice_latency_runs.jsonl"), "a") as f:
        for r in rows: f.write(json.dumps(r) + "\n")

asyncio.run(main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 10))
