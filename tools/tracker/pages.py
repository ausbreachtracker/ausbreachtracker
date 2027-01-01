"""The pages written beside the main page, from the same records.

  * breaches/<entry name>/ : one page per report. It is plain HTML, so it
    can be read without JavaScript, linked to on its own, and found by
    searching for the organisation.
  * breaches/ : every report by organisation, A to Z. This is the site map
    for people. It links to each report's page.
  * stats/ : bar charts of the reports by month, day of the week, sector, kind
    of data leaked and supplier, and of how long breaches took to be made public.
    Below them are the days since the draft privacy law was published, and
    well-known names with no report here. Both are set in settings.json.
  * suppliers/yotpo/ : the main page, opened with "yotpo" in its search and
    in the compact view, to show the reports whose breach came through Yotpo.
  * feed.xml : the newest reports, and updates to reports, as an RSS feed.
  * sitemap.xml and robots.txt : tell search engines where the pages are.

Each page shows what the main page shows for that report. A summary, or the
wording of a notice, is in the records only once a person has verified the
report, so it reaches these pages and the feed only then. The page of a
report that is not verified yet asks search engines not to list it, and the
report is left out of the sitemap until it is verified.

Every piece of text is escaped before it is written.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter
from datetime import date, datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import validate

FEED_SIZE = 50
PREVIEW_IMAGE = "preview.png"
PREVIEW_ALT = ("The Breach Tracker logo: a shield cracked in two, with a castle battlement "
               "along the top and a seven-pointed star")

# Where people send mistakes and updates. The same address is in site/app.js
# and site/index.html.
UPDATE_FORM = "https://report.ausbreachtracker.com/update"

# The same security rules as the main page, site/index.html. A test keeps
# the two in step.
SECURITY_RULES = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
                  "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'")

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
LONG_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December")
# Monday first, the order date.weekday() counts in.
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# The kinds of data the stats page counts together in the line above its
# "What was leaked" chart.
SENSITIVE = ("identity documents", "financial details", "health information",
             "tax file numbers", "passwords")
# The day ranges in the "How long until it was made public" charts, as
# (name, fewest days, most days). None means no upper end.
WAIT_RANGES = (("Same day", 0, 0), ("1 to 7 days", 1, 7), ("8 to 14 days", 8, 14),
               ("15 to 30 days", 15, 30), ("31 to 90 days", 31, 90), ("Over 90 days", 91, None))
# Time zone names, as the main page shows them.
ZONES = {"+11:00": "AEDT", "+10:00": "AEST", "+10:30": "ACDT", "+09:30": "ACST",
         "+08:00": "AWST", "+00:00": "UTC"}

STATUS = {
    "verified": ("VERIFIED", "Checked by a person."),
    "unverified": ("UNVERIFIED", "Auto-accepted. Not yet checked by a person."),
}


def esc(text) -> str:
    return html.escape(str(text), quote=True)


def site_address(settings: dict) -> tuple[str, str]:
    """The website's own address, from `url` in settings.json.

    The feed, the sitemap and link previews need full addresses. Returns
    (the address, or "") and why it was left out.
    """
    url = settings["site"].get("url")
    if url is None:
        return "", "there is no site `url` in settings.json"
    host, problems = validate.check_url(url)
    if host is None or problems or not urlsplit(url).path.endswith("/") or urlsplit(url).query:
        return "", "the site `url` in settings.json must be a plain https address ending in /"
    return url, ""


def day_text(day: date, long: bool = False) -> str:
    months = LONG_MONTHS if long else MONTHS
    return f"{day.day} {months[day.month - 1]} {day.year}"


def time_text(moment: datetime) -> str:
    """A time as written in the entry, such as "3:30 pm AEDT"."""
    minutes = int(moment.utcoffset().total_seconds() // 60)
    offset = f"{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
    hour = moment.hour % 12 or 12
    half = "am" if moment.hour < 12 else "pm"
    return f"{hour}:{moment.minute:02d} {half} {ZONES.get(offset, 'UTC' + offset)}"


def fold(text: str) -> str:
    """A name as the A to Z order compares it: accents taken off, lower case."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def sector_label(key: str, sectors: dict) -> str:
    return str(sectors.get(key, key))


def happened(record: dict) -> tuple[str, str] | None:
    """The breach date line, as ("Found" or "Happened", the date)."""
    if not record["occurred"]:
        return None
    day = day_text(date.fromisoformat(record["occurred"]))
    if record["occurred_is"] == "found":
        return "Found", day
    return "Happened", ("about " if record["occurred_is"] == "about" else "") + day


def report_card(record: dict, sectors: dict) -> str:
    """The same card the main page draws for a report, with its date on it."""
    written, moment = validate.parse_disclosed(record["disclosed"])
    word, note = STATUS[record["status"]]
    lines = [
        f'<article class="entry entry--{record["status"]}">',
        f'<p class="status status--{record["status"]}"><span class="status__word">{word}</span>'
        f'<span class="status__note">{note}</span></p>',
        '<div class="entry__body">',
        f'<p class="entry__when entry__when--date">Disclosed {day_text(written)}</p>',
    ]
    if moment is not None:
        lines.append(f'<p class="entry__when">{time_text(moment)}</p>')
    lines.append(f'<h2 class="entry__name">{esc(record["organisation"])}</h2>')
    if record["parent"]:
        lines.append(f'<p class="entry__parent">Part of {esc(record["parent"])}</p>')
    if record["summary"]:
        lines.append(f'<p class="entry__summary">{esc(record["summary"])}</p>')
    if record["notice"]:
        lines.append('<details class="entry__notice"><summary>What the notice said</summary>'
                     f'<p class="entry__notice-text">{esc(record["notice"])}</p></details>')
    lines.append('<dl class="facts">')
    lines.append(f'<dt>Sector</dt><dd>{esc(sector_label(record["sector"], sectors))}</dd>')
    if record["data_exposed"]:
        lines.append(f'<dt>Exposed</dt><dd>{esc(", ".join(record["data_exposed"]))}</dd>')
    if record["third_party"]:
        lines.append(f'<dt>Through</dt><dd>{esc(record["third_party"])} (a third party)</dd>')
    when = happened(record)
    if when:
        lines.append(f"<dt>{when[0]}</dt><dd>{esc(when[1])}</dd>")
    links = "".join(
        f'<a href="{esc(source["url"])}" rel="noopener noreferrer nofollow" target="_blank">'
        f'{esc(source["site"])}</a>'
        for source in record["sources"]
    )
    term = "Sources" if len(record["sources"]) > 1 else "Source"
    lines.append(f'<dt class="facts__link-term">{term}</dt><dd>{links}</dd>')
    lines.append("</dl>")
    lines.append(f'<p class="entry__page"><a href="{UPDATE_FORM}?report={esc(record["id"])}">'
                 "Report a mistake or update</a></p>")
    lines.append("</div>")
    lines.append("</article>")
    return "\n".join(lines)


def preview_tags(preview: dict, description: str) -> list[str]:
    """The lines in a page's head that make up its link preview."""
    return [
        f'<meta property="og:type" content="{preview["type"]}">',
        f'<meta property="og:site_name" content="{esc(preview["site_name"])}">',
        f'<meta property="og:title" content="{esc(preview["title"])}">',
        f'<meta property="og:description" content="{esc(description)}">',
        f'<meta property="og:url" content="{esc(preview["url"])}">',
        f'<meta property="og:image" content="{esc(preview["image"])}">',
        f'<meta property="og:image:alt" content="{esc(PREVIEW_ALT)}">',
    ]


def page(*, up: str, title: str, description: str, heading: str, intro: str,
         counts: str, counts_more: str = "", top_links: list[tuple[str, str]], main: str,
         footer_links: list[tuple[str, str]], preview: dict | None,
         listed: bool, feed: dict | None) -> str:
    """One whole page. `up` leads from the page's folder back to the main page.
    `counts_more` is the second half of the count line, which narrower screens
    show on a line of its own."""
    head = [
        "<!doctype html>",
        '<html lang="en-AU">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<meta http-equiv="Content-Security-Policy" content="{SECURITY_RULES}">',
        '<meta name="referrer" content="no-referrer">',
    ]
    if not listed:
        head.append('<meta name="robots" content="noindex">')
    head += [
        f"<title>{esc(title)}</title>",
        f'<meta name="description" content="{esc(description)}">',
    ]
    if feed:
        # Lets browsers and feed readers find the feed by themselves (RSS
        # Autodiscovery). The spec asks for a full address.
        head.append(f'<link rel="alternate" type="application/rss+xml" '
                    f'title="{esc(feed["title"])}" href="{esc(feed["url"])}">')
    if preview:
        head += preview_tags(preview, description)
    head += [
        f'<link rel="icon" href="{up}icon.svg" type="image/svg+xml">',
        f'<link rel="preload" href="{up}fonts/overpass-latin-wght-normal.woff2" as="font" '
        'type="font/woff2" crossorigin>',
        f'<link rel="stylesheet" href="{up}style.css">',
        "</head>",
    ]
    links_html = "".join(f'<a href="{esc(href)}">{esc(label)}</a>' for label, href in top_links)
    body = [
        "<body>",
        '<a class="skip" href="#main">Skip to the content</a>',
        '<div class="page">',
        '<header class="masthead">',
        f"<h1>{esc(heading)}</h1>",
        f'<p class="masthead__tagline">{esc(intro)}</p>',
    ]
    if counts:
        more = f' <span class="masthead__more">{esc(counts_more)}</span>' if counts_more else ""
        body.append(f'<p class="masthead__counts">{esc(counts)}{more}</p>')
    body += [
        f'<nav class="toplinks" aria-label="Pages">{links_html}</nav>',
        "</header>",
        f'<main id="main" tabindex="-1">\n{main}\n</main>',
        '<footer class="footer">',
        "<p>Each report repeats what the linked source says. Open the source to read the details.</p>",
        "<p>A crowdsourced tracker run by one volunteer, with AI oversight and curation. "
        "These pages set no cookies and use no trackers.</p>",
        '<p class="footer__links">'
        + "".join(f'<a href="{esc(href)}">{esc(label)}</a>' for label, href in footer_links)
        + "</p>",
        "</footer>",
        "</div>",
        "</body>",
        "</html>",
    ]
    return "\n".join(head + body) + "\n"


def footer_links(up: str, here: str, site_url: str) -> list[tuple[str, str]]:
    links = [("All reports", up), ("Site map", here)]
    if site_url:
        links.append(("RSS feed", f"{up}feed.xml"))
    links.append(("Report a mistake", UPDATE_FORM))
    return links


def feed_link(settings: dict, site_url: str) -> dict | None:
    """The feed's name and full address, for the link in a page's head."""
    if not site_url:
        return None
    return {"title": settings["site"]["title"], "url": f"{site_url}feed.xml"}


def report_page(record: dict, settings: dict, site_url: str) -> str:
    site = settings["site"]
    written, _ = validate.parse_disclosed(record["disclosed"])
    name = record["organisation"]
    title = f"{name} data breach, disclosed {day_text(written, long=True)}"
    if record["summary"]:
        description = record["summary"]
    else:
        description = f"A report of a data breach at {name}, disclosed {day_text(written, long=True)}."
        if record["data_exposed"]:
            description += f" Exposed: {', '.join(record['data_exposed'])}."
    preview = None
    if site_url:
        preview = {"type": "article", "site_name": site["title"], "title": title,
                   "url": f"{site_url}breaches/{record['id']}/",
                   "image": f"{site_url}{PREVIEW_IMAGE}"}
    return page(
        up="../../", title=f"{title} | {site['title']}", description=description,
        heading=f"{name} data breach", intro=f"From {site['title']}. {site['tagline']}",
        counts="", top_links=[("All reports", "../../"), ("Site map", "../")],
        main=f'<section class="day">\n{report_card(record, settings["sectors"])}\n</section>',
        footer_links=footer_links("../../", "../", site_url),
        preview=preview, listed=record["status"] == "verified",
        feed=feed_link(settings, site_url),
    )


def list_page(records: list[dict], settings: dict, site_url: str) -> str:
    site = settings["site"]
    # Newest first already, so reports with the same name stay newest first.
    ordered = sorted(records, key=lambda record: fold(record["organisation"]))
    items = []
    for record in ordered:
        written, _ = validate.parse_disclosed(record["disclosed"])
        status = "Verified." if record["status"] == "verified" else "Unverified."
        items.append(
            f'<li><a href="{record["id"]}/">{esc(record["organisation"])}</a>'
            f'<span class="sitemap__meta">Disclosed {day_text(written)}. {status}</span></li>'
        )
    count = len(records)
    preview = None
    if site_url:
        preview = {"type": "website", "site_name": site["title"], "title": "All reports, A to Z",
                   "url": f"{site_url}breaches/", "image": f"{site_url}{PREVIEW_IMAGE}"}
    return page(
        up="../", title=f"All reports, A to Z | {site['title']}",
        description=(f"Every report on {site['title']} by organisation, "
                     "each with a link to its own page."),
        heading="All reports, A to Z",
        intro=f"Every report on {site['title']}, by organisation. Each name opens that report's own page.",
        counts=f"{count} report{'' if count == 1 else 's'}.",
        top_links=[("All reports, newest first", "../")],
        main='<ul class="sitemap">\n' + "\n".join(items) + "\n</ul>",
        footer_links=footer_links("../", "./", site_url),
        preview=preview, listed=True, feed=feed_link(settings, site_url),
    )


def month_counts(records: list[dict]) -> list[tuple[str, int]]:
    """Reports per month disclosed, newest month first. Every month from the
    first report to the last gets a row, including a month with none."""
    counts = Counter()
    for record in records:
        written, _ = validate.parse_disclosed(record["disclosed"])
        counts[(written.year, written.month)] += 1
    if not counts:
        return []
    (year, month), last = min(counts), max(counts)
    rows = []
    while (year, month) <= last:
        rows.append((f"{MONTHS[month - 1]} {year}", counts[(year, month)]))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return rows[::-1]


def day_counts(records: list[dict]) -> list[tuple[str, int]]:
    """Reports per day of the week disclosed, Monday first."""
    counts = Counter(validate.parse_disclosed(record["disclosed"])[0].weekday()
                     for record in records)
    return [(name, counts[number]) for number, name in enumerate(DAYS)]


def sector_counts(records: list[dict], sectors: dict) -> list[tuple[str, int]]:
    """Reports per sector, most first. Sectors with the same count keep their
    order in settings.json."""
    counts = Counter(record["sector"] for record in records)
    ranked = sorted(sectors, key=lambda key: -counts[key])
    return [(sector_label(key, sectors), counts[key]) for key in ranked]


def data_counts(records: list[dict], data_types: list[str]) -> list[tuple[str, int]]:
    """Reports listing each kind of data, most first, with "other" last.
    Kinds with the same count keep their order in settings.json."""
    counts = Counter(kind for record in records for kind in record["data_exposed"])
    ranked = sorted((kind for kind in data_types if kind != "other"), key=lambda kind: -counts[kind])
    if "other" in data_types:
        ranked.append("other")
    return [(kind[:1].upper() + kind[1:], counts[kind]) for kind in ranked]


def supplier_counts(records: list[dict]) -> list[tuple[str, int]]:
    """Reports per outside supplier (third party), most first, then A to Z."""
    counts = Counter(record["third_party"] for record in records if record["third_party"])
    return sorted(counts.items(), key=lambda item: (-item[1], item[0].lower()))


def waits(records: list[dict], kind: str) -> list[int]:
    """Days from the breach date to the disclosed date, for each report whose
    breach date is of this kind: "found", or "" for the day it happened.
    Reports with no breach date, or an "about" date, are left out."""
    days = []
    for record in records:
        if record["occurred"] and record["occurred_is"] == kind:
            written, _ = validate.parse_disclosed(record["disclosed"])
            days.append((written - date.fromisoformat(record["occurred"])).days)
    return days


def wait_counts(days: list[int]) -> list[tuple[str, int]]:
    """How many of the waits fall in each of WAIT_RANGES."""
    return [(name, sum(1 for day in days if day >= fewest and (most is None or day <= most)))
            for name, fewest, most in WAIT_RANGES]


def wait_line(days: list[int], what: str) -> str:
    """The line above a wait chart: how many reports give the date, how long
    half of them took to be made public, how many took over a month, if any,
    and the longest. `what` ends the sentence "... give the date the breach
    <what>"."""
    if not days:
        return f"No reports give the date the breach {what} yet."
    ordered = sorted(days)
    # Half of the reports, or more, took this many days or fewer.
    half = ordered[(len(ordered) - 1) // 2]
    over_month = sum(1 for day in days if day > 30)
    plural = "report gives" if len(days) == 1 else "reports give"
    line = (f"<strong>{len(days)}</strong> {plural} the date the breach {what}. "
            f"Half were made public within {half} day{'' if half == 1 else 's'}")
    longest = f"the longest took {ordered[-1]} day{'' if ordered[-1] == 1 else 's'}."
    if over_month:
        return f"{line}. {over_month} took over a month, and {longest}"
    return f"{line}, and {longest}"


def bar(count: int, top: int) -> str:
    """One bar, as long against the row as `count` is against the biggest
    count in its chart, `top`. Rounded at its end and square at its start.
    A count of nought draws no bar."""
    shapes = ""
    if count > 0:
        shapes = (f'<rect width="{count / top * 100:.2f}%" height="100%" rx="4"/>'
                  '<rect width="4" height="100%"/>')
    return (f'<svg class="chart__bar" width="100%" height="16" fill="currentColor" '
            f'aria-hidden="true" focusable="false">{shapes}</svg>')


def chart(rows: list[tuple[str, int]], names_above: bool = False,
          wide_names: bool = False) -> str:
    """A bar chart as a list. Each row has a name, a bar and the count written
    out, so the counts can be read without the bars. Long names go above
    their bars. Wide names, such as the day ranges, get a wider column."""
    top = max((count for _, count in rows), default=0)
    items = [
        f'<li class="chart__row"><span class="chart__name">{esc(name)}</span>'
        f'{bar(count, top)}<span class="chart__count">{count}</span></li>'
        for name, count in rows
    ]
    kind = "chart chart--names-above" if names_above else "chart"
    if wide_names:
        kind = "chart chart--wide-names"
    return f'<ol class="{kind}">\n' + "\n".join(items) + "\n</ol>"


def law_counter(settings: dict, today: date) -> str:
    """Days since the government published its draft privacy law, up to today
    in Sydney. Nothing once `law_counter` is taken out of settings.json.

    The site is only rebuilt when something changes, so counter.js brings the
    number up to date when the page is opened. Each digit is shown in its own
    box, and screen readers get the whole number instead."""
    counter = settings.get("stats_page", {}).get("law_counter")
    if not counter:
        return ""
    since = date.fromisoformat(counter["since"])
    days = str((today - since).days)
    digits = "".join(f"<span>{digit}</span>" for digit in days)
    return (
        '<section class="stats" aria-labelledby="draft-privacy-law">\n'
        '<h2 class="stats__title" id="draft-privacy-law">Waiting on a privacy law</h2>\n'
        f'<p class="stats__counter"><strong data-days-since="{since.isoformat()}">'
        f'<span class="stats__days">{days}</span>'
        f'<span class="stats__digits" aria-hidden="true">{digits}</span></strong> '
        'days since the government published its '
        'draft privacy law</p>\n'
        f'<p class="stats__headline">Published {day_text(since, long=True)}. '
        'Not yet introduced to Parliament.</p>\n'
        f'<p class="stats__headline"><a href="{esc(counter["url"])}" '
        'rel="noopener noreferrer" target="_blank">'
        "Read the draft on the Attorney-General's Department website</a></p>\n"
        '<script src="../counter.js" defer></script>\n</section>')


def has_report(name: dict, records: list[dict]) -> bool:
    """Whether any report is about this name, or about one of the owners,
    sister brands or other spellings in its `also` list. Each is looked for as
    whole words in a report's organisation, parent and supplier."""
    wanted = [f" {validate.normalise(term)} " for term in [name["name"], *name.get("also", [])]]
    return any(term in f" {validate.normalise(record[field])} "
               for record in records for field in ("organisation", "parent", "third_party")
               for term in wanted)


def names_without_reports(records: list[dict], settings: dict) -> str:
    """The well-known names in settings.json that no report here is about. A
    name leaves the list by itself once a report about it is added."""
    groups = []
    for group in settings.get("stats_page", {}).get("well_known_names", []):
        names = [name["name"] for name in group["names"] if not has_report(name, records)]
        if names:
            groups.append((group["heading"], names))
    if not groups:
        return ""
    count = sum(len(names) for _, names in groups)
    lists = "\n".join(
        f'<h3 class="stats__subtitle">{esc(heading)}</h3>\n<ul class="stats__names">\n'
        + "\n".join(f"<li>{esc(name)}</li>" for name in names) + "\n</ul>"
        for heading, names in groups)
    return (
        '<section class="stats" aria-labelledby="not-on-the-tracker">\n'
        '<h2 class="stats__title" id="not-on-the-tracker">'
        "Which Australian organisations haven't had a breach since 2022 (that we know of)?</h2>\n"
        '<p class="stats__note">These are some of Australia\'s most popular organisations, '
        'not all of them.</p>\n'
        '<div class="stats__warning">\n<p><strong>No report does not mean no breach.</strong></p>\n'
        "<p>This is not a list of safe organisations. It only means we found no public report "
        "of a breach since 2022. They may have had one we don't know about, or one before "
        "then.</p>\n</div>\n"
        f"{lists}\n"
        f'<p class="stats__note stats__note--end">{count} name{"" if count == 1 else "s"}, '
        "picked by hand. A name comes off when a report about it is added.</p>\n</section>")


def stats_page(records: list[dict], settings: dict, site_url: str,
               now: datetime) -> str:
    site = settings["site"]
    # When the charts were counted, in Sydney time, such as "4:05 pm AEDT".
    counted = now.astimezone(ZoneInfo("Australia/Sydney"))
    sections = [
        ("by-month", "By month", "The month each breach was disclosed, newest first.",
         chart(month_counts(records))),
        ("by-month-excluding-yotpo", "By month (excluding Yotpo)",
         "The month each breach was disclosed, newest first, leaving out reports that came "
         "through Yotpo.",
         chart(month_counts([record for record in records if record["third_party"] != "Yotpo"]))),
        ("by-day", "By day of the week", "The day of the week each breach was disclosed.",
         chart(day_counts(records))),
        ("by-sector", "By sector", "The sector of the organisation breached, most first.",
         chart(sector_counts(records, settings["sectors"]), names_above=True)),
    ]
    count = len(records)
    listed = [record for record in records if record["data_exposed"]]
    unlisted = count - len(listed)
    sensitive = sum(1 for record in listed if set(SENSITIVE) & set(record["data_exposed"]))
    if unlisted == 1:
        unlisted_note = "1 report doesn't say what was leaked, so it isn't counted."
    else:
        unlisted_note = f"{unlisted} reports don't say what was leaked, so they aren't counted."
    sections.append((
        "by-data", "What was leaked",
        "How many reports list each kind of data, most first. " + unlisted_note,
        f'<p class="stats__headline"><strong>{sensitive}</strong> '
        f"report{' includes' if sensitive == 1 else 's include'} ID documents, financial details, "
        "health information, tax file numbers or passwords.</p>\n"
        + chart(data_counts(records, settings["data_types"]), names_above=True)))
    through = sum(1 for record in records if record["third_party"])
    sections.append((
        "by-supplier", "Through a supplier",
        "Reports where the breach came through an outside supplier, by supplier, most first.",
        f'<p class="stats__headline"><strong>{through} of {count}</strong> '
        f"report{'' if count == 1 else 's'} came through an outside supplier.</p>\n"
        + chart(supplier_counts(records), names_above=True)))
    found, happened_on = waits(records, "found"), waits(records, "")
    sections.append((
        "time-to-public", "How long until it was made public",
        "Days from the breach to the day it was made public. Only reports that give a "
        "date for the breach are counted.",
        '<h3 class="stats__subtitle">From when it was found</h3>\n'
        f'<p class="stats__headline">{wait_line(found, "was found")}</p>\n'
        + chart(wait_counts(found), wide_names=True)
        + '\n<h3 class="stats__subtitle">From when it happened</h3>\n'
        f'<p class="stats__headline">{wait_line(happened_on, "happened")}</p>\n'
        + chart(wait_counts(happened_on), wide_names=True)))
    main = "\n".join(
        f'<section class="stats" aria-labelledby="{key}">\n'
        f'<h2 class="stats__title" id="{key}">{title}</h2>\n'
        f'<p class="stats__note">{note}</p>\n{body}\n</section>'
        for key, title, note, body in sections
    )
    for extra in (law_counter(settings, counted.date()), names_without_reports(records, settings)):
        if extra:
            main += "\n" + extra
    preview = None
    if site_url:
        preview = {"type": "website", "site_name": site["title"], "title": "Stats",
                   "url": f"{site_url}stats/", "image": f"{site_url}{PREVIEW_IMAGE}"}
    return page(
        up="../", title=f"Stats | {site['title']}",
        description=(f"The reports on {site['title']} counted by month, day of the week, sector, "
                     "kind of data and supplier, and how long breaches took to be made public."),
        heading="Stats",
        intro=(f"Every report on {site['title']}, verified or not, counted by month, "
               "day of the week, sector, kind of data leaked and supplier, with how long "
               "breaches took to be made public. The charts update each time a report is added."),
        counts=f"{count} report{'' if count == 1 else 's'}.",
        counts_more=f"Updated {day_text(counted.date())}, {time_text(counted)}.",
        top_links=[("All reports, newest first", "../")],
        main=main,
        footer_links=footer_links("../", "../breaches/", site_url),
        preview=preview, listed=True, feed=feed_link(settings, site_url),
    )


def supplier_page(main_page: str, settings: dict, site_url: str) -> str:
    """The main page, opened with "yotpo" in its search and in the compact
    view. `main_page` is site/index.html. app.js reads the two data-
    attributes added here and does the rest."""
    site = settings["site"]
    title = "Yotpo breaches"
    description = f"Every report on {site['title']} where the breach came through Yotpo, newest first."
    head = [f"<title>{esc(title)} | {esc(site['title'])}</title>",
            f'<meta name="description" content="{esc(description)}">']
    if site_url:
        head += preview_tags({"type": "website", "site_name": site["title"], "title": title,
                              "url": f"{site_url}suppliers/yotpo/",
                              "image": f"{site_url}{PREVIEW_IMAGE}"}, description)
    # The page sits two folders down, so the main page's own links need to
    # lead back up. Full addresses and links within the page stay as they are.
    text = re.sub(r'\b(href|src)="(?!https:|#)', r'\1="../../', main_page)
    text = text.replace('<html lang="en-AU">',
                        '<html lang="en-AU" data-up="../../" data-search="yotpo">', 1)
    return re.sub(r'<title>.*?</title>\s*<meta name="description"[^>]*>',
                  lambda _: "\n".join(head), text, count=1)


def feed_time(value: str) -> datetime:
    """The moment a feed item counts from. A date without a time counts from
    the start of that day, in UTC."""
    written, moment = validate.parse_disclosed(value)
    if moment is None:
        moment = datetime(written.year, written.month, written.day, tzinfo=timezone.utc)
    return moment


def feed_text(record: dict, sectors: dict) -> str:
    """The body of one feed item, as HTML."""
    word, note = STATUS[record["status"]]
    parts = [f"<p><strong>{word}.</strong> {note}</p>"]
    if record["summary"]:
        parts.append(f"<p>{esc(record['summary'])}</p>")
    written, _ = validate.parse_disclosed(record["disclosed"])
    facts = [f"Disclosed: {day_text(written)}",
             f"Sector: {esc(sector_label(record['sector'], sectors))}"]
    if record["parent"]:
        facts.append(f"Part of: {esc(record['parent'])}")
    if record["data_exposed"]:
        facts.append(f"Exposed: {esc(', '.join(record['data_exposed']))}")
    if record["third_party"]:
        facts.append(f"Through: {esc(record['third_party'])} (a third party)")
    when = happened(record)
    if when:
        facts.append(f"{when[0]}: {esc(when[1])}")
    parts.append("<p>" + "<br>".join(facts) + "</p>")
    links = ", ".join(f'<a href="{esc(source["url"])}">{esc(source["site"])}</a>'
                      for source in record["sources"])
    parts.append(f"<p>{'Sources' if len(record['sources']) > 1 else 'Source'}: {links}</p>")
    return "".join(parts)


def feed_items(records: list[dict]) -> list[tuple[datetime, dict, bool]]:
    """The newest feed items, newest first, as (when, report, whether it is an
    update).

    Every report is an item from the time it was published here, not the date
    it was disclosed, so an older breach that is added late still gets in. The
    disclosed date stands in when the time is not known. A report with an
    `updated` date is also a second item on that day.
    """
    items = [(feed_time(record["published"] or record["disclosed"]), record, False)
             for record in records]
    items += [(feed_time(record["updated"]), record, True)
              for record in records if record["updated"]]
    # Items with the same time stay in the order of the main page.
    items.sort(key=lambda item: item[0], reverse=True)
    return items[:FEED_SIZE]


def feed(records: list[dict], settings: dict, site_url: str, now: datetime) -> str:
    """The newest reports and updates as an RSS 2.0 feed, newest first."""
    site = settings["site"]
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0">',
        "<channel>",
        f"<title>{esc(site['title'])}</title>",
        f"<link>{esc(site_url)}</link>",
        f"<description>{esc(site['tagline'])}</description>",
        "<language>en-AU</language>",
        f"<lastBuildDate>{format_datetime(now.astimezone(timezone.utc))}</lastBuildDate>",
    ]
    for when, record, is_update in feed_items(records):
        link = f"{site_url}breaches/{record['id']}/"
        title = f"{record['organisation']} data breach"
        guid = f'<guid isPermaLink="true">{esc(link)}</guid>'
        text = feed_text(record, settings["sectors"])
        if is_update:
            # Feed readers tell items apart by guid, so each update needs its own.
            title = f"Update: {title}"
            guid = f'<guid isPermaLink="false">{esc(link)}#updated-{record["updated"]}</guid>'
            day = day_text(date.fromisoformat(record["updated"]))
            text = f"<p>New information was added to this report on {day}.</p>{text}"
        lines += [
            "<item>",
            f"<title>{esc(title)}</title>",
            f"<link>{esc(link)}</link>",
            guid,
            f"<pubDate>{format_datetime(when)}</pubDate>",
            f"<category>{esc(sector_label(record['sector'], settings['sectors']))}</category>",
            f"<description>{esc(text)}</description>",
            "</item>",
        ]
    lines += ["</channel>", "</rss>"]
    return "\n".join(lines) + "\n"


def sitemap(records: list[dict], site_url: str) -> str:
    """The main page, the A to Z page, the stats page, the Yotpo page and
    every verified report's page."""
    addresses = [site_url, f"{site_url}breaches/", f"{site_url}stats/",
                 f"{site_url}suppliers/yotpo/"] + [
        f"{site_url}breaches/{record['id']}/" for record in records
        if record["status"] == "verified"
    ]
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    lines += [f"<url><loc>{esc(address)}</loc></url>" for address in addresses]
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def write(out: Path, records: list[dict], settings: dict, site_url: str,
          now: datetime) -> None:
    """Write every page, and the feed, sitemap and robots file when the
    site's address is known."""
    folder = out / "breaches"
    folder.mkdir()
    for record in records:
        (folder / record["id"]).mkdir()
        (folder / record["id"] / "index.html").write_text(
            report_page(record, settings, site_url), encoding="utf-8")
    (folder / "index.html").write_text(
        list_page(records, settings, site_url), encoding="utf-8")
    (out / "stats").mkdir()
    (out / "stats" / "index.html").write_text(
        stats_page(records, settings, site_url, now), encoding="utf-8")
    (out / "suppliers" / "yotpo").mkdir(parents=True)
    (out / "suppliers" / "yotpo" / "index.html").write_text(
        supplier_page((out / "index.html").read_text(encoding="utf-8"), settings, site_url),
        encoding="utf-8")
    if site_url:
        (out / "feed.xml").write_text(feed(records, settings, site_url, now), encoding="utf-8")
        (out / "sitemap.xml").write_text(sitemap(records, site_url), encoding="utf-8")
        (out / "robots.txt").write_text(f"Sitemap: {site_url}sitemap.xml\n", encoding="utf-8")
