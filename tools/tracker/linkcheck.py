"""Loads each submitted source page once and checks it is about the organisation.

This is the main filter against rubbish submissions: a link on a trusted
website is not enough, the page behind it has to name the organisation next
to words about a breach.

It also guards against old news being passed off as new: when a page states
the day it was published, the entry's disclosed date may not be later than
that day.

Safety rules followed here:
  * Only https pages on the trusted list are ever requested, including after
    a redirect.
  * The website's robots.txt is honoured. If it says no, a person checks instead.
  * At most 2 MB of a page is read, and nothing from the page is ever run.
"""

from __future__ import annotations

import re
import urllib.error
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from typing import Callable
from urllib.parse import urljoin, urlsplit

from .validate import (Finding, check_url, fix, is_trusted, normalise,
                       parse_disclosed, review)

BOT_NAME = "breach-tracker-bot"
MAX_BYTES = 2_000_000
MAX_REDIRECTS = 5
TIMEOUT_SECONDS = 20
KEYWORD_WINDOW = 400
REDIRECT_CODES = (301, 302, 303, 307, 308)
# The tag news pages use to state when an article was first published.
PUBLISHED_TAG = "article:published_time"
# Room for the tag being written in another time zone than the entry's date.
PUBLISHED_GRACE = timedelta(days=1)
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December")


@dataclass
class Response:
    status: int                       # 0 means the request failed outright
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""


Getter = Callable[[str], Response]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Stop urllib following redirects by itself, so each hop can be checked."""

    def redirect_request(self, *args, **kwargs):
        return None


def user_agent(repo: str) -> str:
    return f"{BOT_NAME}/1.0 (+https://github.com/{repo})"


def make_getter(agent: str) -> Getter:
    """The real page loader. Tests supply their own instead."""
    opener = urllib.request.build_opener(_NoRedirect)

    def get(url: str) -> Response:
        request = urllib.request.Request(url, headers={
            "User-Agent": agent,
            "Accept": "text/html,application/xhtml+xml;q=0.9,text/plain;q=0.5",
            "Accept-Language": "en-AU,en;q=0.8",
        })
        try:
            with opener.open(request, timeout=TIMEOUT_SECONDS) as reply:
                body = reply.read(MAX_BYTES)
                headers = {key.lower(): value for key, value in reply.headers.items()}
                return Response(reply.status, headers, body)
        except urllib.error.HTTPError as err:
            headers = {key.lower(): value for key, value in (err.headers or {}).items()}
            return Response(err.code, headers, b"")
        except (urllib.error.URLError, OSError, ValueError):
            return Response(0, {}, b"")

    return get


def _follow(url: str, trusted: list[str], get: Getter) -> tuple[Response | None, str]:
    """Request a page, checking every redirect stays on the trusted list.

    Returns (response, "") on success or (None, reason) on failure.
    """
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        host, problems = check_url(current)
        if problems or host is None or not is_trusted(host, trusted):
            return None, "it redirects to a website that is not on the trusted list"
        response = get(current)
        if response.status in REDIRECT_CODES:
            location = response.headers.get("location", "")
            if not location:
                return None, "it redirects without saying where to"
            current = urljoin(current, location).split("#", 1)[0]
            continue
        return response, ""
    return None, "it redirects too many times"


def robots_allows(url: str, trusted: list[str], get: Getter,
                  cache: dict[str, urllib.robotparser.RobotFileParser | None]) -> bool | None:
    """True or False from the website's robots.txt, or None if it could not be read."""
    host = urlsplit(url).hostname or ""
    if host not in cache:
        parser: urllib.robotparser.RobotFileParser | None = urllib.robotparser.RobotFileParser()
        response, _ = _follow(f"https://{host}/robots.txt", trusted, get)
        if response is None or response.status == 0 or response.status >= 500:
            parser = None
        elif response.status in (401, 403):
            parser.parse(["User-agent: *", "Disallow: /"])
        elif response.status >= 400:
            parser.parse([])
        else:
            parser.parse(response.body.decode("utf-8", errors="replace").splitlines())
        cache[host] = parser
    parser = cache[host]
    if parser is None:
        return None
    return parser.can_fetch(BOT_NAME, url)


# --------------------------------------------------------------------------
# Turning a web page into plain text
# --------------------------------------------------------------------------

class _TextExtractor(HTMLParser):
    SKIPPED = {"script", "style", "noscript", "template", "svg", "iframe"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title: list[str] = []
        self.body: list[str] = []
        self.published: str | None = None
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIPPED:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "meta" and self.published is None and not self._skip_depth:
            fields = dict(attrs)
            label = fields.get("property") or fields.get("name") or ""
            if label.strip().lower() == PUBLISHED_TAG:
                self.published = fields.get("content") or ""

    def handle_endtag(self, tag):
        if tag in self.SKIPPED:
            if self._skip_depth:
                self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip_depth:
            return
        (self.title if self._in_title else self.body).append(data)


_META_CHARSET_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9_\-]+)""", re.I)
_HEADER_CHARSET_RE = re.compile(r"charset\s*=\s*\"?([A-Za-z0-9_\-]+)", re.I)


def decode_html(response: Response) -> str:
    name = None
    match = _HEADER_CHARSET_RE.search(response.headers.get("content-type", ""))
    if match:
        name = match.group(1)
    else:
        meta = _META_CHARSET_RE.search(response.body[:4096])
        if meta:
            name = meta.group(1).decode("ascii", errors="replace")
    for candidate in (name, "utf-8"):
        if not candidate:
            continue
        try:
            return response.body.decode(candidate, errors="replace")
        except LookupError:
            continue
    return response.body.decode("utf-8", errors="replace")


def extract_page(html: str) -> tuple[str, str, date | None]:
    """Return (page title, visible body text, day published if the page states one)."""
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # a badly broken page: use whatever was read so far
        pass
    return " ".join(parser.title), " ".join(parser.body), parse_published(parser.published)


def parse_published(value: str | None) -> date | None:
    """The day written in a page's published-time tag, or None if it is not a date."""
    if not value or len(value) > 40:
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).date()
    except ValueError:
        return None


def day_label(day: date) -> str:
    return f"{day.day} {MONTH_NAMES[day.month - 1]} {day.year}"


# --------------------------------------------------------------------------
# Does the page report a breach at this organisation?
# --------------------------------------------------------------------------

def mentions(text: str, name: str) -> bool:
    """Whole-phrase match on already normalised text."""
    return bool(name) and f" {name} " in f" {text} "


def mentioned_near_keyword(body: str, name: str, keywords: list[str],
                           window: int = KEYWORD_WINDOW) -> bool:
    if not name:
        return False
    padded = f" {body} "
    needle = f" {name} "
    start = 0
    while True:
        index = padded.find(needle, start)
        if index < 0:
            return False
        nearby = padded[max(0, index - window): index + len(needle) + window]
        if any(keyword in nearby for keyword in keywords):
            return True
        start = index + 1


def organisation_reported(title: str, body: str, organisation: str,
                          keywords: list[str]) -> bool:
    """All arguments already normalised."""
    if mentions(title, organisation) and any(k in title or k in body for k in keywords):
        return True
    return mentioned_near_keyword(body, organisation, keywords)


def named_with_organisation(title: str, body: str, name: str, organisation: str,
                            window: int = KEYWORD_WINDOW) -> bool:
    """True when a parent company or third party is named close to the organisation.

    Either both are in the page title, or they sit within `window` characters
    of each other in the text. A name that only appears somewhere else on the
    page does not count: that could be a headline in a list of other stories,
    or a reader's comment. All arguments already normalised.
    """
    if not name or not organisation:
        return False
    if mentions(title, name) and mentions(title, organisation):
        return True
    return mentioned_near_keyword(body, name, [f" {organisation} "], window)


def check_sources(entry: dict, trusted: list[str], settings: dict,
                  get: Getter) -> list[Finding]:
    """Load every source page and compare it with the entry.

    Almost every problem is a REVIEW finding: the form of the entry is fine,
    but a person has to look because the robot could not confirm the link.
    The exception is a disclosed date later than the day the page says it was
    published, which the submitter can correct.
    """
    findings: list[Finding] = []
    organisation = normalise(entry["organisation"])
    disclosed, _ = parse_disclosed(entry.get("disclosed"))
    keywords = [normalise(word) for word in settings["breach_keywords"]]
    extras = {}
    if entry.get("parent"):
        extras["parent company"] = normalise(entry["parent"])
    if entry.get("third_party"):
        extras["third party"] = normalise(entry["third_party"])
    found_extras: set[str] = set()
    robots_cache: dict = {}

    for url in entry["sources"]:
        host = urlsplit(url).hostname or ""
        allowed = robots_allows(url, trusted, get, robots_cache)
        if allowed is None:
            findings.append(review(
                f"The robot could not read the automatic-access rules for `{host}`, "
                "so a person needs to check that link."
            ))
            continue
        if allowed is False:
            findings.append(review(
                f"`{host}` does not allow robots to load this page, "
                "so a person needs to check that link."
            ))
            continue
        response, reason = _follow(url, trusted, get)
        if response is None:
            findings.append(review(
                f"The link on `{host}` could not be checked automatically because {reason}."
            ))
            continue
        if response.status != 200:
            detail = f"the website answered with code {response.status}" if response.status else \
                "the website did not answer"
            findings.append(review(
                f"The link on `{host}` could not be checked automatically because {detail}."
            ))
            continue
        content_type = response.headers.get("content-type", "").lower()
        if not (content_type.startswith("text/html")
                or content_type.startswith("application/xhtml+xml")):
            findings.append(review(
                f"The link on `{host}` is not an ordinary web page (it may be a PDF), "
                "so a person needs to check it."
            ))
            continue
        title, body, published = extract_page(decode_html(response))
        title, body = normalise(title), normalise(body)
        if not organisation_reported(title, body, organisation, keywords):
            findings.append(review(
                f"The page on `{host}` does not appear to report a breach at the "
                "organisation named in the entry."
            ))
        elif (published is not None and disclosed is not None
              and disclosed > published + PUBLISHED_GRACE):
            # Old news passed off as new: the page is older than the day the
            # entry says the breach became public.
            findings.append(fix(
                f"The page on `{host}` gives its publication date as {day_label(published)}, "
                "which is before the disclosed date in this entry. A page cannot report "
                "a breach before it became public. If the date in the entry is wrong, "
                "change `disclosed` and the file name to match the source."
            ))
        for label, name in extras.items():
            if named_with_organisation(title, body, name, organisation):
                found_extras.add(label)

    if not findings:
        for label in extras:
            if label not in found_extras:
                findings.append(review(
                    f"None of the source pages mention the {label} given in the entry "
                    "close to the organisation's name."
                ))
    return findings
