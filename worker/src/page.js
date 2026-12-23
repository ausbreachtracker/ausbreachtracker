// The pages the Worker sends: the form, and what a visitor sees after sending.
// Plain HTML with no JavaScript. Styles, the font and the icon come from the
// Worker's own public/ folder, so nothing is loaded from another website.

import {
  QUESTIONS, SECTORS, OCCURRED_KINDS, DATA_TYPES, PRIVACY_LABEL,
  UPDATE_QUESTIONS, UPDATE_KINDS, UPDATE_PRIVACY_LABEL,
} from "./questions.js";
import { MAX_CHANGE_LENGTH, UPDATE_DATA_TYPES } from "./update.js";

export const TRACKER_URL = "https://ausbreachtracker.com/";
const ISSUES_URL = "https://github.com/ausbreachtracker/ausbreachtracker/issues";
export const GITHUB_FORM_URL =
  "https://github.com/ausbreachtracker/ausbreachtracker/issues/new?template=report-a-breach.yml";

export function escape(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

// The checkboxes that need the full width on a phone.
const WIDE = new Set([
  "ID documents (driver's licence, passport, Medicare card)",
  "Order or purchase history",
  "Account details (usernames, member numbers)",
  "The notice or article doesn't say",
]);

const REPORT_TAGLINE = "Tell us about a hack or data leak affecting Australians. No account needed, and we don't ask who you are.";
const UPDATE_TAGLINE = "Tell us what a report on the tracker gets wrong, or what has come out since. No account needed, and we don't ask who you are.";
const EDIT_TAGLINE = "Change a report you sent, using the edit code you were given.";

const UPDATE_HEADING = "Report a mistake or update";

function shell(title, main, heading = "Report a breach", tagline = REPORT_TAGLINE) {
  return `<!doctype html>
<html lang="en-AU">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta name="robots" content="noindex">
<title>${escape(title)} - Breach Tracker</title>
<link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/form.css">
</head>
<body>
<div class="page">
<p class="crumb"><a href="${TRACKER_URL}">&larr; Back to the tracker</a></p>
<header class="masthead">
<h1>${heading}</h1>
<p class="masthead__tagline">${tagline}</p>
</header>
<main id="main">
${main}
</main>
<footer class="footer"><p class="footer__note">This page sets no cookies, stores nothing in your browser and loads nothing from other websites. Your report doesn't include your IP address.</p></footer>
</div>
</body>
</html>
`;
}

function label(field, id, optional = false) {
  const text = (QUESTIONS[field] ?? UPDATE_QUESTIONS[field]).replace(/ \(optional\)$/, "");
  const extra = optional ? ' <span class="q__opt">(optional)</span>' : "";
  return `<label class="q__label" for="${id}">${escape(text)}${extra}</label>`;
}

function help(text, id) {
  return `<p class="q__help" id="${id}">${text}</p>`;
}

function error(problems, field) {
  return problems[field] ? `<p class="err" id="${field}-err">${escape(problems[field])}</p>` : "";
}

function described(problems, field) {
  return problems[field] ? `${field}-help ${field}-err` : `${field}-help`;
}

function wrap(problems, field, inner) {
  return `<div class="q${problems[field] ? " bad" : ""}">${inner}</div>`;
}

function textInput(field, answers, problems, helpText, optional = false) {
  const invalid = problems[field] ? ' aria-invalid="true"' : "";
  return wrap(problems, field, label(field, field, optional) + help(helpText, `${field}-help`)
    + error(problems, field)
    + `<input type="text" id="${field}" name="${field}" maxlength="200" value="${escape(answers[field])}" aria-describedby="${described(problems, field)}"${invalid}${optional ? "" : " required"}>`);
}

function dateInput(field, answers, problems, helpText, optional = false) {
  const invalid = problems[field] ? ' aria-invalid="true"' : "";
  return wrap(problems, field, label(field, field, optional) + help(helpText, `${field}-help`)
    + error(problems, field)
    + `<input type="date" id="${field}" name="${field}" min="1990-01-01" value="${escape(answers[field])}" aria-describedby="${described(problems, field)}"${invalid}${optional ? "" : " required"}>`);
}

function select(field, answers, problems, helpText, choices, optional = false) {
  const options = choices.map((choice) =>
    `<option${choice === answers[field] ? " selected" : ""}>${escape(choice)}</option>`).join("");
  return wrap(problems, field, label(field, field, optional) + help(helpText, `${field}-help`)
    + error(problems, field)
    + `<select id="${field}" name="${field}" aria-describedby="${described(problems, field)}"${optional ? "" : " required"}><option value="">Choose one</option>${options}</select>`);
}

function checkboxes(field, choices, ticked) {
  return choices.map((choice) => {
    const checked = ticked.includes(choice) ? " checked" : "";
    return `<label${WIDE.has(choice) ? ' class="wide"' : ""}><input type="checkbox" name="${field}" value="${escape(choice)}"${checked}> ${escape(choice)}</label>`;
  }).join("");
}

/** The warning above the form when the same breach may already be reported. */
function duplicateWarning(duplicates) {
  const items = duplicates.map(({ url, text }) => 
    `<li><a href="${escape(url)}" target="_blank" rel="noopener">${escape(text)}</a> (opens in a new tab)</li>`).join("");
  return `<div class="banner" role="alert">
<h2>This may already be reported</h2>
<ul>${items}</ul>
<p>Your report hasn't been sent. If you have something new to add, or yours is a different breach, you can still send it. Your answers are filled in below.</p>
<button type="submit" form="report" class="send">Send anyway</button>
</div>`;
}

/**
 * The form. `answers` and `problems` fill it back in after a mistake.
 * `duplicates` are reports that may be the same, to warn about. `seen` are the
 * keys of the ones this person has been warned about, so they are asked once.
 * `editing` is { code, number, url } when the form changes a report already sent.
 */
export function formPage({ stamp, answers = {}, problems = {}, banner = "", duplicates = [], seen = [], editing = null }) {
  const given = {
    organisation: "", parent: "", sector: "", disclosed: "", occurred: "", occurred_is: "",
    sources: [], data_exposed: [], third_party: "", summary: "", privacy: false, ...answers,
  };
  const count = Object.keys(problems).length;
  const top = duplicates.length
    ? duplicateWarning(duplicates)
    : banner
      ? `<div class="banner" role="alert">${escape(banner)}</div>`
      : count
        ? `<div class="banner" role="alert">Please fix the ${count === 1 ? "point" : `${count} points`} marked below and send again.</div>`
        : editing
          ? editIntro(editing)
          : `<div class="intro">
<p>Your report becomes a public page on GitHub. A person checks every report sent from this form before it appears on the tracker.</p>
<p class="alt">Already sent a report and kept your edit code? <a href="/edit">Edit your report</a>.</p>
<p class="alt">Have a GitHub account? You can also use the <a href="${GITHUB_FORM_URL}">GitHub form</a>.</p>
</div>
<div class="note">
<h2>What we can list</h2>
<ul><li>A <strong>hack or data leak</strong> that affects people in Australia.</li><li>It must have a <strong>public link</strong> anyone can open: the organisation's own notice, a news article, or a government or ASX announcement.</li></ul>
<h2>What we can't list</h2>
<ul><li>Outages only, with no data taken.</li><li>Rumours or hacker claims with no public notice or article.</li><li>Anything that only exists in your inbox.</li></ul>
</div>
<div class="note note--warn"><p><strong>Never paste an email, a screenshot or anyone's personal details.</strong> Everything you send here is published on GitHub, permanently.</p></div>`;

  const checks = checkboxes("data_exposed", DATA_TYPES, given.data_exposed);

  const fields = [
    textInput("organisation", given, problems,
      'The name as the notice or article writes it. Leave off endings like "Pty Ltd".'),
    textInput("parent", given, problems,
      'Only if the source names one. Example: Kathmandu and Rip Curl are owned by "KMD Brands".', true),
    select("sector", given, problems, 'Pick the closest. "Other" is fine if none fit.', SECTORS),
    dateInput("disclosed", given, problems,
      "The date the organisation first told people, or the date of the earliest news article."),
    dateInput("occurred", given, problems,
      "Only if the notice or article says. If it went on for several days, put the first day.", true),
    select("occurred_is", given, problems, "Skip this if you left the date above blank.", OCCURRED_KINDS, true),
    wrap(problems, "sources", label("sources", "sources")
      + help("One to three web addresses, one per line. Each must start with https://. Not accepted: a copy of an email, a screenshot, a Facebook or Reddit post, or a shared Google Drive file.", "sources-help")
      + error(problems, "sources")
      + `<textarea id="sources" name="sources" rows="3" maxlength="1200" autocapitalize="none" autocorrect="off" spellcheck="false" placeholder="Paste your own link(s) here, one per line" aria-describedby="${described(problems, "sources")}" required>${escape(given.sources.join("\n"))}</textarea>`),
    `<fieldset class="q${problems.data_exposed ? " bad" : ""}" aria-describedby="${described(problems, "data_exposed")}"><legend>${escape(QUESTIONS.data_exposed)}</legend>`
      + help("Tick everything the notice or article says was taken or exposed. If it doesn't say, tick the last box.", "data_exposed-help")
      + error(problems, "data_exposed")
      + `<div class="checks">${checks}</div></fieldset>`,
    textInput("third_party", given, problems,
      'Sometimes the breach happens at a supplier, not the organisation itself. Examples: "Yotpo", "Bazaarvoice".', true),
    wrap(problems, "summary", label("summary", "summary", true)
      + help(`One or two plain sentences, up to 300 characters. No web addresses. Use the notice's own words for what happened: if it says "accessed", don't write "stolen".<br><br>Example: "Example Co said customer files were accessed in a data breach. It is still working out what information was involved."`, "summary-help")
      + error(problems, "summary")
      + `<textarea id="summary" name="summary" rows="4" maxlength="600" aria-describedby="${described(problems, "summary")}">${escape(given.summary)}</textarea>`),
    `<div class="q tick${problems.privacy ? " bad" : ""}"><p class="q__label">Before you send</p>${error(problems, "privacy")}`
      + `<label><input type="checkbox" name="privacy" value="yes"${given.privacy ? " checked" : ""} required> ${escape(PRIVACY_LABEL)}</label></div>`,
  ].join("\n");

  const button = editing ? "Save changes" : duplicates.length ? "Send anyway" : "Send report";
  return shell(editing ? "Edit your report" : "Report a breach", `${top}
<form class="report" id="report" method="post" action="${editing ? "/edit" : "/"}">
${editing ? `<input type="hidden" name="save" value="yes">
<input type="hidden" name="code" value="${escape(editing.code)}">
` : ""}<input type="hidden" name="stamp" value="${escape(stamp)}">
<input type="hidden" name="seen" value="${escape(seen.join(" "))}">
<div class="hp" aria-hidden="true"><label for="website_url">Leave this empty</label><input type="text" id="website_url" name="website_url" tabindex="-1" autocomplete="off"></div>
${fields}
<button type="submit" class="send">${button}</button>
</form>`, ...(editing ? ["Edit your report", EDIT_TAGLINE] : []));
}

function editIntro({ number, url }) {
  return `<div class="intro">
<p>You're editing <a href="${escape(url)}" target="_blank" rel="noopener">report #${escape(number)}</a> (opens in a new tab). Change what you need, then press <strong>Save changes</strong>.</p>
</div>
<div class="note note--warn"><p><strong>Saving doesn't erase what you sent before.</strong> Anyone can still see the earlier version on GitHub. Never paste an email, a screenshot or anyone's personal details.</p></div>`;
}

/** Where someone types the edit code for a report they sent. */
export function codePage({ code = "", problem = "" } = {}) {
  const top = problem ? `<div class="banner" role="alert">${escape(problem)}</div>` : "";
  return shell("Edit your report", `${top}
<form class="report report--first" method="post" action="/edit">
<div class="q"><label class="q__label" for="code">Your edit code</label>
<p class="q__help" id="code-help">It was shown once, after you sent the report. It starts with the report's number.</p>
<input type="text" id="code" name="code" maxlength="60" value="${escape(code)}" autocomplete="off" autocapitalize="characters" autocorrect="off" spellcheck="false" aria-describedby="code-help" required></div>
<button type="submit" class="send">Open my report</button>
</form>
<div class="note">
<h2>Lost your code?</h2>
<p>We can't look it up or make a new one, because we don't keep codes or know who sent a report. You can <a href="/">send a new report</a> instead.</p>
</div>`, "Edit your report", EDIT_TAGLINE);
}

/** After changes were saved. */
export function savedPage(url) {
  return shell("Changes saved", `<div class="done">
<h2>Your changes are saved.</h2>
<p>The public page on GitHub shows them now:</p>
<a class="issue" href="${escape(url)}">${escape(url.replace(/^https:\/\//, ""))}</a>
<p>They are added to the report waiting to be checked within a few minutes. If they can't be, a note on that page says why.</p>
<p>Your edit code still works until the report is published or closed, or a Breach Tracker database maintainer changes its wording.</p>
<p><a href="${TRACKER_URL}"><strong>Back to the tracker</strong></a></p>
</div>`, "Edit your report", EDIT_TAGLINE);
}

function codeNote(code) {
  return `<div class="note">
<h2>Your edit code</h2>
<p class="code">${escape(code)}</p>
<p>Use it at <a href="/edit">report.ausbreachtracker.com/edit</a> to fix or add something to the report you've just submitted.</p>
<ul>
<li><strong>Save it now. It's shown only once.</strong> The code is random and we don't keep a copy, so nobody can look it up or work it out again, not even us. It's up to you to keep it.</li>
<li>You can edit a report up to 10 times.</li>
<li>Keep it private. Anyone who has it can edit your report.</li>
<li>It stops working once the report is verified or closed, or a Breach Tracker database maintainer changes its wording.</li>
<li>Editing doesn't erase what you sent before. Anyone can still see the earlier version on GitHub.</li>
</ul>
</div>`;
}

/** After a report was sent. `url` is the public issue, or empty when there is
 *  none to show. `code` is the edit code, which is never shown again. */
export function thanksPage(url, code = "") {
  const link = url
    ? `<p>It is now a public page on GitHub:</p>
<a class="issue" href="${escape(url)}">${escape(url.replace(/^https:\/\//, ""))}</a>
<ol class="steps"><li>A robot checks it within about 15 minutes and replies there.</li><li>A person then checks it before it appears on the tracker.</li></ol>
<p>You don't need an account to read the replies. Keep the link if you want to follow it.</p>
${codeNote(code)}`
    : "<p>A person will check it before it appears on the tracker.</p>";
  return shell("Thanks", `<div class="done">
<h2>Thanks, your report is in.</h2>
${link}
<p><a href="${TRACKER_URL}"><strong>Back to the tracker</strong></a></p>
</div>`);
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-12-17" or "2026-12-17T14:30+11:00" as "17 Dec 2026". */
function shortDate(disclosed) {
  const [year, month, day] = disclosed.slice(0, 10).split("-").map(Number);
  return `${day} ${MONTHS[month - 1]} ${year}`;
}

/** The report the person came from, or picked. */
function chosenReport(report) {
  const listed = report.data_exposed.length ? report.data_exposed.join(", ") : "none";
  return `<div class="q"><p class="q__label">${escape(UPDATE_QUESTIONS.report)}</p>
<input type="hidden" name="report" value="${escape(report.key)}">
<p class="chosen"><a href="${escape(report.url)}" target="_blank" rel="noopener">${escape(report.organisation)}</a>, disclosed ${escape(shortDate(report.disclosed))} (opens in a new tab)<br>Kinds of data listed now: ${escape(listed)}</p>
<p class="q__help">Not this one? <a href="/update">Pick another report</a>.</p></div>`;
}

function reportPicker(reports, problems) {
  const options = [...reports].sort((a, b) => a.organisation.localeCompare(b.organisation, "en-AU"))
    .map((report) => `<option value="${escape(report.key)}">${escape(report.organisation)} (${escape(shortDate(report.disclosed))})</option>`)
    .join("");
  return wrap(problems, "report", label("report", "report")
    + help("They are in A to Z order, with the date each was disclosed.", "report-help")
    + error(problems, "report")
    + `<select id="report" name="report" aria-describedby="${described(problems, "report")}" required><option value="">Choose one</option>${options}</select>`);
}

/**
 * The mistakes and updates form. `reports` is everything on the tracker, and
 * `report` is the one it is about, once that is known.
 */
export function updatePage({ stamp, reports = [], report = null, answers = {}, problems = {}, banner = "" }) {
  const given = { report: "", kind: "", change: "", data_added: [], sources: [], privacy: false, ...answers };
  const count = Object.keys(problems).length;
  const top = banner
    ? `<div class="banner" role="alert">${escape(banner)}</div>`
    : count
      ? `<div class="banner" role="alert">Please fix the ${count === 1 ? "point" : `${count} points`} marked below and send again.</div>`
      : `<div class="intro">
<p>What you send becomes a public page on GitHub. It is checked against its source, and a person approves every change before it appears on the tracker.</p>
<p class="alt">Is the breach not listed yet? <a href="/">Report a breach</a> instead.</p>
<p class="alt">Is something wrong with the website itself? You can <a href="${ISSUES_URL}">open an issue on GitHub</a>, which needs a GitHub account.</p>
</div>
<div class="note note--warn"><p><strong>Never paste an email, a screenshot or anyone's personal details.</strong> Everything you send here is published on GitHub, permanently.</p></div>`;

  const kinds = Object.entries(UPDATE_KINDS).map(([kind, text]) =>
    `<label class="wide"><input type="radio" name="kind" value="${kind}"${given.kind === kind ? " checked" : ""} required> ${escape(text)}</label>`).join("");
  const fields = [
    report
      ? chosenReport(report)
      : reports.length
        ? reportPicker(reports, problems)
        // The list can't be read just now, so what was picked is carried along.
        : `<input type="hidden" name="report" value="${escape(given.report)}">`,
    `<fieldset class="q${problems.kind ? " bad" : ""}"${problems.kind ? ' aria-describedby="kind-err"' : ""}><legend>${escape(UPDATE_QUESTIONS.kind)}</legend>`
      + error(problems, "kind") + `<div class="checks">${kinds}</div></fieldset>`,
    wrap(problems, "change", label("change", "change")
      + help(`Say what the report should say, up to ${MAX_CHANGE_LENGTH} characters. No web addresses here.<br><br>Example: "The organisation now says dates of birth were also accessed."`, "change-help")
      + error(problems, "change")
      + `<textarea id="change" name="change" rows="5" maxlength="1000" aria-describedby="${described(problems, "change")}" required>${escape(given.change)}</textarea>`),
    wrap(problems, "sources", label("sources", "sources")
      + help("Needed for new information. For a mistake, you can leave this blank if the source already on the report shows it. Up to three web addresses, one per line, each starting with https://. Not accepted: a copy of an email, a screenshot, a Facebook or Reddit post, or a shared Google Drive file.", "sources-help")
      + error(problems, "sources")
      + `<textarea id="sources" name="sources" rows="3" maxlength="1200" autocapitalize="none" autocorrect="off" spellcheck="false" aria-describedby="${described(problems, "sources")}">${escape(given.sources.join("\n"))}</textarea>`),
    `<fieldset class="q${problems.data_added ? " bad" : ""}" aria-describedby="${described(problems, "data_added")}"><legend>Extra kinds of data <span class="q__opt">(optional)</span></legend>`
      + help("Tick any that your link says were taken or exposed and the report doesn't list yet.", "data_added-help")
      + error(problems, "data_added")
      + `<div class="checks">${checkboxes("data_added", UPDATE_DATA_TYPES, given.data_added)}</div></fieldset>`,
    `<div class="q tick${problems.privacy ? " bad" : ""}"><p class="q__label">Before you send</p>${error(problems, "privacy")}`
      + `<label><input type="checkbox" name="privacy" value="yes"${given.privacy ? " checked" : ""} required> ${escape(UPDATE_PRIVACY_LABEL)}</label></div>`,
  ].join("\n");

  // With no list there is nothing to send about, unless answers are being kept.
  const form = reports.length || Object.keys(answers).length ? `
<form class="report" method="post" action="/update">
<input type="hidden" name="stamp" value="${escape(stamp)}">
<div class="hp" aria-hidden="true"><label for="website_url">Leave this empty</label><input type="text" id="website_url" name="website_url" tabindex="-1" autocomplete="off"></div>
${fields}
<button type="submit" class="send">Send report</button>
</form>` : "";
  return shell(UPDATE_HEADING, top + form, UPDATE_HEADING, UPDATE_TAGLINE);
}

/** After a mistake or update was sent. `url` is the public issue, or empty when there is none to show. */
export function updateThanksPage(url) {
  const link = url
    ? `<p>It is now a public page on GitHub:</p>
<a class="issue" href="${escape(url)}">${escape(url.replace(/^https:\/\//, ""))}</a>
<p>It will be checked against its source, and a person approves any change before it appears on the tracker. You don't need an account to read that page. Keep the link if you want to follow it.</p>`
    : "<p>A person will check it before anything changes on the tracker.</p>";
  return shell("Thanks", `<div class="done">
<h2>Thanks, we've got it.</h2>
${link}
<p><a href="${TRACKER_URL}"><strong>Back to the tracker</strong></a></p>
</div>`, UPDATE_HEADING, UPDATE_TAGLINE);
}
