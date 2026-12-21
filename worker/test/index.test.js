import { test } from "node:test";
import assert from "node:assert/strict";
import { handle, BANNERS, latestToday } from "../src/index.js";
import { makeStamp } from "../src/stamp.js";
import { GOOD, NOW, SECRET, env, fakeGitHub, formData } from "./helpers.js";

const ORIGIN = "https://report.ausbreachtracker.com/";

async function send(answers, { setup = env(), github = fakeGitHub(), age = 60 } = {}) {
  const stamp = await makeStamp(SECRET, NOW / 1000 - age);
  const request = new Request(ORIGIN, { method: "POST", body: formData({ stamp, ...answers }) });
  const response = await handle(request, setup, { now: NOW, fetcher: github.fetcher });
  return { response, text: await response.text(), github };
}

const opened = (github) => github.calls.filter((call) => call.method === "POST" && call.url.endsWith("/issues"));

test("the form page is plain, private and carries a stamp", async () => {
  const response = await handle(new Request(ORIGIN), env(), { now: NOW });
  assert.equal(response.status, 200);
  const csp = response.headers.get("Content-Security-Policy");
  assert.match(csp, /default-src 'none'/);
  assert.match(csp, /form-action 'self'/);
  assert.doesNotMatch(csp, /script-src/);
  assert.equal(response.headers.get("Set-Cookie"), null);
  const text = await response.text();
  assert.match(text, /name="stamp" value="\d+\.[0-9a-f]{64}"/);
  assert.doesNotMatch(text, /<script/);
  // Only links to the tracker and to GitHub's form; nothing is loaded from elsewhere.
  assert.doesNotMatch(text, /(?:src|href|action)="https?:\/\/(?!ausbreachtracker\.com\/|github\.com\/)/);
  assert.doesNotMatch(text, /src="https?:/);
  assert.match(text, /issues\/new\?template=report-a-breach\.yml/);
});

test("phones are asked not to capitalise or correct the links box", async () => {
  const text = await (await handle(new Request(ORIGIN), env(), { now: NOW })).text();
  assert.match(text, /<textarea id="sources"[^>]* autocapitalize="none" autocorrect="off" spellcheck="false"/);
});

test("a link typed with a capital H is accepted", async () => {
  const { response, github } = await send({ ...GOOD, sources: "Https://www.abc.net.au/news/2026-12-17/sample-widgets-breach/1" });
  assert.equal(response.status, 200);
  assert.equal(github.calls.filter((call) => call.url.endsWith("/issues")).length, 1);
});

test("other addresses are not found", async () => {
  const response = await handle(new Request(`${ORIGIN}admin`), env(), { now: NOW });
  assert.equal(response.status, 404);
});

test("a good report becomes an issue, and the visitor gets its link", async () => {
  const { response, text, github } = await send(GOOD);
  assert.equal(response.status, 200);
  assert.match(text, /Thanks, your report is in/);
  assert.match(text, /href="https:\/\/github\.com\/owner\/tracker\/issues\/123"/);
  const [post] = opened(github);
  const { title, body } = JSON.parse(post.body);
  assert.equal(title, "Report: Sample Widgets");
  assert.match(body, /### Which organisation was breached\?\n\nSample Widgets\n/);
});

test("nothing about the visitor is sent to GitHub", async () => {
  const stamp = await makeStamp(SECRET, NOW / 1000 - 60);
  const github = fakeGitHub();
  const request = new Request(ORIGIN, {
    method: "POST",
    body: formData({ stamp, ...GOOD }),
    headers: { "cf-connecting-ip": "203.0.113.9", "user-agent": "Visitor Browser 1.0" },
  });
  await handle(request, env(), { now: NOW, fetcher: github.fetcher });
  const sent = JSON.stringify(github.calls);
  assert.doesNotMatch(sent, /203\.0\.113\.9|Visitor Browser/);
});

test("a filled-in hidden field gets a thank-you and sends nothing", async () => {
  const { response, text, github } = await send({ ...GOOD, website_url: "https://spam.example" });
  assert.equal(response.status, 200);
  assert.match(text, /Thanks/);
  assert.equal(github.calls.length, 0);
});

test("mistakes are shown on the page with the answers kept", async () => {
  const { response, text, github } = await send({ ...GOOD, disclosed: "", sources: "www.example.com.au/a" });
  assert.equal(response.status, 422);
  assert.match(text, /Please fix the 2 points marked below/);
  assert.match(text, /Please add the date it became public/);
  assert.match(text, /value="Sample Widgets"/);
  assert.match(text, />www\.example\.com\.au\/a<\/textarea>/);
  assert.equal(github.calls.length, 0);
});

test("answers shown again are escaped", async () => {
  const { text } = await send({ ...GOOD, organisation: "<script>x</script>" });
  assert.doesNotMatch(text, /<script>x/);
  assert.match(text, /&lt;script&gt;/);
});

test("a form sent within seconds of loading is turned back", async () => {
  const { response, text, github } = await send(GOOD, { age: 1 });
  assert.equal(response.status, 429);
  assert.ok(text.includes(BANNERS.tooFast.replace(/'/g, "&#39;")));
  assert.equal(github.calls.length, 0);
});

test("a made-up stamp is turned back", async () => {
  const github = fakeGitHub();
  const request = new Request(ORIGIN, { method: "POST", body: formData({ stamp: "1.abc", ...GOOD }) });
  const response = await handle(request, env(), { now: NOW, fetcher: github.fetcher });
  assert.equal(response.status, 400);
  assert.equal(github.calls.length, 0);
});

test("too many sends from one connection wait a minute", async () => {
  const keys = [];
  const setup = env({ RATE_LIMITER: { limit: async ({ key }) => { keys.push(key); return { success: false }; } } });
  const { response, text, github } = await send(GOOD, { setup });
  assert.equal(response.status, 429);
  assert.match(text, /wait a minute/);
  assert.equal(github.calls.length, 0);
  assert.equal(keys.length, 1);
});

test("the daily limit stops new issues", async () => {
  const recent = Array.from({ length: 10 }, (_, i) => ({
    number: i + 1, created_at: "2026-12-17T20:00:00Z", user: { login: "ausbreachtracker-form[bot]" },
  }));
  const { response, text, github } = await send(GOOD, { github: fakeGitHub({ recent }) });
  assert.equal(response.status, 429);
  assert.match(text, /a lot of reports today/);
  assert.equal(opened(github).length, 0);
});

test("when GitHub does not answer, the visitor is told and keeps their answers", async () => {
  const { response, text } = await send(GOOD, { github: fakeGitHub({ fail: true }) });
  assert.equal(response.status, 502);
  assert.match(text, /GitHub didn(&#39;|')t answer/);
  assert.match(text, /value="Sample Widgets"/);
});

test("a very large send is refused before it is read", async () => {
  const github = fakeGitHub();
  const request = new Request(ORIGIN, {
    method: "POST", body: "x=1", headers: { "content-length": "20000", "content-type": "application/x-www-form-urlencoded" },
  });
  const response = await handle(request, env(), { now: NOW, fetcher: github.fetcher });
  assert.equal(response.status, 413);
  assert.equal(github.calls.length, 0);
});

test("the latest date anywhere is used for the future-date check", () => {
  assert.equal(latestToday(Date.parse("2026-12-18T10:00:00Z")), "2026-12-19");
  assert.equal(latestToday(Date.parse("2026-12-18T09:59:00Z")), "2026-12-18");
});
