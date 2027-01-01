"""The report pages, the site map page, the feed and the sitemap (pages.py)."""

import json
import re
import subprocess
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from tracker import pages

from .helpers import GOOD_ID, good_entry, write_entry
from .test_build import GIT_ENV, BuildFixture, commit_all

SITE = "https://ausbreachtracker.com/"
FEED_LINK = r'<link rel="alternate" type="application/rss\+xml" title="Breach Tracker" href="([^"]+)">'
OTHER_ID = "2026-12-16-other-org"


class PagesFixture(BuildFixture):
    def add_two(self):
        """One report not verified yet, and one verified, each with a summary."""
        write_entry(self.root, GOOD_ID, good_entry(summary="Names and emails were taken."))
        write_entry(self.root, OTHER_ID, good_entry(
            organisation="Other Org", disclosed="2026-12-16T15:30+11:00",
            occurred="2026-12-01", occurred_is="about", third_party="Supplier Co",
            sources=["https://www.abc.net.au/news/other/2"],
            summary="Phone numbers were taken."))
        (self.root / "verified.txt").write_text(OTHER_ID + "\n", encoding="utf-8")

    def read(self, *parts):
        return self.out.joinpath(*parts).read_text(encoding="utf-8")

    def set_url(self, value):
        """Change the site address in the throwaway tracker's settings. None takes it out."""
        path = self.root / "config" / "settings.json"
        settings = json.loads(path.read_text(encoding="utf-8"))
        if value is None:
            settings["site"].pop("url", None)
        else:
            settings["site"]["url"] = value
        path.write_text(json.dumps(settings), encoding="utf-8")


class ReportPages(PagesFixture):
    def test_each_report_gets_a_page_named_like_its_file(self):
        self.add_two()
        self.build()
        folders = sorted(path.name for path in (self.out / "breaches").iterdir() if path.is_dir())
        self.assertEqual(folders, [OTHER_ID, GOOD_ID])
        page = self.read("breaches", OTHER_ID, "index.html")
        self.assertIn("<title>Other Org data breach, disclosed 16 December 2026 | Breach Tracker</title>",
                      page)
        self.assertIn('<h2 class="entry__name">Other Org</h2>', page)
        self.assertIn('<p class="entry__when entry__when--date">Disclosed 16 Dec 2026</p>', page)
        self.assertIn('<p class="entry__when">3:30 pm AEDT</p>', page)
        self.assertIn("<dt>Happened</dt><dd>about 1 Dec 2026</dd>", page)
        self.assertIn("<dt>Through</dt><dd>Supplier Co (a third party)</dd>", page)
        self.assertIn('<a href="https://www.abc.net.au/news/other/2" rel="noopener noreferrer nofollow" '
                      'target="_blank">abc.net.au</a>', page)
        self.assertIn('<link rel="stylesheet" href="../../style.css">', page)

    def test_every_report_links_to_the_form_for_mistakes_and_updates(self):
        self.add_two()
        self.build()
        for entry_id in (GOOD_ID, OTHER_ID):
            self.assertIn(f'<a href="{pages.UPDATE_FORM}?report={entry_id}">Report a mistake or update</a>',
                          self.read("breaches", entry_id, "index.html"))
        # The main page draws the same link, and every footer has one for any report.
        form, page = pages.UPDATE_FORM.rsplit("/", 1)
        script = self.read("app.js")
        self.assertIn(f'var REPORT_FORM = "{form}/";', script)
        self.assertIn(f'REPORT_FORM + "{page}?report=" + entry.id', script)
        for parts in (["index.html"], ["stats", "index.html"], ["breaches", "index.html"]):
            self.assertIn(f'<a href="{pages.UPDATE_FORM}">Report a mistake</a>', self.read(*parts))

    def test_a_report_not_verified_yet_shows_no_summary_and_asks_not_to_be_listed(self):
        self.add_two()
        self.build()
        waiting = self.read("breaches", GOOD_ID, "index.html")
        checked = self.read("breaches", OTHER_ID, "index.html")
        self.assertIn('<meta name="robots" content="noindex">', waiting)
        self.assertIn("UNVERIFIED", waiting)
        self.assertNotIn("Names and emails were taken", waiting)
        self.assertNotIn('name="robots"', checked)
        self.assertIn("Phone numbers were taken.", checked)

    def test_pages_carry_the_same_security_rules_as_the_main_page(self):
        self.add_two()
        self.build()

        def rules(page):
            return (re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1),
                    re.search(r'<meta name="referrer" content="([^"]+)"', page).group(1))

        main = self.read("index.html")
        for page in (self.read("breaches", GOOD_ID, "index.html"), self.read("breaches", "index.html")):
            self.assertEqual(rules(page), rules(main))
            self.assertNotIn("<script", page)

    def test_text_is_escaped_on_pages_and_in_the_feed(self):
        entry_id = "2026-12-17-smith-sons"
        write_entry(self.root, entry_id, good_entry(
            organisation="Smith & Sons", parent="O'Brien Group",
            summary='They said "names" & emails were taken.'))
        (self.root / "verified.txt").write_text(entry_id + "\n", encoding="utf-8")
        self.build()
        page = self.read("breaches", entry_id, "index.html")
        self.assertIn("<h1>Smith &amp; Sons data breach</h1>", page)
        self.assertIn("Part of O&#x27;Brien Group", page)
        self.assertIn("They said &quot;names&quot; &amp; emails were taken.", page)
        self.assertIn("<a href=\"2026-12-17-smith-sons/\">Smith &amp; Sons</a>",
                      self.read("breaches", "index.html"))
        item = ET.fromstring(self.read("feed.xml")).find("channel/item")
        self.assertEqual(item.find("title").text, "Smith & Sons data breach")
        self.assertIn("They said &quot;names&quot; &amp; emails were taken.", item.find("description").text)

    def test_the_site_map_page_lists_every_report_a_to_z(self):
        for entry_id, name in (("2026-12-15-zeta-co", "Zeta Co"), ("2026-12-16-alpha", "Alpha"),
                               ("2026-12-17-eclair", "Éclair")):
            write_entry(self.root, entry_id, good_entry(
                organisation=name, disclosed=entry_id[:10],
                sources=[f"https://www.abc.net.au/news/{entry_id}"]))
        self.build()
        listing = self.read("breaches", "index.html")
        self.assertEqual(re.findall(r'<li><a href="[^"]+/">([^<]+)</a>', listing),
                         ["Alpha", "Éclair", "Zeta Co"])
        self.assertIn('<a href="2026-12-16-alpha/">Alpha</a>', listing)
        self.assertIn("Disclosed 16 Dec 2026. Unverified.", listing)
        self.assertIn('<p class="masthead__counts">3 reports.</p>', listing)

    def test_every_page_points_feed_readers_to_the_feed_from_its_head(self):
        self.add_two()
        self.build()
        for page in (self.read("breaches", OTHER_ID, "index.html"),
                     self.read("breaches", GOOD_ID, "index.html"),
                     self.read("breaches", "index.html")):
            self.assertEqual(re.findall(FEED_LINK, page), [f"{SITE}feed.xml"])
            self.assertLess(page.index("application/rss+xml"), page.index("</head>"))

    def test_link_previews_carry_what_the_open_graph_protocol_requires(self):
        self.add_two()
        self.build()
        page = self.read("breaches", OTHER_ID, "index.html")
        for prop in ("og:title", "og:type", "og:image", "og:url", "og:image:alt"):
            self.assertIn(f'<meta property="{prop}" content="', page)
        self.assertIn(f'<meta property="og:url" content="{SITE}breaches/{OTHER_ID}/">', page)
        self.assertIn(f'<meta property="og:image" content="{SITE}preview.png">', page)
        self.assertTrue((self.out / "preview.png").is_file())

    def test_a_report_left_out_of_the_site_gets_no_page(self):
        write_entry(self.root, GOOD_ID, good_entry(sources=["https://bad.example.com/notice"]))
        self.checker.verdicts["bad.example.com"] = "flagged"
        self.build()
        self.assertFalse((self.out / "breaches" / GOOD_ID).exists())
        for name in (("breaches", "index.html"), ("feed.xml",), ("sitemap.xml",)):
            self.assertNotIn("bad.example.com", self.read(*name))

    def test_a_removed_report_loses_its_page_on_the_next_build(self):
        self.add_two()
        self.build()
        (self.root / "entries" / f"{GOOD_ID}.json").unlink()
        self.build()
        self.assertFalse((self.out / "breaches" / GOOD_ID).exists())
        self.assertNotIn(GOOD_ID, self.read("feed.xml"))

    def test_main_page_links_to_the_report_pages_the_site_map_and_the_feed(self):
        self.add_two()
        self.build()
        main = self.read("index.html")
        self.assertIn('<a href="breaches/">Site map</a>', main)
        self.assertIn('<a href="feed.xml">RSS feed</a>', main)
        # The link the page script draws on each card, and the folder it leads to.
        self.assertIn('ownLink.href = up + "breaches/" + entry.id + "/";', self.read("app.js"))
        self.assertTrue((self.out / "breaches" / GOOD_ID / "index.html").is_file())
        # Feed readers look for the feed in the head. The main page names it
        # in full, so it must match the address in settings.json.
        settings = json.loads((self.root / "config" / "settings.json").read_text(encoding="utf-8"))
        self.assertEqual(re.findall(FEED_LINK, main), [settings["site"]["url"] + "feed.xml"])
        self.assertLess(main.index("application/rss+xml"), main.index("</head>"))


class Feed(PagesFixture):
    def channel(self):
        rss = ET.fromstring(self.read("feed.xml"))
        self.assertEqual((rss.tag, rss.get("version")), ("rss", "2.0"))
        return rss.find("channel")

    def test_feed_has_the_newest_reports_first(self):
        self.add_two()
        self.build()
        channel = self.channel()
        for tag in ("title", "link", "description"):
            self.assertTrue(channel.find(tag).text, tag)
        self.assertEqual(channel.find("link").text, SITE)
        items = channel.findall("item")
        self.assertEqual([item.find("title").text for item in items],
                         ["Sample Widgets data breach", "Other Org data breach"])
        first = items[0]
        self.assertEqual(first.find("link").text, f"{SITE}breaches/{GOOD_ID}/")
        self.assertEqual(first.find("guid").text, first.find("link").text)
        self.assertEqual(parsedate_to_datetime(first.find("pubDate").text).isoformat(),
                         "2026-12-17T00:00:00+00:00")
        self.assertEqual(parsedate_to_datetime(items[1].find("pubDate").text).isoformat(),
                         "2026-12-16T15:30:00+11:00")

    def test_summary_reaches_the_feed_only_once_verified(self):
        self.add_two()
        self.build()
        text = {item.find("title").text: item.find("description").text
                for item in self.channel().findall("item")}
        self.assertIn("UNVERIFIED", text["Sample Widgets data breach"])
        self.assertNotIn("Names and emails were taken", self.read("feed.xml"))
        self.assertIn("Phone numbers were taken.", text["Other Org data breach"])

    def test_feed_holds_the_newest_fifty(self):
        for number in range(1, 56):
            day = date(2026, 10, 1) + timedelta(days=number)
            write_entry(self.root, f"{day.isoformat()}-org-{number}", good_entry(
                organisation=f"Org {number}", disclosed=day.isoformat(),
                sources=[f"https://www.abc.net.au/news/org-{number}"]))
        self.build()
        items = self.channel().findall("item")
        self.assertEqual(len(items), pages.FEED_SIZE)
        self.assertEqual(items[0].find("title").text, "Org 55 data breach")
        self.assertEqual(items[-1].find("title").text, "Org 6 data breach")
        self.assertIn('<p class="masthead__counts">55 reports.</p>', self.read("breaches", "index.html"))


    def test_an_updated_report_is_in_the_feed_again_as_an_update(self):
        self.add_two()
        write_entry(self.root, "2026-12-01-older-org", good_entry(
            organisation="Older Org", disclosed="2026-12-01", updated="2026-12-17",
            sources=["https://www.abc.net.au/news/older/3"]))
        self.build()
        items = self.channel().findall("item")
        # After the new reports of the same day, and the report keeps its own item.
        self.assertEqual([item.find("title").text for item in items],
                         ["Sample Widgets data breach", "Update: Older Org data breach",
                          "Other Org data breach", "Older Org data breach"])
        update, first = items[1], items[3]
        link = f"{SITE}breaches/2026-12-01-older-org/"
        self.assertEqual((update.find("link").text, first.find("link").text), (link, link))
        self.assertEqual(first.find("guid").text, link)
        self.assertEqual(update.find("guid").text, f"{link}#updated-2026-12-17")
        self.assertEqual(update.find("guid").get("isPermaLink"), "false")
        self.assertEqual(parsedate_to_datetime(update.find("pubDate").text).isoformat(),
                         "2026-12-17T00:00:00+00:00")
        note = "New information was added to this report on 17 Dec 2026."
        self.assertIn(note, update.find("description").text)
        self.assertNotIn(note, first.find("description").text)

    def test_an_update_to_a_report_too_old_for_the_feed_still_gets_in(self):
        for number in range(1, 56):
            day = date(2026, 10, 1) + timedelta(days=number)
            write_entry(self.root, f"{day.isoformat()}-org-{number}", good_entry(
                organisation=f"Org {number}", disclosed=day.isoformat(),
                updated="2026-12-18" if number == 1 else "",
                sources=[f"https://www.abc.net.au/news/org-{number}"]))
        self.build()
        titles = [item.find("title").text for item in self.channel().findall("item")]
        self.assertEqual(len(titles), pages.FEED_SIZE)
        self.assertEqual(titles[0], "Update: Org 1 data breach")
        self.assertNotIn("Org 1 data breach", titles)


    def test_an_older_breach_added_late_goes_in_by_the_time_it_was_published(self):
        for number in range(1, 56):
            day = date(2026, 10, 1) + timedelta(days=number)
            write_entry(self.root, f"{day.isoformat()}-org-{number}", good_entry(
                organisation=f"Org {number}", disclosed=day.isoformat(),
                sources=[f"https://www.abc.net.au/news/org-{number}"]))
        commit_all(self.root, "start", "2026-12-16T01:00:00+00:00", init=True)
        # Written on a branch on the 16th, and merged on the 17th.
        git = lambda *args, **env: subprocess.run(["git", *args], cwd=self.root, check=True,
                                                  capture_output=True, env=dict(GIT_ENV, **env))
        git("checkout", "-q", "-b", "news")
        write_entry(self.root, "2026-06-05-late-org", good_entry(
            organisation="Late Org", disclosed="2026-06-05",
            sources=["https://www.abc.net.au/news/late/4"]))
        commit_all(self.root, "late", "2026-12-16T02:00:00+00:00")
        git("checkout", "-q", "main")
        git("merge", "-q", "--no-ff", "-m", "merge", "news",
            GIT_AUTHOR_DATE="2026-12-17T03:30:00+00:00", GIT_COMMITTER_DATE="2026-12-17T03:30:00+00:00")
        self.build()
        items = self.channel().findall("item")
        self.assertEqual(len(items), pages.FEED_SIZE)
        # First, dated when it was merged, and it says when it was disclosed.
        self.assertEqual(items[0].find("title").text, "Late Org data breach")
        self.assertEqual(parsedate_to_datetime(items[0].find("pubDate").text).isoformat(),
                         "2026-12-17T03:30:00+00:00")
        self.assertIn("Disclosed: 5 Jun 2026<br>", items[0].find("description").text)
        # The ones that arrived together keep the order of the main page.
        self.assertEqual(items[1].find("title").text, "Org 55 data breach")


class Sitemap(PagesFixture):
    def test_sitemap_lists_verified_pages_and_the_robots_file_points_to_it(self):
        self.add_two()
        self.build()
        urlset = ET.fromstring(self.read("sitemap.xml"))
        space = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        self.assertEqual([loc.text for loc in urlset.findall("s:url/s:loc", space)],
                         [SITE, f"{SITE}breaches/", f"{SITE}stats/", f"{SITE}suppliers/yotpo/",
                          f"{SITE}breaches/{OTHER_ID}/"])
        # Nothing else. A page blocked here could not be read, so a search
        # engine would never see that it asks not to be listed.
        self.assertEqual(self.read("robots.txt"), f"Sitemap: {SITE}sitemap.xml\n")


class StatsPage(PagesFixture):
    ROW = re.compile(r'<li class="chart__row"><span class="chart__name">([^<]+)</span>'
                     r'(<svg[^>]*>.*?</svg>)<span class="chart__count">(\d+)</span></li>')

    def add_four(self):
        """Tuesday 15 Sep, Wednesday 4 Nov, Wednesday 16 Dec and Thursday 17 Dec."""
        for entry_id, disclosed, sector in (
                ("2026-09-15-alpha", "2026-09-15", "health"),
                ("2026-11-04-bravo", "2026-11-04", "retail"),
                ("2026-12-16-charlie", "2026-12-16T15:30+11:00", "retail"),
                ("2026-12-17-delta", "2026-12-17", "finance")):
            write_entry(self.root, entry_id, good_entry(
                organisation=entry_id[11:].title(), disclosed=disclosed, sector=sector,
                sources=[f"https://www.abc.net.au/news/{entry_id}"]))

    def charts(self):
        """Each chart on the stats page, as (name, bar, count) rows, by section id."""
        page = self.read("stats", "index.html")
        sections = re.findall(r'<section class="stats" aria-labelledby="([a-z-]+)">(.*?)</section>',
                              page, re.S)
        return {key: [(name, svg, int(count)) for name, svg, count in self.ROW.findall(body)]
                for key, body in sections}

    def test_reports_are_counted_by_month_day_and_sector(self):
        self.add_four()
        self.build()
        charts = self.charts()

        def counts(key):
            return [(name, count) for name, _, count in charts[key]]

        # Newest month first, and a month with no reports still gets its row.
        self.assertEqual(counts("by-month"),
                         [("Dec 2026", 2), ("Nov 2026", 1), ("Oct 2026", 0), ("Sep 2026", 1)])
        self.assertEqual(counts("by-day"),
                         [("Monday", 0), ("Tuesday", 1), ("Wednesday", 2), ("Thursday", 1),
                          ("Friday", 0), ("Saturday", 0), ("Sunday", 0)])
        # Most first. Finance and health tie, so they keep the order of settings.json.
        sectors = json.loads((self.root / "config" / "settings.json").read_text(encoding="utf-8"))
        labels = sectors["sectors"]
        self.assertEqual(counts("by-sector"),
                         [(labels["retail"], 2), (labels["finance"], 1), (labels["health"], 1),
                          (labels["hospitality"], 0), (labels["technology"], 0),
                          (labels["government"], 0), (labels["education"], 0), (labels["other"], 0)])
        # Built at 03:00 UTC on 18 Dec, which is 2 pm in Sydney (daylight saving).
        # The "Updated" half goes on a line of its own on narrower screens.
        self.assertIn('<p class="masthead__counts">4 reports. <span class="masthead__more">'
                      'Updated 18 Dec 2026, 2:00 pm AEDT.</span></p>',
                      self.read("stats", "index.html"))

    def test_each_bar_is_as_long_as_its_count_against_the_biggest_in_its_chart(self):
        self.add_four()
        self.build()
        months = {name: svg for name, svg, _ in self.charts()["by-month"]}
        self.assertIn('<rect width="100.00%" height="100%" rx="4"/>', months["Dec 2026"])
        self.assertIn('<rect width="50.00%" height="100%" rx="4"/>', months["Nov 2026"])
        self.assertNotIn("<rect", months["Oct 2026"])
        for svg in months.values():
            self.assertIn('aria-hidden="true"', svg)

    def test_a_second_month_chart_leaves_out_reports_through_yotpo(self):
        for entry_id, supplier in (("2026-09-15-alpha", ""), ("2026-11-04-bravo", "Yotpo"),
                                   ("2026-12-16-charlie", "Yotpo"), ("2026-12-17-delta", "Bazaarvoice")):
            write_entry(self.root, entry_id, good_entry(
                organisation=entry_id[11:].title(), disclosed=entry_id[:10], third_party=supplier,
                sources=[f"https://www.abc.net.au/news/{entry_id}"]))
        self.build()
        charts = self.charts()
        # Straight after the chart of every report.
        self.assertEqual(list(charts)[:3], ["by-month", "by-month-excluding-yotpo", "by-day"])
        self.assertEqual([(name, count) for name, _, count in charts["by-month"]],
                         [("Dec 2026", 2), ("Nov 2026", 1), ("Oct 2026", 0), ("Sep 2026", 1)])
        self.assertEqual([(name, count) for name, _, count in charts["by-month-excluding-yotpo"]],
                         [("Dec 2026", 1), ("Nov 2026", 0), ("Oct 2026", 0), ("Sep 2026", 1)])
        self.assertIn('<h2 class="stats__title" id="by-month-excluding-yotpo">'
                      "By month (excluding Yotpo)</h2>", self.read("stats", "index.html"))

    def test_an_empty_tracker_still_gets_a_stats_page(self):
        self.build()
        charts = self.charts()
        self.assertEqual(charts["by-month"], [])
        self.assertEqual([count for _, _, count in charts["by-day"]], [0] * 7)
        self.assertEqual({count for _, _, count in charts["by-sector"]}, {0})
        self.assertIn('<p class="masthead__counts">0 reports. <span class="masthead__more">'
                      'Updated 18 Dec 2026, 2:00 pm AEDT.</span></p>',
                      self.read("stats", "index.html"))

    def test_the_top_says_when_the_charts_were_counted_and_that_they_keep_up(self):
        self.build()
        page = self.read("stats", "index.html")
        self.assertIn("The charts update each time a report is added.</p>", page)
        # Outside daylight saving the time is given as AEST.
        settings = json.loads((self.root / "config" / "settings.json").read_text(encoding="utf-8"))
        winter = pages.stats_page([], settings, SITE, datetime(2026, 6, 20, 5, 5, tzinfo=timezone.utc))
        self.assertIn('<p class="masthead__counts">0 reports. <span class="masthead__more">'
                      'Updated 20 Jun 2026, 3:05 pm AEST.</span></p>',
                      winter)

    def test_stats_page_carries_the_same_security_rules_as_the_main_page(self):
        self.add_four()
        self.build()

        def rules(page):
            return (re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1),
                    re.search(r'<meta name="referrer" content="([^"]+)"', page).group(1))

        stats = self.read("stats", "index.html")
        self.assertEqual(rules(stats), rules(self.read("index.html")))
        # The one script only keeps the privacy law counter up to date.
        self.assertEqual(re.findall(r"<script[^>]*>", stats), ['<script src="../counter.js" defer>'])
        self.assertNotIn("style=", stats)

    def set_stats_page(self, **values):
        """Put these in place of `stats_page` in the throwaway tracker's settings."""
        path = self.root / "config" / "settings.json"
        settings = json.loads(path.read_text(encoding="utf-8"))
        settings["stats_page"] = values
        path.write_text(json.dumps(settings), encoding="utf-8")

    def test_the_law_counter_counts_days_in_sydney_and_goes_when_taken_out(self):
        self.build()
        page = self.read("stats", "index.html")
        # Screen readers get the whole number, and everyone else a box for each digit.
        self.assertIn('<strong data-days-since="2026-08-31"><span class="stats__days">109</span>'
                      '<span class="stats__digits" aria-hidden="true"><span>1</span><span>0</span>'
                      "<span>9</span></span></strong> days since the government "
                      "published its draft privacy law</p>", page)
        self.assertIn("Published 31 August 2026. Not yet introduced to Parliament.</p>", page)
        # 2 pm UTC on 1 Jan is already 2 Jan in Sydney.
        settings = json.loads((self.root / "config" / "settings.json").read_text(encoding="utf-8"))
        late = pages.stats_page([], settings, SITE, datetime(2027, 1, 1, 14, 0, tzinfo=timezone.utc))
        self.assertIn('<span class="stats__days">124</span>', late)
        self.set_stats_page()
        self.build()
        page = self.read("stats", "index.html")
        for gone in ("draft-privacy-law", "counter.js", "not-on-the-tracker"):
            self.assertNotIn(gone, page)

    def test_a_well_known_name_comes_off_once_a_report_is_about_it(self):
        self.set_stats_page(well_known_names=[
            {"heading": "Shops", "names": [
                {"name": "Alpha's"}, {"name": "Bravo", "also": ["Big Group"]},
                {"name": "Charlie", "also": ["Sister Shop"]}, {"name": "Delta"}, {"name": "Echo"}]},
            {"heading": "Banks", "names": [{"name": "Foxtrot"}]}])

        def names():
            self.build()
            return re.findall(r"<li>([^<]+)</li>", self.read("stats", "index.html").split(
                'id="not-on-the-tracker"')[1].split("</section>")[0])

        self.assertEqual(names(), ["Alpha&#x27;s", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot"])
        for entry_id, fields in (
                ("2026-12-01-alpha-australia", {"organisation": "Alpha Australia"}),
                ("2026-12-02-other-brand", {"organisation": "Other Brand", "parent": "Big Group Ltd"}),
                ("2026-12-03-sister-shop", {"organisation": "Sister Shop"}),
                # Only whole words count, so this is not about Delta.
                ("2026-12-04-deltaville", {"organisation": "Deltaville"}),
                ("2026-12-05-foxtrot", {"organisation": "Foxtrot"})):
            write_entry(self.root, entry_id, good_entry(
                disclosed=entry_id[:10], sources=[f"https://www.abc.net.au/news/{entry_id}"], **fields))
        self.assertEqual(names(), ["Delta", "Echo"])
        page = self.read("stats", "index.html")
        self.assertNotIn(">Banks</h3>", page)
        self.assertIn("2 names, picked by hand.", page)
        self.assertIn("<strong>No report does not mean no breach.</strong>", page)

    def test_the_menu_links_to_the_stats_page_and_the_header_does_not(self):
        self.build()
        main = self.read("index.html")
        menu = main[main.index('<nav class="sidenav"'):main.index("</nav>")]
        header = main[main.index('<header class="masthead"'):main.index("</header>")]
        self.assertIn('<a href="stats/">Stats</a>', menu)
        self.assertNotIn("stats/", header)
        # The page script fills in the links at the top and the bottom. It
        # adds no stats link to either.
        self.assertNotIn("stats", self.read("app.js"))


    def test_reports_are_counted_by_kind_of_data_and_supplier(self):
        for entry_id, data, supplier in (
                ("2026-12-01-alpha", ["names", "identity documents"], "Yotpo"),
                ("2026-12-02-bravo", ["names", "email addresses", "other"], "Yotpo"),
                ("2026-12-03-charlie", [], "Bazaarvoice"),
                ("2026-12-04-delta", ["health information"], "")):
            write_entry(self.root, entry_id, good_entry(
                organisation=entry_id[11:].title(), disclosed=entry_id[:10],
                data_exposed=data, third_party=supplier,
                sources=[f"https://www.abc.net.au/news/{entry_id}"]))
        self.build()
        charts = self.charts()
        page = self.read("stats", "index.html")
        # Most first, kinds with the same count in the order of settings.json,
        # and "Other" last whatever its count.
        self.assertEqual([(name, count) for name, _, count in charts["by-data"]], [
            ("Names", 2), ("Email addresses", 1), ("Identity documents", 1),
            ("Health information", 1), ("Phone numbers", 0), ("Home addresses", 0),
            ("Dates of birth", 0), ("Passwords", 0), ("Financial details", 0),
            ("Tax file numbers", 0), ("Employment records", 0), ("Order history", 0),
            ("Account details", 0), ("Other", 1)])
        self.assertIn("1 report doesn't say what was leaked, so it isn't counted.", page)
        self.assertIn('<p class="stats__headline"><strong>2</strong> reports include ID documents, '
                      "financial details, health information, tax file numbers or passwords.</p>",
                      page)
        self.assertEqual([(name, count) for name, _, count in charts["by-supplier"]],
                         [("Yotpo", 2), ("Bazaarvoice", 1)])
        self.assertIn('<p class="stats__headline"><strong>3 of 4</strong> reports came through '
                      "an outside supplier.</p>", page)

    def test_waits_count_found_and_happened_dates_apart(self):
        for entry_id, disclosed, occurred, kind in (
                ("2026-12-16-alpha", "2026-12-16", "2026-12-10", "found"),
                ("2026-12-16-bravo", "2026-12-16T15:30+11:00", "2026-12-16", "found"),
                ("2026-12-01-charlie", "2026-12-01", "2026-11-01", "found"),
                ("2026-12-17-delta", "2026-12-17", "2026-09-01", ""),
                ("2026-12-17-echo", "2026-12-17", "2026-11-01", "about"),
                ("2026-12-17-foxtrot", "2026-12-17", "", "")):
            write_entry(self.root, entry_id, good_entry(
                organisation=entry_id[11:].title(), disclosed=disclosed,
                occurred=occurred, occurred_is=kind,
                sources=[f"https://www.abc.net.au/news/{entry_id}"]))
        self.build()
        rows = [(name, count) for name, _, count in self.charts()["time-to-public"]]
        names = ["Same day", "1 to 7 days", "8 to 14 days", "15 to 30 days",
                 "31 to 90 days", "Over 90 days"]
        # Found 6, 0 and 30 days before; happened 107 days before. The
        # "about" date and the report with no date are left out.
        self.assertEqual(rows[:6], list(zip(names, [1, 1, 0, 1, 0, 0])))
        self.assertEqual(rows[6:], list(zip(names, [0, 0, 0, 0, 0, 1])))
        page = self.read("stats", "index.html")
        self.assertIn("<strong>3</strong> reports give the date the breach was found. Half were made "
                      "public within 6 days, and the longest took 30 days.", page)
        self.assertIn("<strong>1</strong> report gives the date the breach happened. Half were made "
                      "public within 107 days. 1 took over a month, and the longest took 107 days.",
                      page)
        self.assertEqual(page.count('<ol class="chart chart--wide-names">'), 2)

    def test_an_empty_tracker_gets_the_newer_charts_with_nothing_counted(self):
        self.build()
        charts = self.charts()
        page = self.read("stats", "index.html")
        self.assertEqual({count for _, _, count in charts["by-data"]}, {0})
        self.assertEqual(charts["by-supplier"], [])
        self.assertEqual({count for _, _, count in charts["time-to-public"]}, {0})
        self.assertIn("No reports give the date the breach was found yet.", page)
        self.assertIn("No reports give the date the breach happened yet.", page)
        self.assertIn("<strong>0 of 0</strong> reports came through an outside supplier.", page)


class SupplierPage(PagesFixture):
    def test_the_yotpo_page_is_the_main_page_with_the_search_filled_in(self):
        self.build()
        page = self.read("suppliers", "yotpo", "index.html")
        main = self.read("index.html")
        self.assertIn('<html lang="en-AU" data-up="../../" data-search="yotpo">', page)
        self.assertNotIn("data-search", main)
        self.assertNotIn("data-up", main)
        self.assertEqual(page[page.index("<body>"):].replace('="../../', '="'),
                         main[main.index("<body>"):])

        def rules(text):
            return (re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', text).group(1),
                    re.search(r'<meta name="referrer" content="([^"]+)"', text).group(1))

        self.assertEqual(rules(page), rules(main))
        self.assertEqual(re.findall(FEED_LINK, page), [f"{SITE}feed.xml"])

    def test_every_link_on_the_yotpo_page_leads_to_a_file_on_the_site(self):
        self.build()
        page = self.read("suppliers", "yotpo", "index.html")
        links = [link for link in re.findall(r'\b(?:href|src)="([^"]*)"', page)
                 if not link.startswith(("https:", "#"))]
        self.assertIn("../../app.js", links)
        self.assertIn("../../style.css", links)
        for link in links:
            target = self.out / "suppliers" / "yotpo" / link
            if link.endswith("/"):
                target = target / "index.html"
            self.assertTrue(target.is_file(), link)

    def test_the_yotpo_page_has_its_own_title_and_link_preview(self):
        self.build()
        page = self.read("suppliers", "yotpo", "index.html")
        self.assertEqual(re.findall(r"<title>([^<]*)</title>", page), ["Yotpo breaches | Breach Tracker"])
        self.assertEqual(len(re.findall(r'<meta name="description"', page)), 1)
        self.assertIn('<meta property="og:title" content="Yotpo breaches">', page)
        self.assertIn(f'<meta property="og:url" content="{SITE}suppliers/yotpo/">', page)

    def test_the_menu_links_to_the_yotpo_page(self):
        self.build()
        main = self.read("index.html")
        menu = main[main.index('<nav class="sidenav"'):main.index("</nav>")]
        self.assertIn('<a href="suppliers/yotpo/">Yotpo breaches</a>', menu)


class AffectedLink(PagesFixture):
    def test_the_menu_links_to_the_cyber_gov_au_report_page_in_a_new_tab(self):
        self.build()
        main = self.read("index.html")
        menu = main[main.index('<nav class="sidenav"'):main.index("</nav>")]
        self.assertIn('<a href="https://www.cyber.gov.au/submit-a-report" target="_blank" '
                      'rel="noopener noreferrer">What to do if you\'ve been affected</a>', menu)


class SiteAddress(PagesFixture):
    def test_shipped_settings_carry_a_usable_site_address(self):
        result, _ = self.build()
        self.assertEqual(result["address_problem"], "")
        self.assertTrue((self.out / "feed.xml").is_file())

    def test_odd_or_missing_address_leaves_out_the_feed_sitemap_and_previews(self):
        self.add_two()
        for value in (None, "http://ausbreachtracker.com/", "https://ausbreachtracker.com",
                      "https://ausbreachtracker.com/?x=1", "https://user@ausbreachtracker.com/",
                      "javascript:alert(1)", 5, ["x"]):
            self.set_url(value)
            result, _ = self.build()
            self.assertTrue(result["address_problem"], repr(value))
            for name in ("feed.xml", "sitemap.xml", "robots.txt"):
                self.assertFalse((self.out / name).exists(), (name, value))
            page = self.read("breaches", OTHER_ID, "index.html")
            self.assertNotIn('property="og:', page, repr(value))
            self.assertNotIn("RSS feed", page, repr(value))
            self.assertNotIn("application/rss+xml", page, repr(value))
            self.assertTrue((self.out / "breaches" / GOOD_ID / "index.html").is_file())
