// The questions on the website form, word for word the same as on GitHub's
// issue form (.github/ISSUE_TEMPLATE/report-a-breach.yml). The report is sent
// to GitHub as an issue with these questions as headings, so the "Report form"
// workflow (tools/tracker/intake.py) reads it exactly as it reads a GitHub form
// report. A test checks that the two forms still match.

export const QUESTIONS = {
  organisation: "Which organisation was breached?",
  parent: "Parent company (optional)",
  sector: "What kind of organisation is it?",
  disclosed: "When did it become public?",
  occurred: "When did the breach happen? (optional)",
  occurred_is: "What does that date mean? (optional)",
  sources: "Public link(s)",
  data_exposed: "What information was leaked in the breach?",
  third_party: "Did it happen through another company? (optional)",
  summary: "Short summary in your own words (optional)",
};

export const SECTORS = [
  "Shops and online stores (retail)",
  "Hotels, restaurants, travel and entertainment (hospitality)",
  "Banks, insurers, super, accountants and lenders (finance)",
  "Hospitals, clinics, pathology, aged care and health insurers (health)",
  "Software, internet, phone and tech companies (technology)",
  "Government departments, councils and police (government)",
  "Schools, universities and TAFE (education)",
  "Unions, charities and anything else (other)",
];

export const OCCURRED_KINDS = [
  "It's the exact day it happened",
  "It's approximate (the source says \"on or about\" or \"around\")",
  "It's the day the organisation found out about it",
];

export const DATA_TYPES = [
  "Names",
  "Email addresses",
  "Phone numbers",
  "Home addresses",
  "Dates of birth",
  "Passwords",
  "ID documents (driver's licence, passport, Medicare card)",
  "Bank or card details",
  "Health information",
  "Tax file numbers",
  "Employment records",
  "Order or purchase history",
  "Account details (usernames, member numbers)",
  "Something else",
  "The notice or article doesn't say",
];

// The mistakes and updates page (/update). These are only on the website form.
// The link question is worded as above.
export const UPDATE_QUESTIONS = {
  report: "Which report is it about?",
  kind: "Is it a mistake or new information?",
  change: "What should change?",
  data_added: "Extra kinds of data (optional)",
};

export const UPDATE_KINDS = {
  mistake: "A mistake in the report",
  update: "New information about the breach",
};

export const UPDATE_PRIVACY_LABEL =
  "Nothing I've written includes an email, screenshot or anyone's personal details (including mine).";

export const PRIVACY_HEADING = "Before you submit";
export const PRIVACY_LABEL =
  "I've included a public link, and nothing I've written includes an email, screenshot or anyone's personal details (including mine).";
