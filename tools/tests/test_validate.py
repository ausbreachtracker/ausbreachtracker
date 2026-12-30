import json
import shutil
import unittest
from datetime import datetime, timezone

from tracker import validate

from .helpers import GOOD_ID, NOW, REPO_ROOT, good_entry, make_root

SETTINGS = validate.load_settings(REPO_ROOT)
TRUSTED = validate.load_trusted(REPO_ROOT)


def messages(findings):
    return " | ".join(finding.message for finding in findings)


class EntryForm(unittest.TestCase):
    def check(self, entry_id=GOOD_ID, **changes):
        return validate.check_entry(good_entry(**changes), entry_id, SETTINGS, NOW)

    def test_good_entry_passes(self):
        self.assertEqual(self.check(), [])

    def test_optional_fields_can_be_left_out(self):
        entry = {key: value for key, value in good_entry().items()
                 if key in validate.REQUIRED_FIELDS}
        self.assertEqual(validate.check_entry(entry, GOOD_ID, SETTINGS, NOW), [])

    def test_time_with_zone_is_accepted(self):
        self.assertEqual(self.check(disclosed="2026-12-17T14:30+11:00"), [])
        self.assertEqual(self.check(disclosed="2026-12-17T03:30:00Z"), [])

    def test_time_without_zone_is_rejected(self):
        self.assertIn("disclosed date", messages(self.check(disclosed="2026-12-17T14:30")))

    def test_impossible_dates_are_rejected(self):
        for value in ("2026-13-01", "2026-02-30", "17/12/2026", "2026-12-17T25:00+11:00",
                      "2026-12-17T10:00+19:00", 20261217, None):
            self.assertTrue(self.check(disclosed=value), value)

    def test_future_date_is_rejected(self):
        self.assertIn("future", messages(self.check(
            "2026-12-25-sample-widgets", disclosed="2026-12-25")))
        self.assertIn("future", messages(self.check(
            "2026-12-18-sample-widgets", disclosed="2026-12-18T09:00+00:00")))

    def test_today_in_australia_is_not_the_future(self):
        # NOW is 18 Dec 03:00 UTC, which is already the afternoon of the 18th in Sydney.
        self.assertEqual(self.check("2026-12-18-sample-widgets", disclosed="2026-12-18"), [])

    def test_very_old_date_is_rejected(self):
        self.assertTrue(self.check("1999-01-01-sample-widgets", disclosed="1999-01-01"))

    def test_updated_is_a_date_from_the_disclosed_date_to_today(self):
        for value in ("", "2026-12-17", "2026-12-18"):
            self.assertEqual(self.check(updated=value), [], value)
        self.assertIn("future", messages(self.check(updated="2026-12-19")))
        self.assertIn("earlier than the disclosed date", messages(self.check(updated="2026-12-16")))
        for value in ("2026-02-30", "18/12/2026", "2026-12-18T09:00+11:00", 20261218, ["2026-12-18"]):
            self.assertIn("updated date must look like", messages(self.check(updated=value)), repr(value))

    def test_occurred_must_not_be_after_disclosed(self):
        self.assertEqual(self.check(occurred="2026-12-01"), [])
        self.assertIn("later", messages(self.check(occurred="2026-12-18")))
        self.assertTrue(self.check(occurred="last week"))

    def test_occurred_is_says_what_kind_of_date_it_is(self):
        for value in ("", "about", "found"):
            self.assertEqual(self.check(occurred="2026-12-01", occurred_is=value), [], value)
        for value in ("roughly", "About", "found ", ["found"], {"is": "found"}, 1, True):
            self.assertIn("occurred_is", messages(self.check(
                occurred="2026-12-01", occurred_is=value)), repr(value))

    def test_occurred_is_needs_an_occurred_date(self):
        self.assertIn("no occurred date", messages(self.check(occurred_is="found")))
        self.assertIn("no occurred date", messages(self.check(occurred="", occurred_is="about")))

    def test_unknown_sector_is_rejected(self):
        self.assertIn("sector", messages(self.check(sector="banking")))
        self.assertIn("sector", messages(self.check(sector=["retail"])))

    def test_unknown_field_is_rejected_without_echoing_odd_names(self):
        entry = good_entry()
        entry["status"] = "verified"
        entry["<b>@someone</b>"] = "x"
        text = messages(validate.check_entry(entry, GOOD_ID, SETTINGS, NOW))
        self.assertIn("`status`", text)
        self.assertNotIn("someone", text)

    def test_hostile_names_are_rejected_and_never_echoed(self):
        hostile = [
            "<script>alert(1)</script>", "Acme [click](https://evil.example)",
            "@example-owner please look", "Acme https://evil.example", "Acme\nCorp",
            " Acme", "Acme  Corp", "A", "", "x" * 81, "Acme/evil", "Acme: evil",
            "Аcme",  # first letter is Cyrillic
            {"name": "Acme"},
        ]
        for value in hostile:
            findings = self.check(organisation=value)
            self.assertTrue(findings, repr(value))
            if isinstance(value, str) and len(value) > 3:
                self.assertNotIn(value.strip(), messages(findings))

    def test_real_world_style_names_pass(self):
        names = {
            "kikki.K": "kikki-k", "Dan Murphy's": "dan-murphys", "4WD Supacentre": "4wd-supacentre",
            "Example Brothers & Co": "example-brothers-co", "nib": "nib",
            "Attorney-General's Department": "attorney-generals-department",
            "Nestlé Australia": "nestle-australia", "realestate.com.au": "realestate-com-au",
        }
        for name, slug in names.items():
            self.assertEqual(validate.slugify(name), slug)
            self.assertEqual(self.check(f"2026-12-17-{slug}", organisation=name), [], name)

    def test_file_name_must_match_entry(self):
        text = messages(self.check("2026-12-17-something-else"))
        self.assertIn("`2026-12-17-sample-widgets.json`", text)
        self.assertTrue(self.check("2026-12-16-sample-widgets"))
        self.assertTrue(self.check("Sample-Widgets"))

    def test_data_exposed_uses_fixed_list(self):
        self.assertTrue(self.check(data_exposed=["names", "secrets of the universe"]))
        self.assertTrue(self.check(data_exposed=["names", "names"]))
        self.assertTrue(self.check(data_exposed="names"))
        self.assertEqual(self.check(data_exposed=[]), [])

    def test_summary_rules(self):
        self.assertEqual(self.check(summary="Customer names and emails were taken."), [])
        self.assertEqual(self.check(summary="x" * 600), [])
        for value in ("See https://evil.example for more", "visit evil.com now",
                      "<img src=x onerror=alert(1)>", "line one\nline two",
                      "[link](x)", "x" * 601, "@someone look", 5):
            self.assertTrue(self.check(summary=value), repr(value))

    def test_sources_rules(self):
        four = [f"https://www.abc.net.au/{n}" for n in "abcd"]
        self.assertEqual(self.check(sources=four), [])
        bad_lists = [
            [], "https://www.abc.net.au/a", ["https://www.abc.net.au/a"] * 2,
            four + ["https://www.abc.net.au/e"],
            [42],
        ]
        for value in bad_lists:
            self.assertTrue(self.check(sources=value), repr(value))


class Links(unittest.TestCase):
    def test_bad_links_are_rejected(self):
        bad = [
            "http://www.abc.net.au/news/x", "ftp://www.abc.net.au/x", "javascript:alert(1)",
            "https://user:pass@www.abc.net.au/x", "https://www.abc.net.au:8443/x",
            "https://203.0.113.5/x", "https://[2001:db8::1]/x", "https://localhost/x",
            "https://xn--bc-oia.net.au/x", "https://www.abc.net.au/x#frag",
            "https://www.abc.net.au/a b", "https://www.abc.net.au/<script>",
            "https://www.abc.net.au\\@evil.example/x", "https://evil.example\\.abc.net.au/x",
            "https://www.abc.net.au/" + "a" * 300, "", None, "https:///x",
            "https://www.abc.net.au/x\u202e",
            "https://www.abc.net.au/@someone", "https://www.abc.net.au/news/x?by=@someone",
        ]
        for url in bad:
            host, problems = validate.check_url(url)
            self.assertIsNone(host, repr(url))
            self.assertTrue(problems, repr(url))

    def test_good_link_gives_host(self):
        host, problems = validate.check_url("https://WWW.ABC.net.au/news/2026-12-17/x/1?utm=1")
        self.assertEqual((host, problems), ("www.abc.net.au", []))

    def test_trusted_matching_is_exact_or_subdomain(self):
        self.assertTrue(validate.is_trusted("abc.net.au", TRUSTED))
        self.assertTrue(validate.is_trusted("www.abc.net.au", TRUSTED))
        for host in ("abc.net.au.evil.example", "evilabc.net.au", "abc.net.au-evil.example",
                     "net.au", "au"):
            self.assertFalse(validate.is_trusted(host, TRUSTED), host)

    def test_untrusted_source_needs_review(self):
        entry = good_entry(sources=["https://blog.example.com/post"])
        self.assertEqual(validate.check_entry(entry, GOOD_ID, SETTINGS, NOW), [])
        findings = validate.check_trusted_sources(entry, TRUSTED)
        self.assertEqual([finding.kind for finding in findings], [validate.REVIEW])
        self.assertEqual(validate.check_trusted_sources(good_entry(), TRUSTED), [])

    def test_entry_that_lists_no_data_needs_review(self):
        left_out = {key: value for key, value in good_entry().items() if key != "data_exposed"}
        for entry in (good_entry(data_exposed=[]), good_entry(data_exposed=None), left_out):
            self.assertEqual(validate.check_entry(entry, GOOD_ID, SETTINGS, NOW), [])
            findings = validate.check_data_listed(entry)
            self.assertEqual([finding.kind for finding in findings], [validate.REVIEW])
        self.assertEqual(validate.check_data_listed(good_entry()), [])
        self.assertEqual(validate.check_data_listed(good_entry(data_exposed=["other"])), [])

    def test_name_with_a_listed_word_needs_review(self):
        # Made-up words stand in for the real list.
        crude = ["zorp", "blarg fnord"]
        held = (good_entry(organisation="Zorp Widgets"), good_entry(parent="The ZORP Group"),
                good_entry(third_party="Blarg-Fnord Ltd"), good_entry(organisation="Zörp's"))
        for entry in held:
            entry_id = validate.expected_id(entry)
            self.assertEqual(validate.check_entry(entry, entry_id, SETTINGS, NOW), [])
            findings = validate.check_crude_words(entry, crude)
            self.assertEqual([finding.kind for finding in findings], [validate.REVIEW])
            self.assertNotIn("zorp", messages(findings).lower())
            self.assertNotIn("blarg", messages(findings).lower())
        passed = (good_entry(), good_entry(organisation="Zorpington Widgets"),
                  good_entry(parent="Blarg Holdings"), good_entry(third_party="Fnord Blarg"),
                  good_entry(summary="Zorp was here."))
        for entry in passed:
            self.assertEqual(validate.check_crude_words(entry, crude), [])
        self.assertEqual(validate.check_crude_words(good_entry(organisation="Zorp"), []), [])

    def test_crude_list_is_read_in_matching_form(self):
        root = make_root()
        self.addCleanup(shutil.rmtree, root, True)
        listed = root / "config" / "crude-words.txt"
        listed.write_text("# a note\nZorp\n\nzorp  # again\nBlarg-Fnord\n!!!\n", encoding="utf-8")
        self.assertEqual(validate.load_crude(root), ["zorp", "blarg fnord"])
        listed.unlink()
        self.assertEqual(validate.load_crude(root), [])
        self.assertTrue(validate.load_crude(REPO_ROOT), "the repository's own list has words in it")

    def test_search_pages_and_question_mark_links_need_review(self):
        def kinds(link):
            return [finding.kind for finding in
                    validate.check_trusted_sources(good_entry(sources=[link]), TRUSTED)]
        for link in ("https://www.abc.net.au/search?query=acme+data+breach",
                     "https://www.abc.net.au/news/2026-12-17/story/1?utm_source=feed",
                     "https://www.abc.net.au/search/acme-data-breach",
                     "https://www.abc.net.au/news/SEARCH/acme"):
            self.assertEqual(kinds(link), [validate.REVIEW], link)
        for link in ("https://www.abc.net.au/news/2026-12-17/research-lab-breach/1",
                     "https://www.abc.net.au/news/searching-for-answers/2",
                     "https://www.abc.net.au/news/story/3?"):
            self.assertEqual(kinds(link), [], link)


class Files(unittest.TestCase):
    def parse(self, text):
        raw = text if isinstance(text, bytes) else text.encode("utf-8")
        return validate.parse_entry_bytes(raw)

    def test_good_file(self):
        entry, problems = self.parse(json.dumps(good_entry()))
        self.assertEqual(problems, [])
        self.assertEqual(entry["organisation"], "Sample Widgets")

    def test_broken_files(self):
        broken = [
            '{"organisation": "A" "sector": "retail"}', "[1, 2]", '"just text"', "",
            '{"organisation": "A", "organisation": "B"}', '{"value": NaN}',
            b"\xff\xfe\x00", "x" * (validate.MAX_ENTRY_BYTES + 1), "[" * 3000,
        ]
        for text in broken:
            entry, problems = self.parse(text)
            self.assertIsNone(entry, repr(text)[:40])
            self.assertTrue(problems)

    def test_byte_order_mark_is_tolerated(self):
        entry, problems = self.parse(b"\xef\xbb\xbf" + json.dumps(good_entry()).encode())
        self.assertEqual(problems, [])
        self.assertIsNotNone(entry)


class Duplicates(unittest.TestCase):
    def test_same_link_is_flagged(self):
        existing = {"2026-12-10-other-org": good_entry(organisation="Other Org")}
        findings = validate.find_duplicates(good_entry(), GOOD_ID, existing, SETTINGS)
        self.assertIn("`2026-12-10-other-org`", messages(findings))

    def test_same_organisation_within_window_is_flagged(self):
        other = good_entry(disclosed="2026-12-12",
                           sources=["https://www.abc.net.au/news/another/2"])
        findings = validate.find_duplicates(good_entry(), GOOD_ID,
                                            {"2026-12-12-sample-widgets": other}, SETTINGS)
        self.assertEqual(len(findings), 1)

    def test_same_organisation_months_apart_is_fine(self):
        other = good_entry(disclosed="2026-07-01",
                           sources=["https://www.abc.net.au/news/another/2"])
        self.assertEqual(validate.find_duplicates(
            good_entry(), GOOD_ID, {"2026-07-01-sample-widgets": other}, SETTINGS), [])


class Matching(unittest.TestCase):
    def test_normalise(self):
        self.assertEqual(validate.normalise("Kathmandu’s customers"), "kathmandu customers")
        self.assertEqual(validate.normalise("Dan Murphy's"), "dan murphy")
        self.assertEqual(validate.normalise("Cyber-attack  on  NESTLÉ!"), "cyber attack on nestle")
        self.assertEqual(validate.normalise("Woolworths' data"), "woolworths data")


class LineBreaks(unittest.TestCase):
    """Text ending in a line break must never slip past a check."""

    def test_no_pattern_accepts_a_trailing_line_break(self):
        from tracker import github
        cases = [
            (validate.ENTRY_PATH_RE, f"entries/{GOOD_ID}.json"), (validate.ENTRY_ID_RE, GOOD_ID),
            (validate.NAME_RE, "Acme"), (validate.SUMMARY_RE, "Fine."),
            (validate.DATE_RE, "2026-12-17"), (validate.DATETIME_RE, "2026-12-17T14:30+11:00"),
            (validate.HOST_RE, "abc.net.au"), (validate.URL_PATH_RE, "/a"),
            (validate.URL_QUERY_RE, "a=1"), (validate.SAFE_KEY_RE, "status"),
            (github.REPO_RE, "owner/tracker"), (github.LOGIN_RE, "alice"),
            (github.BRANCH_RE, "main"), (github.SHA_RE, "a" * 40),
        ]
        for pattern, text in cases:
            self.assertIsNotNone(pattern.match(text), text)
            for ending in ("\n", "\r\n", "\n\n", "\r", "\x00"):
                self.assertIsNone(pattern.match(text + ending), repr(text + ending))

    def test_entry_fields_ending_in_a_line_break_are_rejected(self):
        for field, value in (("organisation", "Sample Widgets\n"), ("disclosed", "2026-12-17\n"),
                             ("sector", "retail\n"), ("summary", "Fine.\n"),
                             ("occurred_is", "found\n"),
                             ("sources", ["https://www.abc.net.au/news/x\n"])):
            findings = validate.check_entry(good_entry(**{field: value}), GOOD_ID, SETTINGS, NOW)
            self.assertTrue(findings, field)

    def test_field_name_ending_in_a_line_break_is_not_echoed(self):
        entry = good_entry()
        entry["status\n"] = "verified"
        text = messages(validate.check_entry(entry, GOOD_ID, SETTINGS, NOW))
        self.assertNotIn("status", text)


class NoticeText(unittest.TestCase):
    def test_plain_wording_passes(self):
        text = "Dear customer,\n\nYour name and phone number were involved. Call 1300 000 000.\n"
        self.assertEqual(validate.check_notice(text.encode("utf-8")), [])

    def test_email_addresses_links_and_hidden_characters_are_refused(self):
        for text in ("Write to help@example.com", "Go to https://example.com/x", "www.example.org",
                     "see example.com.au", "back\u202ewards", "tab\x0bbed", "", " \n "):
            findings = validate.check_notice(text.encode("utf-8"))
            self.assertTrue(findings, repr(text))
            if len(text) > 8:
                self.assertNotIn(text, messages(findings))
        self.assertTrue(validate.check_notice(b"\xff\xfe\x00"))
        self.assertTrue(validate.check_notice(b"a" * (validate.MAX_NOTICE_BYTES + 1)))


class Config(unittest.TestCase):
    def test_shipped_config_is_usable(self):
        self.assertIn("abc.net.au", TRUSTED)
        self.assertTrue(all(validate.HOST_RE.match(domain) for domain in TRUSTED))
        self.assertGreaterEqual(SETTINGS["limits"]["max_sources"], 1)
        # Every line of the verified list has the form of an entry's name.
        self.assertEqual(validate.load_verified(REPO_ROOT),
                         validate.read_list(REPO_ROOT / "verified.txt"))

    def test_shipped_entries_are_all_valid(self):
        _, problems = validate.load_entries(REPO_ROOT, SETTINGS, datetime.now(timezone.utc))
        self.assertEqual(problems, {})


if __name__ == "__main__":
    unittest.main()
