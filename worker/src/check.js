// Reads the answers sent from the form page, checks them, and writes the text
// of the GitHub issue.
//
// The checks repeat the ones tools/tracker/validate.py makes on every entry,
// worded for the person filling in the form, so most mistakes are shown on the
// page where they can be fixed. intake.py and the robot still check everything
// again. The checks also make sure nothing typed here can add a heading, a
// mention (@name) or a link to the issue text: names and the summary may only
// hold letters, numbers and simple punctuation, and links are checked one by one.

import { QUESTIONS, SECTORS, OCCURRED_KINDS, DATA_TYPES, PRIVACY_HEADING, PRIVACY_LABEL } from "./questions.js";

// The same limits and patterns as tools/tracker/validate.py, except the limits
// on the summary and on links, which are the forms' own ones in tools/tracker/intake.py.
export const MAX_NAME_LENGTH = 80;
export const MAX_SUMMARY_LENGTH = 300;
export const MAX_URL_LENGTH = 300;
export const MAX_SOURCES = 3;
const LETTERS = "A-Za-z0-9À-ÖØ-öø-ÿ";
const NAME_RE = new RegExp(`^[${LETTERS}][${LETTERS} &'’.,()+!\\-]*$`, "u");
const SUMMARY_RE = new RegExp(`^[${LETTERS} .,;:!?'’"“”()/&%$+\\-–]*$`, "u");
const URLISH_RE = /(https?:|www\.|:\/\/|\b[a-z0-9-]+\.(?:com|net|org|au|nz|io|co|info|biz|xyz|ru|cn|top|site|online|link|click|app|dev|me|ly|gl)\b)/i;
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const HOST_RE = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$/;
const URL_PATH_RE = /^[A-Za-z0-9\-._~!$&'()*+,;=:@%/]*$/;
const URL_QUERY_RE = /^[A-Za-z0-9\-._~!$&'()*+,;=:@%/?]*$/;
const EARLIEST_DISCLOSED = "2000-01-01";
const EARLIEST_OCCURRED = "1990-01-01";

export const NO_RESPONSE = "_No response_";

/** Several spaces, tabs or line breaks become one space. */
export function tidy(value) {
  return String(value ?? "").split(/\s+/u).filter(Boolean).join(" ");
}

function realDate(value) {
  if (!DATE_RE.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

function checkName(value, required) {
  if (!value) return required ? "Please fill this in." : null;
  if (value.length > MAX_NAME_LENGTH) return `Please keep this under ${MAX_NAME_LENGTH} characters.`;
  if (!NAME_RE.test(value)) {
    return "Please use letters, numbers, spaces and simple punctuation only, with no web addresses or @ signs.";
  }
  if ([...value].filter((ch) => /[\p{L}\p{N}]/u.test(ch)).length < 2) return "This looks too short.";
  return null;
}

/** One problem with a link, or null if it looks usable. Mirrors validate.check_url. */
export function linkProblem(link) {
  if (link.length > MAX_URL_LENGTH) return `Each link must be under ${MAX_URL_LENGTH} characters.`;
  if (!/^[\x21-\x7e]+$/.test(link)) return "A link contains spaces or unusual characters.";
  const match = /^https:\/\/([^/?#]*)([^?#]*)(?:\?([^#]*))?(#.*)?$/i.exec(link);
  // Any capitalisation, as validate.check_url allows: phones often type "Https://".
  if (!match) return "Each link must start with https://";
  const [, authority, path, query = "", fragment] = match;
  if (authority.includes("@")) return "A link contains a username or password, which isn't allowed.";
  if (authority.includes(":")) return "A link contains a port number, which isn't allowed.";
  const host = authority.toLowerCase();
  if (!HOST_RE.test(host) || host.split(".").some((label) => label.startsWith("xn--"))) {
    return "A link doesn't point to an ordinary website name.";
  }
  if (fragment) return "Remove the part of the link after the # sign.";
  if (path.includes("@") || query.includes("@")) return "A link contains an @ sign, which isn't allowed.";
  if (!URL_PATH_RE.test(path) || !URL_QUERY_RE.test(query)) return "A link contains characters that aren't allowed.";
  return null;
}

/** A simplified form of a link, to spot the same one twice. As validate.comparable_url. */
export function comparable(link) {
  const match = /^https:\/\/([^/?#]*)([^?#]*)(\?[^#]*)?/i.exec(link);
  const host = match[1].toLowerCase().replace(/^www\./, "");
  return host + match[2].replace(/\/+$/, "") + (match[3] || "");
}

/** The first problem with a list of links, or null. An empty list has none. */
export function linksProblem(links) {
  if (links.length > MAX_SOURCES) return `Please give at most ${MAX_SOURCES} links.`;
  const seen = new Set();
  for (const link of links) {
    const problem = linkProblem(link);
    if (problem) return problem;
    const key = comparable(link);
    if (seen.has(key)) return "The same link is listed twice.";
    seen.add(key);
  }
  return null;
}

/** One problem with a piece of free text, or null. `where` names the answer it is in. */
export function textProblem(text, limit, where) {
  if (text.length > limit) return `Please keep this under ${limit} characters.`;
  if (!SUMMARY_RE.test(text)) return "Please use plain sentences with letters, numbers and simple punctuation only.";
  if (URLISH_RE.test(text)) return `Please leave web addresses out of ${where}. Put them under Public link(s).`;
  return null;
}

/**
 * Read the form's answers.
 * `form` is anything with get(name) and getAll(name), such as FormData.
 * `today` is the latest date anywhere today ("YYYY-MM-DD").
 * Returns { answers, problems } where problems maps a field to its message.
 */
export function readForm(form, today) {
  const one = (name) => String(form.get(name) ?? "");
  const answers = {
    organisation: tidy(one("organisation")),
    parent: tidy(one("parent")),
    sector: one("sector"),
    disclosed: one("disclosed").trim(),
    occurred: one("occurred").trim(),
    occurred_is: one("occurred_is"),
    sources: one("sources").split(/\s+/u).filter(Boolean),
    data_exposed: form.getAll("data_exposed").map(String),
    third_party: tidy(one("third_party")),
    summary: tidy(one("summary")),
    privacy: one("privacy") === "yes",
  };
  const problems = {};

  const organisation = checkName(answers.organisation, true);
  if (organisation) problems.organisation = organisation;
  const parent = checkName(answers.parent, false);
  if (parent) problems.parent = parent;
  const thirdParty = checkName(answers.third_party, false);
  if (thirdParty) problems.third_party = thirdParty;

  if (!SECTORS.includes(answers.sector)) problems.sector = "Please pick the closest kind of organisation.";

  if (!answers.disclosed) {
    problems.disclosed = "Please add the date it became public.";
  } else if (!realDate(answers.disclosed)) {
    problems.disclosed = "Please give a real date.";
  } else if (answers.disclosed > today) {
    problems.disclosed = "This date is in the future.";
  } else if (answers.disclosed < EARLIEST_DISCLOSED) {
    problems.disclosed = "This date is too far in the past.";
  }

  if (answers.occurred) {
    if (!realDate(answers.occurred)) {
      problems.occurred = "Please give a real date, or leave this blank.";
    } else if (answers.occurred < EARLIEST_OCCURRED) {
      problems.occurred = "This date is too far in the past.";
    } else if (!problems.disclosed && answers.occurred > answers.disclosed) {
      problems.occurred = "This is later than the date it became public.";
    }
  }
  if (answers.occurred_is && !OCCURRED_KINDS.includes(answers.occurred_is)) {
    problems.occurred_is = "Please pick from the list, or leave this blank.";
  }
  if (!answers.occurred) answers.occurred_is = "";

  const sources = answers.sources.length === 0
    ? "Please add at least one public link, starting with https://"
    : linksProblem(answers.sources);
  if (sources) problems.sources = sources;

  if (answers.data_exposed.length === 0) {
    problems.data_exposed = "Please tick at least one box. If the source doesn't say, tick the last box.";
  } else if (answers.data_exposed.some((choice) => !DATA_TYPES.includes(choice))) {
    problems.data_exposed = "Please pick from the list.";
  }
  // In the list's own order, each once, as GitHub writes several choices.
  answers.data_exposed = DATA_TYPES.filter((choice) => answers.data_exposed.includes(choice));

  if (answers.summary) {
    const summary = textProblem(answers.summary, MAX_SUMMARY_LENGTH, "the summary");
    if (summary) problems.summary = summary;
  }

  if (!answers.privacy) problems.privacy = "Please tick this box to confirm.";
  return { answers, problems };
}

/** The answers in an issue's text by question, or {} when it has none. The first one wins. */
export function readIssue(body) {
  const answers = {};
  const parts = String(body ?? "").replace(/\r\n?/g, "\n").split(/^### (\S.*?)[ \t]*$/m);
  for (let i = 1; i < parts.length; i += 2) {
    const answer = parts[i + 1].trim();
    answers[parts[i]] ??= answer === NO_RESPONSE || answer === "None" ? "" : answer;
  }
  return answers;
}

/** The answers in the text issueFor wrote, as readForm gives them, to fill the form back in.
 *  The privacy box is left for the person to tick again. */
export function answersFrom(body) {
  const issue = readIssue(body);
  const answers = Object.fromEntries(Object.entries(QUESTIONS).map(([field, question]) => [field, issue[question] ?? ""]));
  // Some choices contain ", " themselves, so whole choices are taken off the front one by one.
  let rest = answers.data_exposed;
  answers.data_exposed = DATA_TYPES.filter((choice) => {
    if (rest !== choice && !rest.startsWith(`${choice}, `)) return false;
    rest = rest.slice(choice.length + 2);
    return true;
  });
  answers.sources = answers.sources.split(/\s+/u).filter(Boolean);
  return answers;
}

/** The issue's title and text, laid out the way GitHub writes a form report.
 *  `hidden` is a line kept at the end that GitHub does not show. */
export function issueFor(answers, hidden = "") {
  const value = {
    organisation: answers.organisation,
    parent: answers.parent,
    sector: answers.sector,
    disclosed: answers.disclosed,
    occurred: answers.occurred,
    occurred_is: answers.occurred_is,
    sources: answers.sources.join("\n"),
    data_exposed: answers.data_exposed.join(", "),
    third_party: answers.third_party,
    summary: answers.summary,
  };
  const parts = Object.entries(QUESTIONS).map(
    ([field, question]) => `### ${question}\n\n${value[field] || NO_RESPONSE}`,
  );
  const body = [
    "_Sent through the website form at report.ausbreachtracker.com, without a GitHub account._",
    ...parts,
    `### ${PRIVACY_HEADING}\n\n- [X] ${PRIVACY_LABEL}`,
    ...(hidden ? [hidden] : []),
  ].join("\n\n") + "\n";
  return { title: `Report: ${answers.organisation}`, body };
}
