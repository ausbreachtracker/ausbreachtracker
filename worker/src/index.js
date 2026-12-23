// The website report form, for people without a GitHub account.
//
//   GET  /  shows the form.
//   POST /  checks the answers and, if they are fine, opens a GitHub issue
//           with them as the tracker's GitHub App. The "Report form" workflow
//           then turns the issue into a pull request, and the robot holds it
//           for a person. See docs/MAINTAINING.md, "Reports from the website form".
//
//   GET  /edit  asks for the edit code of a report already sent.
//   POST /edit  opens that report in the form, and saves the changes to its
//           issue. The workflow then updates the pull request. See edit.js.
//
//   GET  /update  asks what is wrong with, or new about, a report that is on
//           the tracker. ?report=<entry name> fills in which one.
//   POST /update  opens an issue with the answers. No workflow acts on it: it
//           waits for a person or the news check. See update.js.
//
// Before anything reaches GitHub, a report must pass these, in this order:
//   - a hidden field that people never see is still empty (robots fill it in;
//     they are shown the thank-you page and nothing is sent),
//   - the answers pass the same checks as an entry (mistakes are shown on the
//     page, with the answers kept),
//   - the page was open for at least a few seconds (a signed time stamp),
//   - this connection has not sent several reports in the last minute
//     (Cloudflare's rate limiter; the address is not stored by the tracker),
//   - fewer than DAILY_LIMIT reports came through this form in the last day,
//   - no report of the same breach is published or waiting to be checked, or
//     the person was told about it and pressed "Send anyway".
// /update makes the same checks, except the last, and has a daily limit of its
// own (UPDATES_DAILY_LIMIT).
//
// Nothing about the visitor is kept or passed on: no cookies, no logs (see
// wrangler.jsonc), and the issue holds only the answers.

import { answersFrom, readForm, issueFor } from "./check.js";
import { checkLine, codeFor, findReport, makeSecret, readCode } from "./edit.js";
import { codePage, formPage, savedPage, thanksPage, updatePage, updateThanksPage } from "./page.js";
import { makeStamp, checkStamp } from "./stamp.js";
import { findDuplicates, published } from "./duplicates.js";
import { isUpdate, readUpdate, updateIssueFor } from "./update.js";
import { GitHub, GitHubError } from "./github.js";

const MAX_BODY_BYTES = 16384;

const PAGE_HEADERS = {
  "Content-Type": "text/html; charset=utf-8",
  "Cache-Control": "no-store",
  "Content-Security-Policy":
    "default-src 'none'; style-src 'self'; font-src 'self'; img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
};

export const BANNERS = {
  tooBig: "That was too much text to send. Please shorten your answers and send again.",
  unreadable: "Your report couldn't be read. Please try again.",
  tooFast: "That was very quick. Please check your answers and press Send report again.",
  stale: "This page was open for a long time. Please check your answers and press Send report again.",
  busy: "Please wait a minute and try again.",
  daily: "We've had a lot of reports today. Please try again tomorrow, or use the GitHub form.",
  wrongCode: "That code doesn't match a report. Please check it and try again.",
  closed: "This report can't be edited any more. That happens once it is published or closed, once a Breach Tracker database maintainer has changed its wording, or after 10 edits. If you have something new to add, please send a new report.",
  notOpened: "Your report couldn't be opened because GitHub didn't answer. Please try again in a few minutes.",
  notSaved: "Your changes weren't saved because GitHub didn't answer. Please try again in a few minutes.",
  listDown: "The list of reports couldn't be read just now. Please try again in a few minutes.",
  notListed: "That report isn't on the tracker any more. Please pick one from the list.",
  dailyUpdates: "We've had a lot of these today. Please try again tomorrow.",
  github: "Your report wasn't sent because GitHub didn't answer. Please try again in a few minutes.",
};

function page(html, status = 200) {
  return new Response(html, { status, headers: PAGE_HEADERS });
}

/** The latest calendar date anywhere in the world right now, as validate.py allows. */
export function latestToday(nowMs) {
  return new Date(nowMs + 14 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

/** A connection may send 3 times a minute, counted by Cloudflare. */
async function sentTooOften(request, env) {
  const { success } = await env.RATE_LIMITER.limit({ key: request.headers.get("cf-connecting-ip") || "unknown" });
  return !success;
}

/** The form a page sent back: { form }, or { problem, status } when it can't be read. */
async function readBody(request) {
  if (Number(request.headers.get("content-length") || 0) > MAX_BODY_BYTES) {
    return { problem: BANNERS.tooBig, status: 413 };
  }
  try {
    return { form: await request.formData() };
  } catch {
    return { problem: BANNERS.unreadable, status: 400 };
  }
}

/** /edit: open a report with its edit code, then save the changes. */
async function handleEdit(request, env, { now, fetcher }) {
  if (request.method !== "POST") return page(codePage());
  const { form, problem, status: refused } = await readBody(request);
  if (problem) return page(codePage({ problem }), refused);

  const code = String(form.get("code") ?? "").trim();
  const saving = form.get("save") === "yes";
  if (!readCode(code)) return page(codePage({ code, problem: BANNERS.wrongCode }), 422);
  const { answers, problems } = saving ? readForm(form, latestToday(now)) : { answers: {}, problems: {} };
  const number = readCode(code).number;
  const editing = { code, number, url: `https://github.com/${env.GITHUB_REPO}/issues/${number}` };
  const again = (changes, status) => page(saving
    ? formPage({ stamp: "", answers, editing, ...changes })
    : codePage({ code, problem: changes.banner }), status);
  if (Object.keys(problems).length > 0) return again({ problems }, 422);
  if (await sentTooOften(request, env)) return again({ banner: BANNERS.busy }, 429);

  const github = new GitHub(env, fetcher, now / 1000);
  try {
    const found = await findReport(code, github, env.APP_LOGIN);
    if (found.problem === "wrong") return page(codePage({ code, problem: BANNERS.wrongCode }), 422);
    if (found.problem === "closed") return page(codePage({ problem: BANNERS.closed }), 409);
    if (!saving) return page(formPage({ stamp: "", answers: answersFrom(found.issue.body), editing }));
    const { title, body } = issueFor(answers, await checkLine(readCode(code).secret));
    await github.updateIssue(number, title, body);
    return page(savedPage(editing.url));
  } catch (err) {
    if (err instanceof GitHubError) return again({ banner: saving ? BANNERS.notSaved : BANNERS.notOpened }, 502);
    throw err;
  }
}

/** /update: send a mistake in, or new information about, a report on the tracker. */
async function handleUpdate(request, env, url, { now, fetcher }) {
  const seconds = now / 1000;
  const stamp = await makeStamp(env.FORM_SECRET, seconds);
  if (request.method !== "POST") {
    const reports = await published(fetcher);
    if (!reports) return page(updatePage({ stamp, banner: BANNERS.listDown }), 502);
    const asked = url.searchParams.get("report");
    const report = reports.find(({ key }) => key === asked);
    return page(updatePage({ stamp, reports, report, banner: asked && !report ? BANNERS.notListed : "" }));
  }
  const { form, problem, status: refused } = await readBody(request);
  if (!problem && String(form.get("website_url") ?? "") !== "") return page(updateThanksPage(""));

  const reports = await published(fetcher);
  if (problem) return page(updatePage({ stamp, reports: reports ?? [], banner: problem }), refused);
  const { answers, problems, report } = readUpdate(form, reports ?? []);
  const again = (changes, status) =>
    page(updatePage({ stamp, reports: reports ?? [], report, answers, ...changes }), status);
  if (!reports) return again({ banner: BANNERS.listDown }, 502);
  const timing = await checkStamp(env.FORM_SECRET, form.get("stamp"), seconds);
  if (timing === "too-fast") return again({ banner: BANNERS.tooFast }, 429);
  if (timing !== "ok") return again({ banner: BANNERS.stale }, 400);
  if (Object.keys(problems).length > 0) return again({ problems }, 422);
  if (await sentTooOften(request, env)) return again({ banner: BANNERS.busy }, 429);

  const github = new GitHub(env, fetcher, seconds);
  try {
    if (await github.issuesInLastDay(env.APP_LOGIN, isUpdate) >= Number(env.UPDATES_DAILY_LIMIT)) {
      return again({ banner: BANNERS.dailyUpdates }, 429);
    }
    const { title, body } = updateIssueFor(answers, report);
    const issue = await github.openIssue(title, body);
    return page(updateThanksPage(issue.url));
  } catch (err) {
    if (err instanceof GitHubError) return again({ banner: BANNERS.github }, 502);
    throw err;
  }
}

export async function handle(request, env, { now = Date.now(), fetcher = fetch } = {}) {
  const url = new URL(request.url);
  if (!["/", "/edit", "/update"].includes(url.pathname)) {
    return new Response("Not found", { status: 404, headers: { "Content-Type": "text/plain; charset=utf-8" } });
  }
  if (!["GET", "HEAD", "POST"].includes(request.method)) {
    return new Response("Method not allowed", { status: 405, headers: { Allow: "GET, HEAD, POST" } });
  }
  if (url.pathname === "/edit") return handleEdit(request, env, { now, fetcher });
  if (url.pathname === "/update") return handleUpdate(request, env, url, { now, fetcher });
  const seconds = now / 1000;
  const stamp = await makeStamp(env.FORM_SECRET, seconds);
  if (request.method !== "POST") return page(formPage({ stamp }));
  const { form, problem, status } = await readBody(request);
  if (problem) return page(formPage({ stamp, banner: problem }), status);

  if (String(form.get("website_url") ?? "") !== "") {
    return page(thanksPage(""));
  }

  const { answers, problems } = readForm(form, latestToday(now));
  const seen = String(form.get("seen") ?? "").split(" ").filter((key) => /^[a-z0-9-]+$/.test(key));
  const timing = await checkStamp(env.FORM_SECRET, form.get("stamp"), seconds);
  if (timing === "too-fast") return page(formPage({ stamp, answers, seen, banner: BANNERS.tooFast }), 429);
  if (timing !== "ok") return page(formPage({ stamp, answers, seen, banner: BANNERS.stale }), 400);
  if (Object.keys(problems).length > 0) return page(formPage({ stamp, answers, problems, seen }), 422);

  if (await sentTooOften(request, env)) return page(formPage({ stamp, answers, seen, banner: BANNERS.busy }), 429);

  const github = new GitHub(env, fetcher, seconds);
  try {
    if (await github.issuesInLastDay(env.APP_LOGIN, (body) => !isUpdate(body)) >= Number(env.DAILY_LIMIT)) {
      return page(formPage({ stamp, answers, seen, banner: BANNERS.daily }), 429);
    }
    const duplicates = await findDuplicates(answers, github, fetcher);
    if (duplicates.some(({ key }) => !seen.includes(key))) {
      // The stamp that was just accepted goes back, so pressing "Send anyway"
      // straight away is not taken for a robot.
      return page(formPage({
        stamp: form.get("stamp"), answers, duplicates, seen: duplicates.map(({ key }) => key),
      }), 409);
    }
    const secret = makeSecret();
    const { title, body } = issueFor(answers, await checkLine(secret));
    const issue = await github.openIssue(title, body);
    return page(thanksPage(issue.url, codeFor(issue.number, secret)));
  } catch (err) {
    if (err instanceof GitHubError) return page(formPage({ stamp, answers, seen, banner: BANNERS.github }), 502);
    throw err;
  }
}

export default {
  fetch(request, env) {
    return handle(request, env);
  },
};
