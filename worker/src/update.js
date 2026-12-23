// Mistakes in, and new information about, reports that are already on the
// tracker. Reads and checks the answers from the /update page, and writes the
// text of the GitHub issue.
//
// The issue is a note, not a submission. It doesn't have the questions a new
// report has, so the "Report form" workflow (tools/tracker/intake.py) leaves it
// alone. The news check reads it, checks its link and drafts a pull request
// that closes it, or a person does.
//
// The rules for text and links are the ones in check.js, so nothing typed here
// can add a heading, a mention (@name) or an unchecked link to the issue.

import { linksProblem, NO_RESPONSE, readIssue, textProblem, tidy } from "./check.js";
import {
  DATA_TYPES, PRIVACY_HEADING, QUESTIONS, UPDATE_KINDS, UPDATE_PRIVACY_LABEL, UPDATE_QUESTIONS,
} from "./questions.js";

export const MAX_CHANGE_LENGTH = 500;
// Every kind of data except the last choice, "The notice or article doesn't say".
export const UPDATE_DATA_TYPES = DATA_TYPES.slice(0, -1);

/** Whether an issue's text came from the mistakes and updates page. */
export function isUpdate(body) {
  return UPDATE_QUESTIONS.kind in readIssue(body);
}

/**
 * Read the page's answers. `form` is as in check.js, and `reports` is
 * everything on the tracker.
 * Returns { answers, problems, report }, where report is the one it is about.
 */
export function readUpdate(form, reports) {
  const one = (name) => String(form.get(name) ?? "");
  const answers = {
    report: one("report"),
    kind: one("kind"),
    change: tidy(one("change")),
    data_added: form.getAll("data_added").map(String),
    sources: one("sources").split(/\s+/u).filter(Boolean),
    privacy: one("privacy") === "yes",
  };
  const problems = {};

  const report = reports.find(({ key }) => key === answers.report);
  if (!report) problems.report = "Please pick a report from the list.";
  if (!Object.hasOwn(UPDATE_KINDS, answers.kind)) problems.kind = "Please pick one.";

  const change = answers.change
    ? textProblem(answers.change, MAX_CHANGE_LENGTH, "this box")
    : "Please say what should change.";
  if (change) problems.change = change;

  const sources = answers.sources.length === 0 && answers.kind === "update"
    ? "New information needs a public link, starting with https://"
    : linksProblem(answers.sources);
  if (sources) problems.sources = sources;

  if (answers.data_added.some((choice) => !UPDATE_DATA_TYPES.includes(choice))) {
    problems.data_added = "Please pick from the list.";
  }
  answers.data_added = UPDATE_DATA_TYPES.filter((choice) => answers.data_added.includes(choice));

  if (!answers.privacy) problems.privacy = "Please tick this box to confirm.";
  return { answers, problems, report };
}

/** The issue's title and text, laid out like a form report. */
export function updateIssueFor(answers, report) {
  const parts = [
    [UPDATE_QUESTIONS.report, `${report.organisation}\n${report.url}`],
    [UPDATE_QUESTIONS.kind, UPDATE_KINDS[answers.kind]],
    [UPDATE_QUESTIONS.change, answers.change],
    [QUESTIONS.sources, answers.sources.join("\n")],
    [UPDATE_QUESTIONS.data_added, answers.data_added.join(", ")],
    [PRIVACY_HEADING, `- [X] ${UPDATE_PRIVACY_LABEL}`],
  ].map(([question, answer]) => `### ${question}\n\n${answer || NO_RESPONSE}`);
  const body = [
    "_Sent through the mistakes and updates page at report.ausbreachtracker.com, without a GitHub account._",
    ...parts,
  ].join("\n\n") + "\n";
  return { title: `${answers.kind === "mistake" ? "Mistake" : "Update"}: ${report.organisation}`, body };
}
