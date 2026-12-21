"""Stimuli, the run plan and its price.

Audio never goes into the repository: SEP-28k labels are CC BY-NC 4.0 and the podcast
audio belongs to its owners. This module reads clips from a folder you point it at and
writes the bench clips to another folder you point it at.
"""
from __future__ import annotations

import hashlib
import json
import random
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from . import audio as A

# set -> arms that hear it
# L2 is secondary: pauses of 3-5 s, where Twilio's own model (not its 5-s limit) decides
SETS = {"S": "ABCD", "L2": "CD", "L6": "BCD", "L10": "CD", "F": "ABCD"}
EXTRA_S = {"L2": 2.0, "L6": 6.0, "L10": 10.0}
REPEAT_SET, REPEAT_CLIPS, REPEAT_TIMES, REPEAT_ARMS = "L6", 10, 2, "CD"

LEAD_S = 7.0                       # silence before the clip: the receptionist's greeting fits in it
TAIL_S = {"S": 3.0, "L2": 3.0, "L6": 3.0, "L10": 3.0, "F": 12.0}   # F waits out the 8-s "no reply" window
OVERHEAD_S = 15.0                  # dial, ring, recording ready, download (estimate until the pilot)

# Twilio US voice prices, USD per minute, price page read 20 Dec 2026
PRICE = {"outbound leg": 0.0140, "inbound leg": 0.0085, "ConversationRelay": 0.07, "recording": 0.0025}
NUMBER_PER_MONTH = 1.15

# Ten complete answers to "how can I help?". Two end on a function word on purpose
# ("... who it's for", "... whenever I can"): fluent people do that, and a rule that
# reads the last word must be allowed to fail on them.
F_TEXTS = [
    "Hi, I'd like to pick up a prescription for James Miller, please.",
    "Hello, I'm calling to check whether my prescription is ready.",
    "Good morning. I need to order a repeat prescription.",
    "Hi there, could you tell me what time you close today?",
    "I'm calling about a prescription my doctor sent over yesterday.",
    "Hi, I ran out of my tablets and I need some more.",
    "Hello, there's a prescription waiting and I'm not sure who it's for.",
    "Hi, I wanted to ask if you have my inhaler in stock.",
    "I need to pick up a prescription, today or tomorrow, whenever I can.",
    "Morning. My name's Sarah Collins and I have a prescription to collect.",
]
F_VOICES = (("a", "Samantha"), ("b", "Daniel"))      # macOS `say` voices


# ------------------------------------------------------------------------ plan
def build_plan(stimuli: List[dict], seed: int = 28, pilot: bool = False) -> List[dict]:
    """Every call of the run, in order. Clips are shuffled; the arms of one clip run
    back to back in random order, so drift in the network hits all arms alike."""
    rng = random.Random(seed)
    by_set: Dict[str, List[dict]] = {k: [] for k in SETS}
    for s in stimuli:
        by_set[s["set"]].append(s)
    if pilot:                                         # 3 clips per set, same bases in S and every L set
        bases = sorted({s["base"] for s in by_set["S"]})[:3]
        for k in ("S", *EXTRA_S):
            by_set[k] = [s for s in by_set[k] if s["base"] in bases]
        by_set["F"] = by_set["F"][:3]
    units = [(s, SETS[k], 0) for k in SETS for s in by_set[k]]
    if not pilot:
        again = sorted(by_set[REPEAT_SET], key=lambda s: s["id"])
        rng.shuffle(again)
        units += [(s, REPEAT_ARMS, r) for s in again[:REPEAT_CLIPS] for r in range(1, REPEAT_TIMES + 1)]
    rng.shuffle(units)
    plan = []
    for s, arms, rep in units:
        order = list(arms)
        rng.shuffle(order)
        for arm in order:
            plan.append({"run": f"r{len(plan) + 1:04d}", "clip": s["id"], "set": s["set"], "arm": arm, "rep": rep,
                         "lead_s": LEAD_S, "tail_s": TAIL_S[s["set"]]})
    return plan


def cost(plan: List[dict], stimuli: List[dict]) -> dict:
    """Price and time of a live run. Twilio's price page gives per-minute prices and
    does not say how a part of a minute is billed, so both readings are printed."""
    dur = {s["id"]: float(s["dur_s"]) for s in stimuli}
    secs = [p["lead_s"] + dur[p["clip"]] + p["tail_s"] for p in plan]
    per_min = sum(PRICE.values())
    return {
        "calls": len(plan),
        "call_s_min": round(min(secs), 1), "call_s_max": round(max(secs), 1),
        "usd_per_started_minute": round(sum(-(-s // 60) for s in secs) * per_min, 2),
        "usd_per_second": round(sum(secs) / 60.0 * per_min, 2),
        "usd_per_minute_all_parts": round(per_min, 4),
        "hours": round(sum(s + OVERHEAD_S for s in secs) / 3600.0, 1),
        "recordings_mb": round(sum(secs) * 8000 * 2 * 2 / 1e6),
    }


# --------------------------------------------------------------- real stimuli
def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def eligible(clip_path: Path, block: A.Span) -> Optional[dict]:
    """Can this window be used? Decided from the sound alone, never from a transcript
    or from how any arm did on it: the clip must be loud enough to find in a recording,
    and the speaker must pause inside the labelled block and speak again after it."""
    rate, ch = A.read_wav(str(clip_path))
    env = A.envelope(ch[0], rate)
    if A._pct(env, 0.95) < 400.0:
        return None
    gap = A.block_pause(env, block)
    if gap is None or gap[1] - gap[0] < 0.25:
        return None
    return {"pause": [round(gap[0], 2), round(gap[1], 2)], "dur_s": round(len(ch[0]) / rate, 2)}


def build_blocks(sep_dir: Path, out_dir: Path, n: int = 30, seed: int = 28) -> List[dict]:
    """S: n SEP-28k windows spread over the episodes. L2, L6, L10: the same windows
    with the pause inside the block made 2, 6 and 10 s longer."""
    manifest = json.loads((sep_dir / "manifest.json").read_text())
    rng = random.Random(seed)
    by_episode: Dict[str, List[dict]] = {}
    for m in sorted(manifest, key=lambda m: m["file"]):
        by_episode.setdefault(f'{m["show"]}_{m["episode"]}', []).append(m)
    for v in by_episode.values():
        rng.shuffle(v)
    picked: List[tuple] = []
    while len(picked) < n and any(by_episode.values()):
        for ep in sorted(by_episode):                 # one from each episode in turn
            while by_episode[ep] and len(picked) < n:
                m = by_episode[ep].pop()
                block = (m["block_at_s"], m["block_at_s"] + 3.0)
                ok = eligible(sep_dir / "clips_8k" / m["file"], block)
                if ok:
                    picked.append((m, ok))
                    break
    out_dir.mkdir(parents=True, exist_ok=True)
    stimuli = []
    for i, (m, ok) in enumerate(picked, 1):
        src = sep_dir / "clips_8k" / m["file"]
        rate, ch = A.read_wav(str(src))
        base = f"S-{i:02d}"
        # 16-bit PCM: the one WAV flavour every player takes; mu-law inside a WAV is not promised by <Play>
        A.write_wav(str(out_dir / f"{base}.wav"), rate, [ch[0]])
        stimuli.append({"id": base, "set": "S", "base": base, "file": f"{base}.wav", "dur_s": ok["dur_s"],
                        "source": m["file"], "block_votes": m["block_votes"], "pause": ok["pause"],
                        "sha": _sha(out_dir / f"{base}.wav")})
        at = round((ok["pause"][0] + ok["pause"][1]) / 2.0, 2)
        for name, extra in EXTRA_S.items():
            sid = f"{name}-{i:02d}"
            A.write_wav(str(out_dir / f"{sid}.wav"), rate, [A.stretch_at(ch[0], rate, at, extra, seed=i)])
            stimuli.append({"id": sid, "set": name, "base": base, "file": f"{sid}.wav",
                            "dur_s": round(ok["dur_s"] + extra, 2), "source": m["file"],
                            "splice_at": at, "extra_s": extra, "sha": _sha(out_dir / f"{sid}.wav")})
    return stimuli


def build_fluent(out_dir: Path) -> List[dict]:
    """F: the ten answers in two synthetic voices, 8 kHz mono like the SEP-28k windows.
    Needs macOS `say` and `ffmpeg`; nothing leaves this machine."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stimuli = []
    for i, text in enumerate(F_TEXTS, 1):
        for tag, voice in F_VOICES:
            sid = f"F-{i:02d}{tag}"
            aiff, wav = out_dir / f"{sid}.aiff", out_dir / f"{sid}.wav"
            subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(aiff), "-ar", "8000", "-ac", "1",
                            "-c:a", "pcm_s16le", str(wav)], check=True)
            aiff.unlink()                             # the intermediate file this function just made
            rate, ch = A.read_wav(str(wav))
            stimuli.append({"id": sid, "set": "F", "base": sid, "file": f"{sid}.wav", "text": text, "voice": voice,
                            "dur_s": round(len(ch[0]) / rate, 2), "sha": _sha(wav)})
    return stimuli
