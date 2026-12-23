import json
import shutil
import unittest

from tracker import sweep, validate
from tracker.github import BOT_NAME, GitHubError
from tracker.linkcheck import Response

from .helpers import GOOD_ID, NOW, FakeChecker, good_entry, make_root, write_entry

REPO = "owner/tracker"
PATH = f"entries/{GOOD_ID}.json"
URL = good_entry()["sources"][0]
GOOD_PAGE = Response(200, {"content-type": "text/html"},
                     b"<title>Sample Widgets data breach</title><p>Sample Widgets was breached.</p>")


def pull(number, login="alice", sha=None, labels=(), association="NONE",
         created="2026-12-18T02:00:00Z", draft=False, state="open", merged_at=None,
         user_type="User", updated=None, head_ref=None, head_repo=REPO, body=""):
    return {
        "number": number, "draft": draft, "state": state, "merged_at": merged_at,
        "created_at": created, "updated_at": updated or created,
        "author_association": association,
        "user": {"login": login, "type": user_type},
        "head": {"sha": sha or f"{number:040x}", "ref": head_ref or f"change-{number}",
                 "repo": {"full_name": head_repo}},
        "body": body,
        "labels": [{"name": name} for name in labels],
    }


def form_pull(number, issue, submitter="alice", **kwargs):
    """A pull request the report form's workflow made from issue `issue`."""
    kwargs.setdefault("head_ref", f"form/issue-{issue}")
    kwargs.setdefault("body", sweep.INTAKE_MARKER.format(submitter=submitter, issue=issue))
    return pull(number, login=BOT_NAME, user_type="Bot", **kwargs)


def robot_comment(sha):
    return {"body": f"note <!-- breach-tracker-bot checked:{sha} -->",
            "user": {"login": BOT_NAME, "type": "Bot"}, "author_association": "NONE"}


def draft_robot_comment(sha):
    return {"body": f"note <!-- breach-tracker-bot draft-checked:{sha} -->",
            "user": {"login": BOT_NAME, "type": "Bot"}, "author_association": "NONE"}


class FakeGitHub:
    """Records every action so tests can check exactly what the robot did."""

    repo = REPO

    def __init__(self, root):
        self.root = root
        self.open, self.closed = [], []
        self.files = {}        # number -> [(status, path, mode, bytes)]
        self.users = {"alice": {"created_at": "2020-01-01T00:00:00Z"}}
        self.existing_comments = {}
        self.events = {}       # number -> label history
        self.full = {}         # number -> full pull request details
        self.summary = {}      # number -> overrides for GitHub's own summary
        self.actions = []      # everything that changes something
        self.downloads = []    # pull requests whose contents were downloaded
        self.fetched_head = {} # number -> sha git reports (defaults to GitHub's latest)
        self.download_error = set()
        self.history = []      # first lines of recent commits on the main branch
        self.removed_before = set()   # paths that were on main once and deleted since
        self.listed_before = set()    # lines verified.txt has ever held, deleted ones included
        self.listings = []     # (state, sort, direction, limit) of every list request
        self.file_lookups = [] # pull requests whose file lists were asked for
        self.merge_error = ""
        self.comment_error = False
        self.branch = "main"

    # read-only
    def repo_info(self):
        return {"default_branch": "main"}

    def current_branch(self):
        return self.branch

    def update_base(self, base):
        pass

    def list_pulls(self, state, base, sort, direction, limit):
        self.listings.append((state, sort, direction, limit))
        key = "created_at" if sort == "created" else "updated_at"
        pulls = sorted(self.open if state == "open" else self.closed,
                       key=lambda item: (item[key], item["number"]),
                       reverse=direction == "desc")
        return pulls[:limit]

    def subjects_since(self, base, since):
        return list(self.history)

    def ever_existed(self, base, path):
        return path in self.removed_before

    def ever_listed(self, base, path):
        return set(self.listed_before)

    def pull(self, number):
        if number in self.full:
            return self.full[number]
        listed = next((p for p in self.open if p["number"] == number), None)
        if listed is None:
            return {"merged": False, "merged_by": None}
        files = self.files[number]
        detail = {
            "merged": False, "merged_by": None, "mergeable": True,
            "head": {"sha": listed["head"]["sha"]},
            "changed_files": len(files), "commits": 1, "deletions": 0,
            "additions": sum(content.count(b"\n") + 1 for _, _, _, content in files),
        }
        detail.update(self.summary.get(number, {}))
        return detail

    def fetch_pull(self, number):
        self.downloads.append(number)
        if number in self.download_error:
            raise GitHubError("git fetch: took longer than 60 seconds")
        return self.fetched_head.get(number, self.pull(number)["head"]["sha"])

    def changed_files(self, base, number):
        return [(status, path) for status, path, _, _ in self.files[number]]

    def tree_entry(self, number, path):
        for index, (_, file_path, mode, _) in enumerate(self.files[number]):
            if file_path == path:
                return mode, "blob", f"{number:036x}{index:04x}"
        return None

    def _content(self, object_id):
        number, index = int(object_id[:36], 16), int(object_id[36:], 16)
        return self.files[number][index][3]

    def blob_size(self, object_id):
        return len(self._content(object_id))

    def blob(self, object_id):
        return self._content(object_id)

    def user(self, login):
        if login not in self.users:
            raise GitHubError("no such user")
        return self.users[login]

    def comments(self, number):
        return self.existing_comments.get(number, [])

    def issue_events(self, number):
        return self.events.get(number, [])

    def pull_files(self, number):
        self.file_lookups.append(number)
        return [{"filename": path, "status": "added" if status == "A" else "modified"}
                for status, path, _, _ in self.files.get(number, [])]

    # things that change something
    def ensure_labels(self, labels):
        self.actions.append(("ensure_labels",))

    def fast_forward(self, base):
        self.actions.append(("fast_forward",))

    def add_label(self, number, label):
        self.actions.append(("add_label", number, label))

    def remove_label(self, number, label):
        self.actions.append(("remove_label", number, label))

    def comment(self, number, text):
        if self.comment_error:
            raise GitHubError("comment refused")
        self.actions.append(("comment", number, text))

    def merge(self, number, sha, title, message):
        if self.merge_error == "refused":
            raise GitHubError("merge refused")
        self.actions.append(("merge", number, sha, title))
        self.history.append(title)
        for status, path, _, content in self.files[number]:
            (self.root / path).write_bytes(content)
        self.full[number] = {"merged": True,
                             "merged_by": {"login": BOT_NAME, "type": "Bot"}}
        if self.merge_error == "lost reply":
            raise GitHubError("connection dropped after the merge went through")

    def commit_and_push(self, base, path, message):
        self.actions.append(("commit_and_push", path, message))


class SweepCase(unittest.TestCase):
    def setUp(self):
        self.root = make_root()
        self.gh = FakeGitHub(self.root)
        self.web = {URL: GOOD_PAGE}
        self.checker = FakeChecker()
        self.clock = None
        self.addCleanup(shutil.rmtree, self.root, True)

    def submit(self, number=7, entry=None, path=PATH, status="A", mode="100644", raw=None, **kwargs):
        content = raw if raw is not None else json.dumps(entry or good_entry()).encode()
        self.gh.open.append(pull(number, **kwargs))
        self.gh.files[number] = [(status, path, mode, content)]

    def submit_form(self, number=7, issue=12, submitter="alice", **kwargs):
        """Submit a pull request made by the report form's workflow."""
        self.gh.open.append(form_pull(number, issue, submitter, **kwargs))
        self.gh.files[number] = [("A", PATH, "100644", json.dumps(good_entry()).encode())]

    def submit_distinct(self, number, **kwargs):
        """A valid submission about its own made-up organisation with its own article."""
        name = f"Sample Org {number}"
        url = f"https://www.abc.net.au/news/2026-12-17/sample-org-{number}/1"
        self.web[url] = Response(200, {"content-type": "text/html"},
                                 f"<title>{name} data breach</title>".encode())
        self.gh.users.setdefault(kwargs.get("login", "alice"), {"created_at": "2020-01-01T00:00:00Z"})
        self.submit(number, entry=good_entry(organisation=name, sources=[url]),
                    path=f"entries/2026-12-17-sample-org-{number}.json", **kwargs)

    def sweep(self, dry_run=False, check_links=True):
        getter = lambda url: self.web.get(url, Response(404))
        extra = {"clock": self.clock} if self.clock else {}
        return sweep.run(self.gh, self.root, dry_run, check_links, now=NOW, getter=getter,
                         checker=self.checker, **extra)

    def did(self, name):
        return [action for action in self.gh.actions if action[0] == name]

    def comment_text(self):
        return "\n".join(action[2] for action in self.did("comment"))

    def assert_held(self, *words):
        changed, log = self.sweep()
        self.assertFalse(changed)
        self.assertEqual(self.did("merge"), [])
        self.assertIn(("add_label", 7, "needs-review"), self.gh.actions)
        text = self.comment_text()
        for word in words:
            self.assertIn(word, text)
        self.assertIn(f"breach-tracker-bot checked:{7:040x}", text)
        return text


class Accepting(SweepCase):
    def test_good_submission_is_published_as_unverified(self):
        self.submit()
        changed, log = self.sweep()
        self.assertTrue(changed)
        names = [action[0] for action in self.gh.actions]
        self.assertLess(names.index("add_label"), names.index("merge"),
                        "the auto-accepted label must go on before the merge")
        self.assertEqual(self.did("add_label"), [("add_label", 7, "auto-accepted")])
        merge = self.did("merge")[0]
        self.assertEqual(merge[2], f"{7:040x}", "merge must be pinned to the checked version")
        self.assertIn("unverified", merge[3])
        self.assertIn("UNVERIFIED", self.comment_text())
        self.assertEqual(self.did("commit_and_push"), [], "accepting must not mark anything verified")
        self.assertEqual(validate.load_verified(self.root), [])

    def test_dry_run_changes_nothing(self):
        self.submit()
        changed, log = self.sweep(dry_run=True)
        self.assertFalse(changed)
        self.assertEqual(self.gh.actions, [])
        self.assertIn("ACCEPTED", "\n".join(log))

    def test_real_run_refuses_to_start_from_another_branch(self):
        self.gh.branch = "first-build"
        with self.assertRaises(GitHubError):
            self.sweep()
        self.assertEqual(self.gh.actions, [])

    def test_two_copies_in_one_run_only_one_accepted(self):
        self.submit(7)
        self.submit(8, login="bob")
        self.gh.users["bob"] = {"created_at": "2020-01-01T00:00:00Z"}
        self.sweep()
        self.assertEqual(len(self.did("merge")), 1)
        self.assertIn("already exists", self.comment_text())

    def test_failed_merge_takes_the_label_back_off(self):
        self.submit()
        self.gh.merge_error = "refused"
        changed, log = self.sweep()
        self.assertFalse(changed)
        self.assertEqual(self.did("remove_label"), [("remove_label", 7, "auto-accepted")])
        self.assertEqual(self.did("comment"), [])
        self.assertIn("could not be processed", "\n".join(log))

    def test_merge_that_went_through_despite_an_error_keeps_its_label(self):
        self.submit()
        self.gh.merge_error = "lost reply"
        changed, log = self.sweep()
        self.assertTrue(changed, "the entry is on main, so the site must be rebuilt")
        self.assertEqual(self.did("remove_label"), [])
        self.assertIn(("add_label", 7, "auto-accepted"), self.gh.actions)
        self.assertEqual(validate.load_verified(self.root), [])

    def test_failed_thank_you_comment_does_not_hide_a_published_entry(self):
        self.submit()
        self.gh.comment_error = True
        changed, log = self.sweep()
        self.assertTrue(changed)
        self.assertEqual(len(self.did("merge")), 1)

    def test_previously_held_submission_that_now_passes_is_accepted(self):
        self.submit(labels=("needs-review",))
        self.sweep()
        self.assertEqual(len(self.did("merge")), 1)
        self.assertIn(("remove_label", 7, "needs-review"), self.gh.actions)


class Holding(SweepCase):
    def test_untrusted_website(self):
        self.submit(entry=good_entry(sources=["https://blog.example.com/post"]))
        self.assert_held("`blog.example.com`", "not on the trusted list")

    def test_entry_that_lists_no_data(self):
        requested = []
        self.web = type("Web", (dict,), {"get": lambda s, url, default: requested.append(url) or default})()
        self.submit(entry=good_entry(data_exposed=[]))
        text = self.assert_held("does not say what kind of data was exposed")
        self.assertIn("You do not need to do anything", text)
        self.assertEqual(requested, [], "the source page is not loaded for an entry that waits anyway")

    def test_name_with_a_listed_word(self):
        # A made-up word stands in for the real list.
        requested = []
        self.web = type("Web", (dict,), {"get": lambda s, url, default: requested.append(url) or default})()
        (self.root / "config" / "crude-words.txt").write_text("zorp\n", encoding="utf-8")
        self.submit(entry=good_entry(organisation="Zorp Widgets"),
                    path="entries/2026-12-17-zorp-widgets.json")
        text = self.assert_held("crude-words list")
        self.assertIn("You do not need to do anything", text)
        self.assertNotIn("zorp", text.lower())
        self.assertEqual(requested, [], "the source page is not loaded for an entry that waits anyway")

    def test_parent_company_named_far_from_the_organisation(self):
        self.web[URL] = Response(200, {"content-type": "text/html"}, (
            "<title>Sample Widgets data breach</title><p>Sample Widgets was breached.</p><p>"
            + "Nothing relevant here. " * 40 + "</p><aside>Other stories: Big Holdings "
            "opens a new office.</aside>").encode())
        self.submit(entry=good_entry(parent="Big Holdings"))
        self.assert_held("parent company", "close to the organisation")

    def test_page_that_does_not_mention_the_organisation(self):
        self.web[URL] = Response(200, {"content-type": "text/html"}, b"<p>Weather report.</p>")
        self.submit()
        self.assert_held("does not appear to report a breach")

    def test_dead_link(self):
        self.web = {}
        self.submit()
        self.assert_held("code 404")

    def test_links_are_not_loaded_when_the_form_is_wrong(self):
        requested = []
        self.web = type("Web", (dict,), {"get": lambda s, url, default: requested.append(url) or default})()
        self.submit(entry=good_entry(sector="nonsense"))
        self.assert_held("sector")
        self.assertEqual(requested, [])

    def test_new_account(self):
        self.gh.users["alice"] = {"created_at": "2026-12-17T12:00:00Z"}
        self.submit()
        self.assert_held("24 hours old")

    def test_unknown_account(self):
        self.submit(login="ghost")
        self.assert_held("could not be looked up")

    def test_robot_account(self):
        self.submit(user_type="Bot", login="some-app[bot]")
        self.assert_held("not an ordinary user account")

    def test_blocked_account(self):
        (self.root / "config" / "blocked-users.txt").write_text("Alice\n", encoding="utf-8")
        self.submit()
        self.assert_held("always checked by a person")

    def test_too_many_submissions_in_a_day(self):
        for number in (1, 2, 3):
            self.gh.closed.append(pull(number, state="closed", created="2026-12-17T20:00:00Z"))
        self.submit()
        self.assert_held("several submissions")

    def test_old_submissions_do_not_count_towards_the_daily_limit(self):
        for number in (1, 2, 3):
            self.gh.closed.append(pull(number, state="closed", created="2026-12-01T00:00:00Z"))
        self.submit()
        self.sweep()
        self.assertEqual(len(self.did("merge")), 1)

    def test_duplicate_of_existing_entry(self):
        write_entry(self.root, "2026-12-15-sample-widgets",
                    good_entry(disclosed="2026-12-15",
                               sources=["https://www.abc.net.au/news/earlier/3"]))
        self.submit()
        self.assert_held("`2026-12-15-sample-widgets`", "duplicate")

    def test_changing_an_existing_entry(self):
        write_entry(self.root, GOOD_ID, good_entry())
        self.submit(status="M")
        self.assert_held("not handled automatically")

    def test_touching_any_other_file(self):
        for path in (".github/workflows/tracker.yml", "site/app.js", "verified.txt",
                     "config/trusted-sources.txt", "entries/sub/2026-12-17-sample-widgets.json",
                     "entries/2026-12-17-Sample-Widgets.json", "entries/2026-12-17-sample-widgets.JSON",
                     "entries/../verified.txt", "entries/2026-12-17-sample-widgets.json.sh",
                     "entries/2026-12-17-sample-widgets.json\n", "entries/2026-12-17-sample-widgets.json "):
            self.setUp()
            self.submit(path=path)
            self.assert_held("not handled automatically")

    def test_entry_plus_another_file(self):
        self.submit()
        self.gh.files[7].append(("A", "site/extra.js", "100644", b"alert(1)"))
        self.assert_held("not handled automatically")

    def test_verified_list_cannot_be_edited_through_a_submission(self):
        self.submit()
        self.gh.files[7].append(("M", "verified.txt", "100644", GOOD_ID.encode()))
        self.assert_held("not handled automatically")
        self.assertEqual(validate.load_verified(self.root), [])

    def test_hidden_extra_change_that_the_summary_missed_is_still_caught(self):
        # Even if GitHub's summary said "one file", the robot's own reading decides.
        self.submit()
        self.gh.files[7].append(("A", ".github/workflows/evil.yml", "100644", b"on: push"))
        self.gh.summary[7] = {"changed_files": 1}
        self.assert_held("not handled automatically")

    def test_symlink_or_program_file(self):
        for mode in ("120000", "100755", "160000"):
            self.setUp()
            self.submit(mode=mode)
            self.assert_held("ordinary text file")

    def test_oversized_file(self):
        self.submit(raw=b" " * (validate.MAX_ENTRY_BYTES + 1))
        self.assert_held("too large")

    def test_broken_json(self):
        self.submit(raw=b'{"organisation": "Sample Widgets" "sector": "retail"}')
        self.assert_held("not valid JSON", "the checks run again")

    def test_notice_text_cannot_arrive_through_a_submission(self):
        self.submit(path=f"notices/{GOOD_ID}.txt",
                    raw=b"Dear customer, your details were accessed.")
        self.sweep()
        self.assertEqual(self.did("merge"), [])
        self.assertFalse((self.root / "notices").exists())
        self.assertIn(("add_label", 7, "needs-review"), self.gh.actions)

    def test_submission_claiming_to_be_verified(self):
        entry = good_entry()
        entry["status"] = "verified"
        self.submit(entry=entry)
        self.assert_held("`status`")

    def test_conflicting_pull_request(self):
        self.submit()
        self.gh.summary[7] = {"mergeable": False}
        self.assert_held("conflicts")

    def test_hostile_text_is_never_repeated_in_comments(self):
        entry = good_entry(organisation="@example-owner <img src=x> [x](https://evil.example)",
                           summary="@everyone https://evil.example", third_party="@someone")
        self.submit(entry=entry)
        text = self.assert_held()
        for word in ("example-owner", "everyone", "someone", "evil.example", "<img"):
            self.assertNotIn(word, text)

    def test_held_submission_is_not_commented_on_twice(self):
        self.submit(labels=("needs-review",), entry=good_entry(sector="nonsense"))
        self.gh.existing_comments[7] = [robot_comment(f"{7:040x}")]
        changed, log = self.sweep()
        self.assertEqual(self.gh.actions, [("ensure_labels",), ("fast_forward",)])
        self.assertEqual(self.gh.downloads, [])
        self.assertIn("still waiting", "\n".join(log))

    def test_held_submission_is_rechecked_after_it_changes(self):
        self.submit(labels=("needs-review",), entry=good_entry(sector="nonsense"))
        self.gh.existing_comments[7] = [robot_comment("0" * 40)]
        self.sweep()
        self.assertEqual(len(self.did("comment")), 1)
        self.assertEqual(self.did("add_label"), [], "the label is already there")


class Skipping(SweepCase):
    def test_draft_is_only_checked_for_duplicates(self):
        self.submit(draft=True)
        changed, log = self.sweep()
        self.assertEqual(self.gh.actions, [("ensure_labels",), ("fast_forward",)])
        self.assertEqual(self.gh.downloads, [7])
        self.assertIn("1 still marked as a draft", "\n".join(log))
        self.assertIn("1 draft(s) looked at for duplicates", "\n".join(log))

    def test_submission_that_changed_mid_read_waits_for_next_run(self):
        self.submit()
        self.gh.fetched_head[7] = "f" * 40
        changed, log = self.sweep()
        self.assertEqual(self.did("merge"), [])
        self.assertEqual(self.did("comment"), [])
        self.assertIn("retry", "\n".join(log))

    def test_newest_version_github_reports_is_the_one_checked_and_merged(self):
        # The list of pull requests can be minutes old. The version in
        # GitHub's own summary is the one downloaded, checked and merged.
        self.submit()
        self.gh.summary[7] = {"head": {"sha": "e" * 40}}
        self.sweep()
        self.assertEqual(self.did("merge")[0][2], "e" * 40)

    def test_held_comment_names_the_version_that_was_checked(self):
        self.submit(entry=good_entry(sector="nonsense"))
        self.gh.summary[7] = {"head": {"sha": "e" * 40}}
        self.sweep()
        self.assertIn("breach-tracker-bot checked:" + "e" * 40, self.comment_text())

    def test_incomplete_details_from_github_are_retried_not_guessed(self):
        self.submit()
        self.gh.summary[7] = {"head": {}}
        changed, log = self.sweep()
        self.assertEqual(self.gh.downloads, [])
        self.assertEqual(self.did("merge") + self.did("comment"), [])
        self.assertIn("could not be processed this time", "\n".join(log))

    def test_maintainer_code_change_is_ignored(self):
        self.submit(path="site/app.js", association="OWNER")
        self.sweep()
        self.assertEqual(self.did("comment"), [])
        self.assertEqual(self.did("add_label"), [])

    def test_maintainer_entry_skips_account_checks_but_not_entry_checks(self):
        self.gh.users.clear()
        self.submit(login="example-owner", association="OWNER")
        self.sweep()
        self.assertEqual(len(self.did("merge")), 1)

    def test_one_broken_submission_does_not_stop_the_others(self):
        self.submit(6)
        del self.gh.files[6]            # reading this one blows up
        self.submit(7)
        changed, log = self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [7])
        self.assertIn("#6: could not be read (KeyError); held for a person", "\n".join(log))

    def test_submission_that_trips_the_robot_up_is_set_aside_not_retried_forever(self):
        self.submit(6)
        del self.gh.files[6]
        self.sweep()
        self.assertIn(("add_label", 6, "needs-review"), self.gh.actions)
        text = self.comment_text()
        self.assertIn("could not read this submission", text)
        self.assertIn(f"breach-tracker-bot checked:{6:040x}", text)

    def test_download_that_cannot_be_read_is_set_aside(self):
        self.submit()

        def broken(base, number):
            raise GitHubError("git diff: fatal: no merge base")
        self.gh.changed_files = broken
        changed, log = self.sweep()
        self.assertIn(("add_label", 7, "needs-review"), self.gh.actions)
        self.assertIn("could not read this submission", self.comment_text())
        self.assertNotIn("no merge base", self.comment_text())


class Abuse(SweepCase):
    """Each test is an attack on the robot itself."""

    def test_big_pull_request_is_refused_before_anything_is_downloaded(self):
        for overrides in ({"changed_files": 400}, {"commits": 21}, {"additions": 201},
                          {"deletions": 1}, {"changed_files": None}):
            self.setUp()
            self.submit()
            self.gh.summary[7] = overrides
            self.sweep()
            self.assertEqual(self.gh.downloads, [], overrides)
            self.assertIn("not handled automatically", self.comment_text())

    def test_blocked_or_robot_accounts_are_never_downloaded(self):
        (self.root / "config" / "blocked-users.txt").write_text("alice\n", encoding="utf-8")
        self.submit()
        self.sweep()
        self.assertEqual(self.gh.downloads, [])

    def test_download_that_takes_too_long_is_set_aside_once(self):
        self.submit()
        self.gh.download_error.add(7)
        changed, log = self.sweep()
        self.assertFalse(changed)
        self.assertIn("could not be downloaded", self.comment_text())
        self.assertIn(("add_label", 7, "needs-review"), self.gh.actions)
        # Next run: it now carries the label and the robot's note, so it is not tried again.
        self.gh.open[0]["labels"] = [{"name": "needs-review"}]
        self.gh.existing_comments[7] = [robot_comment(f"{7:040x}")]
        self.gh.downloads.clear()
        self.sweep()
        self.assertEqual(self.gh.downloads, [])

    def test_slow_download_does_not_block_the_next_submission(self):
        self.submit(6)
        self.gh.download_error.add(6)
        self.submit_distinct(8)
        self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [8])

    def test_pile_of_old_junk_cannot_hide_a_new_submission(self):
        for number in range(1, 81):     # 80 set-aside pull requests, older than the real one
            self.gh.open.append(pull(number, labels=("needs-review",), login="spammer",
                                     created="2026-12-10T00:00:00Z"))
            self.gh.files[number] = [("A", "junk.txt", "100644", b"x")]
            self.gh.existing_comments[number] = [robot_comment(f"{number:040x}")]
        self.submit(500)
        changed, log = self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [500])
        self.assertEqual(self.gh.downloads[0], 500, "the new one comes first")
        self.assertEqual(len(self.gh.downloads), 1 + sweep.MAX_PENDING_READ,
                         "junk is only read to compare the new one with it, up to a limit")
        self.assertIn("80 set aside earlier", "\n".join(log))

    def test_new_submissions_are_capped_per_run_and_the_rest_wait(self):
        for number in range(1, sweep.MAX_NEW_PER_RUN + 6):
            self.submit(number, raw=b"not json", login=f"user{number}")
        changed, log = self.sweep()
        self.assertEqual(len(self.did("comment")), sweep.MAX_NEW_PER_RUN)
        self.assertIn("5 new ones left for the next run", "\n".join(log))

    def test_run_stops_starting_work_when_time_is_up(self):
        ticks = iter([0, 1, 2, 10_000, 10_001, 10_002, 10_003])
        self.clock = lambda: next(ticks)
        for number in (1, 2, 3, 4):
            self.submit(number, raw=b"not json", login=f"user{number}")
        changed, log = self.sweep()
        self.assertEqual(len(self.did("comment")), 2)
        self.assertIn("ran out of time", "\n".join(log))
        self.assertIn("2 new ones left", "\n".join(log))

    def test_stranger_copying_the_hidden_marker_cannot_stop_a_recheck(self):
        self.submit(labels=("needs-review",))
        self.gh.existing_comments[7] = [{
            "body": f"<!-- breach-tracker-bot checked:{7:040x} -->",
            "user": {"login": "mallory", "type": "User"}, "author_association": "NONE",
        }]
        self.sweep()
        self.assertEqual(len(self.did("merge")), 1, "the fixed submission must still be assessed")

    def accepted_earlier_today(self, count):
        self.gh.history = [f"Add entry 2026-12-17-org-{n} (auto-accepted, unverified) (#{n})"
                           for n in range(1, count + 1)]

    def test_daily_cap_on_automatic_accepts(self):
        cap = validate.load_settings(self.root)["limits"]["max_auto_accepts_per_day"]
        self.accepted_earlier_today(cap)
        self.submit(900)
        requested = []
        self.web = type("Web", (dict,), {"get": lambda s, url, default: requested.append(url) or default})()
        changed, log = self.sweep()
        self.assertEqual(self.did("merge"), [])
        self.assertEqual(self.did("comment"), [], "it is not set aside, it simply waits")
        self.assertEqual(requested, [], "no pages are loaded while the limit is reached")
        self.assertIn("daily limit", "\n".join(log))

    def test_cap_counts_accepts_made_in_the_same_run(self):
        settings_path = self.root / "config" / "settings.json"
        settings = json.loads(settings_path.read_text())
        settings["limits"]["max_auto_accepts_per_day"] = 2
        settings_path.write_text(json.dumps(settings))
        for number in (1, 2, 3):
            self.submit_distinct(number, login=f"user{number}")
        self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [1, 2])

    def test_one_under_the_cap_still_accepts(self):
        cap = validate.load_settings(self.root)["limits"]["max_auto_accepts_per_day"]
        self.accepted_earlier_today(cap - 1)
        self.submit(900)
        self.sweep()
        self.assertEqual(len(self.did("merge")), 1)

    def test_only_the_robots_own_accept_lines_count_towards_the_cap(self):
        cap = validate.load_settings(self.root)["limits"]["max_auto_accepts_per_day"]
        self.gh.history = (["Mark verified: 2026-12-17-org-1", "Update settings.json",
                            "Merge pull request #4 from someone/patch-1",
                            "add entry 2026-12-17-x (auto-accepted, unverified) (#9)"] * cap)
        self.submit(900)
        self.sweep()
        self.assertEqual(len(self.did("merge")), 1)

    def test_cap_cannot_be_dodged_by_stirring_up_old_pull_requests(self):
        # The count comes from the main branch's history. Burying today's
        # accepted pull requests under hundreds of freshly touched old ones
        # makes no difference to it.
        cap = validate.load_settings(self.root)["limits"]["max_auto_accepts_per_day"]
        self.accepted_earlier_today(cap)
        for number in range(1000, 1000 + sweep.MAX_CLOSED_LISTED + 50):
            self.gh.closed.append(pull(number, state="closed", login="mallory",
                                       created="2026-11-01T00:00:00Z",
                                       updated="2026-12-18T02:59:00Z"))
        self.submit(900)
        changed, log = self.sweep()
        self.assertEqual(self.did("merge"), [])
        self.assertIn("daily limit", "\n".join(log))

    def test_accept_line_matches_what_the_cap_counts(self):
        self.submit()
        self.sweep()
        title = self.did("merge")[0][3]
        self.assertRegex(title, sweep.ACCEPT_TITLE_RE)
        self.assertRegex(title + " (#7)", sweep.ACCEPT_TITLE_RE)

    def test_search_page_link_cannot_be_accepted_automatically(self):
        # A trusted site's search page repeats the searched words, which would
        # otherwise pass the "page names the organisation" check.
        for link in ("https://www.abc.net.au/search?query=Sample+Widgets+data+breach",
                     "https://www.abc.net.au/news/story/1?utm_source=x",
                     "https://www.abc.net.au/search/sample-widgets-data-breach",
                     "https://www.abc.net.au/news/Search/sample-widgets"):
            self.setUp()
            self.web[link] = GOOD_PAGE
            self.submit(entry=good_entry(sources=[link]))
            self.sweep()
            self.assertEqual(self.did("merge"), [], link)
            self.assertIn("a person", self.comment_text())

    def test_drafts_cannot_use_up_the_run(self):
        for number in range(1, 61):     # 60 drafts, all older than the real one
            self.submit(number, draft=True, login="mallory", created="2026-12-10T00:00:00Z")
        self.submit_distinct(500)
        changed, log = self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [500])
        self.assertEqual(self.gh.downloads[0], 500, "the real submission comes first")
        self.assertEqual(len(self.gh.downloads), 1 + sweep.MAX_DRAFT_CHECKS_PER_RUN)
        self.assertEqual([action[1] for action in self.did("comment")], [500])
        self.assertIn("60 still marked as a draft", "\n".join(log))
        self.assertIn("40 draft(s) not looked at this run", "\n".join(log))

    def test_pull_requests_that_keep_changing_cannot_use_up_the_run(self):
        for number in range(1, 61):
            self.submit(number, raw=b"x", login=f"m{number}", created="2026-12-10T00:00:00Z")
            self.gh.fetched_head[number] = "f" * 40     # never the version GitHub named
        self.submit_distinct(500)
        self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [500])

    def test_work_per_run_is_bounded_even_when_nothing_gets_settled(self):
        for number in range(1, sweep.MAX_NEW_LOOKED_AT + 31):
            self.submit(number, raw=b"x", login=f"m{number}")
            self.gh.fetched_head[number] = "f" * 40
        changed, log = self.sweep()
        self.assertEqual(len(self.gh.downloads), sweep.MAX_NEW_LOOKED_AT)
        self.assertIn("30 new ones left for the next run", "\n".join(log))

    def test_a_thousand_old_pull_requests_cannot_hide_a_new_one(self):
        for labels, draft in ((("needs-review",), False), ((), True)):
            self.setUp()
            for number in range(1, sweep.MAX_OPEN_LISTED + 101):
                self.gh.open.append(pull(number, labels=labels, draft=draft, login="mallory",
                                         created="2026-11-01T00:00:00Z"))
                self.gh.existing_comments[number] = [robot_comment(f"{number:040x}")]
            self.submit(5000)
            self.sweep()
            self.assertEqual([action[1] for action in self.did("merge")], [5000])
            self.assertEqual(self.gh.downloads, [5000])
            self.assertIn(("open", "created", "desc", sweep.MAX_OPEN_LISTED), self.gh.listings)

    def test_robot_stops_rechecking_one_pull_request_after_its_limit(self):
        # The author pushes a change before every run to draw a fresh comment each time.
        self.submit(labels=("needs-review",), entry=good_entry(sector="nonsense"))
        self.gh.existing_comments[7] = [robot_comment(f"{n:040x}")
                                        for n in range(100, 100 + sweep.MAX_CHECKS_PER_PULL)]
        changed, log = self.sweep()
        self.assertEqual(self.did("comment"), [])
        self.assertEqual(self.gh.downloads, [])
        self.assertIn("still waiting", "\n".join(log))

    def test_last_allowed_check_says_it_is_the_last(self):
        self.submit(labels=("needs-review",), entry=good_entry(sector="nonsense"))
        self.gh.existing_comments[7] = [robot_comment(f"{n:040x}")
                                        for n in range(100, 99 + sweep.MAX_CHECKS_PER_PULL)]
        self.sweep()
        self.assertEqual(len(self.did("comment")), 1)
        self.assertIn("which is its limit", self.comment_text())

    def test_earlier_checks_do_not_mention_the_limit(self):
        self.submit(entry=good_entry(sector="nonsense"))
        self.sweep()
        self.assertNotIn("its limit", self.comment_text())

    def test_strangers_comments_do_not_count_as_robot_checks(self):
        self.submit(labels=("needs-review",))
        self.gh.existing_comments[7] = [{
            "body": f"<!-- breach-tracker-bot checked:{n:040x} -->",
            "user": {"login": "mallory", "type": "User"}, "author_association": "NONE",
        } for n in range(100, 100 + sweep.MAX_CHECKS_PER_PULL)]
        self.sweep()
        self.assertEqual(len(self.did("merge")), 1)

    def test_pull_request_buried_in_comments_is_left_for_a_person(self):
        # With more comments than the robot reads, it cannot tell what it has
        # already said, so it says nothing more.
        self.submit(labels=("needs-review",))
        self.gh.existing_comments[7] = [{
            "body": "noise", "user": {"login": "mallory", "type": "User"},
            "author_association": "NONE",
        }] * sweep.COMMENTS_READ
        changed, log = self.sweep()
        self.assertEqual(self.did("merge") + self.did("comment"), [])
        self.assertEqual(self.gh.downloads, [])
        self.assertIn("still waiting", "\n".join(log))

    def test_removed_entry_cannot_be_put_back_automatically(self):
        self.gh.removed_before.add(PATH)
        self.submit()
        self.sweep()
        self.assertEqual(self.did("merge"), [])
        self.assertIn("published before and later removed", self.comment_text())

    def test_old_news_passed_off_as_new_is_held(self):
        self.web[URL] = Response(200, {"content-type": "text/html"}, (
            b'<head><meta property="article:published_time" content="2022-09-22T01:00:00+10:00">'
            b"<title>Sample Widgets data breach</title></head><p>Sample Widgets was breached.</p>"))
        self.submit()
        self.sweep()
        self.assertEqual(self.did("merge"), [])
        text = self.comment_text()
        self.assertIn("publication date as 22 September 2022", text)
        self.assertIn("the checks run again", text)

    def test_pull_request_lists_are_asked_for_newest_first(self):
        self.sweep()
        self.assertEqual(self.gh.listings, [
            ("open", "created", "desc", sweep.MAX_OPEN_LISTED),
            ("closed", "updated", "desc", sweep.MAX_CLOSED_LISTED),
        ])

    def test_log_lines_cannot_carry_runner_commands(self):
        self.assertEqual(sweep.tidy("- #1: bad\n::add-mask::secret\r\n::error::x"),
                         "- #1: bad : :add-mask: :secret : :error: :x")
        self.assertLessEqual(len(sweep.tidy("x" * 5000)), 400)

    def test_error_text_in_the_log_is_tidied(self):
        self.submit()

        def angry_pull(number):
            raise GitHubError("GET x: boom\n::stop-commands::now")
        self.gh.pull = angry_pull
        changed, log = self.sweep()
        self.assertTrue(all("\n" not in line and "::" not in line for line in log), log)


class RepeatsOfWaitingReports(SweepCase):
    """A report is compared with earlier ones that are still waiting for a person."""

    def waiting(self, number=5, entry=None, path=PATH, **kwargs):
        """An earlier pull request the robot has already set aside."""
        kwargs.setdefault("labels", ("needs-review",))
        self.submit(number, entry=entry, path=path, login="bob", **kwargs)
        self.gh.existing_comments[number] = [robot_comment(f"{number:040x}")]

    def test_second_report_of_the_same_breach_is_held(self):
        self.waiting()
        self.submit()
        self.assert_held("Pull request #5, which is still open, uses the same source link",
                         "may be a duplicate")

    def test_same_organisation_with_another_link_is_held(self):
        self.waiting(entry=good_entry(organisation="SAMPLE widgets", disclosed="2026-12-15",
                                      sources=["https://www.abc.net.au/news/earlier/3"]),
                     path="entries/2026-12-15-sample-widgets.json")
        self.submit()
        self.assert_held("Pull request #5", "same organisation within a few days")

    def test_website_report_is_flagged_on_its_issue_too(self):
        self.waiting()
        self.submit_form(issue=12, body=sweep.WEBSITE_MARKER.format(issue=12))
        self.sweep()
        told = {action[1]: action[2] for action in self.did("comment")}
        self.assertEqual(sorted(told), [7, 12])
        for text in told.values():
            self.assertIn("Pull request #5, which is still open", text)

    def test_the_first_report_is_not_held_because_of_a_later_one(self):
        self.submit(7)
        self.waiting(9)
        self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [7])

    def test_a_different_breach_is_not_held(self):
        self.waiting()
        self.submit_distinct(7)
        self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [7])

    def test_a_maintainers_draft_counts_and_a_strangers_does_not(self):
        for association, merged in (("OWNER", 0), ("NONE", 1)):
            self.setUp()
            self.waiting(draft=True, labels=(), association=association)
            self.submit()
            self.sweep()
            self.assertEqual(len(self.did("merge")), merged, association)

    def test_one_published_in_this_run_is_not_called_open(self):
        self.submit(5, login="bob")
        self.gh.users["bob"] = {"created_at": "2020-01-01T00:00:00Z"}
        self.submit(7, entry=good_entry(organisation="Sample Holdings"),
                    path="entries/2026-12-17-sample-holdings.json")
        self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [5])
        self.assertIn(f"already used by the entry `{GOOD_ID}`", self.comment_text())
        self.assertNotIn("still open", self.comment_text())

    def test_one_that_cannot_be_read_does_not_stop_a_new_report(self):
        self.waiting(4)
        self.gh.download_error.add(4)
        self.waiting(5)
        del self.gh.files[5]
        self.submit()
        self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [7])

    def test_slow_ones_do_not_use_up_the_run(self):
        for number in (1, 2, 3, 4):
            self.waiting(number, raw=b"not json")
        now = [0]
        self.clock = lambda: now[0]
        fetch = self.gh.fetch_pull
        def slow(number):
            now[0] += sweep.COMPARE_SECONDS + 1
            return fetch(number)
        self.gh.fetch_pull = slow
        self.submit()
        self.sweep()
        self.assertEqual(self.gh.downloads, [7, 4])


class DraftChecks(SweepCase):
    """A draft gets the duplicate check only, and is never published."""

    def own_draft(self, number=7, **kwargs):
        kwargs.setdefault("login", "example-owner")
        kwargs.setdefault("association", "OWNER")
        self.submit(number, draft=True, **kwargs)

    def published_nearby(self):
        write_entry(self.root, "2026-12-15-sample-widgets",
                    good_entry(disclosed="2026-12-15",
                               sources=["https://www.abc.net.au/news/earlier/3"]))

    def test_draft_that_may_repeat_an_entry_gets_a_note(self):
        self.published_nearby()
        self.own_draft()
        changed, log = self.sweep()
        self.assertFalse(changed)
        self.assertEqual(self.did("merge") + self.did("add_label"), [])
        self.assertEqual([action[1] for action in self.did("comment")], [7])
        text = self.comment_text()
        self.assertIn("`2026-12-15-sample-widgets`", text)
        self.assertIn("may be a duplicate", text)
        self.assertIn(f"breach-tracker-bot draft-checked:{7:040x}", text)
        self.assertNotIn(sweep.MARKER_START, text)
        self.assertIn("#7: draft may be a duplicate", "\n".join(log))

    def test_draft_using_a_published_file_name_gets_a_note(self):
        write_entry(self.root, GOOD_ID, good_entry())
        self.own_draft()
        self.sweep()
        self.assertIn("file name already exists", self.comment_text())

    def test_draft_with_no_duplicate_gets_no_comment(self):
        self.own_draft()
        changed, log = self.sweep()
        self.assertEqual(self.gh.downloads, [7])
        self.assertEqual(self.gh.actions, [("ensure_labels",), ("fast_forward",)])
        self.assertIn("1 draft(s) looked at for duplicates", "\n".join(log))

    def test_same_version_is_not_noted_twice(self):
        self.published_nearby()
        self.own_draft()
        self.gh.existing_comments[7] = [draft_robot_comment(f"{7:040x}")]
        self.sweep()
        self.assertEqual(self.did("comment"), [])
        self.assertEqual(self.gh.downloads, [])

    def test_changed_draft_is_checked_again(self):
        self.published_nearby()
        self.own_draft()
        self.gh.existing_comments[7] = [draft_robot_comment("0" * 40)]
        self.sweep()
        self.assertEqual(len(self.did("comment")), 1)

    def test_stranger_copying_the_marker_cannot_stop_the_note(self):
        self.published_nearby()
        self.own_draft()
        self.gh.existing_comments[7] = [{
            "body": f"<!-- breach-tracker-bot draft-checked:{7:040x} -->",
            "user": {"login": "mallory", "type": "User"}, "author_association": "NONE",
        }]
        self.sweep()
        self.assertEqual(len(self.did("comment")), 1)

    def test_strangers_draft_that_may_repeat_an_entry_gets_a_note(self):
        self.published_nearby()
        self.submit(draft=True)             # alice, not a maintainer
        changed, log = self.sweep()
        self.assertFalse(changed)
        self.assertEqual(self.did("merge") + self.did("add_label"), [])
        self.assertEqual([action[1] for action in self.did("comment")], [7])
        self.assertIn(f"breach-tracker-bot draft-checked:{7:040x}", self.comment_text())

    def test_own_drafts_are_checked_before_strangers_drafts(self):
        for number in range(100, 100 + sweep.MAX_DRAFT_CHECKS_PER_RUN):   # all newer
            self.submit(number, draft=True, login="mallory", created="2026-12-18T02:30:00Z")
        self.own_draft(7)
        changed, log = self.sweep()
        self.assertEqual(self.gh.downloads[0], 7)
        self.assertEqual(len(self.gh.downloads), sweep.MAX_DRAFT_CHECKS_PER_RUN)
        self.assertIn("1 draft(s) not looked at this run", "\n".join(log))

    def test_a_draft_is_noted_at_most_max_checks_per_pull_times(self):
        # The author changes a draft that repeats an entry before every run, to
        # draw a fresh note each time.
        for earlier, notes in ((sweep.MAX_CHECKS_PER_PULL - 1, 1), (sweep.MAX_CHECKS_PER_PULL, 0)):
            self.setUp()
            self.published_nearby()
            self.submit(draft=True)
            self.gh.existing_comments[7] = [draft_robot_comment(f"{n:040x}")
                                            for n in range(100, 100 + earlier)]
            self.sweep()
            self.assertEqual(len(self.did("comment")), notes, earlier)

    def test_strangers_copies_of_the_marker_do_not_count_towards_the_limit(self):
        self.published_nearby()
        self.submit(draft=True)
        self.gh.existing_comments[7] = [{
            "body": f"<!-- breach-tracker-bot draft-checked:{n:040x} -->",
            "user": {"login": "mallory", "type": "User"}, "author_association": "NONE",
        } for n in range(100, 100 + sweep.MAX_CHECKS_PER_PULL)]
        self.sweep()
        self.assertEqual(len(self.did("comment")), 1)

    def test_draft_that_does_not_add_one_entry_is_not_downloaded(self):
        self.own_draft(status="M")
        self.gh.summary[7] = {"deletions": 1}
        self.sweep()
        self.assertEqual(self.gh.downloads, [])
        self.assertEqual(self.did("comment"), [])

    def test_submissions_are_handled_before_drafts(self):
        self.own_draft(8)
        self.submit_distinct(500)
        self.sweep()
        self.assertEqual(self.gh.downloads, [500, 8])

    def test_draft_checks_are_capped_per_run(self):
        for number in range(1, sweep.MAX_DRAFT_CHECKS_PER_RUN + 4):
            self.own_draft(number)
        changed, log = self.sweep()
        self.assertEqual(len(self.gh.downloads), sweep.MAX_DRAFT_CHECKS_PER_RUN)
        self.assertIn("3 draft(s) not looked at this run", "\n".join(log))

    def test_drafts_are_not_checked_when_time_is_up(self):
        ticks = iter([0] + [10_000] * 5)
        self.clock = lambda: next(ticks)
        self.own_draft()
        changed, log = self.sweep()
        self.assertEqual(self.gh.downloads, [])
        self.assertIn("ran out of time", "\n".join(log))

    def test_dry_run_posts_no_note(self):
        self.published_nearby()
        self.own_draft()
        changed, log = self.sweep(dry_run=True)
        self.assertEqual(self.gh.actions, [])
        self.assertIn("#7: draft may be a duplicate", "\n".join(log))

    def test_draft_notes_do_not_use_up_the_checks_on_a_submission(self):
        self.submit(labels=("needs-review",))
        self.gh.existing_comments[7] = [draft_robot_comment(f"{n:040x}")
                                        for n in range(100, 100 + sweep.MAX_CHECKS_PER_PULL)]
        self.gh.existing_comments[7].append(draft_robot_comment(f"{7:040x}"))
        self.sweep()
        self.assertEqual(len(self.did("merge")), 1)

    def test_one_draft_that_cannot_be_read_does_not_stop_the_others(self):
        self.own_draft(6)
        del self.gh.files[6]            # reading this one blows up
        self.published_nearby()
        self.own_draft(7)
        changed, log = self.sweep()
        self.assertEqual([action[1] for action in self.did("comment")], [7])
        self.assertIn("#6: draft could not be checked for duplicates (KeyError)", "\n".join(log))


class Verifying(SweepCase):
    MERGED = "2026-12-18T01:00:00Z"

    def merged(self, number, labels=(), merged_by=("example-owner", "User"), entry_id=GOOD_ID):
        write_entry(self.root, entry_id, good_entry())
        self.gh.closed.append(pull(number, state="closed", merged_at=self.MERGED, labels=labels))
        self.gh.files[number] = [("A", f"entries/{entry_id}.json", "100644", b"{}")]
        self.gh.full[number] = {"merged_by": {"login": merged_by[0], "type": merged_by[1]}}

    def labelled(self, number, when, label="verified"):
        self.gh.events.setdefault(number, []).append(
            {"event": "labeled", "label": {"name": label}, "created_at": when})

    def test_auto_accepted_entry_stays_unverified(self):
        self.merged(3, labels=("auto-accepted",), merged_by=(BOT_NAME, "Bot"))
        changed, _ = self.sweep()
        self.assertFalse(changed)
        self.assertEqual(validate.load_verified(self.root), [])

    def test_verified_label_added_after_acceptance_turns_the_entry_green(self):
        self.merged(3, labels=("auto-accepted", "verified"), merged_by=(BOT_NAME, "Bot"))
        self.labelled(3, "2026-12-18T02:30:00Z")
        changed, _ = self.sweep()
        self.assertTrue(changed)
        self.assertEqual(validate.load_verified(self.root), [GOOD_ID])
        self.assertEqual(self.did("commit_and_push")[0][1], "verified.txt")

    def test_verified_label_added_before_acceptance_does_not_count(self):
        # A maintainer labelled the open pull request, then its author changed it,
        # then the robot accepted the changed version.
        self.merged(3, labels=("auto-accepted", "verified"), merged_by=(BOT_NAME, "Bot"))
        self.labelled(3, "2026-12-18T00:59:59Z")
        changed, log = self.sweep()
        self.assertFalse(changed)
        self.assertEqual(validate.load_verified(self.root), [])
        self.assertIn("does not count", "\n".join(log))

    def test_verified_label_with_no_history_does_not_count(self):
        self.merged(3, labels=("auto-accepted", "verified"), merged_by=(BOT_NAME, "Bot"))
        self.labelled(3, "2026-12-18T02:30:00Z", label="needs-review")
        self.sweep()
        self.assertEqual(validate.load_verified(self.root), [])

    def test_latest_label_time_is_the_one_that_counts(self):
        self.merged(3, labels=("auto-accepted", "verified"), merged_by=(BOT_NAME, "Bot"))
        self.labelled(3, "2026-12-18T00:10:00Z")   # early, removed by the robot on accept
        self.labelled(3, "2026-12-18T03:00:00Z")   # added again after checking
        self.sweep()
        self.assertEqual(validate.load_verified(self.root), [GOOD_ID])

    def test_robot_strips_an_early_verified_label_when_accepting(self):
        self.submit(labels=("verified",))
        self.sweep()
        names = [action[:3] for action in self.gh.actions]
        self.assertLess(names.index(("remove_label", 7, "verified")),
                        names.index(("add_label", 7, "auto-accepted")))
        self.assertIn("Add it again", self.comment_text())
        self.assertEqual(validate.load_verified(self.root), [])

    def test_entry_merged_by_a_person_is_verified_and_labelled(self):
        self.merged(3)
        changed, _ = self.sweep()
        self.assertTrue(changed)
        self.assertEqual(validate.load_verified(self.root), [GOOD_ID])
        self.assertIn(("add_label", 3, "verified"), self.gh.actions)

    def test_person_merging_a_pull_request_the_robot_had_labelled_needs_the_label_too(self):
        self.merged(3, labels=("auto-accepted",))
        self.sweep()
        self.assertEqual(validate.load_verified(self.root), [])

    def test_robot_merge_without_label_is_never_treated_as_a_person(self):
        self.merged(3, merged_by=(BOT_NAME, "Bot"))
        self.sweep()
        self.assertEqual(validate.load_verified(self.root), [])

    def test_unmerged_closed_pull_request_is_ignored(self):
        write_entry(self.root, GOOD_ID, good_entry())
        self.gh.closed.append(pull(3, state="closed", labels=("verified",)))
        self.gh.files[3] = [("A", PATH, "100644", b"{}")]
        self.sweep()
        self.assertEqual(validate.load_verified(self.root), [])

    def test_already_verified_entry_is_not_added_twice(self):
        self.merged(3, labels=("verified",))
        (self.root / "verified.txt").write_text(f"# note\n{GOOD_ID}\n", encoding="utf-8")
        changed, _ = self.sweep()
        self.assertFalse(changed)
        self.assertEqual(self.did("commit_and_push"), [])

    def test_entry_taken_off_the_list_by_hand_stays_off(self):
        # A person merged #3, the robot listed its entry, and a maintainer then
        # deleted that line from verified.txt.
        self.merged(3, labels=("verified",))
        self.gh.listed_before = {GOOD_ID}
        changed, log = self.sweep()
        self.assertFalse(changed)
        self.assertEqual(validate.load_verified(self.root), [])
        self.assertEqual(self.did("commit_and_push"), [])
        self.assertIn("left off", "\n".join(log))

    def test_label_cannot_bring_back_an_entry_taken_off_by_hand(self):
        self.merged(3, labels=("auto-accepted", "verified"), merged_by=(BOT_NAME, "Bot"))
        self.labelled(3, "2026-12-18T02:30:00Z")
        self.gh.listed_before = {GOOD_ID}
        self.sweep()
        self.assertEqual(validate.load_verified(self.root), [])

    def test_other_entries_in_the_same_pull_request_are_still_listed(self):
        other = "2026-12-16-other-org"
        self.merged(3)
        write_entry(self.root, other, good_entry(organisation="Other Org", disclosed="2026-12-16"))
        self.gh.files[3].append(("A", f"entries/{other}.json", "100644", b"{}"))
        self.gh.listed_before = {GOOD_ID}
        self.sweep()
        self.assertEqual(validate.load_verified(self.root), [other])

    def test_entry_put_back_on_the_list_by_hand_is_left_alone(self):
        self.merged(3, labels=("verified",))
        self.gh.listed_before = {GOOD_ID}
        (self.root / "verified.txt").write_text(f"{GOOD_ID}\n", encoding="utf-8")
        changed, _ = self.sweep()
        self.assertFalse(changed)
        self.assertEqual(validate.load_verified(self.root), [GOOD_ID])

    def test_entry_missing_from_main_is_not_verified(self):
        self.merged(3, labels=("verified",))
        (self.root / PATH).unlink()
        self.sweep()
        self.assertEqual(validate.load_verified(self.root), [])

    def test_code_change_merged_by_a_person_verifies_nothing(self):
        self.gh.closed.append(pull(3, state="closed", merged_at=self.MERGED))
        self.gh.files[3] = [("M", "site/app.js", "100644", b"")]
        self.gh.full[3] = {"merged_by": {"login": "example-owner", "type": "User"}}
        self.sweep()
        self.assertEqual(self.did("add_label"), [])
        self.assertEqual(validate.load_verified(self.root), [])

    def test_removed_verified_entry_cannot_come_back_green_through_a_new_submission(self):
        # A person merged #3 a while ago, so its entry was VERIFIED. The entry
        # was later removed. Someone now submits a file with the same name.
        self.gh.closed.append(pull(3, state="closed", merged_at=self.MERGED))
        self.gh.files[3] = [("A", PATH, "100644", b"{}")]
        self.gh.full[3] = {"merged_by": {"login": "example-owner", "type": "User"}}
        self.gh.removed_before.add(PATH)
        self.submit(9)
        self.sweep()
        self.assertEqual(self.did("merge"), [])
        self.assertFalse((self.root / PATH).exists())
        self.assertEqual(validate.load_verified(self.root), [])

    def test_only_the_most_recent_closed_pull_requests_are_examined(self):
        for number in range(1, sweep.SYNC_WINDOW + 31):
            self.gh.closed.append(pull(number, state="closed", merged_at=self.MERGED,
                                       updated=f"2026-12-18T02:{number // 60:02d}:{number % 60:02d}Z"))
            self.gh.files[number] = [("M", "site/app.js", "100644", b"")]
        self.sweep()
        self.assertEqual(len(self.gh.file_lookups), sweep.SYNC_WINDOW)
        self.assertEqual(max(self.gh.file_lookups), sweep.SYNC_WINDOW + 30)

    def test_dry_run_does_not_touch_the_verified_list(self):
        self.merged(3)
        changed, log = self.sweep(dry_run=True)
        self.assertFalse(changed)
        self.assertEqual(self.gh.actions, [])
        self.assertEqual(validate.load_verified(self.root), [])

    def test_accept_then_verify_end_to_end(self):
        self.submit()
        self.sweep()
        self.assertEqual(validate.load_verified(self.root), [])
        # A maintainer adds the label afterwards; next run the pull request is closed and merged.
        self.gh.open.clear()
        self.gh.closed.append(pull(7, state="closed", merged_at="2026-12-18T03:05:00Z",
                                   labels=("auto-accepted", "verified")))
        self.labelled(7, "2026-12-18T03:20:00Z")
        self.sweep()
        self.assertEqual(validate.load_verified(self.root), [GOOD_ID])


class SafetyWarnings(SweepCase):
    """Held submissions have their links looked up with the safety services."""

    BAD = "https://bad.example.com/notice"

    def held_text(self):
        changed, log = self.sweep()
        self.assertFalse(changed)
        self.assertEqual(self.did("merge"), [])
        return self.comment_text(), log

    def test_listed_website_gets_a_bold_warning_at_the_top_of_the_comment(self):
        self.submit(entry=good_entry(sources=[self.BAD]))
        self.checker.verdicts["bad.example.com"] = "flagged"
        text, log = self.held_text()
        warning = ("- **Warning: a safety service lists `bad.example.com` as a harmful "
                   "website. Do not open that link.**")
        self.assertIn(warning, text)
        self.assertLess(text.index(warning), text.index("not on the trusted list"),
                        "the warning must come before the other findings")
        self.assertIn("Warning: a safety service lists `bad.example.com`", "\n".join(log))
        self.assertNotIn(self.BAD, text, "the robot must never post the link itself")

    def test_clear_website_adds_nothing_to_the_comment(self):
        self.submit(entry=good_entry(sources=["https://blog.example.com/post"]))
        text, _ = self.held_text()
        self.assertEqual(self.checker.asked, ["blog.example.com"])
        self.assertNotIn("safety", text)

    def test_check_that_could_not_be_completed_is_said_plainly(self):
        self.submit(entry=good_entry(sources=["https://blog.example.com/post"]))
        self.checker.verdicts["blog.example.com"] = "unchecked"
        self.checker.not_working = ["Quad9 gave no usable answer (no answer in time)"]
        text, log = self.held_text()
        self.assertIn("The safety check on `blog.example.com` could not be completed", text)
        self.assertIn("- safety check: Quad9 gave no usable answer (no answer in time), so "
                      "held submissions could not be fully checked", "\n".join(log))

    def test_accepted_submission_is_not_looked_up_by_the_robot(self):
        # Its link is looked up by the site builder before anything is published.
        self.submit()
        changed, _ = self.sweep()
        self.assertTrue(changed)
        self.assertEqual(self.checker.asked, [])

    def test_held_for_another_reason_still_gets_its_links_looked_up(self):
        self.web[URL] = Response(200, {"content-type": "text/html"}, b"<p>Weather report.</p>")
        self.submit()
        self.checker.verdicts["www.abc.net.au"] = "flagged"
        text, _ = self.held_text()
        self.assertIn("**Warning: a safety service lists `www.abc.net.au`", text)

    def test_entry_with_mistakes_still_gets_its_usable_links_looked_up(self):
        self.submit(entry=good_entry(sector="nonsense", sources=[self.BAD, "http://plain.example.com/x",
                                                                 "not a link", 7]))
        self.checker.verdicts["bad.example.com"] = "flagged"
        text, _ = self.held_text()
        self.assertEqual(self.checker.asked, ["bad.example.com"],
                         "only links that pass the link rules are looked up")
        self.assertIn("**Warning: a safety service lists `bad.example.com`", text)
        self.assertIn("The sector must be one of", text)

    def test_same_website_twice_is_looked_up_once(self):
        self.submit(entry=good_entry(sources=["https://blog.example.com/a",
                                              "https://blog.example.com/b"]))
        self.held_text()
        self.assertEqual(self.checker.asked, ["blog.example.com"])

    def test_number_of_look_ups_for_one_submission_is_capped(self):
        links = [f"https://site{n}.example.com/x" for n in range(40)]
        self.submit(entry=good_entry(sources=links))
        text, _ = self.held_text()
        self.assertEqual(len(self.checker.asked), sweep.sitecheck.LOOKUPS_PER_SUBMISSION)
        self.assertIn("links to more websites than the safety check looks at", text)

    def test_sources_that_are_not_a_list_cannot_trip_the_robot_up(self):
        for odd in (5, "https://bad.example.com/notice", {"a": 1}, None):
            with self.subTest(sources=odd):
                self.setUp()
                self.submit(entry=good_entry(sources=odd))
                text, log = self.held_text()
                self.assertEqual(self.checker.asked, [])
                self.assertIn("`sources` must be a list", text)
                self.assertNotIn("could not be read", "\n".join(log))

    def test_submission_that_is_not_an_entry_is_not_looked_up(self):
        self.submit(path="tools/tracker/sweep.py", raw=b"print('hello')\n")
        text, _ = self.held_text()
        self.assertEqual(self.checker.asked, [])
        self.assertIn("does more than add a single new file", text)

    def test_no_look_ups_when_outside_checks_are_switched_off(self):
        self.submit(entry=good_entry(sources=[self.BAD]))
        changed, log = self.sweep(dry_run=True, check_links=False)
        self.assertEqual(self.checker.asked, [])
        self.assertEqual(self.gh.actions, [])

    def test_dry_run_reports_the_warning_without_commenting(self):
        self.submit(entry=good_entry(sources=[self.BAD]))
        self.checker.verdicts["bad.example.com"] = "flagged"
        changed, log = self.sweep(dry_run=True)
        self.assertEqual(self.gh.actions, [])
        self.assertIn("Warning: a safety service lists `bad.example.com`", "\n".join(log))


class CommandLine(unittest.TestCase):
    def test_link_check_cannot_be_switched_off_for_a_real_run(self):
        with self.assertRaises(SystemExit):
            sweep.main(["--repo", "owner/tracker", "--no-link-check"])


if __name__ == "__main__":
    unittest.main()


class FormReports(SweepCase):
    """Pull requests that the report form's workflow opens on a person's behalf.

    The robot account types the file, so the account checks must fall on the
    person who filled in the form, and that person hears back on their issue.
    """

    def issue_comments(self, issue=12):
        return [action[2] for action in self.did("comment") if action[1] == issue]

    def test_form_report_is_checked_and_published_like_any_other(self):
        self.submit_form()
        changed, log = self.sweep()
        self.assertTrue(changed)
        self.assertEqual([action[1] for action in self.did("merge")], [7])
        self.assertEqual(len(self.issue_comments()), 1)
        self.assertIn("UNVERIFIED", self.issue_comments()[0])

    def test_the_person_who_filled_in_the_form_is_checked_not_the_robot(self):
        self.gh.users["bob"] = {"created_at": "2026-12-17T12:00:00Z"}
        self.submit_form(submitter="bob")
        self.assert_held("less than 24 hours old")
        (note,) = self.issue_comments()
        self.assertIn("24 hours old", note)
        self.assertIn("do not need to do anything", note)
        self.assertNotIn("update this pull request", note)
        self.assertNotIn("breach-tracker-bot checked", note)

    def test_form_report_from_a_blocked_account_waits(self):
        (self.root / "config" / "blocked-users.txt").write_text("Bob\n", encoding="utf-8")
        self.gh.users["bob"] = {"created_at": "2020-01-01T00:00:00Z"}
        self.submit_form(submitter="bob")
        self.assert_held("always checked by a person")
        self.assertEqual(self.gh.downloads, [])

    def test_form_report_from_an_unknown_account_waits(self):
        self.submit_form(submitter="ghost")
        self.assert_held("could not be looked up")

    def test_form_reports_count_towards_the_daily_limit_either_way(self):
        for number in (1, 2):
            self.gh.closed.append(form_pull(number, number, state="closed",
                                            created="2026-12-17T20:00:00Z"))
        self.gh.closed.append(pull(3, state="closed", created="2026-12-17T20:00:00Z"))
        self.submit_form()
        self.assert_held("several submissions")

    def test_robot_pull_request_without_the_marker_waits(self):
        self.submit_form(body="")
        self.assert_held("not an ordinary user account")

    def test_marker_must_name_the_issue_in_the_branch_name(self):
        self.submit_form(body=sweep.INTAKE_MARKER.format(submitter="alice", issue=13))
        self.assert_held("not an ordinary user account")

    def test_marker_on_another_branch_does_not_count(self):
        self.submit_form(head_ref="change-7")
        self.assert_held("not an ordinary user account")

    def test_marker_from_a_fork_does_not_count(self):
        self.submit_form(head_repo="someone/tracker")
        self.assert_held("not an ordinary user account")

    def test_marker_pasted_into_an_ordinary_pull_request_changes_nothing(self):
        self.gh.users["bob"] = {"created_at": "2026-12-17T12:00:00Z"}
        self.submit(login="bob", head_ref="form/issue-12",
                    body=sweep.INTAKE_MARKER.format(submitter="alice", issue=12))
        self.assert_held("less than 24 hours old")

    def test_marker_with_windows_line_ends_is_read(self):
        self.submit_form(body="Report from the form.\r\n"
                         + sweep.INTAKE_MARKER.format(submitter="alice", issue=12) + "\r\n")
        self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [7])

    def test_form_pull_request_is_never_a_maintainer_change(self):
        self.submit_form(association="OWNER")
        self.gh.files[7].append(("A", "junk.txt", "100644", b"x"))
        self.assert_held("more than add a single new file")

    def test_failed_issue_note_does_not_hide_a_held_report(self):
        self.gh.users["bob"] = {"created_at": "2026-12-17T12:00:00Z"}
        self.submit_form(submitter="bob")
        real_comment = self.gh.comment

        def comment(number, text):
            if number == 12:
                raise GitHubError("issue locked")
            real_comment(number, text)

        self.gh.comment = comment
        changed, log = self.sweep()
        self.assertIn(("add_label", 7, "needs-review"), self.gh.actions)
        self.assertIn("held for a person", "\n".join(log))


class WebsiteFormReports(SweepCase):
    """Pull requests made from reports sent through the website form, which
    have no GitHub account behind them."""

    def submit_website(self, number=7, issue=12, **kwargs):
        kwargs.setdefault("body", sweep.WEBSITE_MARKER.format(issue=issue))
        self.submit_form(number, issue, **kwargs)

    def issue_comments(self, issue=12):
        return [action[2] for action in self.did("comment") if action[1] == issue]

    def test_the_robot_reads_the_website_marker(self):
        pull_request = form_pull(7, 12, body=sweep.WEBSITE_MARKER.format(issue=12))
        ctx = type("Ctx", (), {"gh": self.gh})()
        self.assertEqual(sweep.intake_of(pull_request, ctx), sweep.Intake("", 12, website=True))

    def test_a_good_website_report_still_waits_for_a_person(self):
        self.submit_website()
        self.assert_held("website form")
        self.assertEqual(self.did("merge"), [])
        (note,) = self.issue_comments()
        self.assertIn("without a GitHub account", note)
        self.assertIn("do not need to do anything", note)

    def test_no_account_is_looked_up_for_a_website_report(self):
        looked_up = []
        real_user = self.gh.user
        self.gh.user = lambda login: looked_up.append(login) or real_user(login)
        self.submit_website()
        self.sweep()
        self.assertEqual(looked_up, [])

    def test_the_blocked_list_does_not_touch_website_reports(self):
        (self.root / "config" / "blocked-users.txt").write_text("website\n", encoding="utf-8")
        self.submit_website()
        self.assert_held("website form")

    def test_website_marker_must_name_the_issue_in_the_branch_name(self):
        self.submit_website(body=sweep.WEBSITE_MARKER.format(issue=13))
        self.assert_held("not an ordinary user account")

    def test_website_marker_pasted_into_an_ordinary_pull_request_changes_nothing(self):
        self.submit(head_ref="form/issue-12", body=sweep.WEBSITE_MARKER.format(issue=12))
        self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [7])
        self.assertEqual(self.issue_comments(), [])

    def test_website_reports_do_not_count_towards_a_persons_daily_limit(self):
        for number in (1, 2, 3):
            self.gh.closed.append(form_pull(number, number, state="closed",
                                            created="2026-12-17T20:00:00Z",
                                            body=sweep.WEBSITE_MARKER.format(issue=number)))
        self.submit_form()
        self.sweep()
        self.assertEqual([action[1] for action in self.did("merge")], [7])
