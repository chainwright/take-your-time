// node --test deploy/edge/test_worker.mjs
import test from "node:test"; import assert from "node:assert/strict"; import fs from "node:fs";
const src = fs.readFileSync(new URL("./worker.js", import.meta.url), "utf8");
const worker = (await import("data:text/javascript," + encodeURIComponent(src))).default;
const E = "https://line.example";
async function ask(path, { mac, spare, form } = {}) {
  const seen = []; let woke = 0;
  globalThis.fetch = async (u) => { woke++; assert.equal(u, "https://spare.example/health"); if (!spare) throw new Error("asleep"); return new Response("{}"); };
  const env = { SPARE: "spare.example", LINE: { fetch: async (u, o) => { seen.push([u, o]); return mac(u, o); } } };
  const jobs = [];
  const r = await worker.fetch(new Request(E + path, { method: "POST", body: new URLSearchParams(form || { CallSid: "CA1" }),
    headers: { "x-twilio-signature": "sig" } }), env, { waitUntil: (p) => jobs.push(p) });
  await Promise.all(jobs);
  return { status: r.status, text: await r.text(), seen, woke };
}
const up = async (u) => new Response(u.endsWith("/health") ? "{}" : "<app/>"), dead = async () => { throw new Error("no tunnel"); };
const bad = async () => new Response("tunnel", { status: 530 });

test("the Mac answers: passed through untouched, the spare is left asleep", async () => {
  const r = await ask("/voice", { mac: up });
  assert.equal(r.text, "<app/>"); assert.equal(r.woke, 0);
  assert.equal(r.seen[0][1].headers.get("x-twilio-signature"), "sig");
  assert.equal(new TextDecoder().decode(r.seen[0][1].body), "CallSid=CA1");
});
test("a refusal by the app itself is not mistaken for a dead Mac", async () => {
  const r = await ask("/voice", { mac: async () => new Response("no", { status: 403 }) });
  assert.equal(r.status, 403); assert.equal(r.woke, 0);
});
for (const [name, mac] of [["dead", dead], ["tunnel error", bad]])
  test(`the Mac is ${name}: the caller is kept and the spare is woken`, async () => {
    const r = await ask("/voice", { mac });
    assert.match(r.text, /Stay on/); assert.match(r.text, /\/hold\?n=1</); assert.doesNotMatch(r.text, /Goodbye/); assert.equal(r.woke, 1);
  });
test("hold: the spare answers, the call goes to its own address", async () => {
  assert.match((await ask("/hold?n=2", { mac: dead, spare: true })).text, />https:\/\/spare\.example\/voice</);
});
test("hold: the Mac came back first, the call goes to the Mac", async () => {
  assert.match((await ask("/hold?n=1", { mac: up })).text, />\/voice\?n=2</);
});
test("hold: a Mac that is well but keeps failing calls loses to the spare", async () => {
  assert.match((await ask("/hold?n=5", { mac: up, spare: true })).text, /spare\.example/);
});
test("nobody answers: it ends, and says so", async () => {
  let n = 1, rounds = 0;
  for (;;) { const t = (await ask(`/hold?n=${n}`, { mac: dead })).text; const m = t.match(/n=(\d+)/); if (!m) { assert.match(t, /Goodbye/); break; } n = +m[1]; assert.ok(++rounds < 30); }
  assert.equal(rounds, 14);
});
test("a Mac that says it is well and always fails the call does not go round for ever", async () => {
  const mac = async (u) => u.endsWith("/health") ? new Response("{}") : bad(); let p = "/voice", i = 0;
  for (;;) { const t = (await ask(p, { mac })).text; const m = t.match(/>(\/(?:hold|voice)\?n=\d+)</); if (!m) { assert.match(t, /Goodbye/); break; } p = m[1]; assert.ok(++i < 40); }
});
test("the call broke in the middle: an apology and a new start; one that ended is put down", async () => {
  assert.match((await ask("/after", { mac: dead, form: { SessionStatus: "failed" } })).text, /our side.*\/hold\?n=1/s);
  assert.match((await ask("/after", { mac: dead, form: { SessionStatus: "completed" } })).text, /<Hangup\/>/);
  assert.match((await ask("/after", { mac: dead, form: { HandoffData: "{}" } })).text, /<Hangup\/>/);
});
test("other pages say 503 and wake nobody", async () => {
  const r = await ask("/ring.wav", { mac: dead }); assert.equal(r.status, 503); assert.equal(r.woke, 0);
});

test("the real call is over and the Mac is down: the line is put down, nobody is woken", async () => {
  const r = await ask("/rang", { mac: dead, form: { DialCallStatus: "completed" } });
  assert.match(r.text, /<Hangup\/>/); assert.equal(r.woke, 0);
});
