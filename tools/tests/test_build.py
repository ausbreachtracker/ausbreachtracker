import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tracker import build, sitecheck

from .helpers import GOOD_ID, NOW, FakeChecker, good_entry, make_root, write_entry

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "PATH": os.environ["PATH"]}


def commit_all(root, subject, when, init=False):
    """Commit everything in a throwaway tracker, dated as given."""
    env = dict(GIT_ENV, GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
    commands = ([["git", "init", "-q", "-b", "main"]] if init else []) + [
        ["git", "add", "-A"], ["git", "commit", "-q", "--allow-empty", "-m", subject]]
    for command in commands:
        subprocess.run(command, cwd=root, env=env, check=True, capture_output=True)


def shallow_copy(case):
    """A copy of the test's tracker that holds only its newest commit."""
    copy = Path(tempfile.mkdtemp(prefix="tracker-shallow-")) / "copy"
    case.addCleanup(shutil.rmtree, copy.parent, True)
    subprocess.run(["git", "clone", "-q", "--depth", "1", case.root.as_uri(), str(copy)],
                   env=GIT_ENV, check=True, capture_output=True)
    return copy


class BuildFixture(unittest.TestCase):
    """A throwaway tracker to build, shared by the test classes below."""

    def setUp(self):
        self.root = make_root()
        self.out = self.root / "_site"
        self.checker = FakeChecker()
        self.addCleanup(shutil.rmtree, self.root, True)

    def build(self, repo="owner/tracker", branch="main"):
        result = build.build(self.root, self.out, repo, NOW, branch=branch, checker=self.checker)
        data = json.loads((self.out / "data.json").read_text(encoding="utf-8"))
        return result, data

    def set_advice(self, link):
        """Change the advice link in the throwaway tracker's settings. None takes it out."""
        path = self.root / "config" / "settings.json"
        settings = json.loads(path.read_text(encoding="utf-8"))
        if link is None:
            settings["site"].pop("advice_link", None)
        else:
            settings["site"]["advice_link"] = link
        path.write_text(json.dumps(settings), encoding="utf-8")


class BuildCase(BuildFixture):
    def test_empty_tracker_builds(self):
        _, data = self.build()
        self.assertEqual(data["entries"], [])
        self.assertEqual(data["site"]["repo_url"], "https://github.com/owner/tracker")
        self.assertTrue((self.out / "index.html").is_file())
        self.assertTrue((self.out / "app.js").is_file())
        self.assertIn("retail", data["sectors"])

    def test_everything_is_unverified_unless_listed(self):
        write_entry(self.root, GOOD_ID, good_entry())
        write_entry(self.root, "2026-12-16-other-org",
                    good_entry(organisation="Other Org", disclosed="2026-12-16",
                               sources=["https://www.abc.net.au/news/other/2"]))
        (self.root / "verified.txt").write_text("# checked\n2026-12-16-other-org\n", encoding="utf-8")
        _, data = self.build()
        status = {entry["id"]: entry["status"] for entry in data["entries"]}
        self.assertEqual(status, {GOOD_ID: "unverified", "2026-12-16-other-org": "verified"})

    def test_free_text_summary_is_withheld_until_verified(self):
        write_entry(self.root, GOOD_ID, good_entry(summary="Names and emails were taken."))
        _, data = self.build()
        self.assertEqual(data["entries"][0]["summary"], "")
        self.assertNotIn("Names and emails were taken", (self.out / "data.json").read_text())
        (self.root / "verified.txt").write_text(GOOD_ID + "\n", encoding="utf-8")
        _, data = self.build()
        self.assertEqual(data["entries"][0]["summary"], "Names and emails were taken.")

    def test_newest_first_order(self):
        def add(entry_id, disclosed, name):
            write_entry(self.root, entry_id, good_entry(
                organisation=name, disclosed=disclosed,
                sources=[f"https://www.abc.net.au/news/{entry_id}"]))
        add("2026-12-15-alpha", "2026-12-15", "Alpha")
        add("2026-12-17-bravo", "2026-12-17", "Bravo")
        add("2026-12-17-charlie", "2026-12-17T09:00+11:00", "Charlie")
        add("2026-12-17-delta", "2026-12-17T15:30+11:00", "Delta")
        add("2026-12-16-echo", "2026-12-16T23:00+08:00", "Echo")
        _, data = self.build()
        self.assertEqual([entry["organisation"] for entry in data["entries"]],
                         ["Delta", "Charlie", "Bravo", "Echo", "Alpha"])

    def test_order_goes_by_the_disclosed_date_not_the_date_the_breach_happened(self):
        def add(entry_id, disclosed, occurred, name):
            write_entry(self.root, entry_id, good_entry(
                organisation=name, disclosed=disclosed, occurred=occurred,
                sources=[f"https://www.abc.net.au/news/{entry_id}"]))
        add("2026-12-10-old-breach-told-late", "2026-12-10", "2026-03-01", "Old Breach Told Late")
        add("2026-12-05-new-breach-told-early", "2026-12-05", "2026-12-04", "New Breach Told Early")
        _, data = self.build()
        self.assertEqual([entry["organisation"] for entry in data["entries"]],
                         ["Old Breach Told Late", "New Breach Told Early"])

    def test_breach_date_and_what_kind_of_date_it_is_reach_the_page(self):
        write_entry(self.root, GOOD_ID, good_entry(occurred="2026-12-09", occurred_is="found"))
        _, data = self.build()
        self.assertEqual(data["entries"][0]["occurred"], "2026-12-09")
        self.assertEqual(data["entries"][0]["occurred_is"], "found")

    def test_bad_entry_is_left_out_and_reported(self):
        write_entry(self.root, GOOD_ID, good_entry())
        write_entry(self.root, "2026-12-16-bad-org",
                    good_entry(organisation="<script>alert(1)</script>", disclosed="2026-12-16"))
        (self.root / "entries" / "notes.txt").write_text("hello", encoding="utf-8")
        (self.root / "entries" / "2026-12-14-broken.json").write_text("{oops", encoding="utf-8")
        result, data = self.build()
        self.assertEqual([entry["id"] for entry in data["entries"]], [GOOD_ID])
        self.assertEqual(sorted(result["problems"]),
                         ["2026-12-14-broken.json", "2026-12-16-bad-org.json", "notes.txt"])
        self.assertNotIn("<script>", (self.out / "data.json").read_text())

    def test_entry_with_non_https_link_never_reaches_the_site(self):
        write_entry(self.root, GOOD_ID, good_entry(sources=["javascript:alert(1)"]))
        _, data = self.build()
        self.assertEqual(data["entries"], [])

    def test_untrusted_but_valid_link_is_kept_for_human_merged_entries(self):
        write_entry(self.root, GOOD_ID, good_entry(sources=["https://www.example.org/notice"]))
        _, data = self.build()
        self.assertEqual(data["entries"][0]["sources"],
                         [{"url": "https://www.example.org/notice", "site": "example.org"}])

    def test_odd_repo_name_gives_no_link(self):
        _, data = self.build(repo="not a repo")
        self.assertEqual(data["site"]["repo_url"], "")

    def test_branch_name_is_passed_to_the_page_for_its_links(self):
        _, data = self.build()
        self.assertEqual(data["site"]["branch"], "main")

    def test_odd_or_missing_branch_name_gives_no_branch(self):
        for branch in ("", "main; rm -rf /", "a b", "x" * 300, "main\n"):
            _, data = self.build(branch=branch)
            self.assertEqual(data["site"]["branch"], "", repr(branch))

    def test_branch_is_worked_out_from_git_when_not_given(self):
        import subprocess
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
               "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
               "PATH": __import__("os").environ["PATH"]}
        for command in (["git", "init", "-q", "-b", "trunk"], ["git", "add", "-A"],
                        ["git", "commit", "-q", "-m", "start"]):
            subprocess.run(command, cwd=self.root, env=env, check=True, capture_output=True)
        _, data = self.build(branch=None)
        self.assertEqual(data["site"]["branch"], "trunk")
        # A checkout that is not on any branch gives no name rather than a wrong one.
        subprocess.run(["git", "checkout", "-q", "--detach"], cwd=self.root, env=env,
                       check=True, capture_output=True)
        _, data = self.build(branch=None)
        self.assertEqual(data["site"]["branch"], "")

    def test_added_times_come_from_history_and_are_left_off_when_it_is_partial(self):
        other_id = "2026-12-16-other-co"
        other = good_entry(organisation="Other Co", disclosed="2026-12-16",
                           sources=["https://www.abc.net.au/news/2026-12-16/other-co-breach/2"])
        first, second = "2026-12-16T01:00:00+00:00", "2026-12-17T02:30:00+00:00"
        commit_all(self.root, "start", first, init=True)
        write_entry(self.root, other_id, other)
        commit_all(self.root, "one report", first)
        write_entry(self.root, GOOD_ID, good_entry())
        commit_all(self.root, "another report", second)

        self.assertFalse(build.history_is_partial(self.root))
        _, data = self.build()
        self.assertEqual({entry["id"]: entry["added"] for entry in data["entries"]},
                         {other_id: first, GOOD_ID: second})

        # A copy holding only the newest commit: git would call both files new in it.
        copy = shallow_copy(self)
        self.assertTrue(build.history_is_partial(copy))
        self.assertEqual(build.added_times(copy), {})
        build.build(copy, copy / "_site", "owner/tracker", NOW, branch="main", checker=self.checker)
        data = json.loads((copy / "_site" / "data.json").read_text(encoding="utf-8"))
        self.assertEqual([entry["added"] for entry in data["entries"]], ["", ""])

    def test_links_to_other_files_are_never_published(self):
        import os
        secret = self.root / "outside.txt"
        secret.write_text("TOP-SECRET-VALUE", encoding="utf-8")
        hidden = self.root / "private"
        hidden.mkdir()
        (hidden / "notes.txt").write_text("TOP-SECRET-VALUE", encoding="utf-8")
        os.symlink(secret, self.root / "site" / "leak.txt")
        os.symlink("../outside.txt", self.root / "site" / "fonts" / "leak2.woff2")
        os.symlink(hidden, self.root / "site" / "extras")
        result, _ = self.build()
        self.assertEqual(result["links_left_out"],
                         ["site/extras", "site/fonts/leak2.woff2", "site/leak.txt"])
        published = [path for path in self.out.rglob("*") if path.is_file() or path.is_symlink()]
        self.assertTrue(published)
        for path in published:
            self.assertFalse(path.is_symlink(), path)
            self.assertNotIn(b"TOP-SECRET-VALUE", path.read_bytes(), path)
        self.assertFalse((self.out / "leak.txt").exists())
        self.assertFalse((self.out / "extras").exists())
        self.assertTrue((self.out / "index.html").is_file(), "ordinary files are still published")

    def test_site_folder_swapped_for_a_link_stops_the_build(self):
        import os
        elsewhere = self.root / "elsewhere"
        shutil.move(self.root / "site", elsewhere)
        os.symlink(elsewhere, self.root / "site")
        with self.assertRaises(ValueError):
            build.build(self.root, self.out, "owner/tracker", NOW, branch="main",
                        checker=self.checker)
        self.assertFalse(self.out.exists())

    def test_rebuild_replaces_old_output(self):
        self.build()
        (self.out / "stale.txt").write_text("old", encoding="utf-8")
        self.build()
        self.assertFalse((self.out / "stale.txt").exists())

    def test_headers_file_for_cloudflare_is_published_and_matches_the_page(self):
        import re
        self.build()
        headers = (self.out / "_headers").read_text(encoding="utf-8")
        page = (self.out / "index.html").read_text(encoding="utf-8")
        in_page = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1)
        sent = re.search(r"^\s+Content-Security-Policy: (.+)$", headers, re.M).group(1)
        # The header carries the page's own rules, plus the one rule that only
        # works as a real header: no other website may show this one in a frame.
        self.assertEqual(sent, in_page + "; frame-ancestors 'none'")
        referrer = re.search(r'<meta name="referrer" content="([^"]+)"', page).group(1)
        self.assertIn(f"\n  Referrer-Policy: {referrer}\n", headers)
        self.assertTrue(headers.startswith("/*\n"), "the rules must apply to every file")


class SafetyCheck(BuildFixture):
    """Links are only published once both safety services have cleared them."""

    BAD = "https://bad.example.com/notice"
    GOOD = good_entry()["sources"][0]

    def test_every_published_link_was_looked_up(self):
        write_entry(self.root, GOOD_ID, good_entry(sources=[self.GOOD, "https://www.example.org/b"]))
        self.set_advice({"label": "Advice", "url": "https://advice.example.net/help"})
        _, data = self.build()
        self.assertEqual(sorted(self.checker.asked),
                         ["advice.example.net", "www.abc.net.au", "www.example.org"])
        self.assertEqual(len(data["entries"][0]["sources"]), 2)

    def test_link_to_a_listed_website_is_left_out_and_reported(self):
        write_entry(self.root, GOOD_ID, good_entry(sources=[self.GOOD, self.BAD]))
        self.checker.verdicts["bad.example.com"] = "flagged"
        result, data = self.build()
        self.assertEqual([source["url"] for source in data["entries"][0]["sources"]], [self.GOOD])
        self.assertNotIn("bad.example.com", (self.out / "data.json").read_text())
        self.assertEqual(result["withheld"], {GOOD_ID: {
            "reasons": ["a safety service lists `bad.example.com` as a harmful website"],
            "entry_left_out": False}})

    def test_entry_whose_only_link_is_listed_is_not_published(self):
        write_entry(self.root, GOOD_ID, good_entry(sources=[self.BAD]))
        self.checker.verdicts["bad.example.com"] = "flagged"
        result, data = self.build()
        self.assertEqual(data["entries"], [])
        self.assertTrue(result["withheld"][GOOD_ID]["entry_left_out"])
        self.assertNotIn("Sample Widgets", (self.out / "data.json").read_text())

    def test_link_that_could_not_be_checked_is_held_back(self):
        write_entry(self.root, GOOD_ID, good_entry(sources=[self.GOOD, "https://odd.example.com/x"]))
        self.checker.verdicts["odd.example.com"] = "unchecked"
        result, data = self.build()
        self.assertEqual([source["url"] for source in data["entries"][0]["sources"]], [self.GOOD])
        self.assertEqual(result["withheld"][GOOD_ID]["reasons"],
                         ["the safety check on `odd.example.com` could not be completed"])

    def test_a_verified_entry_gets_no_special_treatment(self):
        write_entry(self.root, GOOD_ID, good_entry(sources=[self.BAD]))
        (self.root / "verified.txt").write_text(GOOD_ID + "\n", encoding="utf-8")
        self.checker.verdicts["bad.example.com"] = "flagged"
        _, data = self.build()
        self.assertEqual(data["entries"], [])

    def test_service_not_working_stops_the_build_and_keeps_the_old_site(self):
        write_entry(self.root, GOOD_ID, good_entry())
        self.build()
        before = (self.out / "data.json").read_text(encoding="utf-8")
        write_entry(self.root, "2026-12-16-other-org",
                    good_entry(organisation="Other Org", disclosed="2026-12-16",
                               sources=["https://www.abc.net.au/news/other/2"]))
        self.checker.not_working = ["Quad9 gave no usable answer (no answer in time)"]
        with self.assertRaises(sitecheck.NotWorking) as stopped:
            self.build()
        self.assertEqual(stopped.exception.problems, self.checker.not_working)
        self.assertEqual((self.out / "data.json").read_text(encoding="utf-8"), before,
                         "the site that was already built must be left untouched")

    def test_services_are_tested_even_when_there_is_nothing_to_look_up(self):
        self.set_advice(None)
        self.build()
        self.assertEqual(self.checker.tested, 1)
        self.assertEqual(self.checker.asked, [])
        self.checker.not_working = ["Cloudflare did not refuse its own test name"]
        with self.assertRaises(sitecheck.NotWorking):
            self.build()

    def test_service_that_stops_part_of_the_way_stops_the_build(self):
        write_entry(self.root, GOOD_ID, good_entry())
        checker = self.checker

        class StopsAfterFirstQuestion(FakeChecker):
            def verdict(self, host):
                checker.not_working = ["Quad9 gave no usable answer (curl stopped with code 28)"]
                return "unchecked"

            def confirm_working(self):
                return []

            def problems(self):
                return list(checker.not_working)

        self.checker = StopsAfterFirstQuestion()
        with self.assertRaises(sitecheck.NotWorking):
            self.build()
        self.assertFalse(self.out.exists(), "nothing may be written when a service stopped")


class AdviceLink(BuildFixture):
    """The one link to advice for people caught in a breach."""

    LINK = {"label": "Protecting Your Personal Information",
            "url": "https://advice.example.net/after-a-breach"}

    def test_advice_link_reaches_the_page_after_a_safety_look_up(self):
        self.set_advice(self.LINK)
        result, data = self.build()
        self.assertEqual(data["site"]["advice"], self.LINK)
        self.assertIn("advice.example.net", self.checker.asked)
        self.assertEqual(result["advice_problem"], "")

    def test_shipped_settings_carry_a_usable_advice_link(self):
        _, data = self.build()
        self.assertTrue(data["site"]["advice"]["url"].startswith("https://"))
        self.assertTrue(data["site"]["advice"]["label"])

    def test_advice_link_on_a_listed_website_is_left_out_and_reported(self):
        self.set_advice(self.LINK)
        self.checker.verdicts["advice.example.net"] = "flagged"
        result, data = self.build()
        self.assertIsNone(data["site"]["advice"])
        self.assertIn("advice.example.net", result["advice_problem"])
        self.assertNotIn("advice.example.net", (self.out / "data.json").read_text())

    def test_advice_link_that_could_not_be_checked_is_left_out(self):
        self.set_advice(self.LINK)
        self.checker.verdicts["advice.example.net"] = "unchecked"
        result, data = self.build()
        self.assertIsNone(data["site"]["advice"])
        self.assertIn("could not be completed", result["advice_problem"])

    def test_odd_advice_links_are_left_out(self):
        for link in ({"label": "Advice", "url": "http://advice.example.net/x"},
                     {"label": "Advice", "url": "javascript:alert(1)"},
                     {"label": "<b>Advice</b>", "url": self.LINK["url"]},
                     {"label": "", "url": self.LINK["url"]},
                     {"url": self.LINK["url"]}, "https://advice.example.net/x", ["x"], 5):
            self.set_advice(link)
            result, data = self.build()
            self.assertIsNone(data["site"]["advice"], repr(link))
            self.assertTrue(result["advice_problem"], repr(link))

    def test_no_advice_link_is_fine(self):
        self.set_advice(None)
        result, data = self.build()
        self.assertIsNone(data["site"]["advice"])
        self.assertEqual(result["advice_problem"], "")


class Notices(BuildFixture):
    """The wording of an organisation's notice, added by a maintainer."""

    TEXT = "Dear customer,\n\nWe are writing to tell you about a security incident.\n\n[name removed]"

    def setUp(self):
        super().setUp()
        write_entry(self.root, GOOD_ID, good_entry())

    def verify(self):
        (self.root / "verified.txt").write_text(GOOD_ID + "\n", encoding="utf-8")

    def notice(self, name, text):
        folder = self.root / "notices"
        folder.mkdir(exist_ok=True)
        (folder / name).write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))

    def test_notice_is_only_shown_once_a_person_has_checked_the_entry(self):
        self.notice(f"{GOOD_ID}.txt", self.TEXT)
        _, data = self.build()
        self.assertEqual(data["entries"][0]["notice"], "")
        self.assertNotIn("security incident", (self.out / "data.json").read_text())
        self.verify()
        result, data = self.build()
        self.assertEqual(data["entries"][0]["notice"], self.TEXT)
        self.assertEqual(result["notice_problems"], {})

    def test_notice_holding_an_email_address_or_a_link_never_reaches_the_page(self):
        self.verify()
        for text in ("Write to help@example.com for more.", "See https://example.com/notice",
                     "See www.example.com", "Visit example.com.au today"):
            self.notice(f"{GOOD_ID}.txt", text)
            result, data = self.build()
            self.assertEqual(data["entries"][0]["notice"], "", text)
            self.assertIn(f"{GOOD_ID}.txt", result["notice_problems"], text)
            self.assertNotIn("example.com", (self.out / "data.json").read_text(), text)

    def test_odd_notice_files_are_left_out_and_reported(self):
        self.verify()
        self.notice("2026-12-01-no-such-entry.txt", self.TEXT)
        self.notice("Notes.txt", self.TEXT)
        self.notice(f"{GOOD_ID}.md", self.TEXT)
        result, data = self.build()
        self.assertEqual(sorted(result["notice_problems"]),
                         ["2026-12-01-no-such-entry.txt", f"{GOOD_ID}.md", "Notes.txt"])
        self.assertEqual(data["entries"][0]["notice"], "")
        for bad in (b"", b"   \n", b"\xff\xfe", b"x" * 6001,
                    "hidden\u202etext".encode("utf-8"), b"bell\x07"):
            self.notice(f"{GOOD_ID}.txt", bad)
            result, data = self.build()
            self.assertIn(f"{GOOD_ID}.txt", result["notice_problems"], repr(bad[:12]))
            self.assertEqual(data["entries"][0]["notice"], "")


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.root = make_root()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.real = sitecheck.Checker
        self.addCleanup(setattr, sitecheck, "Checker", self.real)

    def run_main(self, checker):
        import contextlib
        import io
        sitecheck.Checker = lambda: checker
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            code = build.main(["--root", str(self.root), "--repo", "owner/tracker",
                               "--branch", "main"])
        return code, printed.getvalue()

    def test_report_names_links_and_entries_left_out(self):
        write_entry(self.root, GOOD_ID, good_entry(sources=["https://bad.example.com/notice"]))
        checker = FakeChecker()
        checker.verdicts["bad.example.com"] = "flagged"
        code, printed = self.run_main(checker)
        self.assertEqual(code, 0)
        self.assertIn("0 entries published", printed)
        self.assertIn("Both safety services answered and passed their own test.", printed)
        self.assertIn(f"- ENTRY LEFT OUT `entries/{GOOD_ID}.json`: a safety service lists "
                      "`bad.example.com` as a harmful website. None of its links could be "
                      "published.", printed)

    def test_report_names_a_notice_left_out(self):
        write_entry(self.root, GOOD_ID, good_entry())
        (self.root / "notices").mkdir()
        (self.root / "notices" / f"{GOOD_ID}.txt").write_text("Write to help@example.com")
        code, printed = self.run_main(FakeChecker())
        self.assertEqual(code, 0)
        self.assertIn(f"- NOTICE LEFT OUT `notices/{GOOD_ID}.txt`: The notice contains an @ sign.",
                      printed)

    def test_report_says_when_added_times_are_left_off(self):
        write_entry(self.root, GOOD_ID, good_entry())
        commit_all(self.root, "start", "2026-12-17T02:30:00+00:00", init=True)
        code, printed = self.run_main(FakeChecker())
        self.assertEqual(code, 0)
        self.assertNotIn("only part of its history", printed)
        self.root = shallow_copy(self)
        code, printed = self.run_main(FakeChecker())
        self.assertEqual(code, 0)
        self.assertIn('"Added" times are left off the page', printed)

    def test_report_says_when_the_feed_and_sitemap_are_left_out(self):
        path = self.root / "config" / "settings.json"
        settings = json.loads(path.read_text(encoding="utf-8"))
        settings["site"]["url"] = "http://example.com/"
        path.write_text(json.dumps(settings), encoding="utf-8")
        code, printed = self.run_main(FakeChecker())
        self.assertEqual(code, 0)
        self.assertIn("- FEED, SITEMAP AND LINK PREVIEWS LEFT OUT: the site `url` in "
                      "settings.json must be a plain https address ending in /.", printed)

    def test_service_not_working_ends_with_an_error_and_writes_nothing(self):
        checker = FakeChecker()
        checker.not_working = ["Quad9 gave no usable answer (no answer in time)"]
        code, printed = self.run_main(checker)
        self.assertEqual(code, 1, "the job must fail so that nothing is published")
        self.assertIn("STOPPED. Nothing was published", printed)
        self.assertIn("- Quad9 gave no usable answer (no answer in time).", printed)
        self.assertFalse((self.root / "_site").exists())


if __name__ == "__main__":
    unittest.main()
