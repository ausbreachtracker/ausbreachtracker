import { test } from "node:test";
import assert from "node:assert/strict";
import { handle, BANNERS } from "../src/index.js";
import { answersFrom, issueFor, readForm } from "../src/check.js";
import { checkLine, codeFor, makeSecret, readCode } from "../src/edit.js";
import { DATA_TYPES } from "../src/questions.js";
import { makeStamp } from "../src/stamp.js";
import { GOOD, NOW, SECRET, env, fakeGitHub, formData } from "./helpers.js";

const ORIGIN = "https://report.ausbreachtracker.com/";
const APP = "ausbreachtracker-form[bot]";
const PRIVATE = "ABCDE12345FGHJK67890";
const CODE = `150-ABCDE-12345-FGHJK-67890`;
const plain = (text) => text.replace(/&#39;/g, "'");

async function report(changes = {}, answers = {}) {
  const { body } = issueFor(readForm(formData({ ...GOOD, ...answers }), "2026-12-18").answers, await checkLine(PRIVATE));
  return { number: 150, state: "open", user: { login: APP }, labels: [], body, ...changes };
}

async function post(path, answers, { github = fakeGitHub(), setup = env() } = {}) {
  const request = new Request(ORIGIN + path, { method: "POST", body: formData(answers) });
  const response = await handle(request, setup, { now: NOW, fetcher: github.fetcher });
  return { status: response.status, text: plain(await response.text()), headers: response.headers, github };
}
const patches = (github) => github.calls.filter((call) => call.method === "PATCH");

test("a new code is random, and is read back however it is typed", () => {
  const secret = makeSecret();
  assert.match(secret, /^[0-9A-HJKMNP-TV-Z]{20}$/);
  assert.notEqual(secret, makeSecret());
  assert.deepEqual(readCode(codeFor(150, secret)), { number: 150, secret });
  assert.equal(codeFor(150, PRIVATE), CODE);
  assert.deepEqual(readCode(` ${CODE.toLowerCase().replace(/-/g, " ")} `), { number: 150, secret: PRIVATE });
  assert.deepEqual(readCode("150-ABCDE-I2345-FGHJK-6789O"), { number: 150, secret: PRIVATE });
  for (const bad of ["", "150", "ABCDE-12345", `${CODE}A`, "0-ABCDE-12345-FGHJK-67890", CODE.replace("ABCDE", "ABCD?")]) {
    assert.equal(readCode(bad), null, bad);
  }
});

test("sending a report shows a code once, and GitHub gets only its fingerprint", async () => {
  const github = fakeGitHub();
  const { text } = await post("", { stamp: await makeStamp(SECRET, NOW / 1000 - 60), ...GOOD }, { github });
  const code = /<p class="code">([^<]+)<\/p>/.exec(text)[1];
  const { number, secret } = readCode(code);
  assert.equal(number, 123);
  const { body } = JSON.parse(github.calls.at(-1).body);
  assert.ok(body.includes(await checkLine(secret)));
  const sent = JSON.stringify(github.calls);
  assert.ok(!sent.includes(secret) && !sent.includes(code));
  for (const words of ["shown only once", "nobody can look it up or work it out again, not even us", "up to 10 times", "stops working once the report is verified"]) {
    assert.ok(text.includes(words), words);
  }
});

test("every page says the report does not include an IP address", async () => {
  for (const path of ["", "edit"]) {
    const response = await handle(new Request(ORIGIN + path), env(), { now: NOW });
    assert.equal(response.status, 200);
    assert.equal(response.headers.get("Set-Cookie"), null);
    const text = plain(await response.text());
    assert.match(text, /sets no cookies/);
    assert.match(text, /Your report doesn't include your IP address/);
    assert.doesNotMatch(text, /<script/);
  }
});

test("answers come back from the issue as they were given", () => {
  const { answers } = readForm(formData({
    ...GOOD, parent: "Sample Holdings", occurred: "2026-12-01", occurred_is: "It's the exact day it happened",
    sources: `${GOOD.sources}\nhttps://www.sbs.com.au/news/article/sample/1`,
    data_exposed: DATA_TYPES, third_party: "Yotpo", summary: "The store said a system was accessed.",
  }), "2026-12-18");
  const { privacy, ...given } = answers;
  assert.deepEqual(answersFrom(issueFor(answers, "<!-- x -->").body), given);
  const { privacy: _, ...short } = readForm(formData(GOOD), "2026-12-18").answers;
  assert.deepEqual(answersFrom(issueFor(short).body.replace(/\n/g, "\r\n")), short);
});

test("the right code opens the report with its answers filled in", async () => {
  const github = fakeGitHub({ issues: { 150: await report() } });
  const { status, text, headers } = await post("edit", { code: CODE }, { github });
  assert.equal(status, 200);
  assert.equal(headers.get("Cache-Control"), "no-store");
  assert.match(text, /value="Sample Widgets"/);
  assert.match(text, /value="Names" checked/);
  assert.match(text, /action="\/edit"/);
  assert.match(text, /Save changes/);
  assert.match(text, /Saving doesn't erase what you sent before/);
  assert.doesNotMatch(text, /name="privacy" value="yes" checked/);
  assert.equal(patches(github).length, 0);
});

test("saving rewrites the issue, and the same code still works", async () => {
  const github = fakeGitHub({ issues: { 150: await report() } });
  for (const parent of ["First Holdings", "Second Holdings"]) {
    const { status, text } = await post("edit", { code: CODE, save: "yes", ...GOOD, parent }, { github });
    assert.equal(status, 200);
    assert.match(text, /Your changes are saved/);
    const { title, body } = JSON.parse(patches(github).at(-1).body);
    assert.equal(title, "Report: Sample Widgets");
    assert.ok(body.includes(parent) && body.includes(await checkLine(PRIVATE)));
  }
  assert.ok(patches(github)[0].url.endsWith("/repos/owner/tracker/issues/150"));
});

test("a wrong code, or a report that is not the form's, is turned away", async () => {
  const wrong = CODE.replace("ABCDE", "ABCDF");
  const cases = [
    [wrong, await report()], [CODE.replace("150", "151"), await report()], ["nonsense", await report()],
    [CODE, await report({ user: { login: "mallory" } })], [CODE, await report({ pull_request: {} })],
    [CODE, await report({ body: "no hidden line" })],
  ];
  for (const [code, issue] of cases) {
    for (const extra of [{}, { save: "yes", ...GOOD }]) {
      const github = fakeGitHub({ issues: { 150: issue } });
      const { status, text } = await post("edit", { code, ...extra }, { github });
      assert.equal(status, 422, code);
      assert.ok(text.includes(BANNERS.wrongCode));
      assert.doesNotMatch(text, /Sample Widgets/);
      assert.equal(patches(github).length, 0);
    }
  }
});

test("a report that is closed or already reworded can't be edited", async () => {
  for (const changes of [{ state: "closed" }, { labels: [{ name: "editing-closed" }] }]) {
    for (const extra of [{}, { save: "yes", ...GOOD }]) {
      const github = fakeGitHub({ issues: { 150: await report(changes) } });
      const { status, text } = await post("edit", { code: CODE, ...extra }, { github });
      assert.equal(status, 409);
      assert.ok(text.includes(BANNERS.closed));
      assert.equal(patches(github).length, 0);
    }
  }
});

test("mistakes are shown with the changes kept, and nothing is saved", async () => {
  const github = fakeGitHub({ issues: { 150: await report() } });
  const { status, text } = await post("edit", { code: CODE, save: "yes", ...GOOD, parent: "Kept", sources: "" }, { github });
  assert.equal(status, 422);
  assert.match(text, /value="Kept"/);
  assert.ok(text.includes(`name="code" value="${CODE}"`));
  assert.equal(github.calls.length, 0);
});

test("the limit per connection and a GitHub failure keep what was typed", async () => {
  const busy = env({ RATE_LIMITER: { limit: async () => ({ success: false }) } });
  const saving = { code: CODE, save: "yes", ...GOOD, parent: "Kept" };
  for (const [options, status, words] of [
    [{ setup: busy }, 429, BANNERS.busy], [{ github: fakeGitHub({ fail: true }) }, 502, BANNERS.notSaved]]) {
    const { status: got, text } = await post("edit", saving, options);
    assert.equal(got, status);
    assert.ok(text.includes(words));
    assert.match(text, /value="Kept"/);
    const opening = await post("edit", { code: CODE }, options);
    assert.equal(opening.status, status);
    assert.ok(opening.text.includes(CODE));
  }
});
