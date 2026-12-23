// Edit codes: how someone without an account can change a report they sent
// while it waits to be checked.
//
// When a report is sent, a random code is shown once on the thank-you page.
// Only a fingerprint of it (SHA-256) is kept, in a hidden line of the public
// issue. The fingerprint can check a code but can't be turned back into one,
// so nobody, the tracker included, can look a code up or make it again. The
// code says nothing about who sent the report.
//
// A code works while the report's issue is open and does not carry the
// "editing-closed" label, which tools/tracker/intake.py puts on once anyone
// else has changed the wording.

import { GitHubError } from "./github.js";

// The same name as LABEL_EDITING_CLOSED in tools/tracker/intake.py. A test there checks.
export const CLOSED_LABEL = "editing-closed";
// 32 letters and numbers, without the ones easily mistaken for others (I, L, O, U).
const ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
const SECRET_LENGTH = 20;   // 5 bits each: 100 bits, far too many to guess
const CODE_RE = new RegExp(`^([1-9][0-9]{0,8})([${ALPHABET}]{${SECRET_LENGTH}})$`);
const CHECK_RE = /^<!-- edit-code-check: ([0-9a-f]{64}) -->$/m;

/** The random part of a new code. */
export function makeSecret() {
  const bytes = crypto.getRandomValues(new Uint8Array(SECRET_LENGTH));
  return [...bytes].map((byte) => ALPHABET[byte % 32]).join("");
}

/** The code as people see it: the report's number, then the random part in groups. */
export function codeFor(number, secret) {
  return `${number}-${secret.match(/.{5}/g).join("-")}`;
}

/** { number, secret } from what someone typed, or null. Case, spaces and dashes don't matter. */
export function readCode(typed) {
  const text = String(typed ?? "").toUpperCase().replace(/[\s\-–—]/g, "").replace(/O/g, "0").replace(/[IL]/g, "1");
  const match = CODE_RE.exec(text);
  return match && { number: Number(match[1]), secret: match[2] };
}

async function fingerprint(secret) {
  const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`edit-code:${secret}`)));
  return [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

/** The hidden line for the issue. It can check the code but not reveal it. */
export async function checkLine(secret) {
  return `<!-- edit-code-check: ${await fingerprint(secret)} -->`;
}

/** The report a code belongs to: { issue }, or { problem: "wrong" | "closed" }. */
export async function findReport(typed, github, appLogin) {
  const code = readCode(typed);
  if (!code) return { problem: "wrong" };
  let issue;
  try {
    issue = await github.issue(code.number);
  } catch (err) {
    if (err instanceof GitHubError && (err.status === 404 || err.status === 410)) return { problem: "wrong" };
    throw err;
  }
  const kept = CHECK_RE.exec(String(issue.body ?? "").replace(/\r/g, ""));
  if (issue.pull_request || !kept || String(issue.user?.login ?? "").toLowerCase() !== appLogin.toLowerCase()
      || kept[1] !== await fingerprint(code.secret)) {
    return { problem: "wrong" };
  }
  if (issue.state !== "open" || issue.labels.some((label) => label.name === CLOSED_LABEL)) return { problem: "closed" };
  return { issue };
}
