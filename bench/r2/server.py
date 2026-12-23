"""Bench server: the answering leg of every bench call.

POST /r2/voice        TwiML for the arm of the run that is being called
WS   /r2/relay        ConversationRelay <-> ArmCall (the shipped session inside)
GET  /r2/clip/{name}  the clip, for the calling leg's <Play>; needs the bench token
GET  /r2/hush.wav     0.1 s of silence: how the session stops its own guarded answer

The WebSocket loop repeats the one in tyt/server.py (a lock, a ticker at the shipped rate)
with one difference: the session comes from ArmCall, which sets the arm and logs the stage.
Wording is scripted in every arm. Arm D asks Claude the shipped line's one question about standing words
(does this sentence stop halfway?) when the bench has a voice.
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect

from tyt.ring import hush_wav

from .arms import ARMS, ArmCall, hush_url, shipped_tick_s, twiml


@dataclass
class Bench:
    host: str                              # public host Twilio reaches us on
    token: str                             # guards /r2/clip
    clips: Path
    log_path: Path
    auth_token: str = ""                   # Twilio request signature; "" only in tests
    runs: Dict[str, dict] = field(default_factory=dict)   # run id -> {"arm": "C", ...}
    current: Optional[str] = None          # the run being dialled (one call at a time)
    voice: Optional[object] = None         # has stops_halfway(question, words): arm D asks it, as tyt/server.py does
    legs: Dict[str, str] = field(default_factory=dict)    # run id -> the answering leg, once Relay is up
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def log(self, event: dict) -> None:
        with self._lock, open(self.log_path, "a") as f:
            f.write(json.dumps(event) + "\n")

    def run_for(self, to: str) -> Optional[str]:
        """sip:<run>@domain carries the run in the address; a phone number cannot, so
        there the run is the one being dialled."""
        if to.startswith("sip:"):
            name = to[4:].split("@")[0]
            if name in self.runs:
                return name
        return self.current


def make_app(bench: Bench) -> FastAPI:
    app = FastAPI()
    tick_s = shipped_tick_s()      # an answer the session times itself goes out at the next tick

    @app.get("/r2/health")
    async def health() -> Response:
        return Response("ok", media_type="text/plain")

    @app.post("/r2/voice")
    async def voice(request: Request) -> Response:
        form = dict(await request.form())
        if bench.auth_token:
            from twilio.request_validator import RequestValidator  # type: ignore
            q = f"?{request.url.query}" if request.url.query else ""
            url = f"https://{bench.host}{request.url.path}{q}"
            if not RequestValidator(bench.auth_token).validate(
                    url, form, request.headers.get("X-Twilio-Signature", "")):
                return Response(status_code=403)
        run = bench.run_for(str(form.get("To", "")))
        if not run or run not in bench.runs:
            return Response('<?xml version="1.0" encoding="UTF-8"?><Response><Reject/></Response>',
                            media_type="application/xml")
        bench.log({"t": time.time(), "run": run, "voice": True, "leg": form.get("CallSid", "")})
        return Response(twiml(ARMS[bench.runs[run]["arm"]], bench.host, run), media_type="application/xml")

    @app.get("/r2/hush.wav")
    async def hush() -> Response:
        return Response(hush_wav(), media_type="audio/wav")

    @app.get("/r2/clip/{name}")
    async def clip(name: str, k: str = "") -> Response:
        if not bench.token or k != bench.token or "/" in name or ".." in name or not name.endswith(".wav"):
            return Response(status_code=404)
        p = bench.clips / name
        if not p.is_file():
            return Response(status_code=404)
        # Twilio fetches the file before it plays it and keeps it for max-age, so the
        # next arm's call plays the same bytes without asking this machine again.
        return Response(p.read_bytes(), media_type="audio/wav",
                        headers={"Cache-Control": "public, max-age=86400"})

    @app.websocket("/r2/relay")
    async def relay(ws: WebSocket) -> None:
        await ws.accept()
        call: Optional[ArmCall] = None
        lock = asyncio.Lock()

        async def send_all(msgs) -> None:
            for m in msgs:
                await ws.send_text(json.dumps(m))

        checks = set()

        async def check_halfway(question: str, words: str) -> None:
            t0 = time.monotonic()
            halfway = await bench.voice.stops_halfway(question, words)
            bench.log({"t": time.time(), "run": call.run, "halfway": halfway, "took": round((time.monotonic() - t0) * 1000)})
            async with lock:
                call.session.judged(words, halfway)

        async def ticker() -> None:
            while call is None or call.session.stage != "over":
                await asyncio.sleep(tick_s)
                if call is not None:
                    async with lock:
                        out = call.tick(time.monotonic())
                        await send_all(out)
                        ask = call.session.ask_halfway(time.monotonic()) if bench.voice and call.arm.layer and not out else None
                    if ask:
                        task = asyncio.create_task(check_halfway(*ask))
                        checks.add(task)
                        task.add_done_callback(checks.discard)

        t = asyncio.create_task(ticker())
        try:
            while True:
                msg = json.loads(await ws.receive_text())
                if call is None:
                    run = str((msg.get("customParameters") or {}).get("run", ""))
                    if msg.get("type") != "setup" or run not in bench.runs:
                        await ws.close()
                        return
                    call = ArmCall(ARMS[bench.runs[run]["arm"]], run=run, sink=bench.log,
                                   hush_url=hush_url(bench.host))
                    call.session.checks_halfway = bool(bench.voice) and call.arm.layer
                    bench.legs[run] = str(msg.get("callSid", ""))
                    bench.log({"t": time.time(), "run": run, "leg": msg.get("callSid", ""), "relay": True})
                async with lock:
                    await send_all(call.on_message(msg, time.monotonic()))
                if call.session.stage == "over":
                    break
        except WebSocketDisconnect:
            pass
        finally:
            t.cancel()
            for task in list(checks):
                task.cancel()
            if call is not None:
                bench.log({"t": time.time(), "run": call.run, "closed": True,
                           "summary": call.session.summary()})

    return app
