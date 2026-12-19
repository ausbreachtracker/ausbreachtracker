import unittest

from tracker import linkcheck, validate
from tracker.linkcheck import Response

from .helpers import REPO_ROOT, good_entry

SETTINGS = validate.load_settings(REPO_ROOT)
TRUSTED = validate.load_trusted(REPO_ROOT)
URL = good_entry()["sources"][0]
HTML = {"content-type": "text/html; charset=utf-8"}


def page(title, body):
    return Response(200, HTML, f"<html><head><title>{title}</title><script>var x = 1;</script>"
                               f"</head><body>{body}</body></html>".encode("utf-8"))


class FakeWeb:
    """Stands in for the internet. Unknown pages answer 404."""

    def __init__(self, pages):
        self.pages = pages
        self.requested = []

    def __call__(self, url):
        self.requested.append(url)
        return self.pages.get(url, Response(404))


def messages(findings):
    return " | ".join(finding.message for finding in findings)


class SourcePages(unittest.TestCase):
    def run_check(self, pages, **changes):
        web = FakeWeb(pages)
        findings = linkcheck.check_sources(good_entry(**changes), TRUSTED, SETTINGS, web)
        return findings, web

    def test_page_reporting_the_breach_passes(self):
        findings, web = self.run_check({URL: page(
            "Retailer confirms data breach",
            "<p>Sample Widgets said on Thursday that customer records were stolen.</p>")})
        self.assertEqual(findings, [])
        self.assertEqual(web.requested[0], "https://www.abc.net.au/robots.txt")

    def test_name_in_title_and_breach_word_in_body_passes(self):
        findings, _ = self.run_check({URL: page(
            "Sample Widgets apologises to customers",
            "<p>" + "Other words. " * 80 + "The company was hacked last week.</p>")})
        self.assertEqual(findings, [])

    def test_possessive_form_counts(self):
        findings, _ = self.run_check({URL: page(
            "News", "<p>Sample Widgets’ customers had personal details exposed.</p>")})
        self.assertEqual(findings, [])

    def test_passing_mention_far_from_any_breach_word_fails(self):
        filler = "Nothing relevant here. " * 60
        findings, _ = self.run_check({URL: page(
            "Big bank hit by ransomware",
            f"<p>A bank was hacked.</p><p>{filler}</p><p>Sample Widgets opened a new store.</p>"
            f"<p>{filler}</p>")})
        self.assertIn("does not appear to report a breach", messages(findings))

    def test_page_about_someone_else_fails(self):
        findings, _ = self.run_check({URL: page("Other Org data breach",
                                                "<p>Other Org was breached.</p>")})
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].kind, validate.REVIEW)

    def test_name_hidden_in_script_does_not_count(self):
        findings, _ = self.run_check({URL: Response(200, HTML, (
            b"<html><head><title>News</title></head><body><script>"
            b"var t = 'Sample Widgets data breach';</script><p>Weather today.</p></body></html>"))})
        self.assertEqual(len(findings), 1)

    def test_missing_page_fails(self):
        findings, _ = self.run_check({})
        self.assertIn("code 404", messages(findings))

    def test_blocked_and_unreachable_pages_fail(self):
        for status, words in ((403, "code 403"), (0, "did not answer")):
            findings, _ = self.run_check({URL: Response(status)})
            self.assertIn(words, messages(findings))

    def test_pdf_is_left_for_a_person(self):
        findings, _ = self.run_check({URL: Response(200, {"content-type": "application/pdf"}, b"%PDF")})
        self.assertIn("PDF", messages(findings))

    def test_redirect_within_trusted_sites_is_followed(self):
        final = "https://www.abc.net.au/news/moved/1"
        findings, web = self.run_check({
            URL: Response(301, {"location": "/news/moved/1"}),
            final: page("Sample Widgets data breach", "<p>Sample Widgets was breached.</p>"),
        })
        self.assertEqual(findings, [])
        self.assertIn(final, web.requested)

    def test_redirect_to_untrusted_site_is_refused_and_never_requested(self):
        evil = "https://evil.example/landing"
        findings, web = self.run_check({
            URL: Response(302, {"location": evil}),
            evil: page("Sample Widgets data breach", "<p>Sample Widgets was breached.</p>"),
        })
        self.assertIn("not on the trusted list", messages(findings))
        self.assertNotIn(evil, web.requested)

    def test_redirect_to_plain_http_or_odd_address_is_refused(self):
        for target in ("http://www.abc.net.au/x", "https://169.254.169.254/latest",
                       "https://www.abc.net.au:8080/x", "file:///etc/passwd"):
            findings, web = self.run_check({URL: Response(302, {"location": target})})
            self.assertEqual(len(findings), 1, target)
            self.assertNotIn(target, web.requested)

    def test_endless_redirects_stop(self):
        findings, web = self.run_check({URL: Response(302, {"location": URL})})
        self.assertIn("too many times", messages(findings))
        self.assertLess(len(web.requested), 12)

    def test_robots_txt_refusal_is_respected(self):
        robots = Response(200, {"content-type": "text/plain"},
                          b"User-agent: *\nDisallow: /news/\n")
        findings, web = self.run_check({
            "https://www.abc.net.au/robots.txt": robots,
            URL: page("Sample Widgets data breach", "<p>Sample Widgets was breached.</p>"),
        })
        self.assertIn("does not allow robots", messages(findings))
        self.assertNotIn(URL, web.requested)

    def test_robots_txt_allowing_the_page_is_fine(self):
        robots = Response(200, {"content-type": "text/plain"},
                          b"User-agent: *\nDisallow: /private/\n")
        findings, _ = self.run_check({
            "https://www.abc.net.au/robots.txt": robots,
            URL: page("Sample Widgets data breach", "<p>Sample Widgets was breached.</p>"),
        })
        self.assertEqual(findings, [])

    def test_robots_txt_server_error_means_a_person_checks(self):
        findings, web = self.run_check({"https://www.abc.net.au/robots.txt": Response(503)})
        self.assertIn("could not read the automatic-access rules", messages(findings))
        self.assertNotIn(URL, web.requested)

    def test_parent_and_third_party_must_appear_somewhere(self):
        good = page("Sample Widgets data breach",
                    "<p>Sample Widgets, owned by Big Holdings, was breached through "
                    "its supplier Formco.</p>")
        findings, _ = self.run_check({URL: good}, parent="Big Holdings", third_party="Formco")
        self.assertEqual(findings, [])
        findings, _ = self.run_check({URL: good}, parent="Unrelated Group", third_party="Formco")
        self.assertIn("parent company", messages(findings))
        findings, _ = self.run_check({URL: good}, third_party="Rude Words Ltd")
        self.assertIn("third party", messages(findings))

    def test_parent_and_third_party_far_from_the_organisation_do_not_count(self):
        # The names are on the page, but only in a list of other stories.
        far = page("Sample Widgets data breach",
                   "<p>Sample Widgets was breached.</p><p>" + "Nothing relevant here. " * 40
                   + "</p><aside>Other stories: Big Holdings opens a new office. "
                     "Formco wins an award.</aside>")
        findings, _ = self.run_check({URL: far}, parent="Big Holdings")
        self.assertIn("parent company", messages(findings))
        self.assertIn("close to the organisation", messages(findings))
        findings, _ = self.run_check({URL: far}, third_party="Formco")
        self.assertIn("third party", messages(findings))
        self.assertEqual(self.run_check({URL: far})[0], [])

    def test_parent_in_the_title_counts_only_beside_the_organisation(self):
        both = page("Sample Widgets owner Big Holdings confirms data breach",
                    "<p>Customer records were stolen.</p>")
        findings, _ = self.run_check({URL: both}, parent="Big Holdings")
        self.assertEqual(findings, [])
        # A page about something else, with the breach only in a list of other stories.
        alone = page("Big Holdings wins an award",
                     "<p>" + "Nothing relevant here. " * 40 + "</p>"
                     "<aside>Other stories: Sample Widgets data breach.</aside>")
        self.assertEqual(self.run_check({URL: alone})[0], [])
        findings, _ = self.run_check({URL: alone}, parent="Big Holdings")
        self.assertIn("parent company", messages(findings))

    def test_parent_close_to_the_organisation_on_one_page_is_enough(self):
        second = "https://www.itnews.com.au/news/sample-widgets-1"
        pages = {
            URL: page("Sample Widgets data breach", "<p>Sample Widgets was breached.</p>"),
            second: page("Retail group hacked",
                         "<p>Sample Widgets, part of Big Holdings, was hacked.</p>"),
        }
        findings, _ = self.run_check(pages, sources=[URL, second], parent="Big Holdings")
        self.assertEqual(findings, [])

    def test_closeness_is_judged_on_whole_names(self):
        near = linkcheck.named_with_organisation
        self.assertTrue(near("", "sample widgets is owned by big holdings",
                             "big holdings", "sample widgets"))
        self.assertFalse(near("", "sample widgetsmiths is owned by big holdings",
                              "big holdings", "sample widgets"))
        self.assertFalse(near("", "sample widgets is owned by big holdingsworth",
                              "big holdings", "sample widgets"))
        self.assertFalse(near("big holdings", "big holdings", "big holdings", ""))
        self.assertFalse(near("sample widgets", "sample widgets", "", "sample widgets"))

    def test_every_source_is_checked(self):
        second = "https://www.itnews.com.au/news/sample-widgets-1"
        pages = {
            URL: page("Sample Widgets data breach", "<p>Sample Widgets was breached.</p>"),
            second: page("Unrelated", "<p>Nothing to see.</p>"),
        }
        findings, _ = self.run_check(pages, sources=[URL, second])
        self.assertIn("`www.itnews.com.au`", messages(findings))

    def test_other_text_encodings_are_read(self):
        body = "<html><head><title>Nestlé Australia data breach</title></head><body></body></html>"
        response = Response(200, {"content-type": "text/html; charset=iso-8859-1"},
                            body.encode("iso-8859-1"))
        findings, _ = self.run_check({URL: response}, organisation="Nestlé Australia")
        self.assertEqual(findings, [])

    def test_messages_never_repeat_page_or_entry_text(self):
        findings, _ = self.run_check({URL: page("@someone <b>hello</b>", "<p>@someone</p>")},
                                     third_party="Formco")
        self.assertNotIn("someone", messages(findings))
        self.assertNotIn("Formco", messages(findings))


def dated_page(tag, title="Sample Widgets data breach", body="<p>Sample Widgets was breached.</p>"):
    return Response(200, HTML, (f"<html><head>{tag}<title>{title}</title></head>"
                                f"<body>{body}</body></html>").encode("utf-8"))


def published(value, attribute="property"):
    return f'<meta {attribute}="article:published_time" content="{value}">'


class OldNews(unittest.TestCase):
    """An old article must not be accepted as proof of a breach dated today."""

    def findings_for(self, tag, **changes):
        web = FakeWeb({URL: dated_page(tag)})
        return linkcheck.check_sources(good_entry(**changes), TRUSTED, SETTINGS, web)

    def test_article_published_on_the_disclosed_day_passes(self):
        self.assertEqual(self.findings_for(published("2026-12-17T09:30:00+11:00")), [])

    def test_article_published_years_before_the_disclosed_date_is_caught(self):
        findings = self.findings_for(published("2022-09-22T08:00:00+10:00"))
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].kind, validate.FIX)
        self.assertIn("22 September 2022", findings[0].message)
        self.assertIn("`www.abc.net.au`", findings[0].message)

    def test_two_days_earlier_is_caught_one_day_is_allowed(self):
        self.assertEqual(len(self.findings_for(published("2026-12-15T23:59:00+11:00"))), 1)
        self.assertEqual(self.findings_for(published("2026-12-16T00:01:00+11:00")), [])

    def test_tag_written_in_utc_for_an_australian_morning_passes(self):
        # 9.30 am on 17 December in Sydney is still 16 December in UTC.
        self.assertEqual(self.findings_for(published("2026-12-16T22:30:00Z")), [])

    def test_follow_up_article_published_after_the_disclosed_date_passes(self):
        self.assertEqual(self.findings_for(published("2026-12-30T10:00:00+11:00")), [])

    def test_disclosed_time_with_zone_uses_the_day_as_written(self):
        self.assertEqual(self.findings_for(published("2026-12-17T09:30:00+11:00"),
                                           disclosed="2026-12-17T14:30+11:00"), [])
        self.assertEqual(len(self.findings_for(published("2026-12-01T09:30:00+11:00"),
                                               disclosed="2026-12-17T14:30+11:00")), 1)

    def test_page_without_the_tag_is_judged_as_before(self):
        self.assertEqual(self.findings_for(""), [])

    def test_other_ways_of_writing_the_tag(self):
        for tag in (published("2022-09-22", attribute="name"),
                    '<META CONTENT="2022-09-22T08:00:00.000Z" PROPERTY="Article:Published_Time" />',
                    published("20220922T080000Z")):
            self.assertEqual(len(self.findings_for(tag)), 1, tag)

    def test_only_the_first_tag_counts(self):
        tags = published("2026-12-17T09:30:00+11:00") + published("2022-09-22")
        self.assertEqual(self.findings_for(tags), [])

    def test_unreadable_tag_is_ignored_and_never_repeated(self):
        for value in ("yesterday", "@someone", "2022-13-45", "", "9" * 60,
                      "2022-09-22T08:00:00+99:00"):
            findings = self.findings_for(published(value))
            self.assertEqual(findings, [], value)

    def test_tag_inside_a_script_or_template_is_ignored(self):
        for wrapper in ("script", "template", "noscript"):
            tag = f"<{wrapper}>{published('2022-09-22')}</{wrapper}>"
            self.assertEqual(self.findings_for(tag), [], wrapper)

    def test_page_about_someone_else_gets_one_message_not_two(self):
        web = FakeWeb({URL: dated_page(published("2022-09-22"), title="Other Org data breach",
                                       body="<p>Other Org was breached.</p>")})
        findings = linkcheck.check_sources(good_entry(), TRUSTED, SETTINGS, web)
        self.assertEqual(len(findings), 1)
        self.assertIn("does not appear to report a breach", findings[0].message)

    def test_each_source_is_compared(self):
        second = "https://www.itnews.com.au/news/sample-widgets-1"
        web = FakeWeb({URL: dated_page(published("2026-12-17T09:30:00+11:00")),
                       second: dated_page(published("2023-01-05T09:30:00+11:00"))})
        findings = linkcheck.check_sources(good_entry(sources=[URL, second]), TRUSTED, SETTINGS, web)
        self.assertEqual(len(findings), 1)
        self.assertIn("`www.itnews.com.au`", findings[0].message)
        self.assertIn("5 January 2023", findings[0].message)

    def test_reading_the_date(self):
        self.assertEqual(str(linkcheck.parse_published("2026-12-17T09:30:00+11:00")), "2026-12-17")
        self.assertEqual(str(linkcheck.parse_published(" 2026-12-17T09:30:00Z ")), "2026-12-17")
        self.assertEqual(str(linkcheck.parse_published("2026-12-17")), "2026-12-17")
        for bad in (None, "", "soon", "2026-02-30", "0000-01-01"):
            self.assertIsNone(linkcheck.parse_published(bad), bad)


class RealLoader(unittest.TestCase):
    """Exercises the real page loader against a tiny web server on this machine."""

    @classmethod
    def setUpClass(cls):
        import http.server
        import os
        import threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/page")
                    self.end_headers()
                elif self.path == "/page":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(b"<title>hello</title>" + self.headers["User-Agent"].encode())
                elif self.path == "/huge":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(b"x" * (linkcheck.MAX_BYTES + 5000))
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *args):
                pass

        cls._saved = {name: os.environ.get(name) for name in ("NO_PROXY", "no_proxy")}
        os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.get = staticmethod(linkcheck.make_getter("test-agent/1.0"))

    @classmethod
    def tearDownClass(cls):
        import os
        cls.server.shutdown()
        cls.server.server_close()
        for name, value in cls._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def test_page_is_loaded_with_our_user_agent(self):
        response = self.get(self.base + "/page")
        self.assertEqual(response.status, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/html"))
        self.assertIn(b"test-agent/1.0", response.body)

    def test_redirect_is_reported_not_followed(self):
        response = self.get(self.base + "/redirect")
        self.assertEqual(response.status, 302)
        self.assertEqual(response.headers["location"], "/page")
        self.assertEqual(response.body, b"")

    def test_missing_page_gives_its_code(self):
        self.assertEqual(self.get(self.base + "/nope").status, 404)

    def test_huge_page_is_cut_off(self):
        self.assertEqual(len(self.get(self.base + "/huge").body), linkcheck.MAX_BYTES)

    def test_unreachable_server_gives_zero(self):
        self.assertEqual(self.get("http://127.0.0.1:1/").status, 0)


class Agent(unittest.TestCase):
    def test_user_agent_names_the_project(self):
        self.assertEqual(linkcheck.user_agent("example-owner/breach-tracker"),
                         "breach-tracker-bot/1.0 (+https://github.com/example-owner/breach-tracker)")


if __name__ == "__main__":
    unittest.main()
