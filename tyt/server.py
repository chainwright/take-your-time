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
            async with lock:
                await send_all(s.handle(msg, time.monotonic()))
            if s.stage == "over":
                break
    except WebSocketDisconnect:
        pass
    finally:
        t.cancel()
        log.info("call %s summary %s", s.call_sid, json.dumps(s.summary()))
