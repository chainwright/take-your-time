"""HTTP + WebSocket server for Twilio ConversationRelay.

POST /voice  -> TwiML that connects the call to our WebSocket.
WS   /relay  -> ConversationRelay messages <-> Session.

Env: PUBLIC_HOST (e.g. tyt.example.com), TWILIO_AUTH_TOKEN (request signature
check; skipped only when TYT_DEV=1).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from xml.sax.saxutils import quoteattr

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect

from .session import INTRO, Session
from .voice import ClaudeVoice, Ctx

log = logging.getLogger("tyt")
app = FastAPI()
if os.environ.get("TYT_VOICE", "claude") == "claude" and os.environ.get("TYT_DEV") != "1":
    app.state.voice = ClaudeVoice()


def twiml(host: str) -> str:
    attrs = {
        "url": f"wss://{host}/relay",
        "welcomeGreeting": INTRO,
        "welcomeGreetingInterruptible": "dtmf",
        "interruptible": "any",
        "dtmfDetection": "true",
        "partialPrompts": "false",
        # Longest patience Relay allows; our floor holder covers the rest.
        # turnMinSilence only applies with turnDetection on (Relay noun docs).
        "turnDetection": "true",
        "eotThreshold": "0.9",
        "turnMinSilence": "2000",
        "speechTimeout": "5000",
        "ttsProvider": "ElevenLabs",
        "transcriptionProvider": "Deepgram",
        "hints": "prescription,pharmacy,appointment,surgery,date of birth",
    }
    if os.environ.get("TYT_RELAY_DEFAULTS") == "1":
        # bench R baseline: Relay's own turn-taking, none of our patience settings
        for k in ("turnDetection", "eotThreshold", "turnMinSilence", "speechTimeout"):
            attrs.pop(k, None)
    a = " ".join(f"{k}={quoteattr(v)}" for k, v in attrs.items())
    return f'<?xml version="1.0" encoding="UTF-8"?><Response><Connect><ConversationRelay {a}/></Connect></Response>'


@app.post("/voice")
async def voice(request: Request) -> Response:
    if os.environ.get("TYT_DEV") != "1":
        from twilio.request_validator import RequestValidator  # type: ignore
        form = dict(await request.form())
        ok = RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).validate(
            str(request.url), form, request.headers.get("X-Twilio-Signature", ""))
        if not ok:
            return Response(status_code=403)
    host = os.environ.get("PUBLIC_HOST") or request.headers.get("host", "")
    return Response(twiml(host), media_type="application/xml")


BENCH_LOG = os.environ.get("TYT_BENCH_LOG")   # bench R: one JSON line per Relay event and per our decision


def bench(event: dict) -> None:
    if BENCH_LOG:
        with open(BENCH_LOG, "a") as f:
            f.write(json.dumps(event) + "\n")


@app.get("/bench/clip/{name}")
async def bench_clip(name: str, t: str = "") -> Response:
    """Bench R only: serve a stammer clip to Twilio's <Play>. Off unless TYT_BENCH_TOKEN is set."""
    tok, root = os.environ.get("TYT_BENCH_TOKEN"), os.environ.get("TYT_BENCH_CLIPS")
    if not tok or t != tok or not root or "/" in name or not name.endswith(".wav"):
        return Response(status_code=404)
    path = os.path.join(root, name)
    if not os.path.isfile(path):
        return Response(status_code=404)
    with open(path, "rb") as f:
        return Response(f.read(), media_type="audio/wav")


@app.websocket("/relay")
async def relay(ws: WebSocket) -> None:
    await ws.accept()
    s = Session()
    lock = asyncio.Lock()
    voice = app.state.voice if hasattr(app.state, "voice") else None

    async def send_all(msgs):
        for m in msgs:
            ctx = m.pop("_voice", None)
            if ctx and voice is not None:
                m["token"] = await voice.say(Ctx(**ctx))
            await ws.send_text(json.dumps(m))

    async def ticker():
        while s.stage != "over":
            await asyncio.sleep(1.0)
            async with lock:
                await send_all(s.tick(time.monotonic()))

    t = asyncio.create_task(ticker())
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            now = time.monotonic()
            bench({"t": time.time(), "call": s.call_sid or msg.get("callSid", ""), "in": msg.get("type"),
                   "text": msg.get("voicePrompt"), "last": msg.get("last")})
            async with lock:
                out = s.handle(msg, now)
                for m in out:
                    bench({"t": time.time(), "call": s.call_sid, "out": m.get("type"), "token": m.get("token")})
                await send_all(out)
            if s.stage == "over":
                break
    except WebSocketDisconnect:
        pass
    finally:
        t.cancel()
        log.info("call %s summary %s", s.call_sid, json.dumps(s.summary()))
