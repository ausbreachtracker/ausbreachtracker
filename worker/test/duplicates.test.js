import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { handle } from "../src/index.js";
import { issueFor, readForm } from "../src/check.js";
import { WINDOW_DAYS, readReport, sameReport, slugify } from "../src/duplicates.js";
import { makeStamp } from "../src/stamp.js";
import { GOOD, NOW, SECRET, env, fakeGitHub, formData } from "./helpers.js";

const LINK = GOOD.sources;
const OTHER_LINK = "https://www.sbs.com.au/news/article/another/1";
const issue = (number, changes = {}) => ({
  number,
  html_url: `https://github.com/owner/tracker/issues/${number}`,
  body: issueFor(readForm(formData({ ...GOOD, ...changes }), "2026-12-18").answers).body,
});
const entry = (changes = {}) => ({
  id: "2026-12-17-sample-widgets", organisation: "Sample Widgets", disclosed: "2026-12-17",
  sources: [{ url: LINK, site: "abc.net.au" }], ...changes,
});

async function send(github, changes = {}, stamp = undefined) {
  stamp ??= await makeStamp(SECRET, NOW / 1000 - 60);
  const request = new Request("https://report.ausbreachtracker.com/", {
    method: "POST", body: formData({ stamp, ...GOOD, ...changes }),
  });
  const response = await handle(request, env(), { now: NOW, fetcher: github.fetcher });
  return { status: response.status, text: await response.text() };
}

const opened = (github) => github.calls.filter((call) => call.method === "POST" && call.url.endsWith("/issues")).length;
const hidden = (text, name) => new RegExp(`name="${name}" value="([^"]*)"`).exec(text)[1];

test("the window is the robot's", () => {
  const settings = JSON.parse(readFileSync(new URL("../../config/settings.json", import.meta.url), "utf8"));
  assert.equal(WINDOW_DAYS, settings.limits.duplicate_window_days);
});

test("names are compared as validate.slugify does", () => {
  assert.equal(slugify("Dan Murphy's"), "dan-murphys");
  assert.equal(slugify("  NESTLÉ & Co. "), "nestle-co");
  assert.equal(slugify("MatchWorks"), slugify("Matchworks"));
});

test("the same link, or the same organisation within a week, is the same report", () => {
  const one = { organisation: "Sample Widgets", disclosed: "2026-12-17", sources: [LINK] };
  const other = (changes) => ({ organisation: "Other Org", disclosed: "2026-01-01", sources: [OTHER_LINK], ...changes });
  assert.ok(sameReport(one, other({ sources: [LINK.replace("www.", "") + "/"] })));
  assert.ok(sameReport(one, other({ organisation: "SAMPLE widgets", disclosed: "2026-12-10T09:00+11:00" })));
  assert.ok(!sameReport(one, other({ organisation: "Sample Widgets", disclosed: "2026-12-09" })));
  assert.ok(!sameReport(one, other({ disclosed: "2026-12-17" })));
});

test("a report is read back from its issue, and other issues are not reports", () => {
  assert.deepEqual(readReport(issue(5, { sources: `${LINK}\n${OTHER_LINK}` }).body),
    { organisation: "Sample Widgets", disclosed: "2026-12-17", sources: [LINK, OTHER_LINK] });
  assert.equal(readReport("The date on one entry is wrong."), null);
  assert.equal(readReport(null), null);
});

test("a breach that is waiting to be checked is pointed out, and nothing is sent", async () => {
  const github = fakeGitHub({ open: [issue(150)] });
  const { status, text } = await send(github, { organisation: "SAMPLE Widgets" });
  assert.equal(status, 409);
  assert.match(text, /This may already be reported/);
  assert.match(text, /href="https:\/\/github\.com\/owner\/tracker\/issues\/150"[^>]*>Report #150 is waiting/);
  assert.match(text, /value="SAMPLE Widgets"/);
  assert.equal(opened(github), 0);
});

test("a breach that is on the tracker is pointed out", async () => {
  const github = fakeGitHub({ entries: [entry()] });
  const { status, text } = await send(github, { sources: OTHER_LINK });
  assert.equal(status, 409);
  assert.match(text, /href="https:\/\/ausbreachtracker\.com\/breaches\/2026-12-17-sample-widgets\/"[^>]*>Sample Widgets is already on the tracker/);
  assert.equal(opened(github), 0);
});

test("pressing Send anyway sends it, even straight away", async () => {
  const github = fakeGitHub({ open: [issue(150)], entries: [entry()] });
  const { text } = await send(github);
  assert.match(text, /<button type="submit" form="report" class="send">Send anyway/);
  const again = await send(github, { seen: hidden(text, "seen") }, hidden(text, "stamp"));
  assert.equal(again.status, 200);
  assert.match(again.text, /Thanks, your report is in/);
  assert.equal(opened(github), 1);
});

test("someone who then changes the report is warned about a different one", async () => {
  const github = fakeGitHub({ open: [issue(150), issue(151, { organisation: "Other Org", sources: OTHER_LINK })] });
  const { text } = await send(github);
  assert.equal(hidden(text, "seen"), "issue-150");
  const again = await send(github, { organisation: "Other Org", sources: OTHER_LINK, seen: "issue-150" });
  assert.equal(again.status, 409);
  assert.match(again.text, /issues\/151/);
});

test("having been warned is remembered when something else needs fixing", async () => {
  const { status, text } = await send(fakeGitHub(), { disclosed: "", seen: "issue-150 <x>" });
  assert.equal(status, 422);
  assert.equal(hidden(text, "seen"), "issue-150");
});

test("other breaches, other issues and pull requests are not pointed out", async () => {
  const github = fakeGitHub({
    open: [issue(150, { organisation: "Other Org", sources: OTHER_LINK }), { ...issue(151), pull_request: {} },
      { number: 152, body: "A question." }],
    entries: [entry({ disclosed: "2026-07-01", sources: [{ url: OTHER_LINK }] })],
  });
  assert.equal((await send(github)).status, 200);
  assert.equal(opened(github), 1);
});

test("a tracker that cannot be read does not stop a report", async () => {
  const github = fakeGitHub({ entries: null });
  assert.equal((await send(github)).status, 200);
  assert.equal(opened(github), 1);
});

test("names from elsewhere are escaped", async () => {
  const { text } = await send(fakeGitHub({ entries: [entry({ organisation: "<script>x</script>" })] }));
  assert.doesNotMatch(text, /<script>/);
});
