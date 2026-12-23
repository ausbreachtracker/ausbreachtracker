"""Goes through the open pull requests and decides what happens to each.

  * A pull request that adds exactly one new entry and passes every check is
    merged and published as UNVERIFIED.
  * Anything else is left open, labelled "needs-review", with a comment that
    explains why in plain language. The websites it links to are looked up
    with two safety services first (see sitecheck.py), and the comment
    opens with a warning in bold if either lists one as harmful.
  * Entries become VERIFIED when a maintainer merges the pull request
    themselves, or puts the "verified" label on it after the robot accepted it.
  * A pull request that the report form's workflow opened is checked as if
    the person who filled in the form had sent it, and that person is told
    the outcome on their issue. A report sent through the website form, with
    no GitHub account, always waits for a person.
  * A draft is never merged or labelled. A draft that adds one entry only
    gets the duplicate check, and a comment if the entry may repeat one
    already published.

Run with --dry-run to see the decisions without changing anything.

Built to be hard to abuse:
  * Cheap checks come first. Nothing is downloaded from a pull request until
    GitHub's own summary says it is one small added file.
  * Each download has a time limit, and a pull request that cannot be read is
    set aside so it is not retried on every run.
  * The newest open pull requests are always the ones read, new ones are
    handled before ones already set aside, and drafts or pull requests that
    keep being skipped do not use up a run. Drafts are looked at only after
    everything else, a maintainer's first, at most MAX_DRAFT_CHECKS_PER_RUN
    a run. A backlog cannot hide a new submission.
  * The robot checks one pull request at most MAX_CHECKS_PER_PULL times, and
    notes a draft at most as often, so it cannot be made to post comments
    without end.
  * The daily limit is counted from the main branch's own history, which
    nobody outside can alter.
  * A run stops starting new work after RUN_BUDGET_SECONDS.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import linkcheck, sitecheck, validate
from .github import BOT_NAME, BRANCH_RE, GitHub, GitHubError
from .validate import FIX, Finding, fix, review

LABEL_ACCEPTED = "auto-accepted"
LABEL_REVIEW = "needs-review"
LABEL_VERIFIED = "verified"
LABELS = {
    LABEL_ACCEPTED: ("d73a4a", "Accepted by the robot. Shown as UNVERIFIED until a person checks it."),
    LABEL_REVIEW: ("fbca04", "Not accepted automatically. Waiting for a person."),
    LABEL_VERIFIED: ("0e8a16", "A person has checked this entry. Shown as VERIFIED."),
}
MAINTAINER_ROLES = {"OWNER", "MEMBER", "COLLABORATOR"}
MARKER_START = "<!-- breach-tracker-bot checked:"
MARKER = MARKER_START + "{sha} -->"
# The robot's duplicate note on a draft names the version it checked, so one
# version is not noted twice. It is not MARKER: a note on a draft is not one
# of the robot's checks of a submission, and must not use them up once the
# draft is marked ready for review.
DRAFT_MARKER_START = "<!-- breach-tracker-bot draft-checked:"
DRAFT_MARKER = DRAFT_MARKER_START + "{sha} -->"

# A pull request that the report form's workflow made from an issue. It is
# authored by the repository's own robot account, its branch is in this
# repository and named after the issue, and its text carries this line naming
# the person who filled in the form. Only a workflow of this repository can
# open a pull request as that account, and nobody outside can edit one, so the
# line can be trusted. The account checks are then made on that person.
#
# A report sent through the website form has no GitHub account behind it. Its
# line says "website" instead of naming anyone, and the robot always holds it
# for a person.
INTAKE_BRANCH_RE = re.compile(r"^form/issue-(?P<issue>[1-9][0-9]{0,8})\Z")
INTAKE_MARKER = "<!-- breach-tracker-intake: submitter={submitter} issue={issue} -->"
WEBSITE_MARKER = "<!-- breach-tracker-intake: website issue={issue} -->"
INTAKE_MARKER_RE = re.compile(
    r"^<!-- breach-tracker-intake: (?:submitter=(?P<submitter>[A-Za-z0-9][A-Za-z0-9-]{0,38})"
    r"|(?P<website>website)) issue=(?P<issue>[1-9][0-9]{0,8}) -->\r?$",
    re.MULTILINE,
)

# The first line of the commit the robot makes when it accepts an entry. The
# daily limit is counted by finding these lines in the main branch's history.
ACCEPT_TITLE = "Add entry {entry_id} (auto-accepted, unverified) (#{number})"
ACCEPT_TITLE_RE = re.compile(r"^Add entry [a-z0-9-]+ \(auto-accepted, unverified\)")

MAX_OPEN_LISTED = 1000       # newest open pull requests read per run
MAX_CLOSED_LISTED = 300      # most recently changed closed pull requests read per run
SYNC_WINDOW = 50             # of those, how many are examined for the verified list
MAX_NEW_PER_RUN = 50         # new pull requests accepted or set aside per run
MAX_NEW_LOOKED_AT = 150      # new pull requests opened up per run, whatever the outcome
MAX_RECHECKS_PER_RUN = 20    # set-aside pull requests re-examined per run
MAX_CHECKS_PER_PULL = 5      # times the robot will check any one pull request
COMMENTS_READ = 100          # comments read on a pull request (one page from GitHub)
RUN_BUDGET_SECONDS = 9 * 60  # no new work is started after this long
MAX_COMMITS = 20             # more than this is not a simple submission
MAX_ADDED_LINES = 200
MAX_DRAFT_CHECKS_PER_RUN = 20  # drafts looked at for duplicates per run
MAX_PENDING_READ = 30        # open pull requests read per run only to compare others with them
COMPARE_SECONDS = 2 * 60     # no more of those are read in a run after this long spent on them

ACCEPTED_COMMENT = (
    "Thanks for the report. This entry passed the automatic checks and has been "
    "published.\n\n"
    "It is marked **UNVERIFIED** in red until a person has checked it against the source."
)
EARLY_LABEL_NOTE = (
    "\n\nMaintainers: the `verified` label was on this pull request before the robot "
    "accepted it, so it has been removed. Add it again once you have checked the "
    "published entry."
)
HELD_INTRO = (
    "Thanks for the report. This was not accepted automatically, so it is waiting "
    "for a person to look at it.\n\n**What the checks found**\n\n"
)
HELD_OUTRO_FIX = (
    "\n\nIf you fix the points above and update this pull request, the checks run again."
)
HELD_OUTRO_REVIEW = "\n\nYou do not need to do anything. A maintainer will take it from here."
LAST_CHECK_NOTE = (
    f"\n\nThe robot has now checked this pull request {MAX_CHECKS_PER_PULL} times, which "
    "is its limit. Any further changes will be looked at by a person."
)
NOT_AN_ENTRY = (
    "This pull request does more than add a single new file in the `entries` folder, "
    "so it is not handled automatically. A maintainer will review it."
)
UNREADABLE = "The robot could not read this submission, so a person needs to check it."
WEBSITE_HELD = (
    "This report was sent through the website form, without a GitHub account, "
    "so a person checks it before it is published."
)
DRAFT_NOTE_INTRO = (
    "This draft may repeat an entry that is already published. The robot never "
    "publishes a draft, so nothing else happens until it is marked ready for review."
    "\n\n**What the duplicate check found**\n\n"
)


@dataclass
class Decision:
    number: int
    action: str                      # "accept", "hold", "skip", or "note" (a draft
                                     # that may repeat a published entry)
    entry_id: str | None = None
    entry: dict | None = None
    head_sha: str = ""
    findings: list[Finding] = field(default_factory=list)
    note: str = ""


@dataclass
class Reading:
    """What a pull request adds, read as data. `entry` is None when it does not
    add one entry that passes the form checks, and `note` says why."""
    head_sha: str = ""
    entry_id: str = ""
    entry: dict | None = None
    note: str = ""


class OpenReports:
    """The open pull requests that may each add an entry, so a new report can be
    compared with the ones still waiting. Each is downloaded at most once."""

    def __init__(self, gh: GitHub, root: Path, base: str, settings: dict, now: datetime,
                 pulls: list[dict], clock: Callable[[], float] = time.monotonic):
        self.gh, self.root, self.base = gh, root, base
        self.settings, self.now = settings, now
        self.pulls = pulls             # newest first
        self.clock = clock
        self.readings: dict[int, Reading] = {}
        self.read_to_compare = 0
        self.seconds_comparing = 0.0

    def read(self, number: int) -> Reading:
        """The one entry a pull request adds. Nothing is downloaded until
        GitHub's own summary says it is one small added file."""
        if number not in self.readings:
            self.readings[number] = self._read(number)
        return self.readings[number]

    def _read(self, number: int) -> Reading:
        detail = self.gh.pull(number)
        head = listed_sha(detail)
        if not head:
            raise GitHubError("the pull request details were incomplete")
        if not adds_one_small_file(detail):
            return Reading(note="does not add one entry")
        if self.gh.fetch_pull(number) != head:
            return Reading(note="changed while being read; will retry next run")
        changes = self.gh.changed_files(self.base, number)
        match = validate.ENTRY_PATH_RE.match(changes[0][1]) if len(changes) == 1 else None
        if len(changes) != 1 or changes[0][0] != "A" or not match:
            return Reading(note="does not add one entry")
        path = changes[0][1]
        entry_id = match.group(1)
        tree = self.gh.tree_entry(number, path)
        if (tree is None or tree[0] != "100644" or tree[1] != "blob"
                or self.gh.blob_size(tree[2]) > validate.MAX_ENTRY_BYTES):
            return Reading(note="entry could not be read")
        entry, _ = validate.parse_entry_bytes(self.gh.blob(tree[2]))
        if entry is None or validate.check_entry(entry, entry_id, self.settings, self.now):
            return Reading(note="entry has problems to fix first")
        return Reading(head, entry_id, entry)

    def matches(self, entry: dict, before: int | None = None) -> list[tuple[int, str]]:
        """(number, reason) of each waiting pull request that may be the same
        report. With `before`, only ones opened earlier than that number count,
        so the first of two reports is never held because of the second.

        Strangers' drafts are not reports yet, so they do not count. One that
        cannot be read is passed over: it must not stop a new report.
        """
        found = []
        for pull in self.pulls:
            number = int(pull["number"])
            if before is not None and number >= before:
                continue
            if pull.get("draft") and not is_own_draft(pull, self):
                continue
            if number not in self.readings and not self._read_to_compare(number):
                continue
            other = self.readings[number].entry
            reason = validate.same_report(entry, other, self.settings) if other else ""
            if reason:
                found.append((number, reason))
        return sorted(found)

    def _read_to_compare(self, number: int) -> bool:
        """Read one more pull request, unless this run has spent enough on that."""
        if self.read_to_compare >= MAX_PENDING_READ or self.seconds_comparing > COMPARE_SECONDS:
            return False
        self.read_to_compare += 1
        started = self.clock()
        try:
            self.read(number)
        except Exception:   # whatever is wrong with it is not the new report's doing
            self.readings[number] = Reading(note="could not be read")
        self.seconds_comparing += self.clock() - started
        return True

    def closed(self, number: int) -> None:
        """A pull request was merged, so it is no longer waiting."""
        self.pulls = [pull for pull in self.pulls if int(pull["number"]) != number]


@dataclass
class Context:
    gh: GitHub
    root: Path
    base: str
    settings: dict
    trusted: list[str]
    blocked: set[str]
    crude: list[str]                 # words that make a name wait for a person
    existing: dict[str, dict]
    now: datetime
    getter: linkcheck.Getter | None
    recent_pulls: list[dict]         # open and recently closed, for counting per account
    recently_closed: list[dict]      # the closed ones examined for the verified list
    dry_run: bool
    accepted_today: int = 0
    checker: sitecheck.Checker | None = None   # None when outside look-ups are switched off
    waiting: OpenReports | None = None         # the open pull requests, to compare others with


def label_names(pull: dict) -> set[str]:
    return {label.get("name", "") for label in pull.get("labels") or []}


def listed_sha(pull: dict) -> str:
    return str((pull.get("head") or {}).get("sha") or "")


def adds_one_small_file(detail: dict) -> bool:
    """GitHub's own summary says a pull request only adds one small file."""
    return (
        detail.get("changed_files") == 1
        and int(detail.get("commits") or 0) <= MAX_COMMITS
        and int(detail.get("additions") or 0) <= MAX_ADDED_LINES
        and int(detail.get("deletions") or 0) == 0
    )


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def tidy(line: str) -> str:
    """Make a line safe to print in the run log.

    Error text can include words from outside. Line breaks are removed and
    "::" is split, so nothing in it can be read as an instruction by the
    machine running the job.
    """
    return re.sub(r"[\r\n\x00-\x1f\x7f]+", " ", line).replace("::", ": :")[:400]


@dataclass(frozen=True)
class Intake:
    """Where a form report came from: the issue, and who filled in the form.
    A report from the website form has no submitter, and `website` is True."""
    submitter: str
    issue: int
    website: bool = False


def intake_of(pull: dict, ctx: Context) -> Intake | None:
    """The form report behind a pull request, or None for an ordinary one."""
    user = pull.get("user") or {}
    if user.get("login") != BOT_NAME or user.get("type") != "Bot":
        return None
    head = pull.get("head") or {}
    if (head.get("repo") or {}).get("full_name") != ctx.gh.repo:
        return None
    branch = INTAKE_BRANCH_RE.match(str(head.get("ref") or ""))
    marker = INTAKE_MARKER_RE.search(str(pull.get("body") or ""))
    if branch is None or marker is None or branch.group("issue") != marker.group("issue"):
        return None
    return Intake(marker.group("submitter") or "", int(marker.group("issue")),
                  website=marker.group("website") is not None)


def submitter_login(pull: dict, ctx: Context) -> str:
    """Who sent a pull request: the person behind a form report, else its author."""
    intake = intake_of(pull, ctx)
    if intake is not None:
        return intake.submitter
    return str((pull.get("user") or {}).get("login") or "")


def account_gate(pull: dict, ctx: Context) -> list[Finding]:
    """Checks on the submitter that need no downloads and no look-ups."""
    intake = intake_of(pull, ctx)
    if intake is None and (pull.get("user") or {}).get("type") != "User":
        return [review("The submitter is not an ordinary user account.")]
    if intake is not None and intake.website:
        # No account to check. author_findings holds it for a person.
        return []
    if submitter_login(pull, ctx).lower() in ctx.blocked:
        return [review("Submissions from this account are always checked by a person.")]
    return []


def author_findings(pull: dict, ctx: Context) -> list[Finding]:
    """Account age and how much this account has sent lately, to slow down spam.
    A report from the website form has no account, so it always waits for a person."""
    intake = intake_of(pull, ctx)
    if intake is None and pull.get("author_association") in MAINTAINER_ROLES:
        return []
    if intake is not None and intake.website:
        return [review(WEBSITE_HELD)]
    login = submitter_login(pull, ctx)
    limits = ctx.settings["limits"]
    findings = []
    try:
        created = parse_time(ctx.gh.user(login).get("created_at"))
    except GitHubError:
        return [review("The submitting account could not be looked up, so a person needs to check this.")]
    days = limits["min_account_age_days"]
    minimum_age = timedelta(days=days)
    if created is None or ctx.now - created < minimum_age:
        age_text = "24 hours" if days == 1 else f"{days} days"
        findings.append(review(
            f"The submitting GitHub account is less than {age_text} old, "
            "so a person needs to check this."
        ))
    since = ctx.now - timedelta(days=1)
    others = [
        other for other in ctx.recent_pulls
        if other.get("number") != pull.get("number")
        and submitter_login(other, ctx) == login
        and (parse_time(other.get("created_at")) or ctx.now) >= since
    ]
    if len(others) >= limits["max_submissions_per_author_per_day"]:
        findings.append(review(
            "This account has sent several submissions in the last day, so a person "
            "needs to check this one."
        ))
    return findings


def evaluate(pull: dict, ctx: Context) -> Decision:
    """Decide what to do with one open pull request. Reads only."""
    number = int(pull["number"])
    if pull.get("draft"):
        return Decision(number, "skip", note="draft")
    decision = Decision(number, "hold", head_sha=listed_sha(pull))
    maintainer = (intake_of(pull, ctx) is None
                  and pull.get("author_association") in MAINTAINER_ROLES)

    # 1. Who is asking. Nothing has been downloaded yet.
    decision.findings = account_gate(pull, ctx)
    if decision.findings:
        return decision

    # 2. GitHub's own summary of the pull request, still without downloading it.
    #    The version it names is the one that gets checked: the list this pull
    #    request came from can be a few minutes old.
    detail = ctx.gh.pull(number)
    head = listed_sha(detail)
    if not head:
        raise GitHubError("the pull request details were incomplete")
    decision.head_sha = head
    if not adds_one_small_file(detail):
        if maintainer:
            return Decision(number, "skip", note="maintainer change, not an entry")
        decision.findings = [review(NOT_AN_ENTRY)]
        decision.note = "not-an-entry"
        return decision
    if detail.get("mergeable") is False:
        decision.findings = [review("This pull request conflicts with newer changes.")]
        return decision

    # 3. Download it, with a time limit.
    try:
        fetched = ctx.gh.fetch_pull(number)
    except GitHubError:
        decision.findings = [review(
            "The pull request could not be downloaded for checking. It may be too large."
        )]
        return decision
    if fetched != head:
        return Decision(number, "skip", note="changed while being read; will retry next run")

    # 4. Read what was downloaded, as data. From here on nothing depends on
    #    GitHub answering, so a failure is about this pull request itself and
    #    it is set aside instead of being tried again on every run.
    try:
        return assess_download(pull, decision, maintainer, ctx)
    except GitHubError:
        return Decision(number, "hold", head_sha=head, findings=[review(UNREADABLE)])


def assess_download(pull: dict, decision: Decision, maintainer: bool, ctx: Context) -> Decision:
    """The checks on a pull request whose contents have been downloaded."""
    number = decision.number
    changes = ctx.gh.changed_files(ctx.base, number)
    match = validate.ENTRY_PATH_RE.match(changes[0][1]) if len(changes) == 1 else None
    if len(changes) != 1 or changes[0][0] != "A" or not match:
        if maintainer:
            return Decision(number, "skip", note="maintainer change, not an entry")
        decision.findings = [review(NOT_AN_ENTRY)]
        decision.note = "not-an-entry"
        return decision

    path = changes[0][1]
    decision.entry_id = match.group(1)
    tree = ctx.gh.tree_entry(number, path)
    if tree is None or tree[0] != "100644" or tree[1] != "blob":
        decision.findings = [fix("The entry must be an ordinary text file.")]
        return decision
    if ctx.gh.blob_size(tree[2]) > validate.MAX_ENTRY_BYTES:
        decision.findings = [fix(
            f"The file is too large. Entries must be under {validate.MAX_ENTRY_BYTES} bytes."
        )]
        return decision

    entry, problems = validate.parse_entry_bytes(ctx.gh.blob(tree[2]))
    if entry is None:
        decision.findings = problems
        return decision
    decision.entry = entry

    findings = validate.check_entry(entry, decision.entry_id, ctx.settings, ctx.now)
    if not findings:
        if decision.entry_id in ctx.existing or (ctx.root / path).exists():
            findings.append(review("An entry with this file name already exists."))
        elif ctx.gh.ever_existed(ctx.base, path):
            # Otherwise a removed entry could be put back with different
            # contents and pick up the standing of the one that was removed.
            findings.append(review(
                "An entry with this file name was published before and later removed, "
                "so a person needs to check this."
            ))
    if not findings:
        findings += validate.check_trusted_sources(entry, ctx.trusted)
        findings += validate.check_data_listed(entry)
        findings += validate.check_crude_words(entry, ctx.crude)
        findings += validate.find_duplicates(entry, decision.entry_id, ctx.existing, ctx.settings)
        findings += waiting_duplicates(entry, number, ctx)
        findings += author_findings(pull, ctx)
    if not findings and ctx.accepted_today >= ctx.settings["limits"]["max_auto_accepts_per_day"]:
        return Decision(number, "skip",
                        note="the daily limit for automatic accepts is reached; will retry later")
    if not findings and ctx.getter is not None:
        findings += linkcheck.check_sources(entry, ctx.trusted, ctx.settings, ctx.getter)
    if findings and ctx.checker is not None:
        # This submission is going to wait for a person. Before they open
        # anything, tell them if a safety service lists a linked website as
        # harmful. The warning goes at the top of the comment.
        findings = sitecheck.findings_for(entry, ctx.checker) + findings

    decision.findings = findings
    if not findings:
        decision.action = "accept"
    return decision


def waiting_duplicates(entry: dict, number: int, ctx: Context) -> list[Finding]:
    """Earlier pull requests, still open, that may be the same report."""
    if ctx.waiting is None:
        return []
    why = {"link": "uses the same source link",
           "organisation": "is for the same organisation within a few days"}
    return [
        review(f"Pull request #{other}, which is still open, {why[reason]}. "
               "This may be a duplicate.")
        for other, reason in ctx.waiting.matches(entry, before=number)
    ]


def held_comment(decision: Decision, last_check: bool = False,
                 for_issue: bool = False) -> str:
    """The comment on a held pull request, or (`for_issue`) the copy for the
    issue a form report came from. That copy has no marker, and never asks
    for a fix: the person who filled in the form cannot change the pull request.
    """
    if decision.note == "not-an-entry":
        body = NOT_AN_ENTRY
    else:
        points = "\n".join(f"- {finding.message}" for finding in decision.findings)
        needs_fix = any(finding.kind == FIX for finding in decision.findings)
        outro = HELD_OUTRO_FIX if needs_fix and not for_issue else HELD_OUTRO_REVIEW
        body = HELD_INTRO + points + outro
    if for_issue:
        return body
    if last_check:
        body += LAST_CHECK_NOTE
    return body + "\n\n" + MARKER.format(sha=decision.head_sha)


def check_history(pull: dict, ctx: Context) -> tuple[bool, int]:
    """For a pull request that was set aside: (leave it alone, checks made so far).

    It is left alone when the robot has already commented on this exact
    version, when the robot has checked it MAX_CHECKS_PER_PULL times, or when
    it has more comments than the robot reads. Only the robot's own comments,
    or a maintainer's, count: a stranger who copies the hidden marker into a
    comment changes nothing.
    """
    comments = ctx.gh.comments(int(pull["number"]))
    if len(comments) >= COMMENTS_READ:
        return True, MAX_CHECKS_PER_PULL
    marker = MARKER.format(sha=listed_sha(pull))
    checks = 0
    this_version = False
    for comment in comments:
        author = comment.get("user") or {}
        trusted = (author.get("login") == BOT_NAME
                   or comment.get("author_association") in MAINTAINER_ROLES)
        body = comment.get("body") or ""
        if trusted and MARKER_START in body:
            checks += 1
            this_version = this_version or marker in body
    return this_version or checks >= MAX_CHECKS_PER_PULL, checks


def is_own_draft(pull: dict, ctx: Context) -> bool:
    """A draft that a maintainer opened (not one made by the report form)."""
    return (bool(pull.get("draft")) and intake_of(pull, ctx) is None
            and pull.get("author_association") in MAINTAINER_ROLES)


def draft_noted(pull: dict, ctx: Context) -> bool:
    """True when the robot has already left its duplicate note on this exact
    version of a draft, has noted the draft MAX_CHECKS_PER_PULL times, or the
    draft has more comments than the robot reads.

    As in check_history, only the robot's own comments, or a maintainer's,
    count: a stranger who copies the hidden marker into a comment changes nothing.
    """
    comments = ctx.gh.comments(int(pull["number"]))
    if len(comments) >= COMMENTS_READ:
        return True
    marker = DRAFT_MARKER.format(sha=listed_sha(pull))
    notes = 0
    for comment in comments:
        author = comment.get("user") or {}
        trusted = (author.get("login") == BOT_NAME
                   or comment.get("author_association") in MAINTAINER_ROLES)
        body = comment.get("body") or ""
        if trusted and DRAFT_MARKER_START in body:
            if marker in body:
                return True
            notes += 1
    return notes >= MAX_CHECKS_PER_PULL


def check_draft(pull: dict, ctx: Context) -> Decision:
    """Run the duplicate check on a draft. Reads only.

    Returns a "note" decision, with what was found, when the draft adds one
    entry that may repeat one already published, and "skip" otherwise. A
    draft is never accepted or held: this only tells whoever is preparing it.
    """
    number = int(pull["number"])
    reading = ctx.waiting.read(number)
    if reading.entry is None:
        return Decision(number, "skip", note=f"draft {reading.note}")
    entry_id, entry = reading.entry_id, reading.entry
    path = f"entries/{entry_id}.json"
    findings = []
    if entry_id in ctx.existing or (ctx.root / path).exists():
        findings.append(review("An entry with this file name already exists."))
    elif ctx.gh.ever_existed(ctx.base, path):
        findings.append(review(
            "An entry with this file name was published before and later removed."
        ))
    findings += validate.find_duplicates(entry, entry_id, ctx.existing, ctx.settings)
    if not findings:
        return Decision(number, "skip", note="draft, no duplicate found")
    return Decision(number, "note", entry_id=entry_id, entry=entry, head_sha=reading.head_sha,
                    findings=findings)


def draft_note(decision: Decision) -> str:
    """The comment on a draft that may repeat a published entry."""
    points = "\n".join(f"- {finding.message}" for finding in decision.findings)
    return DRAFT_NOTE_INTRO + points + "\n\n" + DRAFT_MARKER.format(sha=decision.head_sha)


def apply(decision: Decision, pull: dict, ctx: Context, checks: int = 0) -> bool:
    """Carry out a decision. Returns True when an entry was published.

    `checks` is how many times the robot has already checked this pull request.
    """
    number = decision.number
    labels = label_names(pull)
    intake = intake_of(pull, ctx)
    if decision.action == "accept":
        # A "verified" label put on before the robot accepts does not count:
        # the pull request could have changed since the maintainer looked.
        early_label = LABEL_VERIFIED in labels
        if early_label:
            ctx.gh.remove_label(number, LABEL_VERIFIED)
        # Label first: if anything fails after this, the entry can only ever
        # end up UNVERIFIED, never wrongly treated as accepted by a person.
        ctx.gh.add_label(number, LABEL_ACCEPTED)
        try:
            ctx.gh.merge(
                number, decision.head_sha,
                ACCEPT_TITLE.format(entry_id=decision.entry_id, number=number),
                "Accepted automatically after passing the checks. Not yet checked by a person.",
            )
        except GitHubError:
            # Find out whether the merge happened anyway before touching the
            # label. If that cannot be established, the label stays on.
            if not ctx.gh.pull(number).get("merged"):
                ctx.gh.remove_label(number, LABEL_ACCEPTED)
                raise
        ctx.existing[decision.entry_id] = decision.entry
        ctx.accepted_today += 1
        if ctx.waiting is not None:
            ctx.waiting.closed(number)
        try:  # the entry is published; tidying up must not hide that
            if LABEL_REVIEW in labels:
                ctx.gh.remove_label(number, LABEL_REVIEW)
            ctx.gh.comment(number, ACCEPTED_COMMENT + (EARLY_LABEL_NOTE if early_label else ""))
            if intake is not None:
                ctx.gh.comment(intake.issue, ACCEPTED_COMMENT)
        except GitHubError:
            pass
        return True
    if decision.action == "hold":
        ctx.gh.comment(number, held_comment(decision, checks + 1 >= MAX_CHECKS_PER_PULL))
        if LABEL_REVIEW not in labels:
            ctx.gh.add_label(number, LABEL_REVIEW)
        if intake is not None:
            try:  # the pull request holds the record; the issue is told as a courtesy
                ctx.gh.comment(intake.issue, held_comment(decision, for_issue=True))
            except GitHubError:
                pass
    return False


def entry_ids_in_pull(number: int, ctx: Context) -> list[str]:
    """Entries a merged pull request added that are present on the main branch."""
    ids = []
    for item in ctx.gh.pull_files(number):
        match = validate.ENTRY_PATH_RE.match(str(item.get("filename") or ""))
        if match and item.get("status") == "added" and (ctx.root / item["filename"]).is_file():
            ids.append(match.group(1))
    return ids


def labelled_after_merge(number: int, pull: dict, ctx: Context) -> bool:
    """True when the "verified" label was put on after the pull request was merged."""
    merged_at = parse_time(pull.get("merged_at"))
    if merged_at is None:
        return False
    latest = None
    for event in ctx.gh.issue_events(number):
        if (event.get("event") == "labeled"
                and (event.get("label") or {}).get("name") == LABEL_VERIFIED):
            when = parse_time(event.get("created_at"))
            if when is not None and (latest is None or when > latest):
                latest = when
    return latest is not None and latest >= merged_at


def sync_verified(ctx: Context, log: list[str]) -> bool:
    """Record which entries a person has vouched for. Returns True if the list changed.

    An entry counts as checked by a person when
      * a person (not the robot) merged its pull request, or
      * the robot merged it and a maintainer added "verified" afterwards.

    An entry that was on the list once and is not there now was taken off by
    a person. It is left off: only a person puts it back.
    """
    known = set(validate.load_verified(ctx.root))
    taken_off = {line for line in ctx.gh.ever_listed(ctx.base, "verified.txt")
                 if validate.ENTRY_ID_RE.match(line)} - known
    additions: list[str] = []
    for pull in ctx.recently_closed:
        if pull.get("state") != "closed" or not pull.get("merged_at"):
            continue
        number = int(pull["number"])
        labels = label_names(pull)
        if LABEL_ACCEPTED in labels and LABEL_VERIFIED not in labels:
            continue  # accepted by the robot and nobody has vouched for it
        ids = [entry_id for entry_id in entry_ids_in_pull(number, ctx)
               if entry_id not in known]
        for entry_id in ids:
            if entry_id in taken_off:
                log.append(f"- #{number}: `{entry_id}` was taken off the verified list "
                           "by hand, so it is left off")
        ids = [entry_id for entry_id in ids if entry_id not in taken_off]
        if not ids:
            continue
        merged_by = ctx.gh.pull(number).get("merged_by") or {}
        if merged_by.get("type") == "User":
            if LABEL_VERIFIED not in labels and not ctx.dry_run:
                ctx.gh.add_label(number, LABEL_VERIFIED)
        elif LABEL_VERIFIED not in labels:
            continue
        elif not labelled_after_merge(number, pull, ctx):
            log.append(
                f"- #{number}: the verified label was put on before the robot accepted "
                "this, so it does not count. Remove the label, check the published "
                "entry, then add the label again."
            )
            continue
        for entry_id in ids:
            known.add(entry_id)
            additions.append(entry_id)
            log.append(f"- #{number}: `{entry_id}` marked VERIFIED")
    if not additions or ctx.dry_run:
        return False
    path = ctx.root / "verified.txt"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    path.write_text(text + "".join(f"{entry_id}\n" for entry_id in additions), encoding="utf-8")
    ctx.gh.commit_and_push(ctx.base, "verified.txt", "Mark verified: " + ", ".join(additions))
    return True


def accepted_in_last_day(gh: GitHub, base: str, now: datetime) -> int:
    """How many entries the robot accepted in the last 24 hours.

    Counted from the main branch's own history. Lists of pull requests are not
    used for this, because anyone can reshuffle those by commenting on old ones.
    """
    return sum(1 for subject in gh.subjects_since(base, now - timedelta(days=1))
               if ACCEPT_TITLE_RE.match(subject))


def run(gh: GitHub, root: Path, dry_run: bool, check_links: bool,
        now: datetime | None = None, getter: linkcheck.Getter | None = None,
        clock: Callable[[], float] = time.monotonic,
        checker: sitecheck.Checker | None = None) -> tuple[bool, list[str]]:
    """One full pass. Returns (did anything published change, log lines).

    `check_links` switches on everything that reaches outside GitHub: loading
    the source pages, and the safety look-ups on held submissions.
    """
    started = clock()
    now = now or datetime.now(timezone.utc)
    log: list[str] = []
    info = gh.repo_info()
    base = str(info["default_branch"])
    if not BRANCH_RE.match(base):
        raise GitHubError("unexpected default branch name")
    if not dry_run:
        if gh.current_branch() != base:
            raise GitHubError(f"a real run must start from the {base} branch")
        gh.ensure_labels(LABELS)
        gh.fast_forward(base)
    else:
        gh.update_base(base)

    settings = validate.load_settings(root)
    existing, _ = validate.load_entries(root, settings, now)
    daily_limit = settings["limits"]["max_auto_accepts_per_day"]
    # Newest first, so a backlog of old pull requests can never push new ones
    # out of the part of the list that is read.
    open_pulls = gh.list_pulls("open", base, "created", "desc", MAX_OPEN_LISTED)
    closed_pulls = gh.list_pulls("closed", base, "updated", "desc", MAX_CLOSED_LISTED)
    if check_links and getter is None:
        getter = linkcheck.make_getter(linkcheck.user_agent(gh.repo))
    if check_links and checker is None:
        checker = sitecheck.Checker()
    ctx = Context(
        gh=gh, root=root, base=base, settings=settings,
        trusted=validate.load_trusted(root), blocked=validate.load_blocked(root),
        crude=validate.load_crude(root),
        existing=existing, now=now, getter=getter if check_links else None,
        recent_pulls=open_pulls + closed_pulls,
        recently_closed=closed_pulls[:SYNC_WINDOW], dry_run=dry_run,
        accepted_today=accepted_in_last_day(gh, base, now),
        checker=checker if check_links else None,
        waiting=OpenReports(gh, root, base, settings, now, open_pulls, clock),
    )

    # New pull requests first, oldest first. Then the ones already set aside,
    # most recently touched first, in case their author has fixed them.
    # Drafts are not submissions yet, so they are never published. They only
    # get the duplicate check, after everything else, and a maintainer's come
    # first, so a pile of drafts from others cannot push them out of the run.
    fresh = [pull for pull in open_pulls if LABEL_REVIEW not in label_names(pull)]
    new = sorted((pull for pull in fresh if not pull.get("draft")),
                 key=lambda pull: int(pull["number"]))
    drafts = len(fresh) - len(new)
    listed_drafts = [pull for pull in fresh if pull.get("draft")]   # newest first
    drafts_to_check = ([pull for pull in listed_drafts if is_own_draft(pull, ctx)]
                       + [pull for pull in listed_drafts if not is_own_draft(pull, ctx)])
    parked = sorted(
        (pull for pull in open_pulls if LABEL_REVIEW in label_names(pull)),
        key=lambda pull: str(pull.get("updated_at") or ""), reverse=True,
    )

    changed = False

    def handle(pull: dict, checks: int) -> bool:
        """Assess one pull request and act on the result.

        Returns True when it was settled (accepted or set aside), False when
        it was skipped or could not be processed and will be looked at again.
        """
        nonlocal changed
        number = int(pull["number"])
        try:
            decision = evaluate(pull, ctx)
        except GitHubError as err:
            log.append(f"- #{number}: could not be processed this time ({err})")
            return False
        except Exception as err:
            # Something in this pull request trips the robot up. Set it aside,
            # so it is not tried again on every run.
            decision = Decision(number, "hold", head_sha=listed_sha(pull),
                                findings=[review(UNREADABLE)])
            decision.note = f"could not be read ({type(err).__name__})"
        if decision.action == "skip":
            log.append(f"- #{number}: skipped ({decision.note})")
            return False
        if decision.action == "accept":
            lines = [f"- #{number}: `{decision.entry_id}` ACCEPTED as unverified"]
        elif decision.note.startswith("could not be read"):
            lines = [f"- #{number}: {decision.note}; held for a person"]
            decision.note = ""
        else:
            lines = [f"- #{number}: held for a person"]
            lines += [f"    - {finding.message}" for finding in decision.findings]
        if not dry_run:
            try:
                changed = apply(decision, pull, ctx, checks) or changed
            except GitHubError as err:
                log.append(f"- #{number}: could not be processed this time ({err})")
                return False
            except Exception as err:  # one odd pull request must not stop the rest
                log.append(f"- #{number}: could not be processed this time ({type(err).__name__})")
                return False
        log.extend(lines)
        return True

    settled = looked_at = 0
    out_of_time = limit_reached = False
    for pull in new:
        if clock() - started > RUN_BUDGET_SECONDS:
            out_of_time = True
            break
        if ctx.accepted_today >= daily_limit:
            limit_reached = True
            break
        if settled >= MAX_NEW_PER_RUN or looked_at >= MAX_NEW_LOOKED_AT:
            break
        looked_at += 1
        if handle(pull, 0):
            settled += 1
    left_for_later = len(new) - looked_at

    waiting = rechecked = 0
    for pull in parked:
        if out_of_time or rechecked >= MAX_RECHECKS_PER_RUN:
            waiting += 1
            continue
        if clock() - started > RUN_BUDGET_SECONDS:
            out_of_time = True
            waiting += 1
            continue
        rechecked += 1
        try:
            leave_alone, checks = check_history(pull, ctx)
        except GitHubError as err:
            log.append(f"- #{int(pull['number'])}: could not be processed this time ({err})")
            continue
        if leave_alone:
            waiting += 1
            continue
        handle(pull, checks)

    # Last, drafts, a maintainer's first: the duplicate check only, and a note
    # on any that may repeat a published entry. Nothing here publishes a draft.
    draft_looks = 0
    for pull in drafts_to_check:
        if out_of_time or draft_looks >= MAX_DRAFT_CHECKS_PER_RUN:
            break
        if clock() - started > RUN_BUDGET_SECONDS:
            out_of_time = True
            break
        draft_looks += 1
        number = int(pull["number"])
        try:
            if draft_noted(pull, ctx):
                continue
            decision = check_draft(pull, ctx)
        except GitHubError as err:
            log.append(f"- #{number}: draft could not be checked for duplicates this time ({err})")
            continue
        except Exception as err:  # one odd draft must not stop the rest
            log.append(f"- #{number}: draft could not be checked for duplicates "
                       f"({type(err).__name__})")
            continue
        if decision.action != "note":
            continue
        if not dry_run:
            try:
                ctx.gh.comment(number, draft_note(decision))
            except GitHubError as err:
                log.append(f"- #{number}: the duplicate note could not be posted this time ({err})")
                continue
        log.append(f"- #{number}: draft may be a duplicate; noted on the draft")
        log.extend(f"    - {finding.message}" for finding in decision.findings)
    drafts_not_looked_at = len(drafts_to_check) - draft_looks

    if out_of_time:
        log.append("- ran out of time for this run; the rest are picked up next run")
    if limit_reached:
        log.append("- the daily limit for automatic accepts is reached, so new "
                   "submissions wait until it frees up")
    if waiting:
        log.append(f"- {waiting} set aside earlier and still waiting for a person")
    if left_for_later:
        log.append(f"- {left_for_later} new ones left for the next run")
    if drafts:
        log.append(f"- {drafts} still marked as a draft by the author, so not published")
    if draft_looks:
        log.append(f"- {draft_looks} draft(s) looked at for duplicates")
    if drafts_not_looked_at:
        log.append(f"- {drafts_not_looked_at} draft(s) not looked at this run")
    if ctx.checker is not None:
        for problem in ctx.checker.problems():
            log.append(f"- safety check: {problem}, so held submissions could not "
                       "be fully checked")
    if changed:
        gh.fast_forward(base)
    try:
        changed = sync_verified(ctx, log) or changed
    except GitHubError as err:
        log.append(f"- verified list could not be updated this time ({err})")
    if not log:
        log.append("- nothing to do")
    return changed, [tidy(line) for line in log]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--dry-run", action="store_true",
                        help="show decisions without changing anything")
    parser.add_argument("--no-link-check", action="store_true",
                        help="testing only: skip loading the source pages and the "
                             "safety look-ups")
    args = parser.parse_args(argv)
    if args.no_link_check and not args.dry_run:
        parser.error("--no-link-check is only allowed together with --dry-run")

    root = Path(args.root)
    gh = GitHub(args.repo, root)
    changed, log = run(gh, root, args.dry_run, not args.no_link_check)

    heading = "Sweep (dry run, nothing changed)" if args.dry_run else "Sweep"
    report = f"### {heading}\n\n" + "\n".join(log) + "\n"
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(report + "\n")
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as handle:
            handle.write(f"changed={'true' if changed else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
