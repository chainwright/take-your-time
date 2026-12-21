"""Hosts the phone line on Modal: one always-warm container in the US, next to Twilio and the Claude API.

    modal deploy deploy/modal_app.py

Needs a Modal secret named `tyt-line` with PUBLIC_HOST, TWILIO_AUTH_TOKEN and ANTHROPIC_API_KEY
(see README for the optional ones), and one named `tyt-memory`. Then point the Twilio number's voice
webhook at https://<host>/voice.

Remembering callers (tyt/memory.py) is on only if `tyt-memory` holds TYT_MEMORY_KEY, the key that
hashes a remembered caller's number; with the key empty, the feature is off. The records
live on the Volume `tyt-memory`, one small file per caller, kept across restarts and redeploys.
Not a modal.Dict: a Dict entry expires after 7 days without a read or write, and someone who
practises every other week would be forgotten without being asked.
"""
import os
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent
image = modal.Image.debian_slim(python_version="3.12")
if modal.is_local():
    image = image.pip_install_from_requirements(str(ROOT / "requirements.txt")).add_local_dir(
        str(ROOT / "tyt"), "/root/tyt", ignore=["**/__pycache__"])

app = modal.App("take-your-time", image=image)
memory = modal.Volume.from_name("tyt-memory", create_if_missing=True, version=2)
MEMORY_DIR = "/data/memory"


@app.function(secrets=[modal.Secret.from_name("tyt-line"), modal.Secret.from_name("tyt-memory"), modal.Secret.from_dict({"TYT_BUILD": os.environ.get("TYT_BUILD", ""),
                       # the bridge to the real call is off unless the deploy is run with TYT_BRIDGE=1
                       "TYT_BRIDGE": os.environ.get("TYT_BRIDGE", ""), "TYT_NUMBER": "+12792563226",
                       # the live trace page (tyt/trace.py) only while a deploy names a key, e.g. for one filmed call
                       **({"TYT_TRACE_KEY": os.environ["TYT_TRACE_KEY"]} if os.environ.get("TYT_TRACE_KEY") else {})})], region="us", cpu=0.25, memory=384,
              min_containers=1, max_containers=1, timeout=3600,   # a call holds one WebSocket for minutes
              volumes={"/data": memory})        # one container is the only writer
@modal.concurrent(max_inputs=50)
@modal.asgi_app(label="tyt")
def line():
    import os
    import threading

    os.environ.setdefault("TYT_MEMORY_DIR", MEMORY_DIR)
    from tyt import memory as tyt_memory
    # Modal also commits in the background every few seconds; this makes a "press 1" or a
    # "press 9" durable at once, off the event loop that carries the calls.
    tyt_memory.on_write = lambda: threading.Thread(target=memory.commit, daemon=True).start()
    from tyt.server import app as server
    return server
