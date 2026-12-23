// One address for the phone line that never changes. Twilio rings this; it passes the request, WebSocket included,
// through a named Cloudflare tunnel to the app on the Mac (binding LINE, a Workers VPC service).
// No public hostname and no DNS in between: a restart on the Mac is back as soon as the process is.
// The Twilio signature travels through untouched and is checked by the app, which knows this address as PUBLIC_HOST.
//
// When the Mac does not answer, the caller is kept on the line, not sent away: SPARE, a copy of the app on Render that
// sleeps until it is asked, is woken, and the call goes to whichever of the two answers first. The spare knows its own
// address as PUBLIC_HOST, so from then on Twilio talks to it directly and this Worker is out of the call.
const VOICE = 'voice="Polly.Joanna"';
const xml = (inner) => new Response(`<?xml version="1.0" encoding="UTF-8"?><Response>${inner}</Response>`, { headers: { "content-type": "text/xml" } });
const say = (s) => `<Say ${VOICE}>${s}</Say>`;
const DOWN = say("This is Take Your Time, the practice phone line. The line is not working right now. Please try again a little later. Goodbye.");
const FIRST = "This is Take Your Time. The line needs up to a minute to wake up. You don't have to do anything. Stay on, and it will start by itself.";
const DROPPED = "Sorry, the line dropped, and that was our side, not you. Stay on, and it will start again by itself. It can take up to a minute.";
const ROUNDS = 14;            // about 8 s each: a cold start on Render is "about one minute"
const MAC_MS = 6000;          // Twilio itself waits 15 s for an answer

const good = async (promise) => { try { return (await promise).status === 200; } catch (e) { return false; } };
const wait = (n, words) => xml((words ? say(words) : "") + `<Pause length="5"/><Redirect method="POST">/hold?n=${n}</Redirect>`);

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const n = Math.max(0, parseInt(url.searchParams.get("n") || "0", 10) || 0);
    const wake = (ms) => good(fetch(`https://${env.SPARE}/health`, { signal: AbortSignal.timeout(ms) }));

    if (url.pathname === "/hold") {
      if (n > ROUNDS) return xml(DOWN);
      const [mac, spare] = await Promise.all([
        good(env.LINE.fetch("http://line.internal/health", { signal: AbortSignal.timeout(3000) })), wake(4000)]);
      // n goes along, so a Mac that says it is well and then fails the call cannot send the caller round for ever
      if (mac && n <= 4) return xml(`<Redirect method="POST">/voice?n=${n + 1}</Redirect>`);
      if (spare) return xml(`<Redirect method="POST">https://${env.SPARE}/voice</Redirect>`);
      if (mac) return xml(`<Redirect method="POST">/voice?n=${n + 1}</Redirect>`);
      return wait(n + 1, n % 3 === 2 ? "Still here. It's still waking up." : "");
    }

    const call = ["/voice", "/after", "/rang"].includes(url.pathname);
    const body = ["GET", "HEAD"].includes(request.method) ? undefined : await request.arrayBuffer();
    try {
      const r = await env.LINE.fetch(`http://line.internal${url.pathname}${url.search}`,
        { method: request.method, headers: request.headers, body, redirect: "manual",
          ...(call ? { signal: AbortSignal.timeout(MAC_MS) } : {}) });
      if (r.status < 502) return r;      // 502 and up come from the tunnel, not from the app
    } catch (e) {}
    if (!call) return new Response("the line is restarting", { status: 503 });
    if (url.pathname === "/rang") return xml("<Hangup/>");      // the real call is over; nothing is left to say
    if (n > ROUNDS) return xml(DOWN);
    ctx.waitUntil(wake(20000));
    if (url.pathname === "/voice") return wait(n + 1, n ? "" : FIRST);
    // /after: the practice call is over. One that ended on its own only needs the line put down; one that broke starts again.
    const ended = new URLSearchParams(new TextDecoder().decode(body || new ArrayBuffer(0)));
    return ended.get("HandoffData") || ended.get("SessionStatus") === "completed" ? xml("<Hangup/>") : wait(1, DROPPED);
  },
};
