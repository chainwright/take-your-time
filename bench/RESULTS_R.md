# Bench R: real stammered speech through a real phone call (14.12.2026) — WITHDRAWN

**Withdrawn 21.12.2026.** The clips started about 12 s into each call, while the call was still at the menu, so neither column measures our floor holder: the "ours" 0/30 is Relay's own turn detection with our settings, and the baseline had it switched off. The numbers below are kept only as the record of that run. A fair run is being rebuilt.

30 SEP-28k windows (8 s each, a 3-s span labelled "Block" by 2–3 of 3 annotators; every 7th window → all 4 episodes), played by a calling leg from our Twilio number into our live Take Your Time line (ConversationRelay, Deepgram STT). Same clips, same order, two runs:
- **baseline** — Relay's own turn-taking (TYT_RELAY_DEFAULTS=1) and the plain rule "answer every finished turn";
- **ours** — our Relay settings (turnDetection, eotThreshold 0.9, turnMinSilence 2000, speechTimeout 5000, partial prompts) + the floor holder.

| | baseline | ours |
|---|---|---|
| Relay ended the caller's turn inside the labelled block | **20/30** | **0/30** |
| the line spoke inside the block | **20/30** | **0/30** |
| turn ends per call (one clip = one turn) | 1–3 (16 calls: 2, 5 calls: 3) | exactly 1 in all 30 |
| first turn end after call setup (clip plays 12–20 s) | median 17.0 s | median 25.6 s |

Reading:
- With Relay defaults, two out of three real blocks were cut: the line would have started answering mid-word. With ours, none.
- The price is patience: our first reply comes about 4–6 s after the caller's speech ends (clip end ≈ 20 s). That is the design (STAMMA: "wait"), but it is also the number to watch for fluent callers.
- Limits: 30 clips, podcast speakers (not phone callers), alignment ±0.5 s, one STT provider. Per-clip rows: RESULTS_R_base.md, RESULTS_R_ours.md. Raw: logs/tyt_bench_{base,ours}.jsonl (outside the repo), runs_r_{base,ours}.jsonl.
- Data fix the same day: 130/207 clips had been empty stubs (partial episode downloads); all 207 re-cut before these runs (sep28k/OFFLINE_2026-12-11.md).
