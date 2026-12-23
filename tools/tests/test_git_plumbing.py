"""Runs the real git commands the robot uses against throwaway repositories.

A bare repository stands in for GitHub. Pull requests are faked by creating
refs/pull/<number>/head there, which is how GitHub exposes them.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from datetime import datetime, timezone

from tracker import sweep, validate
from tracker.github import EVENT_PAGES, FILE_PAGES, GitHub, GitHubError, run_limited

from .helpers import GOOD_ID, good_entry

ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
           GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com",
           GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, env=ENV, check=True,
                          capture_output=True).stdout.decode()


class GitPlumbing(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tracker-git-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.origin = self.tmp / "origin.git"
        self.author = self.tmp / "author"      # where "pull requests" are prepared
        self.work = self.tmp / "work"          # the robot's checkout
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(self.tmp, "clone", "-q", str(self.origin), str(self.author))
        (self.author / "entries").mkdir()
        (self.author / "entries" / "README.md").write_text("entries\n")
        (self.author / "verified.txt").write_text("# verified\n")
        git(self.author, "add", "-A")
        git(self.author, "commit", "-q", "-m", "base")
        git(self.author, "push", "-q", "origin", "HEAD:main")
        git(self.tmp, "clone", "-q", str(self.origin), str(self.work))
        self.gh = GitHub("owner/tracker", self.work)
        self._saved = {key: os.environ.get(key) for key in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM")}
        os.environ["GIT_CONFIG_GLOBAL"] = os.environ["GIT_CONFIG_SYSTEM"] = "/dev/null"
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def open_pull(self, number, prepare):
        """Create a branch in the author's clone, let `prepare` change files, publish as a PR."""
        git(self.author, "checkout", "-q", "-B", f"pr{number}", "origin/main")
        prepare(self.author)
        git(self.author, "add", "-A")
        git(self.author, "commit", "-q", "-m", f"pull request {number}")
        git(self.author, "push", "-q", "origin", f"HEAD:refs/pull/{number}/head")
        return git(self.author, "rev-parse", "HEAD").strip()

    def commit_on_main(self, subject, committed, authored=None, change=None):
        """Put one commit on the stand-in for GitHub's main branch, dated as given."""
        git(self.author, "checkout", "-q", "-B", "main", "origin/main")
        if change is None:
            marker = self.author / "notes.txt"
            marker.write_text((marker.read_text() if marker.exists() else "") + subject + "\n")
        else:
            change(self.author)
        git(self.author, "add", "-A")
        env = dict(ENV, GIT_COMMITTER_DATE=committed, GIT_AUTHOR_DATE=authored or committed)
        subprocess.run(["git", "commit", "-q", "-m", subject], cwd=self.author, env=env,
                       check=True, capture_output=True)
        git(self.author, "push", "-q", "origin", "HEAD:main")
        git(self.author, "fetch", "-q", "origin")

    def test_daily_count_comes_from_the_main_branch_history(self):
        accept = "Add entry {} (auto-accepted, unverified) (#{})"
        self.commit_on_main(accept.format("2026-12-15-old-org", 1), "2026-12-17T02:59:59+00:00")
        self.commit_on_main(accept.format("2026-12-17-new-org", 2), "2026-12-17T03:00:01+00:00")
        self.commit_on_main("Mark verified: 2026-12-17-new-org", "2026-12-17T05:00:00+00:00")
        self.commit_on_main(accept.format("2026-12-18-late-org", 3), "2026-12-18T12:30:00+11:00")
        # Written today but dated long ago by its committer: the committer date decides.
        self.commit_on_main(accept.format("2026-12-01-back-dated", 4), "2026-12-01T00:00:00+00:00",
                            authored="2026-12-18T02:00:00+00:00")
        self.gh.update_base("main")
        now = datetime(2026, 12, 18, 3, 0, tzinfo=timezone.utc)
        since = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc)
        # ("base" is this test's own starting commit, made at the real time of the test run.)
        found = [subject for subject in self.gh.subjects_since("main", since) if subject != "base"]
        self.assertEqual(sorted(found), sorted([
            accept.format("2026-12-17-new-org", 2), "Mark verified: 2026-12-17-new-org",
            accept.format("2026-12-18-late-org", 3),
        ]))
        self.assertEqual(sweep.accepted_in_last_day(self.gh, "main", now), 2)

    def test_empty_history_counts_as_nothing_accepted(self):
        self.gh.update_base("main")
        now = datetime(2030, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(self.gh.subjects_since("main", now), [])
        self.assertEqual(sweep.accepted_in_last_day(self.gh, "main", now), 0)

    def test_file_name_that_was_on_main_before_is_recognised(self):
        path = f"entries/{GOOD_ID}.json"

        def add(repo):
            (repo / path).write_text("{}")

        def remove(repo):
            (repo / path).unlink()

        self.gh.update_base("main")
        self.assertFalse(self.gh.ever_existed("main", path))
        self.commit_on_main("add it", "2026-12-10T00:00:00+00:00", change=add)
        self.gh.update_base("main")
        self.assertTrue(self.gh.ever_existed("main", path))
        self.commit_on_main("remove it", "2026-12-11T00:00:00+00:00", change=remove)
        self.gh.update_base("main")
        self.assertTrue(self.gh.ever_existed("main", path), "a deleted file still counts")
        self.assertFalse(self.gh.ever_existed("main", "entries/2026-12-17-other-org.json"))
        # The name is taken literally, never as a pattern.
        self.assertFalse(self.gh.ever_existed("main", "entries/*.json"))
        self.assertFalse(self.gh.ever_existed("main", ":(glob)entries/**"))
        with self.assertRaises(GitHubError):
            self.gh.ever_existed("main --all", path)
        with self.assertRaises(GitHubError):
            self.gh.subjects_since("main --all", datetime(2026, 1, 1, tzinfo=timezone.utc))

    def test_lines_once_on_the_verified_list_are_remembered(self):
        other = "2026-12-16-other-org"

        def add(repo):
            (repo / "verified.txt").write_text(f"# verified\n{GOOD_ID}\n{other}\n")

        def remove(repo):
            (repo / "verified.txt").write_text(f"# verified\n{other}\n")

        self.gh.update_base("main")
        self.assertNotIn(GOOD_ID, self.gh.ever_listed("main", "verified.txt"))
        self.commit_on_main("Mark verified", "2026-12-10T00:00:00+00:00", change=add)
        self.commit_on_main("take one off by hand", "2026-12-11T00:00:00+00:00", change=remove)
        self.gh.update_base("main")
        self.assertNotIn(GOOD_ID, git(self.author, "show", "origin/main:verified.txt"))
        listed = self.gh.ever_listed("main", "verified.txt")
        self.assertIn(GOOD_ID, listed, "a line deleted since still counts")
        self.assertIn(other, listed)
        self.assertEqual(self.gh.ever_listed("main", "no-such-file.txt"), set())
        with self.assertRaises(GitHubError):
            self.gh.ever_listed("main --all", "verified.txt")

    def test_reading_a_normal_submission(self):
        content = json.dumps(good_entry()).encode()

        def prepare(repo):
            (repo / "entries" / f"{GOOD_ID}.json").write_bytes(content)

        sha = self.open_pull(7, prepare)
        self.gh.update_base("main")
        self.assertEqual(self.gh.fetch_pull(7), sha)
        changes = self.gh.changed_files("main", 7)
        self.assertEqual(changes, [("A", f"entries/{GOOD_ID}.json")])
        mode, kind, object_id = self.gh.tree_entry(7, changes[0][1])
        self.assertEqual((mode, kind), ("100644", "blob"))
        self.assertEqual(self.gh.blob_size(object_id), len(content))
        self.assertEqual(self.gh.blob(object_id), content)
        # Nothing from the pull request was checked out into the working folder.
        self.assertFalse((self.work / "entries" / f"{GOOD_ID}.json").exists())
        self.assertEqual(self.gh.current_branch(), "main")

    def test_pull_request_behind_main_only_shows_its_own_changes(self):
        def prepare(repo):
            (repo / "entries" / f"{GOOD_ID}.json").write_text("{}")

        self.open_pull(7, prepare)
        git(self.author, "checkout", "-q", "-B", "main", "origin/main")
        (self.author / "site.txt").write_text("newer change on main\n")
        git(self.author, "add", "-A")
        git(self.author, "commit", "-q", "-m", "main moves on")
        git(self.author, "push", "-q", "origin", "HEAD:main")
        self.gh.update_base("main")
        self.gh.fetch_pull(7)
        self.assertEqual(self.gh.changed_files("main", 7), [("A", f"entries/{GOOD_ID}.json")])

    def test_sneaky_changes_are_all_reported(self):
        def prepare(repo):
            (repo / "entries" / f"{GOOD_ID}.json").write_text("{}")
            (repo / "verified.txt").write_text(f"{GOOD_ID}\n")
            (repo / ".github" / "workflows").mkdir(parents=True)
            (repo / ".github" / "workflows" / "evil.yml").write_text("on: push\n")
            (repo / "entries" / "README.md").unlink()
            (repo / "entries" / "odd\nname.json").write_text("{}")

        self.open_pull(8, prepare)
        self.gh.update_base("main")
        self.gh.fetch_pull(8)
        changes = dict((path, status) for status, path in self.gh.changed_files("main", 8))
        self.assertEqual(changes, {
            f"entries/{GOOD_ID}.json": "A", "verified.txt": "M",
            ".github/workflows/evil.yml": "A", "entries/README.md": "D",
            "entries/odd\nname.json": "A",
        })
        self.assertIsNone(validate.ENTRY_PATH_RE.match("entries/odd\nname.json"))

    def test_rename_cannot_disguise_a_change(self):
        def prepare(repo):
            (repo / "entries" / "README.md").rename(repo / "entries" / f"{GOOD_ID}.json")

        self.open_pull(9, prepare)
        self.gh.update_base("main")
        self.gh.fetch_pull(9)
        statuses = sorted(status for status, _ in self.gh.changed_files("main", 9))
        self.assertEqual(statuses, ["A", "D"], "a rename must show as a delete plus an add")

    def test_symlink_and_program_files_are_recognised(self):
        def prepare(repo):
            os.symlink("../verified.txt", repo / "entries" / f"{GOOD_ID}.json")
            script = repo / "entries" / "2026-12-17-run-me.json"
            script.write_text("#!/bin/sh\n")
            script.chmod(0o755)

        self.open_pull(10, prepare)
        self.gh.update_base("main")
        self.gh.fetch_pull(10)
        self.assertEqual(self.gh.tree_entry(10, f"entries/{GOOD_ID}.json")[0], "120000")
        self.assertEqual(self.gh.tree_entry(10, "entries/2026-12-17-run-me.json")[0], "100755")
        self.assertIsNone(self.gh.tree_entry(10, "entries/not-there.json"))

    def test_unknown_pull_request_is_an_error(self):
        with self.assertRaises(GitHubError):
            self.gh.fetch_pull(999)

    def test_odd_object_ids_and_branch_names_are_refused(self):
        for bad in ("HEAD", "main; rm -rf /", "--help", ""):
            with self.assertRaises(GitHubError):
                self.gh.blob(bad)
            with self.assertRaises(GitHubError):
                self.gh.blob_size(bad)
        with self.assertRaises(GitHubError):
            self.gh.update_base("main --upload-pack=evil")

    def test_fast_forward_and_saving_the_verified_list(self):
        git(self.author, "checkout", "-q", "-B", "main", "origin/main")
        (self.author / "entries" / f"{GOOD_ID}.json").write_text(json.dumps(good_entry()))
        git(self.author, "add", "-A")
        git(self.author, "commit", "-q", "-m", "merged elsewhere")
        git(self.author, "push", "-q", "origin", "HEAD:main")

        self.gh.fast_forward("main")
        self.assertTrue((self.work / "entries" / f"{GOOD_ID}.json").is_file())

        (self.work / "verified.txt").write_text(f"# verified\n{GOOD_ID}\n")
        self.gh.commit_and_push("main", "verified.txt", f"Mark verified: {GOOD_ID}")
        git(self.author, "fetch", "-q", "origin")
        self.assertIn(GOOD_ID, git(self.author, "show", "origin/main:verified.txt"))
        log = git(self.author, "log", "-1", "--format=%an <%ae> %s", "origin/main")
        self.assertIn("github-actions[bot]", log)
        self.assertIn("Mark verified", log)

    def test_form_report_branch_is_pushed_and_then_seen(self):
        self.assertFalse(self.gh.branch_exists("form/issue-12"))
        (self.work / "entries" / f"{GOOD_ID}.json").write_text(json.dumps(good_entry()))
        self.gh.commit_and_push("form/issue-12", f"entries/{GOOD_ID}.json",
                                f"Report form: {GOOD_ID} (issue #12)")
        self.assertTrue(self.gh.branch_exists("form/issue-12"))
        self.assertFalse(self.gh.branch_exists("form/issue-13"))
        git(self.author, "fetch", "-q", "origin")
        self.assertIn("Sample Widgets", git(self.author, "show", f"origin/form/issue-12:entries/{GOOD_ID}.json"))
        self.assertNotIn(GOOD_ID, git(self.author, "ls-tree", "--name-only", "origin/main", "entries/"),
                         "main must be untouched")
        with self.assertRaises(GitHubError):
            self.gh.branch_exists("bad name")

    def test_an_edited_report_replaces_its_branch_unless_someone_else_pushed(self):
        branch, path = "form/issue-12", self.work / "entries" / f"{GOOD_ID}.json"
        start = git(self.work, "rev-parse", "HEAD").strip()
        def write(parent, replacing=""):
            git(self.work, "reset", "-q", "--hard", start)      # each run starts from main
            path.write_text(json.dumps(good_entry(parent=parent)))
            self.gh.commit_and_push(branch, f"entries/{GOOD_ID}.json", "Report form", replacing)
            return git(self.work, "rev-parse", "HEAD").strip()
        first = write("One")
        second = write("Two", replacing=first)
        git(self.author, "fetch", "-q", "origin")
        self.assertEqual(git(self.author, "rev-parse", f"origin/{branch}").strip(), second)
        self.assertEqual(git(self.author, "rev-list", "--count", f"{start}..origin/{branch}").strip(), "1")
        with self.assertRaises(GitHubError):
            write("Three", replacing=first)                     # the branch has moved on
        git(self.author, "fetch", "-q", "origin")
        self.assertEqual(git(self.author, "rev-parse", f"origin/{branch}").strip(), second)
        with self.assertRaises(GitHubError):
            write("Four", replacing="main")

    def test_interrupted_download_leftovers_are_removed(self):
        pack = self.work / ".git" / "objects" / "pack"
        pack.mkdir(parents=True, exist_ok=True)
        (pack / "tmp_pack_AbC123").write_bytes(b"half a download")
        (pack / "tmp_idx_XyZ").write_bytes(b"x")
        keep = pack / "pack-0000.pack"
        keep.write_bytes(b"real")
        self.gh.discard_partial_downloads()
        self.assertEqual(sorted(path.name for path in pack.iterdir() if path.name.startswith("tmp_")), [])
        self.assertTrue(keep.exists())

    def test_git_never_stops_to_ask_for_a_password(self):
        # A server that demands a login must make git fail straight away,
        # not sit waiting for someone to type a password.
        import http.server
        import threading
        import time

        class Locked(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="locked"')
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Locked)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        saved = {key: os.environ.get(key) for key in ("NO_PROXY", "no_proxy")}
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
                                 for k, v in saved.items()])
        git(self.work, "remote", "add", "locked",
            f"http://127.0.0.1:{server.server_address[1]}/repo.git")
        started = time.monotonic()
        with self.assertRaises(GitHubError) as caught:
            self.gh.git("fetch", "--quiet", "locked", seconds=30)
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn("terminal prompts disabled", str(caught.exception))


class PagedHistory(unittest.TestCase):
    """A pull request's history is read to the end, but not without limit."""

    def history_reader(self, lengths):
        asked = []

        class Paged(GitHub):
            def api(self, path, method="GET", body=None):
                asked.append(path)
                page = int(path.rsplit("page=", 1)[1])
                size = lengths[page - 1] if page <= len(lengths) else 100
                return [{"event": "renamed", "page": page}] * size

        return Paged("owner/tracker", Path(".")), asked

    def test_all_pages_are_read(self):
        gh, asked = self.history_reader([100, 100, 100, 40])
        self.assertEqual(len(gh.issue_events(7)), 340)
        self.assertEqual(len(asked), 4)
        self.assertTrue(asked[0].endswith("issues/7/events?per_page=100&page=1"))

    def test_short_history_takes_one_request(self):
        gh, asked = self.history_reader([3])
        self.assertEqual(len(gh.issue_events(7)), 3)
        self.assertEqual(len(asked), 1)

    def test_padded_history_stops_at_the_limit(self):
        gh, asked = self.history_reader([])
        self.assertEqual(len(gh.issue_events(7)), EVENT_PAGES * 100)
        self.assertEqual(len(asked), EVENT_PAGES)


class PagedFiles(unittest.TestCase):
    """Every file of a large pull request is listed, not only the first hundred."""

    def files_reader(self, lengths):
        asked = []

        class Paged(GitHub):
            def api(self, path, method="GET", body=None):
                asked.append(path)
                page = int(path.rsplit("page=", 1)[1])
                size = lengths[page - 1] if page <= len(lengths) else 100
                return [{"filename": f"entries/file-{page}-{index}.json", "status": "added"}
                        for index in range(size)]

        return Paged("owner/tracker", Path(".")), asked

    def test_every_page_of_a_large_pull_request_is_read(self):
        gh, asked = self.files_reader([100, 100, 23])
        self.assertEqual(len(gh.pull_files(1)), 223)
        self.assertEqual(len(asked), 3)
        self.assertTrue(asked[0].endswith("pulls/1/files?per_page=100&page=1"))

    def test_small_pull_request_takes_one_request(self):
        gh, asked = self.files_reader([1])
        self.assertEqual(len(gh.pull_files(1)), 1)
        self.assertEqual(len(asked), 1)

    def test_file_list_stops_at_the_limit(self):
        gh, asked = self.files_reader([])
        self.assertEqual(len(gh.pull_files(1)), FILE_PAGES * 100)
        self.assertEqual(len(asked), FILE_PAGES)


class TimeLimits(unittest.TestCase):
    def test_command_over_its_limit_is_stopped_with_its_helpers(self):
        import os
        import time
        folder = Path(tempfile.mkdtemp(prefix="tracker-limit-"))
        self.addCleanup(shutil.rmtree, folder, True)
        script = "sleep 300 & echo $! > helper.pid; wait"
        started = time.monotonic()
        with self.assertRaises(GitHubError) as caught:
            run_limited(["sh", "-c", script], folder, 1)
        self.assertLess(time.monotonic() - started, 10)
        self.assertIn("took longer than 1 seconds", str(caught.exception))
        helper = int((folder / "helper.pid").read_text().strip())
        for _ in range(50):
            try:
                os.kill(helper, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            self.fail("the helper program was left running")

    def test_command_within_its_limit_returns_its_output(self):
        code, output, errors = run_limited(["sh", "-c", "cat; echo err >&2; exit 3"],
                                           Path("."), 10, data=b"hello")
        self.assertEqual((code, output, errors), (3, b"hello", b"err\n"))


if __name__ == "__main__":
    unittest.main()
