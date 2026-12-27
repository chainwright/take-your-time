"""HTTP + WebSocket server for Twilio ConversationRelay.

POST /voice  -> TwiML that connects the call to our WebSocket.
WS   /relay  -> ConversationRelay messages <-> Session.
WS   /ear    -> the caller's side of the audio, only to time it (see ear.py).

Env: PUBLIC_HOST (e.g. tyt.example.com), TWILIO_AUTH_TOKEN (request signature
check; skipped only when TYT_DEV=1).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import random
import re
import secrets
import time
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import quoteattr

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse

from . import bridge, trace
from .ear import Ear
from .memory import _ANONYMOUS, line_greeting
from .other_end import GREETING, OtherEnd, load_voices
from .own import FILL_S, ClaudeFiller
from .ring import hush_wav, ring_wav
from .session import COACH_VOICE, INTRO, PATIENCE, Session, _env_voice
from .voice import BUDGET_S as VOICE_BUDGET_S, Ahead, ClaudeVoice, Ctx

log = logging.getLogger("tyt")
if not log.handlers:                   # uvicorn sets up only its own loggers: without this the one line per call is dropped
    log.addHandler(logging.StreamHandler())
    log.setLevel(logging.INFO)
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def _seconds(name: str, default: float, low: float, high: float) -> float:
    try:
        v = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return v if low <= v <= high else default


def voice_budget() -> float:
    """Seconds one wording request may take before the scripted line is spoken (tyt/voice.py)."""
    return _seconds("TYT_VOICE_BUDGET_S", VOICE_BUDGET_S, 0.1, 2.5)


if os.environ.get("TYT_VOICE", "claude") == "claude" and os.environ.get("TYT_DEV") != "1":
    # The request itself may live longer than the budget: it is started before the turn ends.
    app.state.voice = ClaudeVoice(timeout_s=_seconds("TYT_VOICE_HTTP_S", 4.0, 1.0, 10.0))
    # Your own call: the other end's lines, written while the line asks for the guess and rings.
    app.state.filler = ClaudeFiller(timeout_s=_seconds("TYT_OWN_HTTP_S", FILL_S, 2.0, 20.0))

# Real people's names, kept outside the repository. With none, the line opens straight on
# the practice call, exactly as it did before there was an other end.
VOICES_DIR = os.environ.get("TYT_VOICES", "")


def line_voices() -> list:
    return load_voices(VOICES_DIR)


def _report_input() -> str:
    v = os.environ.get("TYT_REPORT_INPUT", "speech")
    return v if v in ("none", "dtmf", "speech", "any") else "speech"


def twiml(host: str, caller: str = "") -> str:
    long = PATIENCE["long"]
    attrs = {
        "url": f"wss://{host}/relay",
        "welcomeGreeting": GREETING if line_voices() else line_greeting(INTRO, caller),   # + welcome-back (tyt/memory.py)
        "welcomeGreetingInterruptible": "dtmf",
        "interruptible": "any",
        "dtmfDetection": "true",
        # Partial prompts let the floor holder see a caller who is mid-sentence, so the
        # silence ladder never starts talking over someone who resumed after a block
        # (live call 14.12: with "false" Deepgram merged "It's the th … third of March"
        # into one turn and our 15 s nudge cut in while the caller was speaking).
        "partialPrompts": "true",
        # Longest patience Relay allows; our floor holder covers the rest. The session
        # shortens it with a `config` message only while it waits for a yes or no.
        # turnMinSilence only applies with turnDetection on (Relay noun docs).
        "turnDetection": "true",
        "eotThreshold": str(long["eotThreshold"]),
        "turnMinSilence": str(long["turnMinSilence"]),
        "speechTimeout": str(long["speechTimeout"]),
        # Relay echoes each config change as an `info` message when it takes effect,
        # so the call log shows the voice and patience switches really happened.
        # Speaker events time the caller's "Hello?" against the silence of The Other End.
        "events": "speaker-events config-updated" if line_voices() else "config-updated",
        # Report what the caller says while the line itself is talking (Relay's default since
        # May 2025 is "none": on the self-call of 20.12 "Yes, it is." said under the read-back
        # never reached us). The floor holder drops the line's own echo and double reports.
        "reportInputDuringAgentSpeech": _report_input(),
        "ttsProvider": "ElevenLabs",
        "voice": _env_voice("TYT_COACH_VOICE", COACH_VOICE),
        "transcriptionProvider": "Deepgram",
        "hints": "prescription,pharmacy,appointment,surgery,date of birth",
    }
    if os.environ.get("TYT_RELAY_DEFAULTS") == "1":
        # bench R baseline: Relay's own turn-taking, none of our patience settings
        for k in ("turnDetection", "eotThreshold", "turnMinSilence", "speechTimeout", "reportInputDuringAgentSpeech"):
            attrs.pop(k, None)
    if not attrs["voice"]:
        attrs.pop("voice")
    a = " ".join(f"{k}={quoteattr(v)}" for k, v in attrs.items())
    ear = f'<Start><Stream url="wss://{host}/ear" track="inbound_track"/></Start>' if line_voices() else ""
    act = f' action={quoteattr(f"https://{host}/after")}' if bridge_on() else ""
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{ear}<Connect{act}><ConversationRelay {a}/></Connect></Response>'


def bridge_on() -> bool:
    """The bridge to the real number is off unless TYT_BRIDGE=1."""
    return bridge.on()


HANGUP_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response><Hangup/></Response>'


@app.get("/health")
async def health() -> dict:
    # Which deploy answered: after a deploy the old container keeps answering for about a minute.
    return {"ok": True, "build": os.environ.get("TYT_BUILD", ""),
            "remembers": bool(os.environ.get("TYT_MEMORY_KEY"))}     # whether the key is set, never the key


@app.post("/voice")
async def voice(request: Request) -> Response:
    host = os.environ.get("PUBLIC_HOST") or request.headers.get("host", "")
    form = dict(await request.form())
    if os.environ.get("TYT_DEV") != "1":
        from twilio.request_validator import RequestValidator  # type: ignore
        ok = RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).validate(
            signed_url(request, host), form, request.headers.get("X-Twilio-Signature", ""))
        if not ok:
            return Response(status_code=403)
        number = str(form.get("From", ""))
        if over_daily_cap(number):
            return Response(WITHHELD_CAP_TWIML if withheld(number) else DAILY_CAP_TWIML, media_type="application/xml")
        refused = admit_call(str(form.get("CallSid", "")))
        if refused:
            return Response(refused, media_type="application/xml")
    return Response(twiml(host, str(form.get("From", ""))), media_type="application/xml")


@app.post("/after")
async def after(request: Request) -> Response:
    """Twilio asks here what to do once the Relay session has ended. Only a session that asked for
    the bridge, on a signed request, for a number that still passes bridge.allow(), is connected;
    everything else hangs up, as every call did before there was a bridge."""
    host = os.environ.get("PUBLIC_HOST") or request.headers.get("host", "")
    form = dict(await request.form())
    if os.environ.get("TYT_DEV") != "1":
        from twilio.request_validator import RequestValidator  # type: ignore
        ok = RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).validate(
            signed_url(request, host), form, request.headers.get("X-Twilio-Signature", ""))
        if not ok:
            return Response(status_code=403)
    if not bridge_on():
        return Response(HANGUP_TWIML, media_type="application/xml")
    try:
        hand = json.loads(str(form.get("HandoffData") or "{}"))
    except ValueError:
        hand = {}
    typed = hand.get("bridge_number") if isinstance(hand, dict) else None
    caller = str(form.get("From", ""))
    if not isinstance(typed, str) or not typed:
        return Response(HANGUP_TWIML, media_type="application/xml")
    v = bridge.allow(caller, typed, bridge.own_number())
    log.info("bridge %s to %s", v.reason,
             bridge.tag(v.e164) if v.e164 else "-")
    if not v.ok:
        return Response(HANGUP_TWIML, media_type="application/xml")
    return Response(bridge.dial_twiml(v.e164, caller, action=f"https://{host}/rang" if host else ""), media_type="application/xml")


@app.post("/rang")
async def rang(request: Request) -> Response:
    """Twilio asks here once the real call is over. If it never began, the caller is told so."""
    host = os.environ.get("PUBLIC_HOST") or request.headers.get("host", "")
    form = dict(await request.form())
    if os.environ.get("TYT_DEV") != "1":
        from twilio.request_validator import RequestValidator  # type: ignore
        if not RequestValidator(os.environ["TWILIO_AUTH_TOKEN"]).validate(
                signed_url(request, host), form, request.headers.get("X-Twilio-Signature", "")):
            return Response(status_code=403)
    status = str(form.get("DialCallStatus", ""))
    if status in bridge.NO_ANSWER:
        bridge.give_back(str(form.get("From", "")))
    log.info("bridge ended: %s", status if status in bridge.NO_ANSWER or status in ("completed", "answered", "canceled") else "other")
    return Response(bridge.rang_twiml(status), media_type="application/xml")


def signed_url(request: Request, host: str) -> str:
    """The URL Twilio signed. Behind a proxy or tunnel request.url is the inner
    http://localhost one, so rebuild it from the public host."""
    if not os.environ.get("PUBLIC_HOST"):
        return str(request.url)
    q = f"?{request.url.query}" if request.url.query else ""
    return f"https://{host}{request.url.path}{q}"


# Browser phone for our own live tests before the number is live. Off unless
# TYT_WEBPHONE_KEY is set; the token endpoint needs that key, so nobody else
# can place calls on the account.
@app.get("/phone")
async def phone(k: str = "") -> Response:
    key = os.environ.get("TYT_WEBPHONE_KEY")
    if not key or k != key:
        return Response(status_code=404)
    html = (Path(__file__).parent / "phone.html").read_text()
    return Response(html.replace("__KEY__", key), media_type="text/html")


@app.get("/phone/clip/{name}")
async def phone_clip(name: str, k: str = "") -> Response:
    key, root = os.environ.get("TYT_WEBPHONE_KEY"), os.environ.get("TYT_WEBPHONE_CLIPS")
    if not key or k != key or not root or "/" in name or ".." in name:
        return Response(status_code=404)
    p = Path(root) / name
    if not p.is_file():
        return Response(status_code=404)
    return Response(p.read_bytes(), media_type="audio/wav")


@app.get("/phone/token")
async def phone_token(k: str = "") -> Response:
    key = os.environ.get("TYT_WEBPHONE_KEY")
    if not key or k != key:
        return Response(status_code=404)
    from twilio.jwt.access_token import AccessToken  # type: ignore
    from twilio.jwt.access_token.grants import VoiceGrant  # type: ignore
    tok = AccessToken(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_API_KEY"],
                      os.environ["TWILIO_API_SECRET"], identity="tester", ttl=900)
    tok.add_grant(VoiceGrant(outgoing_application_sid=os.environ["TWILIO_TWIML_APP_SID"]))
    return Response(json.dumps({"token": tok.to_jwt()}), media_type="application/json")


class _NoKey(logging.Filter):
    """The trace key rides in the page's URL; the access log keeps the path, never the key."""
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and any(isinstance(a, str) and "k=" in a for a in record.args):
            record.args = tuple(re.sub(r"([?&]k=)[^&\s]*", r"\1•", a) if isinstance(a, str) else a for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(_NoKey())


# The live turn trace (tyt/trace.py). Off unless TYT_TRACE_KEY is set; without the key both
# answer 404, as if they did not exist. The page takes the key and the call from its own URL.
_PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}


@app.get("/trace")
async def trace_page(k: str = "") -> Response:
    if not trace.allowed(k):
        return Response(status_code=404)
    html = (Path(__file__).parent / "trace.html").read_text()
    return Response(html, media_type="text/html", headers=_PRIVATE)


@app.get("/trace/events")
async def trace_events(request: Request, k: str = "", call: str = "latest") -> Response:
    if not trace.allowed(k) or (call != "latest" and trace.find(call) is None):
        return Response(status_code=404)
    return StreamingResponse(trace.stream(call, request.headers.get("last-event-id", ""), request.is_disconnected),
                             media_type="text/event-stream", headers={**_PRIVATE, "X-Accel-Buffering": "no"})


# How often silence is looked at. The line's own end-of-turn waits (1.5-4 s) are met to
# within this; at 1 s a "No, that's all" could wait 2.5 s instead of 1.5.
TICK_S = 0.25
BENCH_LOG = os.environ.get("TYT_BENCH_LOG")   # bench R: one JSON line per Relay event and per our decision


BENCH_TEXT = os.environ.get("TYT_BENCH_TEXT") == "1"   # words only on bench runs; a real caller's words are never written


def loggable(m: dict) -> Optional[str]:
    """The words of a message, for the timing log and the trace: a number the caller typed is not among them."""
    return "[the number, read back]" if m.get("_private") else m.get("token")


def call_tag(sid: str) -> str:
    """One call's lines in the timing log belong together, and nothing in them says whose call it was:
    an HMAC of the call id under the key that lives and dies with the process."""
    return hmac.new(_CAP_KEY, ("tyt-call:" + str(sid)).encode(), hashlib.sha256).hexdigest()[:10]


def bench(event: dict) -> None:
    if BENCH_LOG:
        if not BENCH_TEXT:
            # what the caller said and what we said back (name, date of birth...) stay out of the log;
            # length is kept so timing and turn counts still work
            event = {k: (len(v) if isinstance(v, str) else v) if k in ("text", "token", "voiced") else v
                     for k, v in event.items()}
            if event.get("call"):              # Twilio's call id leads to the caller's number in its console
                event["call"] = call_tag(event["call"])
        try:
            with open(BENCH_LOG, "a") as f:
                f.write(json.dumps(event) + "\n")
        except OSError as e:                  # a full disk: the call matters, its timing doesn't
            log.warning("timing log not written: %s", type(e).__name__)


@app.get("/hush.wav")
async def hush() -> Response:
    return Response(hush_wav(), media_type="audio/wav")


@app.get("/ring.wav")
async def ring() -> Response:
    """The hand-over ring, fetched by Relay's `play` message. Generated, not a stored file."""
    return Response(ring_wav(), media_type="audio/wav")


@app.get("/ring-us.wav")
async def ring_us() -> Response:
    return Response(ring_wav(us=True), media_type="audio/wav")


@app.get("/voices/{name}")
async def voice_clip(name: str) -> Response:
    """Half a name, for Relay's `play`. Only the files of voices somebody has listened to."""
    parts = ("a", "b", "thanks")
    if name not in {f"{v.id}-{p}.wav" for v in line_voices() for p in parts}:
        return Response(status_code=404)
    p = Path(VOICES_DIR) / name
    return Response(p.read_bytes(), media_type="audio/wav") if p.is_file() else Response(status_code=404)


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


# A practice call takes minutes; a line that is open to anyone still needs an end to what one
# number can run up (inbound minutes are paid for).
# The whole line has two more: minutes a day for everyone together, and calls at once.
CALL_CAP_S = float(os.environ.get("TYT_CALL_CAP_MIN", "30")) * 60
HALFWAY_CAP = 40     # questions to Claude about one call's half-said sentences: a call has about a dozen turns
CALLS_PER_DAY = int(os.environ.get("TYT_CALLS_PER_DAY", "10"))
GLOBAL_MIN_PER_DAY = float(os.environ.get("TYT_GLOBAL_MIN_PER_DAY", "300"))
MAX_CONCURRENT = int(os.environ.get("TYT_MAX_CONCURRENT", "3"))
_CALLS: dict = {}        # (day, hash of the caller's number) -> calls today; memory only, never written
END_GRACE_S = 15.0       # after "end", how long the line waits for Relay to close the socket


async def drain(ws: WebSocket, grace: float) -> None:
    """Read and drop whatever Relay still sends until it closes the socket, or `grace` runs out."""
    try:
        await asyncio.wait_for(_until_closed(ws), grace)
    except (asyncio.TimeoutError, WebSocketDisconnect, RuntimeError):
        pass


async def _until_closed(ws: WebSocket) -> None:
    while True:
        await ws.receive_text()


_LIVE: dict = {}         # CallSid -> when /voice let it in (monotonic); gone when its relay socket closes
_USED: dict = {}         # day -> seconds of finished calls that day, all callers together
LIVE_GRACE_S = 120.0     # a call let in whose socket never closed stops counting as live after its cap and this
_OPENED: set = set()     # CallSids whose relay socket has opened
OPEN_GRACE_S = 90.0      # a call let in whose socket never opened (hung up at once, answer lost on the way) stops counting after this
# Twilio's From when the caller withholds their number. All of them are one caller for the daily cap:
# otherwise withholding the number would be a way round it.
WITHHELD = {"", "anonymous", "restricted", "unknown", "private", "blocked", "unavailable"}


def withheld(number: str) -> bool:
    n = (number or "").strip()
    return n.lower() in WITHHELD or n in _ANONYMOUS


_CAP_KEY = secrets.token_bytes(32)      # lives and dies with the process, like the counts


def over_daily_cap(number: str, today: Optional[str] = None) -> bool:
    """Count this call against the number. The number itself is not kept, only an HMAC of the
    day and the number under a key made when the process starts and never written anywhere, so
    the count's keys cannot be turned back into numbers by trying them all.
    Withheld numbers share one count."""
    if CALLS_PER_DAY <= 0:
        return False
    day = today or time.strftime("%Y-%m-%d")
    for k in [k for k in _CALLS if k[0] != day]:
        del _CALLS[k]
    key = (day, "withheld" if withheld(number) else hmac.new(_CAP_KEY, f"{day}:{number}".encode(), hashlib.sha256).hexdigest())
    _CALLS[key] = _CALLS.get(key, 0) + 1
    return _CALLS[key] > CALLS_PER_DAY


def admit_call(sid: str, now: Optional[float] = None, today: Optional[str] = None) -> Optional[str]:
    """None, and the call counts as live, if the line has room for it; otherwise the TwiML to say instead.
    Room: under TYT_GLOBAL_MIN_PER_DAY minutes today (finished calls plus the time live ones have run)
    and fewer than TYT_MAX_CONCURRENT calls live. 0 switches either check off."""
    now = time.monotonic() if now is None else now
    day = today or time.strftime("%Y-%m-%d")
    for k in [k for k, t0 in _LIVE.items() if now - t0 > (CALL_CAP_S + LIVE_GRACE_S if k in _OPENED else OPEN_GRACE_S)]:
        del _LIVE[k]
        _OPENED.discard(k)
    for d in [d for d in _USED if d != day]:
        del _USED[d]
    if GLOBAL_MIN_PER_DAY > 0 and _USED.get(day, 0.0) + sum(now - t0 for t0 in _LIVE.values()) >= GLOBAL_MIN_PER_DAY * 60:
        return LINE_DAY_CAP_TWIML
    if MAX_CONCURRENT > 0 and len(_LIVE) >= MAX_CONCURRENT:
        return BUSY_TWIML
    _LIVE[sid or f"unnamed-{now}"] = now
    return None


def call_ended(sid: str, now: Optional[float] = None, today: Optional[str] = None) -> None:
    """The relay socket closed: the call is no longer live, and its minutes count for the day."""
    t0 = _LIVE.pop(sid, None)
    _OPENED.discard(sid)
    if t0 is None:
        return
    now = time.monotonic() if now is None else now
    day = today or time.strftime("%Y-%m-%d")
    _USED[day] = _USED.get(day, 0.0) + max(0.0, now - t0)


DAILY_CAP_TWIML = ('<?xml version="1.0" encoding="UTF-8"?><Response><Say>'
                   f"You've had {CALLS_PER_DAY} practice calls today, which is as many as this line gives one number. "
                   "Ring again tomorrow. If you'd like to try the real call, now is a good time."
                   "</Say><Hangup/></Response>")
WITHHELD_CAP_TWIML = ('<?xml version="1.0" encoding="UTF-8"?><Response><Say>'
                      "Calls from withheld numbers have had all the practice calls this line gives today. "
                      "Ring again tomorrow, or from a number that isn't withheld. "
                      "If you'd like to try the real call, now is a good time."
                      "</Say><Hangup/></Response>")
LINE_DAY_CAP_TWIML = ('<?xml version="1.0" encoding="UTF-8"?><Response><Say>'
                      "This practice line has given all the time it has for today. Ring again tomorrow. "
                      "If you'd like to try the real call, now is a good time."
                      "</Say><Hangup/></Response>")
BUSY_TWIML = ('<?xml version="1.0" encoding="UTF-8"?><Response><Say>'
              "Every practice line is in use right now. Ring again in a few minutes. "
              "If you'd like to try the real call, now is a good time."
              "</Say><Hangup/></Response>")


# enforce: refuse unsigned; check: log only. Unset: /relay enforces (a live call on 21.12 arrived
# signed and passed), /ear only logs until a call with recorded voices shows its stream signed too.
WS_SIGNATURE = os.environ.get("TYT_WS_SIGNATURE", "")


def ws_mode(path: str) -> str:
    return WS_SIGNATURE or ("enforce" if path == "/relay" else "check")


def ws_signed(ws: WebSocket) -> bool:
    """Twilio signs the WebSocket handshake the same way as a webhook: X-Twilio-Signature over
    the wss URL with no form fields. Without the auth token (tests, TYT_DEV) there is nothing to check."""
    token = os.environ.get("TWILIO_AUTH_TOKEN")
    if not token or os.environ.get("TYT_DEV") == "1":
        return True
    from twilio.request_validator import RequestValidator  # type: ignore
    sig = ws.headers.get("x-twilio-signature", "")
    host = os.environ.get("PUBLIC_HOST") or ws.headers.get("host", "")
    q = f"?{ws.url.query}" if ws.url.query else ""
    v = RequestValidator(token)
    return bool(sig) and any(v.validate(f"{scheme}://{host}{ws.url.path}{q}", {}, sig) for scheme in ("wss", "https"))


async def ws_admit(ws: WebSocket) -> bool:
    """Accept the socket if Twilio signed it. In check mode an unsigned one is logged and let in,
    so a live call can show the header arrives before anything is refused."""
    ok = ws_signed(ws)
    if not ok:
        log.warning("ws %s: signature %s", ws.url.path, "missing" if not ws.headers.get("x-twilio-signature") else "wrong")
        if ws_mode(ws.url.path) == "enforce":
            await ws.close(code=1008)
            return False
    await ws.accept()
    return True


EARS: dict = {}          # call sid -> Ear, for as long as the call needs one


def forget_ear(sid: str) -> None:
    e = EARS.pop(sid, None)
    if e:
        e.done = True


@app.websocket("/ear")
async def ear_stream(ws: WebSocket) -> None:
    """Twilio Media Stream, one way. The call sid in `start` is the key, and only Twilio knows it."""
    if not await ws_admit(ws):
        return
    sid, e = "", Ear()
    try:
        while not e.done:
            m = json.loads(await ws.receive_text())
            if m.get("event") == "start":
                sid = str(m["start"].get("callSid", ""))
                EARS[sid] = e
            elif m.get("event") == "media" and sid:
                e.feed(base64.b64decode(m["media"]["payload"]), float(m["media"]["timestamp"]), time.monotonic())
            elif m.get("event") == "stop":
                break
        else:
            await ws.close()
    except WebSocketDisconnect:
        pass
    finally:
        EARS.pop(sid, None)                     # half an ear is worse than none
        bench({"t": time.time(), "call": sid, "in": "ear", "frames": e.frames, "spans": len(e.spans)})


@app.websocket("/relay")
async def relay(ws: WebSocket) -> None:
    if not await ws_admit(ws):
        return
    host = os.environ.get("PUBLIC_HOST") or ws.headers.get("host", "")
    s = base = Session(ring_url=f"https://{host}/ring.wav" if host else "", hush_url=f"https://{host}/hush.wav" if host else "")
    voices = line_voices()
    if voices and host:
        random.shuffle(voices)
        s = OtherEnd(voices, f"https://{host}", s)
        s.ear = lambda: EARS.get(s.call_sid)
    w = trace.watch(base, s)                  # reads the call, never changes it; does nothing when off
    lock = asyncio.Lock()
    voice = app.state.voice if hasattr(app.state, "voice") else None
    ahead = Ahead(voice, voice_budget()) if voice is not None else None
    warm = None
    filler = getattr(app.state, "filler", None)
    checks = {"left": HALFWAY_CAP if hasattr(voice, "stops_halfway") and os.environ.get("TYT_HALFWAY", "1") != "0" else 0, "tasks": set()}
    base.checks_halfway = checks["left"] > 0
    own = {"fill": None, "tasks": []}         # your own call: the model's scenario, and the wait for it

    def start_fill(said: str) -> None:
        """The caller's words go to the model here. They are not logged. A second time only when the
        rest of them came after a block: the call written from half a request is dropped."""
        if filler is not None:
            if own["fill"] is not None:
                own["fill"].cancel()
            own["fill"] = asyncio.create_task(filler.fill(said, base.us))
            own["fill"].add_done_callback(lambda t: t.cancelled() or t.exception())

    async def hand_over(until: float) -> None:
        """The ring has gone out: the receptionist speaks when the scenario is ready, or the
        built-in call does at `until`. Never holds the lock while it waits."""
        task, scenario = own["fill"], None
        if task is not None:
            left = until - time.monotonic()
            if not task.done() and left > 0:
                await asyncio.wait({task}, timeout=left)
            if task.done() and not task.cancelled() and task.exception() is None:
                scenario = task.result()
            elif not task.done():
                log.warning("own call: scenario not ready by the end of the ring; built-in call used")
        bench({"t": time.time(), "call": s.call_sid, "own": "model" if scenario else "built-in"})
        async with lock:
            try:
                out = s.own_ready(scenario, time.monotonic())
            except Exception:
                # a task's exception is never seen: the caller would hear the ring and then nothing
                log.exception("own call: the model's scenario broke the call; built-in call used")
                out = s.own_ready(None, time.monotonic())
            if not out:
                bench({"t": time.time(), "call": s.call_sid, "own": "nothing to say", "stage": s.stage})
            for m in out:
                bench({"t": time.time(), "call": s.call_sid, "out": m.get("type"), "token": loggable(m),
                       **{k: m[k] for k in ("interruptible", "preemptible") if k in m}})
            try:
                await send_all(out)
            except (WebSocketDisconnect, RuntimeError) as e:
                bench({"t": time.time(), "call": s.call_sid, "own": f"not sent: {type(e).__name__}"})

    async def check_halfway(question: str, words: str) -> None:
        """The caller is quiet: does Claude think the sentence stops halfway? The session waits FINISHED_S at most."""
        t0 = time.monotonic()
        halfway = await voice.stops_halfway(question, words)
        bench({"t": time.time(), "call": s.call_sid, "halfway": halfway, "ms": round((time.monotonic() - t0) * 1000)})
        async with lock:
            base.judged(words, halfway)

    async def send_all(msgs):
        for m in msgs:
            said = m.pop("_fill", None)
            if said is not None:
                start_fill(said)
            wait = m.pop("_own_wait", None)
            ctx = m.pop("_voice", None)
            ms = None
            if ctx and ahead is not None:
                t0 = time.monotonic()
                m["token"] = await ahead.say(Ctx(**ctx))     # at most the budget; usually ready already
                s.spoke(ctx["line"], m["token"], time.monotonic())
                ms = round((time.monotonic() - t0) * 1000)
                bench({"t": time.time(), "call": s.call_sid, "voiced": m["token"],
                       "scripted": m["token"] == ctx.get("line"), "ms": ms,
                       **ahead.last})
            shown = {**m, "token": loggable(m)}
            m.pop("_private", None)
            await ws.send_text(json.dumps(m))
            w.sent(shown, time.monotonic(), ctx.get("line") if ctx else None, ms)
            if wait is not None:
                own["tasks"].append(asyncio.create_task(hand_over(wait)))

    began = time.monotonic()

    async def ticker():
        while s.stage != "over":
            due = s.next_due() if isinstance(s, OtherEnd) else None    # a person's own pause ends on time
            await asyncio.sleep(TICK_S if due is None else min(TICK_S, max(0.01, due - time.monotonic())))
            async with lock:
                now = time.monotonic()
                if s.stage == "practice":
                    forget_ear(s.call_sid)          # a practice call is nobody's to time
                w.before(now)
                out = s.time_up(now) if now - began >= CALL_CAP_S else s.tick(now)
                w.after(now)
                for m in out:
                    bench({"t": time.time(), "call": s.call_sid, "out": m.get("type"), "token": loggable(m), "tick": True})
                await send_all(out)
                if ahead is not None and not out:
                    # the caller's words have stopped moving: ask for the reply's wording now,
                    # while Relay is still deciding that the turn is over
                    ctx = s.foresee(now)
                    if ctx and ahead.start(Ctx(**ctx)):
                        bench({"t": time.time(), "call": s.call_sid, "ahead": "asked"})
                    ask = base.ask_halfway(now) if checks["left"] > 0 else None
                    if ask:
                        checks["left"] -= 1
                        base.checks_halfway = checks["left"] > 0
                        task = asyncio.create_task(check_halfway(*ask))
                        checks["tasks"].add(task)
                        task.add_done_callback(checks["tasks"].discard)

    t = asyncio.create_task(ticker())
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            now = time.monotonic()
            ev = {"t": time.time(), "call": s.call_sid or msg.get("callSid", ""), "in": msg.get("type"),
                  "text": msg.get("voicePrompt"), "last": msg.get("last")}
            if msg.get("type") == "info":     # config echo and on/off events; never what was said
                ev["name"] = msg.get("name")
                ev["info"] = msg.get("value") if msg.get("name") != "tokensPlayed" else None
            bench(ev)
            if msg.get("type") == "setup":
                _OPENED.add(str(msg.get("callSid", "")))
            if msg.get("type") == "setup" and warm is None and hasattr(voice, "warm"):
                warm = asyncio.create_task(voice.warm())      # the greeting takes 15 s; the connection is open by then
            async with lock:
                w.before(now)
                out = s.handle(msg, now)
                w.after(now, msg)
                for m in out:
                    bench({"t": time.time(), "call": s.call_sid, "out": m.get("type"), "token": loggable(m),
                           **({"config": {k: m[k] for k in ("language", "session") if k in m}}
                              if m.get("type") == "config" else {})})
                await send_all(out)
            if s.stage == "over":
                # Relay closes the socket itself once it has acted on "end", and only then posts the
                # handoffData to the <Connect action>. Closing first loses it: 21.12 live, Twilio 64105
                # "Websocket ended", session_status failed, no HandoffData, and the bridge hung up.
                await drain(ws, END_GRACE_S)
                break
    except WebSocketDisconnect:
        pass
    finally:
        t.cancel()
        for task in list(checks["tasks"]) + own["tasks"] + ([own["fill"]] if own["fill"] is not None else []):
            task.cancel()
        forget_ear(s.call_sid)
        call_ended(s.call_sid)
        w.end(time.monotonic())
        if ahead is not None:
            ahead.close()
        # no call id and nothing the caller told us: the id leads to their number in the Twilio console
        log.info("call summary %s relay %s voice %s", json.dumps(s.counts()),
                 json.dumps(s.diagnostics()), json.dumps(ahead.counts() if ahead is not None else {}))
