import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { handle, BANNERS } from "../src/index.js";
import { issueFor, readForm } from "../src/check.js";
import { makeStamp } from "../src/stamp.js";
import { isUpdate } from "../src/update.js";
import { GOOD, NOW, SECRET, env, fakeGitHub, formData } from "./helpers.js";

const PAGE = "https://report.ausbreachtracker.com/update";
const ID = "2026-12-17-sample-widgets";
const entry = (changes = {}) => ({
  id: ID, organisation: "Sample Widgets", disclosed: "2026-12-17T14:30+11:00",
  sources: [{ url: GOOD.sources }], data_exposed: ["names", "email addresses"], ...changes,
});
const UPDATE = {
  report: ID, kind: "update", change: "The store now says dates of birth were\nalso accessed.",
  data_added: ["Dates of birth", "ID documents (driver's licence, passport, Medicare card)"],
  sources: "https://www.abc.net.au/news/2026-12-18/sample-widgets-update/2", privacy: "yes",
};
const plain = (text) => text.replace(/&#39;/g, "'");
const tracker = (options = {}) => fakeGitHub({ entries: [entry()], ...options });
const opened = (github) => github.calls.filter((call) => call.method === "POST" && call.url.endsWith("/issues"));

async function open(query = "", github = tracker()) {
  const response = await handle(new Request(PAGE + query), env(), { now: NOW, fetcher: github.fetcher });
  return { status: response.status, text: plain(await response.text()), headers: response.headers };
}

async function send(changes = {}, { github = tracker(), setup = env(), age = 60 } = {}) {
  const stamp = await makeStamp(SECRET, NOW / 1000 - age);
  const request = new Request(PAGE, {
    method: "POST", body: formData({ stamp, ...UPDATE, ...changes }), headers: { "cf-connecting-ip": "203.0.113.9" },
  });
  const response = await handle(request, setup, { now: NOW, fetcher: github.fetcher });
  return { status: response.status, text: plain(await response.text()), github };
}

test("a link from a report fills in which one it is", async () => {
  const { status, text, headers } = await open(`?report=${ID}`);
  assert.equal(status, 200);
  assert.ok(text.includes(`<input type="hidden" name="report" value="${ID}">`));
  assert.match(text, /Sample Widgets<\/a>, disclosed 17 Dec 2026/);
  assert.match(text, /Kinds of data listed now: names, email addresses/);
  assert.doesNotMatch(text, /<select/);
  assert.equal(headers.get("Set-Cookie"), null);
  assert.doesNotMatch(text, /<script|src="https?:/);
  assert.match(text, /sets no cookies/);
});

test("without one, the reports are listed A to Z to pick from", async () => {
  const { text } = await open("", tracker({ entries: [entry({ id: "2026-12-01-zed", organisation: "Zed" }), entry()] }));
  assert.match(text, /<select id="report"/);
  assert.ok(text.indexOf(">Sample Widgets (17 Dec 2026)<") < text.indexOf(">Zed (17 Dec 2026)<"));
});

test("a report that isn't on the tracker is not filled in or repeated", async () => {
  const { status, text } = await open("?report=<script>x</script>");
  assert.equal(status, 200);
  assert.ok(text.includes(BANNERS.notListed));
  assert.match(text, /<select id="report"/);
  assert.doesNotMatch(text, /script>x/);
});

test("new information becomes an issue, exactly as in the sample", async () => {
  const { status, text, github } = await send();
  assert.equal(status, 200);
  assert.match(text, /href="https:\/\/github\.com\/owner\/tracker\/issues\/123"/);
  const [post] = opened(github);
  const { title, body } = JSON.parse(post.body);
  assert.equal(title, "Update: Sample Widgets");
  assert.equal(body, readFileSync(new URL("sample-update.md", import.meta.url), "utf8"));
  assert.ok(isUpdate(body));
  assert.doesNotMatch(JSON.stringify(github.calls), /203\.0\.113\.9/);
});

test("a mistake needs no link, but new information does", async () => {
  const mistake = await send({ kind: "mistake", sources: "", data_added: [] });
  assert.equal(mistake.status, 200);
  const { title, body } = JSON.parse(opened(mistake.github)[0].body);
  assert.equal(title, "Mistake: Sample Widgets");
  assert.match(body, /### Public link\(s\)\n\n_No response_/);
  const update = await send({ sources: "" });
  assert.equal(update.status, 422);
  assert.match(update.text, /New information needs a public link/);
  assert.equal(opened(update.github).length, 0);
});

test("answers that need fixing are kept, and nothing is sent", async () => {
  const cases = [
    [{ report: "2026-01-01-nobody" }, /Please pick a report from the list/],
    [{ report: "" }, /Please pick a report from the list/],
    [{ kind: "" }, /Please pick one/], [{ kind: "constructor" }, /Please pick one/],
    [{ change: "" }, /Please say what should change/], [{ change: "x".repeat(501) }, /under 500 characters/],
    [{ change: "Ask @someone" }, /simple punctuation only/], [{ change: "See example.com for more" }, /leave web addresses out of this box/],
    [{ kind: "mistake", sources: "http://example.com.au/a" }, /must start with https/],
    [{ data_added: ["The notice or article doesn't say"] }, /Please pick from the list/],
    [{ privacy: "" }, /Please tick this box/],
  ];
  for (const [changes, message] of cases) {
    const { status, text, github } = await send(changes);
    assert.equal(status, 422, JSON.stringify(changes));
    assert.match(text, message);
    assert.equal(opened(github).length, 0);
  }
  const { text } = await send({ privacy: "" });
  assert.match(text, /value="update" checked/);
  assert.match(text, /value="Dates of birth" checked/);
  assert.match(text, /dates of birth were also accessed\.<\/textarea>/);
  assert.match(text, /sample-widgets-update\/2<\/textarea>/);
});

test("robots, floods and GitHub failures are handled as on the report form", async () => {
  const hidden = await send({ website_url: "https://spam.example" });
  assert.equal(hidden.status, 200);
  assert.equal(hidden.github.calls.length, 0);
  const busy = env({ RATE_LIMITER: { limit: async () => ({ success: false }) } });
  for (const [options, status, words] of [
    [{ age: 1 }, 429, BANNERS.tooFast], [{ age: 7 * 60 * 60 }, 400, BANNERS.stale],
    [{ setup: busy }, 429, BANNERS.busy], [{ github: tracker({ fail: true }) }, 502, BANNERS.github]]) {
    const { status: got, text, github } = await send({}, options);
    assert.equal(got, status);
    assert.ok(text.includes(words));
    assert.match(text, /also accessed\.<\/textarea>/);
    assert.equal(opened(github).length, 0);
  }
});

test("when the tracker can't be read, what was picked and typed is kept", async () => {
  const { status, text, github } = await send({}, { github: tracker({ entries: null }) });
  assert.equal(status, 502);
  assert.ok(text.includes(BANNERS.listDown));
  assert.ok(text.includes(`name="report" value="${ID}"`));
  assert.match(text, /also accessed\.<\/textarea>/);
  assert.equal(opened(github).length, 0);
  const opening = await open("", tracker({ entries: null }));
  assert.equal(opening.status, 502);
  assert.doesNotMatch(opening.text, /<form/);
});

test("updates and new reports each have their own daily limit", async () => {
  const sample = readFileSync(new URL("sample-update.md", import.meta.url), "utf8");
  const report = issueFor(readForm(formData(GOOD), "2026-12-18").answers).body;
  const ten = (body) => Array.from({ length: 10 }, (_, i) => ({
    number: i + 1, body, created_at: "2026-12-17T20:00:00Z", user: { login: "ausbreachtracker-form[bot]" },
  }));
  const full = await send({}, { github: tracker({ recent: ten(sample) }) });
  assert.equal(full.status, 429);
  assert.ok(full.text.includes(BANNERS.dailyUpdates));
  assert.equal((await send({}, { github: tracker({ recent: ten(report) }) })).status, 200);

  const github = fakeGitHub({ recent: ten(sample) });
  const stamp = await makeStamp(SECRET, NOW / 1000 - 60);
  const request = new Request("https://report.ausbreachtracker.com/", { method: "POST", body: formData({ stamp, ...GOOD }) });
  assert.equal((await handle(request, env(), { now: NOW, fetcher: github.fetcher })).status, 200);
});
