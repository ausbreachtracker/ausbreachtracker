"""Turns a report sent through GitHub's "Report a breach" form into a pull request.

The "Report form" workflow runs this when an issue is opened. The issue's text
arrives through the environment, never on the command line, and is only ever
read as data. The script:

  * reads the answers out of the issue text and turns them into an entry file,
    exactly as a person would write one by hand;
  * checks the entry's form (validate.py) before anything else happens, and if
    it fails, tells the submitter on the issue, in plain words, what to fix;
  * applies the blocked list and the 3-a-day rule, so a flood never becomes a
    pile of pull requests;
  * pushes the file on a branch named after the issue and opens a pull request
    that names the submitter, so the robot (sweep.py) checks it as if that
    person had sent it. The pull request closes the issue when it is merged.

Issues that are not form reports are left alone.

The website form (report.ausbreachtracker.com, code in worker/) sends its
reports the same way: it opens an issue with the same questions, as the
tracker's own GitHub App. Those issues have no person's account behind them,
so the blocked list and the per-account limit do not apply. A daily limit on
all website reports together applies instead, and the robot always holds the
pull request for a person.

Someone who kept their edit code can change a website report while it waits.
The form then rewrites the issue's text, and this script, run again, puts the
new answers in the pull request. It stops doing that once anyone else has
changed the pull request, so nobody's wording is ever overwritten. With
--changed-pull, it marks the report's issue so the form turns edits away too.

With --closed-pull it does the opposite job: when a pull request made from a
form report is closed without being merged, the report's issue is closed too,
with a note pointing at the pull request. (A merged one closes its issue by
itself, through the "Closes #N" line.)
"""

from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from . import validate
from .github import BOT_EMAIL, BOT_NAME, LOGIN_RE, GitHub, GitHubError
from .sweep import (INTAKE_MARKER, LABEL_REVIEW, LABELS, MAX_OPEN_LISTED, WEBSITE_MARKER,
                    OpenReports, intake_of, parse_time, tidy)
from .validate import FIX, Finding, fix

LABEL_FIX = "needs-fix"
# On a website report's issue: the form no longer accepts edits to it. The same
# name is in worker/src/edit.js.
LABEL_EDITING_CLOSED = "editing-closed"
INTAKE_LABELS = {
    LABEL_REVIEW: LABELS[LABEL_REVIEW],
    LABEL_FIX: ("e99695", "A form report that could not be turned into an entry. Waiting for a person."),
    LABEL_EDITING_CLOSED: ("c5def5", "The person who sent this can no longer edit it with their code."),
}
MAX_EDITS = 10      # times the sender can change one report
MAX_SOURCES = 3     # links on either form; an entry itself may have more (max_sources in settings.json)
MAX_SUMMARY_LENGTH = 300   # on either form; an entry itself may have a longer one (validate.py)
BRANCH = "form/issue-{issue}"
PULL_TITLE = "Add {entry_id} (report form)"

# The question on the form for each entry field. These must match the labels
# in .github/ISSUE_TEMPLATE/report-a-breach.yml; a test checks that they do.
QUESTIONS = {
    "organisation": "Which organisation was breached?",
    "parent": "Parent company (optional)",
    "sector": "What kind of organisation is it?",
    "disclosed": "When did it become public?",
    "occurred": "When did the breach happen? (optional)",
    "occurred_is": "What does that date mean? (optional)",
    "sources": "Public link(s)",
    "data_exposed": "What information was leaked in the breach?",
    "third_party": "Did it happen through another company? (optional)",
    "summary": "Short summary in your own words (optional)",
}
# A question only the mistakes and updates page asks (worker/src/questions.js).
# Its issues are about a report that is already listed, so they are left alone
# here and don't count towards the daily limit on new reports.
UPDATE_QUESTION = "Is it a mistake or new information?"
REQUIRED = ("organisation", "sector", "disclosed", "sources")

# The form's plain-language choices, and the tracker's codes for them. The
# sector code is the word in brackets at the end of each sector choice.
SECTOR_RE = re.compile(r"\((?P<code>[a-z]+)\)\Z")
OCCURRED_KINDS = {
    "It's the exact day it happened": "",
    "It's approximate (the source says \"on or about\" or \"around\")": "about",
    "It's the day the organisation found out about it": "found",
}
DATA_TYPES = {
    "Names": "names",
    "Email addresses": "email addresses",
    "Phone numbers": "phone numbers",
    "Home addresses": "home addresses",
    "Dates of birth": "dates of birth",
    "Passwords": "passwords",
    "ID documents (driver's licence, passport, Medicare card)": "identity documents",
    "Bank or card details": "financial details",
    "Health information": "health information",
    "Tax file numbers": "tax file numbers",
    "Employment records": "employment records",
    "Order or purchase history": "order history",
    "Account details (usernames, member numbers)": "account details",
    "Something else": "other",
}
# The last choice on that question. It adds nothing to the entry, so the
# report waits for a person, as a hand-made entry with an empty list does.
UNKNOWN_DATA = "The notice or article doesn't say"

# GitHub writes each answer under a heading made of the question. An optional
# box left empty appears as "_No response_", and a dropdown left unchosen as
# "None".
HEADING_RE = re.compile(r"^### (?P<label>\S.*?)[ \t]*$", re.MULTILINE)
NO_RESPONSE = "_No response_"
EMPTY_ANSWERS = (NO_RESPONSE, "None")

THANKS = (
    "Thanks for the report. It is now pull request #{number} and is being checked. "
    "You'll hear back here within about 15 minutes."
)
FIX_INTRO = "Thanks for the report. It could not be turned into an entry yet.\n\n**What to fix**\n\n"
FIX_OUTRO = (
    "\n\nIf you can, send the report again with these fixed. Otherwise a person will "
    "look at this one."
)
HELD_BLOCKED = (
    "Thanks for the report. Reports from this account are always checked by a person, "
    "so this one waits for them."
)
HELD_RATE = (
    "Thanks for the report. This account has sent several reports in the last day, "
    "so this one waits for a person."
)
HELD_WEBSITE_RATE = (
    "Thanks for the report. The website form has sent several reports in the last day, "
    "so this one waits for a person."
)
MAY_REPEAT = "This may be the same breach as {numbers}, which {verb} still open.\n\n"
HELD_EXISTS = (
    "Thanks for the report. The tracker already has an entry for this organisation on "
    "this date. A person will check whether this report adds anything."
)
EDITED_MARKER = "<!-- breach-tracker-intake edited -->"
EDITED_NOTE = (
    "The person who sent this report has edited it with their edit code, so this pull "
    "request has changed. Please check it again before merging.\n\n" + EDITED_MARKER
)
EDIT_NOT_ADDED = (
    "Thanks for the update. Your changes are saved here, but they were not added to pull "
    "request #{number}, because {why}. A person will look at them."
)
CLOSED_NOTE = (
    "The pull request made from this report (#{number}) was closed without being merged, "
    "so this report is closed too. Any reason given is on the pull request."
)


@dataclass(frozen=True)
class Report:
    """An issue as the workflow hands it over."""
    issue: int
    author: str
    author_type: str
    body: str


def closed_pull_from_environment(env) -> tuple[dict, bool]:
    """The closed or changed pull request as the workflow hands it over: (details, was it merged)."""
    number = str(env.get("PR_NUMBER") or "")
    if not number.isdigit() or not 0 < int(number) < 10**9:
        raise ValueError("PR_NUMBER is missing or is not a number")
    pull = {
        "number": int(number),
        "user": {"login": str(env.get("PR_AUTHOR") or ""),
                 "type": str(env.get("PR_AUTHOR_TYPE") or "")},
        "head": {"ref": str(env.get("PR_HEAD_REF") or ""),
                 "repo": {"full_name": str(env.get("PR_HEAD_REPO") or "")}},
        "body": str(env.get("PR_BODY") or ""),
    }
    return pull, str(env.get("PR_MERGED") or "").lower() == "true"


def report_from_environment(env) -> Report:
    number = str(env.get("ISSUE_NUMBER") or "")
    if not number.isdigit() or not 0 < int(number) < 10**9:
        raise ValueError("ISSUE_NUMBER is missing or is not a number")
    author = str(env.get("ISSUE_AUTHOR") or "")
    if not LOGIN_RE.match(author):
        raise ValueError("ISSUE_AUTHOR is missing or is not a username")
    return Report(int(number), author, str(env.get("ISSUE_AUTHOR_TYPE") or ""),
                  str(env.get("ISSUE_BODY") or ""))


# --------------------------------------------------------------------------
# Reading the form
# --------------------------------------------------------------------------

def parse_form(body: str) -> dict[str, str]:
    """The answers by question. When a heading repeats, the first answer wins."""
    text = body.replace("\r\n", "\n").replace("\r", "\n")
    headings = list(HEADING_RE.finditer(text))
    answers: dict[str, str] = {}
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        value = text[match.end():end].strip()
        answers.setdefault(match.group("label"), "" if value in EMPTY_ANSWERS else value)
    return answers


def is_form_report(answers: dict[str, str]) -> bool:
    return all(QUESTIONS[field] in answers for field in REQUIRED)


def clean_name(text: str) -> str:
    return " ".join(text.split())


def read_sector(answer: str, settings: dict) -> tuple[str, list[Finding]]:
    match = SECTOR_RE.search(answer.strip())
    code = match.group("code") if match else ""
    if code in settings["sectors"]:
        return code, []
    return "", [fix("Pick the kind of organisation from the list.")]


def read_occurred_kind(answer: str) -> tuple[str, list[Finding]]:
    answer = answer.strip()
    if not answer:
        return "", []
    if answer in OCCURRED_KINDS:
        return OCCURRED_KINDS[answer], []
    return "", [fix("Pick what the breach date means from the list.")]


def read_sources(answer: str) -> tuple[list[str], list[Finding]]:
    """Links, one per line or separated by spaces. Stray commas and <> are dropped."""
    links = [piece.strip("<>,;") for piece in answer.split()]
    links = [link for link in links if link]
    if not links:
        return [], [fix("Add at least one public link, starting with https://")]
    if len(links) > MAX_SOURCES:
        return links[:MAX_SOURCES], [fix(f"Give at most {MAX_SOURCES} links.")]
    return links, []


def read_data_types(answer: str) -> tuple[list[str], list[Finding]]:
    """GitHub joins several choices with ", ". Some choices contain ", " themselves,
    so pieces are joined back up until they make a known choice."""
    answer = answer.strip()
    if not answer:
        return [], []
    known = {**DATA_TYPES, UNKNOWN_DATA: ""}
    pieces = answer.split(", ")
    codes: list[str] = []
    start = 0
    while start < len(pieces):
        for end in range(len(pieces), start, -1):
            choice = ", ".join(pieces[start:end])
            if choice in known:
                if known[choice] and known[choice] not in codes:
                    codes.append(known[choice])
                start = end
                break
        else:
            return codes, [fix("Pick the kinds of information from the list.")]
    return codes, []


def read_summary(answer: str) -> tuple[str, list[Finding]]:
    summary = " ".join(answer.split())
    if len(summary) > MAX_SUMMARY_LENGTH:
        return summary, [fix(f"The summary is too long (limit {MAX_SUMMARY_LENGTH} characters).")]
    return summary, []


def build_entry(answers: dict[str, str], settings: dict) -> tuple[dict, list[Finding]]:
    """An entry built from the answers, and any choice that could not be read."""
    problems: list[Finding] = []

    def answer(field: str) -> str:
        return answers.get(QUESTIONS[field], "")

    sector, found = read_sector(answer("sector"), settings)
    problems += found
    sources, found = read_sources(answer("sources"))
    problems += found
    data_exposed, found = read_data_types(answer("data_exposed"))
    problems += found
    summary, found = read_summary(answer("summary"))
    problems += found
    occurred = answer("occurred").strip()
    occurred_is, found = read_occurred_kind(answer("occurred_is")) if occurred else ("", [])
    problems += found
    entry = {
        "organisation": clean_name(answer("organisation")),
        "parent": clean_name(answer("parent")),
        "sector": sector,
        "disclosed": answer("disclosed").strip(),
        "occurred": occurred,
        "occurred_is": occurred_is,
        "sources": sources,
        "data_exposed": data_exposed,
        "third_party": clean_name(answer("third_party")),
        "summary": summary,
    }
    return entry, problems


def entry_text(entry: dict) -> bytes:
    """An entry as it is written to its file."""
    return json.dumps(entry, indent=2, ensure_ascii=False).encode("utf-8") + b"\n"


def problems_with(entry: dict, entry_id: str, settings: dict, now: datetime) -> list[Finding]:
    """The form checks, worded for someone who never saw the file."""
    findings = [finding for finding in validate.check_entry(entry, entry_id, settings, now)
                if finding.kind == FIX]
    if not entry_id:
        # The date or the name is unusable, and that is already in the list.
        findings = [finding for finding in findings
                    if not finding.message.startswith("The file name")]
    return findings


# --------------------------------------------------------------------------
# Acting on a report
# --------------------------------------------------------------------------

def from_website(report: Report, settings: dict) -> bool:
    """Whether the issue was opened by the website form's GitHub App. GitHub
    sets the author's name and type, so nobody else can appear as the App."""
    return (report.author_type == "Bot"
            and report.author.lower() == settings["website_form"]["app_login"].lower())


def hold(gh: GitHub, issue: int, text: str) -> None:
    gh.comment(issue, text)
    gh.add_label(issue, LABEL_REVIEW)


def may_repeat(entry: dict, base: str, gh: GitHub, root: Path, settings: dict,
               now: datetime) -> str:
    """A line for the pull request when an open one may be the same report, so
    it shows at once instead of after the robot's next run. Nothing if that
    cannot be found out: the robot makes the same comparison later."""
    try:
        pulls = gh.list_pulls("open", base, "created", "desc", MAX_OPEN_LISTED)
        found = OpenReports(gh, root, base, settings, now, pulls).matches(entry)
    except GitHubError:
        return ""
    if not found:
        return ""
    numbers = " and ".join(f"#{number}" for number, _ in found)
    return MAY_REPEAT.format(numbers=numbers, verb="is" if len(found) == 1 else "are")


def process(report: Report, gh: GitHub, root: Path, now: datetime | None = None) -> str:
    """Deal with one opened issue. Returns a short note of what was done."""
    now = now or datetime.now(timezone.utc)
    answers = parse_form(report.body)
    if not is_form_report(answers):
        return "not a form report, left alone"
    settings = validate.load_settings(root)
    website = from_website(report, settings)
    if report.author_type != "User" and not website:
        return "not from an ordinary user account, left alone"

    gh.ensure_labels(INTAKE_LABELS)
    if not website and report.author.lower() in validate.load_blocked(root):
        hold(gh, report.issue, HELD_BLOCKED)
        return "blocked account, waiting for a person"

    since = now - timedelta(days=1)
    if website:
        # Counted from recent issues, not with GitHub's "creator" filter,
        # which is only known to work for people's accounts.
        listed = [item for item in gh.list_recent_issues(since)
                  if str((item.get("user") or {}).get("login") or "").lower()
                  == report.author.lower()
                  and UPDATE_QUESTION not in parse_form(str(item.get("body") or ""))]
        limit = settings["website_form"]["max_reports_per_day"]
    else:
        listed = gh.list_issues_by(report.author, since)
        limit = settings["limits"]["max_submissions_per_author_per_day"]
    earlier = [
        item for item in listed
        if int(item.get("number") or 0) != report.issue
        and (parse_time(item.get("created_at")) or now) >= since
    ]
    if len(earlier) >= limit:
        hold(gh, report.issue, HELD_WEBSITE_RATE if website else HELD_RATE)
        return "too many reports today, waiting for a person"

    entry, problems = build_entry(answers, settings)
    entry_id = validate.expected_id(entry) or ""
    if not problems:
        problems = problems_with(entry, entry_id, settings, now)
    if problems:
        points = "\n".join(f"- {problem.message}" for problem in problems)
        gh.comment(report.issue, FIX_INTRO + points + FIX_OUTRO)
        gh.add_label(report.issue, LABEL_FIX)
        return "could not be read as an entry, waiting for a person"

    path = Path("entries") / f"{entry_id}.json"
    if (root / path).exists():
        hold(gh, report.issue, HELD_EXISTS)
        return "already listed, waiting for a person"
    branch = BRANCH.format(issue=report.issue)
    pushed_earlier = gh.branch_exists(branch)
    if pushed_earlier and gh.pulls_for_branch(branch):
        return "already turned into a pull request earlier"
    if not pushed_earlier:
        (root / path).write_bytes(entry_text(entry))
        gh.commit_and_push(branch, str(path), f"Report form: {entry_id} (issue #{report.issue})")
    # Otherwise an earlier run pushed the file but could not open the pull
    # request. The branch holds the same answers, so only that step is left.
    base = str(gh.repo_info()["default_branch"])
    repeat = may_repeat(entry, base, gh, root, settings, now)
    if website:
        body = (
            WEBSITE_MARKER.format(issue=report.issue) + "\n\n"
            f"Sent through the website form, without a GitHub account, in #{report.issue}. "
            "The robot checks it like any other submission, then holds it for a person.\n\n"
            f"{repeat}Closes #{report.issue}"
        )
    else:
        body = (
            INTAKE_MARKER.format(submitter=report.author, issue=report.issue) + "\n\n"
            f"Sent through the report form by `{report.author}` in #{report.issue}. "
            "The robot checks it like any other submission.\n\n"
            f"{repeat}Closes #{report.issue}"
        )
    pull = gh.create_pull(PULL_TITLE.format(entry_id=entry_id), branch, base, body)
    number = int(pull["number"])
    gh.comment(report.issue, THANKS.format(number=number))
    return f"opened pull request #{number}"


def process_edit(number: int, editor: str, gh: GitHub, root: Path,
                 now: datetime | None = None) -> str:
    """The text of an issue was changed. If the website form did it, for someone
    with an edit code, put the new answers in the report's pull request."""
    now = now or datetime.now(timezone.utc)
    settings = validate.load_settings(root)
    # Read afresh: two quick edits could otherwise be handled out of order.
    issue = gh.issue(number)
    user = issue.get("user") or {}
    report = Report(number, str(user.get("login") or ""), str(user.get("type") or ""),
                    str(issue.get("body") or ""))
    if not from_website(report, settings) or editor.lower() != report.author.lower():
        return "not an edit from the website form, left alone"
    if issue.get("state") != "open":
        return "the report is already closed, left alone"
    answers = parse_form(report.body)
    if not is_form_report(answers):
        return "not a form report, left alone"
    branch = BRANCH.format(issue=number)
    pull = next((item for item in gh.pulls_for_branch(branch) if item.get("state") == "open"), None)
    if pull is None:
        return "no open pull request, so only the issue has changed"
    pull_number = int(pull["number"])
    head = str((pull.get("head") or {}).get("sha") or "")
    gh.ensure_labels(INTAKE_LABELS)

    def not_added(why: str) -> str:
        gh.comment(number, EDIT_NOT_ADDED.format(number=pull_number, why=why))
        return f"not added to pull request #{pull_number}: {why}"

    commits = gh.pull_commits(pull_number)
    if not commits or any(((item.get("commit") or {}).get("author") or {}).get("email") != BOT_EMAIL
                          for item in commits):
        gh.add_label(number, LABEL_EDITING_CLOSED)
        return not_added("someone has already changed the wording there")
    edits = sum(1 for comment in gh.comments(pull_number)
                if (comment.get("user") or {}).get("login") == BOT_NAME
                and EDITED_MARKER in (comment.get("body") or ""))
    if edits >= MAX_EDITS:
        gh.add_label(number, LABEL_EDITING_CLOSED)
        return not_added("this report has been edited too many times")

    entry, problems = build_entry(answers, settings)
    entry_id = validate.expected_id(entry) or ""
    if problems or problems_with(entry, entry_id, settings, now):
        return not_added("they could not be turned into an entry")
    path = Path("entries") / f"{entry_id}.json"
    if (root / path).exists():
        return not_added("the tracker already has an entry for this organisation on this date")
    base = str(gh.repo_info()["default_branch"])
    try:
        before = OpenReports(gh, root, base, settings, now, []).read(pull_number)
        if (before.entry_id, before.entry) == (entry_id, entry):
            return "nothing in the entry changed"
    except GitHubError:
        pass   # it cannot be compared, so write it again
    (root / path).write_bytes(entry_text(entry))
    try:
        gh.commit_and_push(branch, str(path), f"Report form: {entry_id} (issue #{number}, edited)",
                           replacing=head)
    except GitHubError:
        return not_added("the pull request could not be updated")
    gh.rename_pull(pull_number, PULL_TITLE.format(entry_id=entry_id))
    gh.comment(pull_number, EDITED_NOTE)
    if edits + 1 >= MAX_EDITS:
        gh.add_label(number, LABEL_EDITING_CLOSED)
    return f"updated pull request #{pull_number}"


def close_editing(pull: dict, gh: GitHub) -> str:
    """Someone pushed to a pull request. If it came from the website form, the
    sender can no longer edit the report. The robot's own pushes never get
    here: GitHub starts no workflow for them."""
    intake = intake_of(pull, SimpleNamespace(gh=gh))
    if intake is None or not intake.website:
        return "not a website report, left alone"
    gh.ensure_labels(INTAKE_LABELS)
    gh.add_label(intake.issue, LABEL_EDITING_CLOSED)
    return f"closed editing on issue #{intake.issue}"


def close_report(pull: dict, merged: bool, gh: GitHub) -> str:
    """A pull request was closed. If it came from a form report and was not
    merged, close the report's issue with a note. Returns a short note."""
    intake = intake_of(pull, SimpleNamespace(gh=gh))
    if intake is None:
        return "not a form report, left alone"
    if merged:
        return "merged, so GitHub closes the issue itself"
    if gh.issue(intake.issue).get("state") != "open":
        return f"issue #{intake.issue} was already closed"
    gh.comment(intake.issue, CLOSED_NOTE.format(number=int(pull["number"])))
    gh.close_issue(intake.issue)
    return f"closed issue #{intake.issue}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--closed-pull", action="store_true",
                        help="a pull request was closed: close its report's issue if the "
                             "pull request came from the form and was not merged")
    parser.add_argument("--changed-pull", action="store_true",
                        help="someone pushed to a pull request: if it came from the website "
                             "form, stop the sender from editing it")
    args = parser.parse_args(argv)
    root = Path(args.root)
    try:
        if args.changed_pull:
            pull, _ = closed_pull_from_environment(os.environ)
            print(f"Pull request #{pull['number']}: {close_editing(pull, GitHub(args.repo, root))}")
        elif args.closed_pull:
            pull, merged = closed_pull_from_environment(os.environ)
            outcome = close_report(pull, merged, GitHub(args.repo, root))
            print(f"Pull request #{pull['number']}: {outcome}")
        else:
            report = report_from_environment(os.environ)
            if os.environ.get("ISSUE_ACTION") == "edited":
                editor = str(os.environ.get("ISSUE_EDITOR") or "")
                outcome = process_edit(report.issue, editor, GitHub(args.repo, root), root)
            else:
                outcome = process(report, GitHub(args.repo, root), root)
            print(f"Issue #{report.issue}: {outcome}")
    except (ValueError, GitHubError) as err:
        print(f"::error::{tidy(str(err))}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
