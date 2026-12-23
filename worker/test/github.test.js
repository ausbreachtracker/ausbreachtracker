import { test } from "node:test";
import assert from "node:assert/strict";
import { createVerify } from "node:crypto";
import { GitHub, GitHubError, appToken } from "../src/github.js";
import { PRIVATE_PEM, PUBLIC_KEY, NOW, env, fakeGitHub } from "./helpers.js";

const decode = (part) => JSON.parse(Buffer.from(part, "base64url").toString());

test("the App token is signed with GitHub's own key file as it comes", async () => {
  const token = await appToken("12345", PRIVATE_PEM, NOW / 1000);
  const [header, claims, signature] = token.split(".");
  assert.deepEqual(decode(header), { alg: "RS256", typ: "JWT" });
  const body = decode(claims);
  assert.equal(body.iss, "12345");
  assert.equal(body.iat, NOW / 1000 - 60);
  assert.ok(body.exp - body.iat <= 600);
  const verify = createVerify("RSA-SHA256");
  verify.update(`${header}.${claims}`);
  assert.ok(verify.verify(PUBLIC_KEY, Buffer.from(signature, "base64url")));
});

test("only the App's own issues from the last day are counted", async () => {
  const app = "ausbreachtracker-form[bot]";
  const { calls, fetcher } = fakeGitHub({ recent: [
    { number: 5, created_at: "2026-12-17T20:00:00Z", user: { login: app } },
    { number: 6, created_at: "2026-12-17T21:00:00Z", user: { login: "alice" } },
    { number: 7, created_at: "2026-12-17T22:00:00Z", user: { login: app }, pull_request: {} },
    { number: 4, created_at: "2026-12-16T01:00:00Z", user: { login: app } },
  ] });
  const github = new GitHub(env(), fetcher, NOW / 1000);
  assert.equal(await github.issuesInLastDay(app, () => true), 1);
  assert.equal(await github.issuesInLastDay(app, () => false), 0);
  assert.equal(calls[0].url, "https://api.github.com/repos/owner/tracker/installation");
  assert.match(calls[0].headers.Authorization, /^Bearer ey/);
  assert.equal(calls[1].url, "https://api.github.com/app/installations/678/access_tokens");
  assert.equal(calls[1].method, "POST");
  assert.match(calls[2].url, /\/repos\/owner\/tracker\/issues\?state=all&since=2026-12-17T03:00:00Z/);
  assert.equal(calls[2].headers.Authorization, "Bearer installation-token");
  assert.ok(calls[2].headers["User-Agent"]);
});

test("the issue is opened with the title and text given", async () => {
  const { calls, fetcher } = fakeGitHub();
  const github = new GitHub(env(), fetcher, NOW / 1000);
  const issue = await github.openIssue("Report: Sample Widgets", "text");
  assert.deepEqual(issue, { number: 123, url: "https://github.com/owner/tracker/issues/123" });
  const post = calls.at(-1);
  assert.equal(post.url, "https://api.github.com/repos/owner/tracker/issues");
  assert.deepEqual(JSON.parse(post.body), { title: "Report: Sample Widgets", body: "text" });
  assert.equal(calls.filter((call) => call.url.endsWith("/access_tokens")).length, 1);
  assert.equal(calls.filter((call) => call.url.endsWith("/installation")).length, 1);
});

test("a GitHub failure is reported as one", async () => {
  const { fetcher } = fakeGitHub({ fail: true });
  await assert.rejects(new GitHub(env(), fetcher, NOW / 1000).openIssue("t", "b"), GitHubError);
});
