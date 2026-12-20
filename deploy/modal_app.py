"""Hosts the phone line on Modal: one always-warm container in the US, next to Twilio and the Claude API.

    modal deploy deploy/modal_app.py

Needs a Modal secret named `tyt-line` with PUBLIC_HOST, TWILIO_AUTH_TOKEN and ANTHROPIC_API_KEY
(see README for the optional ones). Then point the Twilio number's voice webhook at https://<host>/voice.
"""
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent
image = modal.Image.debian_slim(python_version="3.12")
if modal.is_local():
    image = image.pip_install_from_requirements(str(ROOT / "requirements.txt")).add_local_dir(
        str(ROOT / "tyt"), "/root/tyt", ignore=["**/__pycache__"])

# Live call of 20.12: Relay cuts an answer sent while it still counts the caller's turn as open.
# Off here until that is solved; Relay's own end of turn decides.
EARLY = {"TYT_EARLY_CLOSE": "0"}
app = modal.App("take-your-time", image=image)


@app.function(secrets=[modal.Secret.from_name("tyt-line"), modal.Secret.from_dict(EARLY)], region="us", cpu=0.25, memory=384,
              min_containers=1, max_containers=1, timeout=3600)   # a call holds one WebSocket for minutes
@modal.concurrent(max_inputs=50)
@modal.asgi_app(label="tyt")
def line():
    from tyt.server import app as server
    return server
