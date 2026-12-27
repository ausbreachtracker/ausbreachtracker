import json
import shutil
import unittest

from tracker import intake, sweep, validate
from tracker.github import BOT_EMAIL, BOT_NAME, GitHubError

from .helpers import GOOD_ID, NOW, REPO_ROOT, good_entry, make_root, write_entry

SETTINGS = validate.load_settings(REPO_ROOT)
APP = SETTINGS["website_form"]["app_login"]
FORM = REPO_ROOT / ".github" / "ISSUE_TEMPLATE" / "report-a-breach.yml"
CHECKBOX = ("### Before you submit\n\n- [x] I've included a public link, and nothing I've "
            "written includes an email, screenshot or anyone's personal details (including mine).")


def form_body(**changes) -> str:
    """The issue text GitHub writes for a filled-in form. Empty boxes become _No response_."""
    answers = {
        "organisation": "Sample Widgets",
        "parent": "",
        "sector": "Shops and online stores (retail)",
        "disclosed": "2026-12-17",
        "occurred": "",
        "occurred_is": "",
        "sources": "https://www.abc.net.au/news/2026-12-17/sample-widgets-breach/1",
        "data_exposed": "Names, Email addresses",
        "third_party": "",
        "summary": "",
    }
    answers.update(changes)
    parts = [f"### {question}\n\n{answers[field] or intake.NO_RESPONSE}"
             for field, question in intake.QUESTIONS.items()]
    return "\n\n".join(parts + [CHECKBOX]) + "\n"


def messages(findings):
    return " | ".join(finding.message for finding in findings)


def form_fields():
    """(label by id, options by id) read from the issue form without a YAML library."""
    labels, options, current, in_options = {}, {}, None, False
    for line in FORM.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("- type:"):
            current, in_options = None, False
        elif stripped.startswith("id: "):
            current, in_options = stripped[4:].strip(), False
        elif current and stripped.startswith("label: ") and current not in labels:
            labels[current] = stripped[len("label: "):].strip()
        elif current and stripped == "options:":
            in_options = True
            options[current] = []
        elif in_options and stripped.startswith("- ") and not stripped.startswith("- label:"):
            options[current].append(stripped[2:].strip())
        elif in_options and stripped and not stripped.startswith("- "):
            in_options = False
    return labels, options


class ReadingTheForm(unittest.TestCase):
    def test_answers_are_read_under_their_questions(self):
        answers = intake.parse_form(form_body(parent="Sample Holdings"))
        self.assertEqual(answers["Which organisation was breached?"], "Sample Widgets")
        self.assertEqual(answers["Parent company (optional)"], "Sample Holdings")
        self.assertEqual(answers["When did the breach happen? (optional)"], "")
        self.assertTrue(intake.is_form_report(answers))

    def test_windows_line_ends_are_fine(self):
        answers = intake.parse_form(form_body().replace("\n", "\r\n"))
        self.assertEqual(answers["When did it become public?"], "2026-12-17")

    def test_first_answer_wins_when_a_heading_is_repeated(self):
        body = form_body(summary="Fine.\n\n### Which organisation was breached?\n\nSomeone Else")
        answers = intake.parse_form(body)
        self.assertEqual(answers["Which organisation was breached?"], "Sample Widgets")

    def test_other_issues_are_not_reports(self):
        self.assertFalse(intake.is_form_report(intake.parse_form("The date on one entry is wrong.")))
        self.assertFalse(intake.is_form_report(intake.parse_form("")))
        self.assertFalse(intake.is_form_report(intake.parse_form("### Public link(s)\n\nhttps://x")))


class Translating(unittest.TestCase):
    def build(self, **changes):
        return intake.build_entry(intake.parse_form(form_body(**changes)), SETTINGS)

    def test_a_filled_in_form_becomes_the_same_entry_a_person_would_write(self):
        entry, problems = self.build()
        self.assertEqual(problems, [])
        self.assertEqual(entry, good_entry())
        self.assertEqual(list(entry), list(good_entry()), "fields in the template order")
        self.assertEqual(validate.check_entry(entry, GOOD_ID, SETTINGS, NOW), [])

    def test_every_sector_choice_is_read_from_its_bracketed_word(self):
        for choice in form_fields()[1]["sector"]:
            entry, problems = self.build(sector=choice)
            self.assertEqual(problems, [], choice)
            self.assertIn(entry["sector"], SETTINGS["sectors"])

    def test_information_types_with_commas_inside_are_matched_whole(self):
        entry, problems = self.build(
            data_exposed="Names, ID documents (driver's licence, passport, Medicare card), Something else")
        self.assertEqual(problems, [])
        self.assertEqual(entry["data_exposed"], ["names", "identity documents", "other"])

    def test_source_that_does_not_say_leaves_the_list_empty(self):
        entry, problems = self.build(data_exposed=intake.UNKNOWN_DATA)
        self.assertEqual((entry["data_exposed"], problems), ([], []))
        entry, problems = self.build(data_exposed=f"Names, {intake.UNKNOWN_DATA}")
        self.assertEqual((entry["data_exposed"], problems), (["names"], []))

    def test_repeated_information_type_is_listed_once(self):
        entry, _ = self.build(data_exposed="Names, Names")
        self.assertEqual(entry["data_exposed"], ["names"])

    def test_unknown_information_type_is_reported(self):
        entry, problems = self.build(data_exposed="Names, Shoe size")
        self.assertIn("kinds of information", messages(problems))

    def test_unknown_sector_is_reported(self):
        entry, problems = self.build(sector="Something I typed")
        self.assertIn("kind of organisation", messages(problems))

    def test_breach_date_and_its_meaning(self):
        entry, problems = self.build(occurred="2026-12-01",
                                     occurred_is="It's approximate (the source says \"on or about\" or \"around\")")
        self.assertEqual(problems, [])
        self.assertEqual((entry["occurred"], entry["occurred_is"]), ("2026-12-01", "about"))
        entry, _ = self.build(occurred="2026-12-01", occurred_is="It's the exact day it happened")
        self.assertEqual(entry["occurred_is"], "")
        entry, _ = self.build(occurred="2026-12-01",
                              occurred_is="It's the day the organisation found out about it")
        self.assertEqual(entry["occurred_is"], "found")

    def test_date_meaning_is_ignored_when_there_is_no_date(self):
        entry, problems = self.build(occurred="", occurred_is="It's the exact day it happened")
        self.assertEqual(problems, [])
        self.assertEqual(entry["occurred_is"], "")

    def test_unknown_date_meaning_is_reported(self):
        entry, problems = self.build(occurred="2026-12-01", occurred_is="Dunno")
        self.assertIn("breach date means", messages(problems))

    def test_links_are_split_on_lines_or_spaces_and_tidied(self):
        entry, problems = self.build(
            sources="<https://www.abc.net.au/news/a/1>,  https://www.sbs.com.au/news/b\nhttps://www.example.com.au/notice;")
        self.assertEqual(problems, [])
        self.assertEqual(entry["sources"], ["https://www.abc.net.au/news/a/1",
                                            "https://www.sbs.com.au/news/b",
                                            "https://www.example.com.au/notice"])

    def test_too_many_or_no_links_are_reported(self):
        _, problems = self.build(sources="\n".join(f"https://www.abc.net.au/{n}" for n in range(4)))
        self.assertIn("at most 3 links", messages(problems))
        _, problems = self.build(sources="")
        self.assertIn("at least one public link", messages(problems))

    def test_names_and_summary_are_tidied(self):
        entry, _ = self.build(organisation="  Sample   Widgets ", third_party=" Yotpo ",
                              summary="One line.\nAnother   line.")
        self.assertEqual(entry["organisation"], "Sample Widgets")
        self.assertEqual(entry["third_party"], "Yotpo")
        self.assertEqual(entry["summary"], "One line. Another line.")

    def test_a_form_summary_keeps_the_shorter_limit(self):
        self.assertEqual(self.build(summary="x" * 300)[1], [])
        self.assertIn("limit 300 characters", messages(self.build(summary="x" * 301)[1]))

    def test_plain_words_for_a_date_in_the_wrong_shape(self):
        entry, problems = self.build(disclosed="17/12/2026")
        self.assertEqual(problems, [])
        problems = intake.problems_with(entry, validate.expected_id(entry) or "", SETTINGS, NOW)
        self.assertIn("disclosed date", messages(problems))
        self.assertNotIn("file name", messages(problems))


class InStepWithTheForm(unittest.TestCase):
    """The translator and the issue form must agree, or answers would be lost."""

    def test_questions_match_the_form(self):
        labels, _ = form_fields()
        for field, question in intake.QUESTIONS.items():
            self.assertEqual(labels.get(field), question, field)

    def test_sector_choices_cover_every_sector(self):
        _, options = form_fields()
        codes = []
        for choice in options["sector"]:
            match = intake.SECTOR_RE.search(choice)
            self.assertIsNotNone(match, choice)
            codes.append(match.group("code"))
        self.assertEqual(sorted(codes), sorted(SETTINGS["sectors"]))

    def test_date_meaning_choices_match(self):
        _, options = form_fields()
        self.assertEqual(options["occurred_is"], list(intake.OCCURRED_KINDS))

    def test_information_choices_cover_every_data_type(self):
        _, options = form_fields()
        self.assertEqual(options["data_exposed"], list(intake.DATA_TYPES) + [intake.UNKNOWN_DATA])
        self.assertEqual(sorted(set(intake.DATA_TYPES.values())), sorted(SETTINGS["data_types"]))


class FakeGitHub:
    repo = "owner/tracker"

    def __init__(self):
        self.actions = []
        self.issues = []       # what list_issues_by returns
        self.branches = set()
        self.pulls = {}        # branch -> pull requests GitHub knows for it
        self.open_pulls = []   # what list_pulls returns
        self.entries = {}      # pull request number -> the entry it adds
        self.issue_states = {} # number -> "open" or "closed"
        self.next_pull = 40
        self.issue_text = None      # (author, author type, text) of the issue now
        self.authors = [BOT_EMAIL]  # who made each commit of the pull request
        self.pull_comments = []
        self.push_refused = False

    def issue(self, number):
        login, kind, body = self.issue_text or ("", "", "")
        return {"number": number, "state": self.issue_states.get(number, "open"),
                "user": {"login": login, "type": kind}, "body": body}

    def close_issue(self, number):
        self.actions.append(("close_issue", number))

    def repo_info(self):
        return {"default_branch": "main"}

    def ensure_labels(self, labels):
        self.actions.append(("ensure_labels", tuple(labels)))

    def add_label(self, number, label):
        self.actions.append(("add_label", number, label))

    def comment(self, number, text):
        self.actions.append(("comment", number, text))

    def list_issues_by(self, login, since):
        return [item for item in self.issues if item["user"]["login"] == login]

    def list_recent_issues(self, since):
        return list(self.issues)

    def list_pulls(self, state, base, sort, direction, limit):
        return list(self.open_pulls)

    # Reading a pull request to compare a new report with it
    def pull(self, number):
        return {"head": {"sha": f"{number:040x}"}, "changed_files": 1, "commits": 1,
                "additions": 16, "deletions": 0}

    def fetch_pull(self, number):
        return f"{number:040x}"

    def changed_files(self, base, number):
        return [("A", f"entries/{validate.expected_id(self.entries[number])}.json")]

    def tree_entry(self, number, path):
        return "100644", "blob", str(number)

    def blob_size(self, object_id):
        return len(self.blob(object_id))

    def blob(self, object_id):
        return json.dumps(self.entries[int(object_id)]).encode()

    def branch_exists(self, branch):
        return branch in self.branches

    def pulls_for_branch(self, branch):
        return list(self.pulls.get(branch, []))

    def pull_commits(self, number):
        return [{"commit": {"author": {"email": email}}} for email in self.authors]

    def comments(self, number):
        return self.pull_comments

    def rename_pull(self, number, title):
        self.actions.append(("rename_pull", number, title))

    def commit_and_push(self, branch, path, message, replacing=""):
        if replacing and self.push_refused:
            raise GitHubError("git push: stale info")
        self.actions.append(("commit_and_push", branch, path, message, *([replacing] if replacing else [])))

    def create_pull(self, title, head, base, body):
        self.actions.append(("create_pull", title, head, base, body))
        return {"number": self.next_pull}


class ActingOnAReport(unittest.TestCase):
    def setUp(self):
        self.root = make_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.gh = FakeGitHub()

    def process(self, body=None, author="alice", author_type="User", issue=12, **changes):
        report = intake.Report(issue, author, author_type, form_body(**changes) if body is None else body)
        return intake.process(report, self.gh, self.root, NOW)

    def did(self, name):
        return [action for action in self.gh.actions if action[0] == name]

    def labels(self):
        return [action[2] for action in self.did("add_label")]

    def test_good_report_becomes_a_pull_request(self):
        outcome = self.process()
        self.assertEqual(outcome, "opened pull request #40")
        written = (self.root / "entries" / f"{GOOD_ID}.json").read_text(encoding="utf-8")
        self.assertEqual(written, json.dumps(good_entry(), indent=2, ensure_ascii=False) + "\n")
        self.assertEqual(self.did("commit_and_push"),
                         [("commit_and_push", "form/issue-12", f"entries/{GOOD_ID}.json",
                           f"Report form: {GOOD_ID} (issue #12)")])
        (_, title, head, base, body), = self.did("create_pull")
        self.assertEqual((head, base), ("form/issue-12", "main"))
        self.assertIn(GOOD_ID, title)
        self.assertIn(sweep.INTAKE_MARKER.format(submitter="alice", issue=12), body)
        self.assertIn("Closes #12", body)
        self.assertEqual(self.did("comment"), [("comment", 12, intake.THANKS.format(number=40))])
        self.assertEqual(self.labels(), [])

    def test_the_robot_will_treat_that_pull_request_as_a_form_report(self):
        self.process()
        (_, _, head, _, body), = self.did("create_pull")
        pull = {"user": {"login": "github-actions[bot]", "type": "Bot"},
                "head": {"ref": head, "repo": {"full_name": self.gh.repo}}, "body": body}
        ctx = type("Ctx", (), {"gh": self.gh})()
        self.assertEqual(sweep.intake_of(pull, ctx), sweep.Intake("alice", 12))

    def test_other_issues_are_left_alone(self):
        outcome = self.process(body="The entry for Sample Widgets has the wrong date.")
        self.assertIn("left alone", outcome)
        self.assertEqual(self.gh.actions, [])

    def test_report_from_a_robot_account_is_left_alone(self):
        outcome = self.process(author="some-app[bot]", author_type="Bot")
        self.assertIn("left alone", outcome)
        self.assertEqual(self.gh.actions, [])

    def test_website_form_report_becomes_a_pull_request_with_the_website_marker(self):
        outcome = self.process(author=APP, author_type="Bot")
        self.assertEqual(outcome, "opened pull request #40")
        (_, _, head, _, body), = self.did("create_pull")
        self.assertIn(sweep.WEBSITE_MARKER.format(issue=12), body)
        self.assertNotIn("submitter=", body)
        self.assertIn("without a GitHub account", body)
        pull = {"user": {"login": "github-actions[bot]", "type": "Bot"},
                "head": {"ref": head, "repo": {"full_name": self.gh.repo}}, "body": body}
        ctx = type("Ctx", (), {"gh": self.gh})()
        self.assertEqual(sweep.intake_of(pull, ctx), sweep.Intake("", 12, website=True))

    def test_pull_request_names_an_open_one_for_the_same_breach(self):
        self.gh.open_pulls = [{"number": 35}, {"number": 33}]
        self.gh.entries = {35: good_entry(organisation="Other Org", sources=["https://www.abc.net.au/news/x/1"]),
                           33: good_entry(organisation="SAMPLE Widgets")}
        for author, author_type in ((APP, "Bot"), ("alice", "User")):
            self.gh.actions.clear()
            for path in (self.root / "entries").iterdir():
                path.unlink()
            self.assertEqual(self.process(author=author, author_type=author_type),
                             "opened pull request #40")
            (_, _, head, _, body), = self.did("create_pull")
            self.assertIn("This may be the same breach as #33, which is still open.\n\nCloses #12", body)
            pull = {"user": {"login": "github-actions[bot]", "type": "Bot"},
                    "head": {"ref": head, "repo": {"full_name": self.gh.repo}}, "body": body}
            self.assertIsNotNone(sweep.intake_of(pull, type("Ctx", (), {"gh": self.gh})()))

    def test_open_pull_requests_that_cannot_be_listed_do_not_stop_a_report(self):
        def refused(*args):
            raise GitHubError("GitHub did not answer")
        self.gh.list_pulls = refused
        self.assertEqual(self.process(), "opened pull request #40")
        self.assertNotIn("may be the same", self.did("create_pull")[0][4])

    def test_the_app_is_only_trusted_as_a_robot_account(self):
        outcome = self.process(author=APP, author_type="User")
        self.assertEqual(outcome, "opened pull request #40")
        (_, _, _, _, body), = self.did("create_pull")
        self.assertIn(sweep.INTAKE_MARKER.format(submitter=APP, issue=12), body)

    def test_the_blocked_list_is_not_applied_to_the_website_form(self):
        (self.root / "config" / "blocked-users.txt").write_text(APP + "\n", encoding="utf-8")
        self.assertEqual(self.process(author=APP, author_type="Bot"), "opened pull request #40")

    def test_website_reports_over_the_daily_limit_wait_for_a_person(self):
        limit = SETTINGS["website_form"]["max_reports_per_day"]
        # Numbered from 1000, so none is the report's own issue (12).
        for number in range(1000, 1000 + limit):
            self.gh.issues.append({"number": number, "created_at": "2026-12-17T20:00:00Z",
                                   "user": {"login": APP}})
        self.gh.issues.append({"number": 99, "created_at": "2026-12-17T20:00:00Z",
                               "user": {"login": "alice"}})   # someone else's
        outcome = self.process(author=APP, author_type="Bot")
        self.assertIn("too many", outcome)
        self.assertEqual(self.labels(), ["needs-review"])
        self.assertIn("website form", self.did("comment")[0][2])
        self.assertEqual(self.did("create_pull"), [])

    def test_website_reports_under_the_daily_limit_go_through(self):
        limit = SETTINGS["website_form"]["max_reports_per_day"]
        for number in range(1000, 1000 + limit - 1):
            self.gh.issues.append({"number": number, "created_at": "2026-12-17T20:00:00Z",
                                   "user": {"login": APP}})
        for number in range(100, 100 + limit):
            self.gh.issues.append({"number": number, "created_at": "2026-12-17T20:00:00Z",
                                   "user": {"login": "alice"}})
        text = (REPO_ROOT / "worker" / "test" / "sample-update.md").read_text(encoding="utf-8")
        for number in range(2000, 2000 + limit):   # mistakes and updates have their own limit
            self.gh.issues.append({"number": number, "created_at": "2026-12-17T20:00:00Z",
                                   "user": {"login": APP}, "body": text})
        self.assertEqual(self.process(author=APP, author_type="Bot"), "opened pull request #40")

    def test_blocked_account_waits_for_a_person(self):
        (self.root / "config" / "blocked-users.txt").write_text("Alice\n", encoding="utf-8")
        outcome = self.process()
        self.assertIn("blocked", outcome)
        self.assertEqual(self.labels(), ["needs-review"])
        self.assertIn("always checked by a person", self.did("comment")[0][2])
        self.assertEqual(self.did("create_pull"), [])

    def test_fourth_report_in_a_day_waits_for_a_person(self):
        for number in (1, 2, 3):
            self.gh.issues.append({"number": number, "created_at": "2026-12-17T20:00:00Z",
                                   "user": {"login": "alice"}})
        self.gh.issues.append({"number": 12, "created_at": "2026-12-18T02:59:00Z",
                               "user": {"login": "alice"}})   # this very issue
        outcome = self.process()
        self.assertIn("too many", outcome)
        self.assertEqual(self.labels(), ["needs-review"])
        self.assertEqual(self.did("create_pull"), [])

    def test_old_reports_do_not_count_towards_the_day(self):
        for number in (1, 2, 3):
            self.gh.issues.append({"number": number, "created_at": "2026-12-10T20:00:00Z",
                                   "user": {"login": "alice"}})
        self.assertEqual(self.process(), "opened pull request #40")

    def test_unreadable_answers_get_a_plain_note_and_no_pull_request(self):
        outcome = self.process(disclosed="17/12/2026")
        self.assertIn("could not be read", outcome)
        self.assertEqual(self.labels(), ["needs-fix"])
        (_, number, text), = self.did("comment")
        self.assertEqual(number, 12)
        self.assertIn("What to fix", text)
        self.assertIn("disclosed date", text)
        self.assertEqual(self.did("commit_and_push"), [])
        self.assertFalse(list((self.root / "entries").iterdir()))

    def test_already_listed_organisation_waits_for_a_person(self):
        write_entry(self.root, GOOD_ID, good_entry())
        outcome = self.process()
        self.assertIn("already listed", outcome)
        self.assertEqual(self.labels(), ["needs-review"])
        self.assertEqual(self.did("create_pull"), [])

    def test_running_twice_for_one_issue_opens_nothing_twice(self):
        self.gh.branches.add("form/issue-12")
        self.gh.pulls["form/issue-12"] = [{"number": 39, "state": "open"}]
        outcome = self.process()
        self.assertIn("earlier", outcome)
        self.assertEqual(self.did("create_pull"), [])
        self.assertEqual(self.did("comment"), [])

    def test_branch_left_by_a_failed_run_still_gets_its_pull_request(self):
        self.gh.branches.add("form/issue-12")      # pushed last time, then GitHub refused the pull request
        outcome = self.process()
        self.assertEqual(outcome, "opened pull request #40")
        self.assertEqual(self.did("commit_and_push"), [], "the branch already holds the file")
        self.assertFalse(list((self.root / "entries").iterdir()))
        (_, _, head, _, _), = self.did("create_pull")
        self.assertEqual(head, "form/issue-12")
        self.assertEqual(self.did("comment"), [("comment", 12, intake.THANKS.format(number=40))])

    def test_dropdown_left_unchosen_arrives_as_the_word_none(self):
        # The issue text as GitHub wrote it for a real test report, with the
        # information question as it reads now.
        body = (
            "### Which organisation was breached?\n\nSample Widgets\n\n"
            "### Parent company (optional)\n\n_No response_\n\n"
            "### What kind of organisation is it?\n\nUnions, charities and anything else (other)\n\n"
            "### When did it become public?\n\n2026-12-17\n\n"
            "### When did the breach happen? (optional)\n\n2026-12-01\n\n"
            "### What does that date mean? (optional)\n\nNone\n\n"
            "### Public link(s)\n\nhttps://www.abc.net.au/news/2026-12-17/sample-widgets-breach/1\n\n"
            "### What information was leaked in the breach?\n\nThe notice or article doesn't say\n\n"
            "### Did it happen through another company? (optional)\n\n_No response_\n\n"
            "### Short summary in your own words (optional)\n\n_No response_\n\n"
            "### Before you submit\n\n[x] I've included a public link, and nothing I've written "
            "includes an email, screenshot or anyone's personal details (including mine).\n"
        )
        entry, problems = intake.build_entry(intake.parse_form(body), SETTINGS)
        self.assertEqual(problems, [])
        self.assertEqual(entry["occurred"], "2026-12-01")
        self.assertEqual(entry["occurred_is"], "")
        self.assertEqual(entry["sector"], "other")
        self.assertEqual(entry["data_exposed"], [])
        self.assertEqual(self.process(body=body), "opened pull request #40")

    def test_environment_is_checked(self):
        env = {"ISSUE_NUMBER": "12", "ISSUE_AUTHOR": "alice", "ISSUE_AUTHOR_TYPE": "User",
               "ISSUE_BODY": "x"}
        self.assertEqual(intake.report_from_environment(env), intake.Report(12, "alice", "User", "x"))
        for broken in ({**env, "ISSUE_NUMBER": "twelve"}, {**env, "ISSUE_NUMBER": ""},
                       {**env, "ISSUE_AUTHOR": "not a login"}, {**env, "ISSUE_AUTHOR": ""}):
            with self.assertRaises(ValueError):
                intake.report_from_environment(broken)
        self.assertEqual(intake.report_from_environment({"ISSUE_NUMBER": "3", "ISSUE_AUTHOR": "bob"}),
                         intake.Report(3, "bob", "", ""))


class EditingAReport(unittest.TestCase):
    """The website form changed the issue's text, for someone with an edit code."""

    HEAD = f"{40:040x}"

    def setUp(self):
        self.root = make_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.gh = FakeGitHub()
        self.gh.pulls["form/issue-12"] = [{"number": 40, "state": "open", "head": {"sha": self.HEAD}}]
        self.gh.entries[40] = good_entry()

    def edit(self, editor=APP, author=APP, author_type="Bot", **changes):
        self.gh.issue_text = (author, author_type, form_body(**changes))
        return intake.process_edit(12, editor, self.gh, self.root, NOW)

    def did(self, name):
        return [action for action in self.gh.actions if action[0] == name]

    def assert_not_added(self, outcome, words):
        self.assertIn("not added", outcome)
        self.assertEqual(self.did("commit_and_push"), [])
        (_, number, text), = self.did("comment")
        self.assertEqual(number, 12)
        self.assertIn(words, text)
        self.assertIn("#40", text)

    def test_an_edit_replaces_the_entry_in_the_pull_request(self):
        self.assertEqual(self.edit(parent="Sample Holdings"), "updated pull request #40")
        self.assertEqual(self.did("commit_and_push"),
                         [("commit_and_push", "form/issue-12", f"entries/{GOOD_ID}.json",
                           f"Report form: {GOOD_ID} (issue #12, edited)", self.HEAD)])
        written = json.loads((self.root / "entries" / f"{GOOD_ID}.json").read_text(encoding="utf-8"))
        self.assertEqual(written, good_entry(parent="Sample Holdings"))
        self.assertEqual(self.did("comment"), [("comment", 40, intake.EDITED_NOTE)])
        self.assertEqual(self.did("add_label"), [])

    def test_a_new_date_or_name_moves_the_file_and_renames_the_pull_request(self):
        self.edit(disclosed="2026-12-16")
        self.assertEqual(self.did("commit_and_push")[0][2], "entries/2026-12-16-sample-widgets.json")
        self.assertEqual(self.did("rename_pull"),
                         [("rename_pull", 40, "Add 2026-12-16-sample-widgets (report form)")])

    def test_an_edit_that_changes_nothing_does_nothing(self):
        self.assertIn("nothing in the entry changed", self.edit())
        self.assertEqual(self.did("commit_and_push") + self.did("comment"), [])

    def test_wording_someone_else_changed_is_never_overwritten(self):
        self.gh.authors = [BOT_EMAIL, "person@example.com"]
        self.assert_not_added(self.edit(parent="Sample Holdings"), "already changed the wording")
        self.assertEqual(self.did("add_label"), [("add_label", 12, "editing-closed")])

    def test_a_change_made_at_the_same_moment_is_not_overwritten(self):
        self.gh.push_refused = True
        self.assert_not_added(self.edit(parent="Sample Holdings"), "could not be updated")

    def test_only_the_website_form_can_edit_and_only_its_own_reports(self):
        for changes in ({"editor": "mallory"}, {"editor": ""}, {"editor": "other-app[bot]"},
                        {"author": "alice", "author_type": "User", "editor": "alice"},
                        {"author": APP, "author_type": "User"}):
            self.assertIn("left alone", self.edit(parent="Sample Holdings", **changes), changes)
        self.assertEqual(self.gh.actions, [])

    def test_nothing_happens_once_the_report_is_dealt_with(self):
        self.gh.issue_states[12] = "closed"
        self.assertIn("already closed", self.edit(parent="Sample Holdings"))
        self.gh.issue_states[12] = "open"
        self.gh.pulls["form/issue-12"][0]["state"] = "closed"
        self.assertIn("no open pull request", self.edit(parent="Sample Holdings"))
        self.assertEqual(self.gh.actions, [])

    def test_an_edit_into_an_entry_already_listed_is_not_added(self):
        write_entry(self.root, "2026-12-16-sample-widgets", good_entry(disclosed="2026-12-16"))
        self.assert_not_added(self.edit(disclosed="2026-12-16"), "already has an entry")

    def test_unreadable_answers_are_not_added(self):
        self.assert_not_added(self.edit(disclosed="17/12/2026"), "could not be turned into an entry")

    def test_the_number_of_edits_is_limited(self):
        note = {"user": {"login": BOT_NAME}, "body": intake.EDITED_NOTE}
        copied = {"user": {"login": "mallory"}, "body": intake.EDITED_NOTE}
        self.gh.pull_comments = [note] * (intake.MAX_EDITS - 1) + [copied] * 5
        self.assertEqual(self.edit(parent="Sample Holdings"), "updated pull request #40")
        self.assertEqual(self.did("add_label"), [("add_label", 12, "editing-closed")])
        self.gh.actions.clear()
        self.gh.pull_comments.append(note)
        self.assert_not_added(self.edit(parent="Other Holdings"), "too many times")

    def test_a_persons_push_closes_editing_on_a_website_report_only(self):
        def pushed(body):
            pull, _ = intake.closed_pull_from_environment({
                "PR_NUMBER": "40", "PR_AUTHOR": BOT_NAME, "PR_AUTHOR_TYPE": "Bot",
                "PR_HEAD_REF": "form/issue-12", "PR_HEAD_REPO": "owner/tracker", "PR_BODY": body})
            return intake.close_editing(pull, self.gh)
        self.assertIn("left alone", pushed("no marker"))
        self.assertIn("left alone", pushed(sweep.INTAKE_MARKER.format(submitter="alice", issue=12)))
        self.assertEqual(self.gh.actions, [])
        self.assertEqual(pushed(sweep.WEBSITE_MARKER.format(issue=12)), "closed editing on issue #12")
        self.assertEqual(self.did("add_label"), [("add_label", 12, "editing-closed")])


class ClosingAReport(unittest.TestCase):
    """A form-made pull request closed without merging closes its issue."""

    def setUp(self):
        self.gh = FakeGitHub()

    def closed_pull(self, **changes):
        env = {"PR_NUMBER": "40", "PR_MERGED": "false", "PR_AUTHOR": "github-actions[bot]",
               "PR_AUTHOR_TYPE": "Bot", "PR_HEAD_REF": "form/issue-12",
               "PR_HEAD_REPO": "owner/tracker",
               "PR_BODY": sweep.INTAKE_MARKER.format(submitter="alice", issue=12) + "\n\nCloses #12"}
        env.update(changes)
        return intake.closed_pull_from_environment(env)

    def test_closing_a_form_pull_request_closes_the_issue_with_a_note(self):
        pull, merged = self.closed_pull()
        self.assertEqual(intake.close_report(pull, merged, self.gh), "closed issue #12")
        self.assertEqual(self.gh.actions, [
            ("comment", 12, intake.CLOSED_NOTE.format(number=40)),
            ("close_issue", 12),
        ])

    def test_a_merged_one_is_left_to_github(self):
        pull, merged = self.closed_pull(PR_MERGED="true")
        self.assertIn("merged", intake.close_report(pull, merged, self.gh))
        self.assertEqual(self.gh.actions, [])

    def test_an_issue_already_closed_is_left_alone(self):
        self.gh.issue_states[12] = "closed"
        pull, merged = self.closed_pull()
        self.assertIn("already closed", intake.close_report(pull, merged, self.gh))
        self.assertEqual(self.gh.actions, [])

    def test_other_pull_requests_are_left_alone(self):
        for changes in ({"PR_AUTHOR": "alice", "PR_AUTHOR_TYPE": "User"},
                        {"PR_HEAD_REF": "change-40"},
                        {"PR_HEAD_REPO": "someone/tracker"},
                        {"PR_BODY": "no marker here"},
                        {"PR_BODY": sweep.INTAKE_MARKER.format(submitter="alice", issue=13)}):
            pull, merged = self.closed_pull(**changes)
            self.assertIn("left alone", intake.close_report(pull, merged, self.gh), changes)
        self.assertEqual(self.gh.actions, [])

    def test_environment_is_checked(self):
        with self.assertRaises(ValueError):
            self.closed_pull(PR_NUMBER="forty")
        pull, merged = intake.closed_pull_from_environment({"PR_NUMBER": "40"})
        self.assertEqual((pull["number"], merged), (40, False))
        self.assertIn("left alone", intake.close_report(pull, merged, self.gh))


class WebsiteFormIssueText(unittest.TestCase):
    """worker/test/sample-issue.md is the issue text the website form writes
    (the Worker's own tests check that). intake.py must read it as it reads a
    report from GitHub's form."""

    def test_the_website_forms_issue_text_reads_as_a_form_report(self):
        text = (REPO_ROOT / "worker" / "test" / "sample-issue.md").read_text(encoding="utf-8")
        answers = intake.parse_form(text)
        self.assertTrue(intake.is_form_report(answers))
        entry, problems = intake.build_entry(answers, SETTINGS)
        self.assertEqual(problems, [])
        self.assertEqual(entry, good_entry(
            parent="Sample Holdings",
            occurred="2026-12-01",
            occurred_is="found",
            sources=["https://www.abc.net.au/news/2026-12-17/sample-widgets-breach/1",
                     "https://www.sbs.com.au/news/article/sample-widgets/1"],
            data_exposed=["names", "identity documents", "order history"],
            third_party="Yotpo",
            summary="The store said a supplier's system was accessed.",
        ))
        entry_id = validate.expected_id(entry)
        self.assertEqual(intake.problems_with(entry, entry_id, SETTINGS, NOW), [])
        # The form keeps a hidden line at the end, to check an edit code with.
        hidden = f"\n<!-- edit-code-check: {'0' * 64} -->\n"
        self.assertEqual(intake.build_entry(intake.parse_form(text + hidden), SETTINGS), (entry, []))

    def test_a_mistake_or_update_is_not_a_form_report(self):
        text = (REPO_ROOT / "worker" / "test" / "sample-update.md").read_text(encoding="utf-8")
        answers = intake.parse_form(text)
        self.assertFalse(intake.is_form_report(answers))
        self.assertIn(intake.UPDATE_QUESTION, answers)

    def test_the_form_looks_for_the_label_that_closes_editing(self):
        source = (REPO_ROOT / "worker" / "src" / "edit.js").read_text(encoding="utf-8")
        self.assertIn(f'CLOSED_LABEL = "{intake.LABEL_EDITING_CLOSED}"', source)
        self.assertIn(f"after {intake.MAX_EDITS} edits",
                      (REPO_ROOT / "worker" / "src" / "index.js").read_text(encoding="utf-8"))
