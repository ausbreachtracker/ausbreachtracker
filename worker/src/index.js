// The website report form, for people without a GitHub account.
//
//   GET  /  shows the form.
//   POST /  checks the answers and, if they are fine, opens a GitHub issue
//           with them as the tracker's GitHub App. The "Report form" workflow
//           then turns the issue into a pull request, and the robot holds it
//           for a person. See docs/MAINTAINING.md, "Reports from the website form".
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
//
// Nothing about the visitor is kept or passed on: no cookies, no logs (see
// wrangler.jsonc), and the issue holds only the answers.

import { readForm, issueFor } from "./check.js";
import { formPage, thanksPage } from "./page.js";
import { makeStamp, checkStamp } from "./stamp.js";
import { findDuplicates } from "./duplicates.js";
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
  github: "Your report wasn't sent because GitHub didn't answer. Please try again in a few minutes.",
};

function page(html, status = 200) {
  return new Response(html, { status, headers: PAGE_HEADERS });
}

/** The latest calendar date anywhere in the world right now, as validate.py allows. */
export function latestToday(nowMs) {
  return new Date(nowMs + 14 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

export async function handle(request, env, { now = Date.now(), fetcher = fetch } = {}) {
  const url = new URL(request.url);
  if (url.pathname !== "/") {
    return new Response("Not found", { status: 404, headers: { "Content-Type": "text/plain; charset=utf-8" } });
  }
  const seconds = now / 1000;
  const stamp = await makeStamp(env.FORM_SECRET, seconds);
  if (request.method === "GET" || request.method === "HEAD") {
    return page(formPage({ stamp }));
  }
  if (request.method !== "POST") {
    return new Response("Method not allowed", { status: 405, headers: { Allow: "GET, HEAD, POST" } });
  }

  if (Number(request.headers.get("content-length") || 0) > MAX_BODY_BYTES) {
    return page(formPage({ stamp, banner: BANNERS.tooBig }), 413);
  }
  let form;
  try {
    form = await request.formData();
  } catch {
    return page(formPage({ stamp, banner: BANNERS.unreadable }), 400);
  }

  if (String(form.get("website_url") ?? "") !== "") {
    return page(thanksPage(""));
  }

  const { answers, problems } = readForm(form, latestToday(now));
  const seen = String(form.get("seen") ?? "").split(" ").filter((key) => /^[a-z0-9-]+$/.test(key));
  const timing = await checkStamp(env.FORM_SECRET, form.get("stamp"), seconds);
  if (timing === "too-fast") return page(formPage({ stamp, answers, seen, banner: BANNERS.tooFast }), 429);
  if (timing !== "ok") return page(formPage({ stamp, answers, seen, banner: BANNERS.stale }), 400);
  if (Object.keys(problems).length > 0) return page(formPage({ stamp, answers, problems, seen }), 422);

  const { success } = await env.RATE_LIMITER.limit({ key: request.headers.get("cf-connecting-ip") || "unknown" });
  if (!success) return page(formPage({ stamp, answers, seen, banner: BANNERS.busy }), 429);

  const github = new GitHub(env, fetcher, seconds);
  try {
    if (await github.issuesInLastDay(env.APP_LOGIN) >= Number(env.DAILY_LIMIT)) {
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
    const { title, body } = issueFor(answers);
    const issue = await github.openIssue(title, body);
    return page(thanksPage(issue.url));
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
