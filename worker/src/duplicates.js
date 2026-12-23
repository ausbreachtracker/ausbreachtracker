// Looks for a report of the same breach that is already published or still
// waiting to be checked, so the person can be told before they send. It only
// warns: they can always send anyway, and the robot compares reports again.
//
// Two reports may be the same when they share a link, or name the same
// organisation within a few days of each other. This mirrors same_report in
// tools/tracker/validate.py.

import { QUESTIONS } from "./questions.js";
import { comparable, linkProblem } from "./check.js";
import { TRACKER_URL } from "./page.js";

// "duplicate_window_days" in config/settings.json. A test checks it matches.
export const WINDOW_DAYS = 7;
const PUBLISHED_TIMEOUT_MS = 4000;
const ENTRY_ID_RE = /^[a-z0-9-]+$/;

/** As validate.slugify: "Dan Murphy's" becomes "dan-murphys". */
export function slugify(name) {
  return String(name ?? "").normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase()
    .replace(/['’ʼ`]/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
}

function links(report) {
  return report.sources.filter((link) => linkProblem(link) === null).map(comparable);
}

export function sameReport(one, other) {
  const known = new Set(links(other));
  if (links(one).some((link) => known.has(link))) return true;
  const slug = slugify(one.organisation);
  if (!slug || slug !== slugify(other.organisation)) return false;
  // A date with a time ("2026-12-17T14:30+11:00") counts as the day written.
  const days = [one, other].map((report) => Date.parse(`${report.disclosed.slice(0, 10)}T00:00:00Z`) / 86400000);
  return Math.abs(days[0] - days[1]) <= WINDOW_DAYS;
}

/** The answers in the text of a form report, or null if it is not one. */
export function readReport(body) {
  const answers = {};
  const parts = String(body ?? "").replace(/\r\n?/g, "\n").split(/^### (\S.*?)[ \t]*$/m);
  for (let i = 1; i < parts.length; i += 2) answers[parts[i]] ??= parts[i + 1].trim();
  const organisation = answers[QUESTIONS.organisation];
  const disclosed = answers[QUESTIONS.disclosed];
  const sources = answers[QUESTIONS.sources];
  if (!organisation || !disclosed || !sources) return null;
  const pieces = sources.split(/\s+/).map((piece) => piece.replace(/^[<>,;]+|[<>,;]+$/g, ""));
  return { organisation, disclosed, sources: pieces.filter(Boolean) };
}

/** Everything on the tracker, or nothing if it can't be read just now. */
async function published(fetcher) {
  try {
    const response = await fetcher(`${TRACKER_URL}data.json`, { signal: AbortSignal.timeout(PUBLISHED_TIMEOUT_MS) });
    if (!response.ok) return [];
    return (await response.json()).entries
      .filter((entry) => ENTRY_ID_RE.test(entry.id))
      .map((entry) => ({
        key: entry.id,
        url: `${TRACKER_URL}breaches/${entry.id}/`,
        text: `${entry.organisation} is already on the tracker`,
        organisation: entry.organisation,
        disclosed: entry.disclosed,
        sources: entry.sources.map((source) => source.url),
      }));
  } catch {
    return [];
  }
}

function waiting(issues) {
  return issues.flatMap((issue) => {
    const report = readReport(issue.body);
    return report ? [{
      key: `issue-${issue.number}`,
      url: issue.html_url,
      text: `Report #${issue.number} is waiting to be checked`,
      ...report,
    }] : [];
  });
}

/** Reports that may be the same as these answers: [{ key, url, text }]. */
export async function findDuplicates(answers, github, fetcher) {
  const [onTracker, issues] = await Promise.all([published(fetcher), github.openIssues()]);
  return [...onTracker, ...waiting(issues)]
    .filter((other) => sameReport(answers, other))
    .map(({ key, url, text }) => ({ key, url, text }));
}
