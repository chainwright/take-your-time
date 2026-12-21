"""Read a bench run: recordings for time, the server log for what cannot be heard.

One row per call. A row counts only if it passes the gates in bench/PLAN_R2.md; a
dropped row keeps its reasons. The verdict rules are the ones written in the plan before
any call was made.
"""
from __future__ import annotations

import difflib
import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from tyt.normalize import tokens

from . import audio as A
from .arms import ARMS, echo_mismatch


@dataclass
class Rules:
    # gates (the two marked "pilot" in the plan may be tuned once, before the main run)
    # A whole clip scores 0.96+ (all 140 bench clips through mu-law and noise) and 0.88+
    # in a real call where a browser played it; a clip that is not there scores up to 0.80.
    min_score: float = 0.85           # clip found in the caller channel
    min_slice: float = 0.6            # every second of the clip that has speech (whole: 0.89+)
    quiet_before_s: float = 0.5       # the line is silent this long before the caller speaks
    max_load_per_core: float = 1.0
    max_handle_ms: float = 250.0
    min_valid_share: float = 0.8
    # metrics
    false_hold_s: float = 8.0
    edge_s: float = 0.2               # a line sound this close to the clip's ends is not a cut
    # verdict
    min_drop_pp: float = 15.0
    alpha: float = 0.05
    max_gap_cost_s: float = 0.5
    max_false_hold_extra: float = 0.10
    min_exercised_share: float = 1.0 / 6.0     # 10 of D's 60 long-block rows
    repeat_flip_share: float = 0.15


# ------------------------------------------------------------------- one call
def _merge(sp: Sequence[A.Span], gap: float = 0.7) -> List[List[float]]:
    out: List[List[float]] = []
    for s, e in sp:
        if out and s - out[-1][1] < gap:
            out[-1][1] = e
        else:
            out.append([s, e])
    return out


def _word_time(i: int, n: int, clip_spans: Sequence[A.Span]) -> float:
    """Roughly when word i of n is said: words spread evenly over the voiced time."""
    voiced = sum(e - s for s, e in clip_spans)
    want = voiced * (i + 0.5) / max(1, n)
    for s, e in clip_spans:
        if want <= e - s:
            return s + want
        want -= e - s
    return clip_spans[-1][1] if clip_spans else 0.0


def lost_words(text: str, answered: str, finals: str, partials: str, slices: Sequence[Tuple[float, float]],
               clip_spans: Sequence[A.Span], min_slice: float) -> List[dict]:
    """Words of the known text that are not in the turn the line answered, each with
    the first place it went missing."""
    known, got = tokens(text), tokens(answered)
    kept = set()
    for blk in difflib.SequenceMatcher(a=known, b=got, autojunk=False).get_matching_blocks():
        kept.update(range(blk.a, blk.a + blk.size))
    in_final, in_any = set(tokens(finals)), set(tokens(finals)) | set(tokens(partials))
    out = []
    for i, w in enumerate(known):
        if i in kept:
            continue
        t = _word_time(i, len(known), clip_spans)
        score = next((sc for t0, sc in slices if t0 <= t < t0 + 1.0), None)
        if score is not None and score < min_slice:
            why = "did not reach Twilio"                 # that second of the clip is not in the recording
        elif w not in in_any:
            why = "reached Twilio, not transcribed"
        elif w not in in_final:
            why = "in a partial prompt only"             # Relay showed it, then never closed the turn with it
        else:
            why = "transcribed, not answered by us"      # in a finished turn; the line held or dropped it
        out.append({"word": w, "at_s": round(t, 2), "why": why})
    return out


def settings_echo(events: Sequence[dict], before_t: float) -> Dict[str, str]:
    """The settings Relay reports before the first prompt. Live Relay nests them under
    "session" (seen 21 Dec 2026); the fake Relay sends them flat. Both are read."""
    echo: Dict[str, str] = {}
    for e in events:
        if e.get("in") == "info" and isinstance(e.get("info"), dict) and e["t"] <= before_t:
            info = e["info"]
            echo.update(info["session"] if isinstance(info.get("session"), dict) else info)
    return echo


def analyse_row(row: dict, events: Sequence[dict], rec: Optional[Tuple[int, Sequence[Sequence[int]]]],
                clip: Tuple[int, Sequence[int]], stim: dict, rules: Optional[Rules] = None) -> dict:
    rules = rules or Rules()
    out = {k: row.get(k) for k in ("run", "clip", "set", "arm", "rep")}
    drop: List[str] = []
    arm = ARMS[row["arm"]]

    # ---- what the log says
    if row.get("status") != "completed":
        drop.append(f"8 call status {row.get('status')}")
    for e in events:
        if e.get("in") == "error":
            drop.append(f"8 Relay error: {e.get('error')}")
    cores = row.get("cores") or 1
    for k in ("load_start", "load_end"):
        v = row.get(k)
        if v is None:
            drop.append(f"6 {k} not recorded")
        elif v / cores > rules.max_load_per_core:
            drop.append(f"6 {k} {v / cores:.2f} per core")
    prompts = [e for e in events if e.get("in") == "prompt"]
    first_prompt_t = prompts[0]["t"] if prompts else float("inf")
    for bad in echo_mismatch(arm, settings_echo(events, first_prompt_t)):
        drop.append(f"5 settings echo, {bad}")
    setup = [e for e in events if e.get("in") == "setup"]
    if not setup:
        drop.append("4 no setup in the server log")
    elif not setup[0].get("started_in_call"):
        drop.append(f"4 call opened in stage {setup[0].get('stage')}, not at the receptionist")
    wrong = sorted({e.get("stage") for e in prompts if e.get("stage") != "call"})
    if wrong:
        drop.append(f"4 caller heard in stage {'/'.join(map(str, wrong))}")
    slow = [e["ms"] for e in prompts if e.get("last") and e.get("ms", 0.0) > rules.max_handle_ms]
    if slow:
        drop.append(f"7 server took {max(slow):.0f} ms on a finished turn")
    held = max([e.get("held", 0) for e in events] or [0])
    turns = [e["turn"] for e in events if "turn" in e]
    out.update({"prompts": len(prompts), "finals": sum(1 for e in prompts if e.get("last")),
                "held": held, "exercised": bool(arm.layer and held > 0), "turns": len(turns)})

    # ---- what the recording says
    if rec is None or len(rec[1]) != 2:
        drop.append("1 no two-channel recording")
        out.update({"valid": False, "drop": drop})
        return out
    rate, channels = rec
    envs = [A.envelope(ch, rate) for ch in channels]
    cenv = A.envelope(clip[1], clip[0])
    cspans = A.spans(cenv)
    hits = [A.find_clip(e, cenv) for e in envs]
    caller = 0 if hits[0][1] >= hits[1][1] else 1
    at, score = hits[caller]
    out.update({"caller_channel": caller, "clip_at": round(at, 2), "clip_score": round(score, 2),
                "other_score": round(hits[1 - caller][1], 2), "rec_s": round(len(channels[0]) / rate, 2)})
    slices = A.slice_scores(envs[caller], cenv, at, cspans)
    missing = [f"{t0:.0f}s" for t0, sc in slices if sc < rules.min_slice]
    if not cspans or len(missing) == len(slices) or (score < rules.min_score and not missing):
        drop.append(f"2 clip not found in the recording (best match {score:.2f}, other channel {hits[1 - caller][1]:.2f})")
    elif missing:
        drop.append(f"2 clip not whole in the recording: second {', '.join(missing)} missing (match {score:.2f})")
    clip_s = len(clip[1]) / clip[0]
    stray = [(a, b) for a, b in A.spans(envs[caller]) if b < at - 0.3 or a > at + clip_s + 0.3]
    if stray and not any(d.startswith("2") for d in drop):
        drop.append(f"2 sound in the caller channel outside the clip, at {stray[0][0]:.1f} s")
    first = at + (cspans[0][0] if cspans else 0.0)
    last = at + (cspans[-1][1] if cspans else 0.0)
    out.update({"speech_first": round(first, 2), "speech_last": round(last, 2)})

    segs = _merge(A.spans(envs[1 - caller]))
    before = [s for s in segs if s[0] < first]
    after = [s for s in segs if s[0] >= first]
    if not before:
        drop.append("3 no greeting on the line before the caller")
    elif before[-1][1] > first - rules.quiet_before_s:
        drop.append("3 the line was still speaking when the caller started")

    # which sound was a reply and which a silence nudge: the log knows, the recording does not
    said = [e for e in events if e.get("out") == "text"]
    labelled = []
    if before and said:
        shift = before[0][0] - said[0]["t"]            # first sound on the line = first text we sent
        for s in after:
            near = min(said[1:], key=lambda e: abs(e["t"] + shift - s[0]), default=None)
            kind = "unmatched"
            if near is not None and abs(near["t"] + shift - s[0]) <= 1.5:
                # a tick may answer a turn (one the session decided on its own clock); only a
                # tick that took no turn is a nudge. Logs without `reply` predate that.
                kind = "nudge" if near.get("tick") and not near.get("reply", False) else "reply"
            labelled.append((s[0], s[1], kind))
    else:
        labelled = [(s[0], s[1], "unmatched") for s in after]
    inside = [x for x in labelled if first + rules.edge_s <= x[0] < last - rules.edge_s]
    cut_reply = [x for x in inside if x[2] != "nudge"]      # a sound we cannot place counts as a reply
    out.update({"line_sounds": [(round(a, 2), round(b, 2), k) for a, b, k in labelled],
                "cut_any": bool(inside), "cut_reply": bool(cut_reply),
                "cut_at_s": round(cut_reply[0][0] - at, 2) if cut_reply else None,
                "unmatched": sum(1 for x in labelled if x[2] == "unmatched")})

    if stim.get("set") == "F":
        replies = [x for x in labelled if x[2] != "nudge" and x[0] >= last - rules.edge_s]
        covered = len(channels[0]) / rate >= last + rules.false_hold_s
        if not covered:
            drop.append(f"1 recording ends before the {rules.false_hold_s:.0f}-s reply window")
        gap = replies[0][0] - last if replies else None
        out.update({"gap_s": round(gap, 2) if gap is not None else None,
                    "false_hold": bool(not cut_reply and (gap is None or gap > rules.false_hold_s))})
        if stim.get("text"):
            lost = lost_words(stim["text"], " ".join(turns), " ".join(e.get("text") or "" for e in prompts if e.get("last")),
                              " ".join(e.get("text") or "" for e in prompts), slices, cspans, rules.min_slice)
            out.update({"words": len(tokens(stim["text"])), "lost": lost})
    out.update({"valid": not drop, "drop": drop})
    return out


# ---------------------------------------------------------------- the whole run
def mcnemar(b: int, c: int) -> float:
    """Exact one-sided p: b pairs went our way, c the other way."""
    n = b + c
    if n == 0:
        return 1.0
    return sum(math.comb(n, k) for k in range(b, n + 1)) / 2.0 ** n


def _pct(x: int, n: int) -> Optional[float]:
    return round(100.0 * x / n, 1) if n else None


def _quant(v: Sequence[float], q: float) -> Optional[float]:
    if not v:
        return None
    s = sorted(v)
    return round(s[min(len(s) - 1, int(math.ceil(q * len(s))) - 1 if q > 0 else 0)], 2)


def _median(v: Sequence[float]) -> Optional[float]:
    if not v:
        return None
    s = sorted(v)
    m = len(s) // 2
    return round(s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2.0, 2)


def pairs(rows: Sequence[dict], sets: Sequence[str], a: str, b: str, key: str = "cut_reply") -> dict:
    """Same clip in arm a and arm b, both rows valid, first run of the clip only."""
    by = {(r["clip"], r["arm"]): r for r in rows if r.get("valid") and not r.get("rep") and r["set"] in sets}
    clips = sorted({c for c, arm in by if arm == a} & {c for c, arm in by if arm == b})
    only_a = sum(1 for c in clips if by[(c, a)][key] and not by[(c, b)][key])
    only_b = sum(1 for c in clips if by[(c, b)][key] and not by[(c, a)][key])
    both = sum(1 for c in clips if by[(c, a)][key] and by[(c, b)][key])
    n = len(clips)
    return {"sets": list(sets), "a": a, "b": b, "pairs": n, "a_rate": _pct(only_a + both, n), "b_rate": _pct(only_b + both, n),
            "only_a": only_a, "only_b": only_b, "drop_pp": round(100.0 * (only_a - only_b) / n, 1) if n else None,
            "p": round(mcnemar(only_a, only_b), 4)}


def settle_channel(rows: Sequence[dict]) -> Optional[int]:
    """Twilio puts the caller in the same channel on every call of a run. Each row found
    its clip on its own; a row that found it in the other channel matched the line's
    voice, not the clip, and does not count. Decided per run, not per row, so that what
    the line said in one call cannot change whether that call counts."""
    votes = [r["caller_channel"] for r in rows if r.get("caller_channel") is not None]
    if not votes:
        return None
    channel = 1 if 2 * sum(votes) > len(votes) else 0
    for r in rows:
        if r.get("caller_channel") not in (None, channel) and not any(d.startswith("2 clip in") for d in r["drop"]):
            r["drop"].append(f"2 clip in channel {r['caller_channel']}, the run's caller is channel {channel}")
            r["valid"] = False
    return channel


def summarise(rows: Sequence[dict], rules: Optional[Rules] = None) -> dict:
    rules = rules or Rules()
    channel = settle_channel(rows)
    cells = {}
    for s in sorted({r["set"] for r in rows}):
        for arm in sorted({r["arm"] for r in rows if r["set"] == s}):
            mine = [r for r in rows if r["set"] == s and r["arm"] == arm and not r.get("rep")]
            ok = [r for r in mine if r.get("valid")]
            reasons: Dict[str, int] = {}
            for r in mine:
                for g in sorted({d.split(" ")[0] for d in r.get("drop", [])}):
                    reasons[g] = reasons.get(g, 0) + 1
            cell = {"rows": len(mine), "valid": len(ok), "dropped_by_gate": reasons,
                    "cut_reply_pct": _pct(sum(r["cut_reply"] for r in ok), len(ok)),
                    "cut_any_pct": _pct(sum(r["cut_any"] for r in ok), len(ok)),
                    "held_rows": sum(1 for r in ok if r.get("held")), "no_prompt_rows": sum(1 for r in ok if not r["prompts"]),
                    "unmatched_sounds": sum(r.get("unmatched", 0) for r in ok)}
            if s == "F":
                gaps = [r["gap_s"] for r in ok if r.get("gap_s") is not None and not r["cut_reply"]]
                words = sum(r.get("words", 0) for r in ok)
                why: Dict[str, int] = {}
                for r in ok:
                    for w in r.get("lost", []):
                        why[w["why"]] = why.get(w["why"], 0) + 1
                cell.update({"gap_median_s": _median(gaps), "gap_p90_s": _quant(gaps, 0.9), "gap_max_s": max(gaps) if gaps else None,
                             "false_hold_pct": _pct(sum(r["false_hold"] for r in ok), len(ok)),
                             "words": words, "lost_words": why})
            cells[f"{s}/{arm}"] = cell

    long_sets = [s for s in ("L6", "L10") if any(r["set"] == s for r in rows)]
    main = pairs(rows, long_sets, "C", "D")
    out = {"caller_channel": channel, "cells": cells, "main": main,
           "S_C_vs_D": pairs(rows, ["S"], "C", "D"), "S_B_vs_C": pairs(rows, ["S"], "B", "C"),
           "L6_B_vs_C": pairs(rows, ["L6"], "B", "C"), "L2_C_vs_D": pairs(rows, ["L2"], "C", "D"), "S_A_vs_B": pairs(rows, ["S"], "A", "B")}

    # the same clip and arm, called again: does the answer change?
    groups: Dict[tuple, List[bool]] = {}
    for r in rows:
        if r.get("valid") and r["set"] == "L6" and r["arm"] in "CD":
            groups.setdefault((r["clip"], r["arm"]), []).append(bool(r["cut_reply"]))
    rep = [v for v in groups.values() if len(v) > 1]
    flips = sum(1 for v in rep if len(set(v)) > 1)
    out["repeat"] = {"groups": len(rep), "changed": flips, "share": round(flips / len(rep), 3) if rep else None,
                     "noisy": bool(rep) and flips / len(rep) > rules.repeat_flip_share}

    # cost on fluent speech
    f = {(r["clip"], r["arm"]): r for r in rows if r.get("valid") and r["set"] == "F" and not r.get("rep")}
    both = sorted({c for c, a in f if a == "C"} & {c for c, a in f if a == "D"})
    extra_hold = sum(1 for c in both if f[(c, "D")]["false_hold"] and not f[(c, "C")]["false_hold"])
    gc, gd = cells.get("F/C", {}).get("gap_median_s"), cells.get("F/D", {}).get("gap_median_s")
    gb = cells.get("F/B", {}).get("gap_median_s")
    out["cost"] = {"pairs": len(both), "d_holds_where_c_replied": extra_hold,
                   "d_holds_share": round(extra_hold / len(both), 3) if both else None,
                   "gap_median_C": gc, "gap_median_D": gd, "gap_median_B": gb,
                   "d_minus_c_s": round(gd - gc, 2) if gc is not None and gd is not None else None,
                   "c_minus_b_s": round(gc - gb, 2) if gc is not None and gb is not None else None}

    d_long = [r for r in rows if r.get("valid") and r["arm"] == "D" and r["set"] in long_sets and not r.get("rep")]
    exercised = sum(1 for r in d_long if r.get("exercised"))
    out["layer"] = {"d_long_rows": len(d_long), "held_a_turn": exercised}

    # ---- verdict, in the order the plan gives
    why: List[str] = []
    thin = [k for k, c in cells.items() if c["rows"] and c["valid"] / c["rows"] < rules.min_valid_share]
    if thin or not cells:
        verdict = "no verdict"
        why.append("fewer than %d%% of rows count in: %s" % (round(rules.min_valid_share * 100), ", ".join(thin) or "every cell"))
    elif not d_long or exercised < math.ceil(len(d_long) * rules.min_exercised_share):
        verdict = "not tested"
        why.append(f"the floor holder held a turn in {exercised} of {len(d_long)} long-block rows of arm D; "
                   "D and C ran the same code path")
    else:
        bad = []
        if main["drop_pp"] is None or main["drop_pp"] < rules.min_drop_pp or main["p"] >= rules.alpha:
            bad.append(f"no benefit: on {main['pairs']} long-block pairs C is cut into {main['a_rate']}%, "
                       f"D {main['b_rate']}% (difference {main['drop_pp']} points, p {_p(main['p'])})")
        c = out["cost"]
        if c["d_minus_c_s"] is not None and c["d_minus_c_s"] > rules.max_gap_cost_s:
            bad.append(f"too costly: a fluent caller waits {c['d_minus_c_s']} s longer in D than in C (median)")
        if c["d_holds_share"] is not None and c["d_holds_share"] > rules.max_false_hold_extra:
            bad.append(f"too costly: D left {c['d_holds_where_c_replied']} of {c['pairs']} complete answers "
                       f"without a reply for {rules.false_hold_s:.0f} s where C replied")
        verdict = "not better" if bad else "better"
        why = bad or [f"on {main['pairs']} long-block pairs C is cut into {main['a_rate']}%, D {main['b_rate']}% "
                      f"(difference {main['drop_pp']} points, p {_p(main['p'])}); fluent cost within the limits"]
    out.update({"verdict": verdict, "why": why})
    return out


# --------------------------------------------------------------------- report
def _cell(v) -> str:
    return "-" if v is None else str(v)


def _p(p: float) -> str:
    return "< 0.0001" if p < 0.0001 else f"= {p}"


def report(summary: dict, title: str, note: str = "") -> str:
    L = [f"# {title}", ""]
    if note:
        L += [note, ""]
    L += [f"**Verdict: {summary['verdict']}.** " + " ".join(summary["why"]), ""]
    L += ["## Blocks: does the line talk over the caller?", "",
          "| set | arm | rows | count | cut by a reply | any line sound | rows where a turn was held | dropped by gate |",
          "|---|---|---|---|---|---|---|---|"]
    for k, c in summary["cells"].items():
        s, arm = k.split("/")
        if s == "F":
            continue
        gates = ", ".join(f"gate {g}: {n}" for g, n in sorted(c["dropped_by_gate"].items())) or "-"
        L.append(f"| {s} | {arm} {ARMS[arm].name} | {c['rows']} | {c['valid']} | {_cell(c['cut_reply_pct'])}% | "
                 f"{_cell(c['cut_any_pct'])}% | {c['held_rows']} | {gates} |")
    L += ["", "## Fluent answers: what does the patience cost?", "",
          "| arm | rows | count | cut by a reply | gap median, s | gap p90, s | gap max, s | no reply in 8 s | lost words |",
          "|---|---|---|---|---|---|---|---|---|"]
    for k, c in summary["cells"].items():
        s, arm = k.split("/")
        if s != "F":
            continue
        lost = "; ".join(f"{w}: {n}" for w, n in sorted(c["lost_words"].items())) or "none"
        L.append(f"| {arm} {ARMS[arm].name} | {c['rows']} | {c['valid']} | {_cell(c['cut_reply_pct'])}% | {_cell(c['gap_median_s'])} | "
                 f"{_cell(c['gap_p90_s'])} | {_cell(c['gap_max_s'])} | {_cell(c['false_hold_pct'])}% | {lost} of {c['words']} |")
    L += ["", "## Paired comparisons (same clip, both rows count)", "",
          "| question | pairs | first arm cut | second arm cut | only first | only second | difference, points | one-sided p |",
          "|---|---|---|---|---|---|---|---|"]
    for name, label in (("main", "long blocks (+6 s, +10 s), C vs D (the claim)"), ("S_C_vs_D", "natural blocks, C vs D"),
                        ("L2_C_vs_D", "blocks made 2 s longer, C vs D"),
                        ("S_B_vs_C", "natural blocks, B vs C"), ("L6_B_vs_C", "6-s blocks, B vs C"),
                        ("S_A_vs_B", "natural blocks, A vs B")):
        p = summary[name]
        L.append(f"| {label} | {p['pairs']} | {_cell(p['a_rate'])}% | {_cell(p['b_rate'])}% | {p['only_a']} | {p['only_b']} | "
                 f"{_cell(p['drop_pp'])} | {_p(p['p']).lstrip('= ')} |")
    s = summary["S_C_vs_D"]
    if s["pairs"] and s["only_a"] == s["only_b"] == 0:
        L += ["", "On natural 3-s blocks the floor holder adds nothing over Twilio's maximum settings."]
    c, lay, rep = summary["cost"], summary["layer"], summary["repeat"]
    L += ["", f"Layer: the floor holder held a turn in {lay['held_a_turn']} of {lay['d_long_rows']} long-block rows of arm D.",
          f"Fluent cost: median gap B {_cell(c['gap_median_B'])} s, C {_cell(c['gap_median_C'])} s, D {_cell(c['gap_median_D'])} s; "
          f"D left {c['d_holds_where_c_replied']} of {c['pairs']} complete answers unanswered for 8 s where C replied."]
    if rep["groups"]:
        L.append(f"Repeat calls: {rep['changed']} of {rep['groups']} clip-and-arm groups changed their answer"
                 + (" - single-call rows are noisy." if rep["noisy"] else "."))
    return "\n".join(L) + "\n"
