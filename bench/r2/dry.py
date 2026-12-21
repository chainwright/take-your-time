"""The dry run: the whole bench with a fake Relay in place of Twilio.

Same plan builder, same ArmCall, same analysis as a live run. Its numbers describe the
fake's end-of-turn model, not Twilio; the point is that the bench measures what it says.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Tuple

from . import fake
from .analyse import Rules, analyse_row, summarise
from .stimuli import build_plan

# Ways to break the run on purpose. The analysis has to notice each one.
MUTATIONS = {
    "clip-in-menu": "v1's mistake: no key presses, the clip plays 12 s into the menu",
    "layer-off": "arm D runs without the floor holder",
    "half-clip": "the second half of every clip never reaches Twilio",
    "busy-machine": "load is over the limit on every call",
}


def run(n_blocks: int = 30, n_fluent: int = 10, seed: int = 28, mutate: Optional[str] = None, pilot: bool = False,
        rules: Optional[Rules] = None, progress: Optional[Callable[[int, int], None]] = None,
        keep: Optional[Callable[[dict, fake.Sim, fake.Script], None]] = None) -> Tuple[List[dict], dict]:
    if mutate is not None and mutate not in MUTATIONS:
        raise ValueError(f"unknown mutation {mutate}")
    scripts: Dict[str, fake.Script] = fake.dry_scripts(n_blocks, n_fluent, seed)
    plan = build_plan([s.stimulus() for s in scripts.values()], seed=seed, pilot=pilot)
    clips = {}
    rows = []
    for i, p in enumerate(plan):
        sc = scripts[p["clip"]]
        kw = {"lead_s": p["lead_s"], "tail_s": p["tail_s"], "rep": p["rep"]}
        if mutate == "clip-in-menu":
            kw.update({"fast_forward": False, "lead_s": 12.0})
        if mutate == "layer-off":
            kw["layer"] = False
        if mutate == "half-clip":
            kw["faults"] = fake.Faults(drop_audio=(sc.dur_s / 2.0, sc.dur_s))
        if mutate == "busy-machine":
            kw["faults"] = fake.Faults(load_per_core=2.9)
        sim = fake.simulate(p["arm"], sc, p["run"], **kw)
        if sc.id not in clips:
            clips[sc.id] = fake.clip_audio(sc)
        rows.append(analyse_row(sim.row, sim.events, (fake.RATE, sim.channels), (fake.RATE, clips[sc.id]),
                                sc.stimulus(), rules))
        if keep:
            keep(p, sim, sc)
        if progress:
            progress(i + 1, len(plan))
    return rows, summarise(rows, rules)
