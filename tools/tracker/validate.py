"""Rules every entry must meet.

Everything in this file is a pure check: no network access and no GitHub
calls. The same rules are used when a pull request is assessed and when the
site is built, so an entry that breaks them never reaches the page.

Messages returned from here are posted as comments on pull requests. They
must never repeat text taken from a submission, because a submitter could
use that to make the robot post links or mention other people.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

ENTRY_PATH_RE = re.compile(
    r"^entries/(\d{4}-\d{2}-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*)\.json\Z"
)
ENTRY_ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*\Z")
NOTICE_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}-[a-z0-9]+(?:-[a-z0-9]+)*)\.txt\Z")
MAX_ENTRY_BYTES = 4096
MAX_NOTICE_BYTES = 6000
MAX_ID_LENGTH = 90
MAX_NAME_LENGTH = 80
MAX_SUMMARY_LENGTH = 600     # over 300 is for large hacks only; the forms keep to 300 (intake.py)
MAX_URL_LENGTH = 300

REQUIRED_FIELDS = ("organisation", "sector", "disclosed", "sources")
OPTIONAL_FIELDS = ("parent", "updated", "occurred", "occurred_is", "data_exposed", "third_party",
                   "summary")
ALL_FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS

_LETTERS = "A-Za-z0-9À-ÖØ-öø-ÿ"
NAME_RE = re.compile(rf"^[{_LETTERS}][{_LETTERS} &'’.,()+!\-]*\Z")
SUMMARY_RE = re.compile(rf"^[{_LETTERS} .,;:!?'’\"“”()/&%$+\-–]*\Z")
URLISH_RE = re.compile(
    r"(?i)(https?:|www\.|://|\b[a-z0-9-]+\.(?:com|net|org|au|nz|io|co|info|biz|"
    r"xyz|ru|cn|top|site|online|link|click|app|dev|me|ly|gl)\b)"
)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\Z")
DATETIME_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?(Z|[+-]\d{2}:\d{2})\Z"
)
HOST_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}\Z")
URL_PATH_RE = re.compile(r"^[A-Za-z0-9\-._~!$&'()*+,;=:@%/]*\Z")
URL_QUERY_RE = re.compile(r"^[A-Za-z0-9\-._~!$&'()*+,;=:@%/?]*\Z")
SAFE_KEY_RE = re.compile(r"^[a-z_]{1,30}\Z")

EARLIEST_DISCLOSED = date(2000, 1, 1)
EARLIEST_OCCURRED = date(1990, 1, 1)

# What the occurred date is, when it is not the exact day the breach happened.
#   about: the source gives an approximate date ("on or about")
#   found: the source only says when the breach was found
OCCURRED_KINDS = ("about", "found")

FIX = "fix"        # the submitter needs to change the file
REVIEW = "review"  # nothing wrong with the form, but a person must look


@dataclass(frozen=True)
class Finding:
    kind: str
    message: str


def fix(message: str) -> Finding:
    return Finding(FIX, message)


def review(message: str) -> Finding:
    return Finding(REVIEW, message)


# --------------------------------------------------------------------------
# Loading configuration
# --------------------------------------------------------------------------

def read_list(path: Path) -> list[str]:
    """Read a one-item-per-line text file, ignoring blanks and # notes."""
    if not path.exists():
        return []
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            items.append(line)
    return items


def load_settings(root: Path) -> dict:
    return json.loads((root / "config" / "settings.json").read_text(encoding="utf-8"))


def load_trusted(root: Path) -> list[str]:
    domains = []
    for item in read_list(root / "config" / "trusted-sources.txt"):
        item = item.lower().strip(".")
        if HOST_RE.match(item):
            domains.append(item)
    return domains


def load_blocked(root: Path) -> set[str]:
    return {item.lstrip("@").lower() for item in read_list(root / "config" / "blocked-users.txt")}


def load_crude(root: Path) -> list[str]:
    """The crude-words list, each line reduced the same way names are for matching."""
    words = []
    for item in read_list(root / "config" / "crude-words.txt"):
        item = normalise(item)
        if item and item not in words:
            words.append(item)
    return words


def load_verified(root: Path) -> list[str]:
    return [item for item in read_list(root / "verified.txt") if ENTRY_ID_RE.match(item)]


# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------

def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def slugify(name: str) -> str:
    """Turn an organisation name into the lower-case, hyphenated file name part."""
    text = _strip_accents(name).lower()
    text = re.sub(r"['’ʼ`]", "", text)
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")


def normalise(text: str) -> str:
    """Reduce text to lower-case words separated by single spaces, for matching.

    A possessive ending is dropped, so "Kathmandu's customers" still matches
    the organisation name "Kathmandu".
    """
    text = _strip_accents(text).casefold()
    text = re.sub(r"['’ʼ`]s\b", "", text)
    text = re.sub(r"['’ʼ`]", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return text.strip()


# --------------------------------------------------------------------------
# Reading an entry file
# --------------------------------------------------------------------------

class _DuplicateKey(ValueError):
    pass


def _no_duplicate_keys(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise _DuplicateKey(key)
        seen[key] = value
    return seen


def _reject_constant(_name):
    raise ValueError("not a plain number")


def parse_entry_bytes(raw: bytes) -> tuple[dict | None, list[Finding]]:
    """Turn the raw bytes of an entry file into a dictionary, or explain why not."""
    if len(raw) > MAX_ENTRY_BYTES:
        return None, [fix(f"The file is too large. Entries must be under {MAX_ENTRY_BYTES} bytes.")]
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None, [fix("The file is not plain UTF-8 text.")]
    try:
        data = json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except _DuplicateKey:
        return None, [fix("The file lists the same field twice.")]
    except json.JSONDecodeError as err:
        return None, [fix(
            f"The file is not valid JSON (problem near line {err.lineno}, "
            f"column {err.colno}). A missing comma or quotation mark is the usual cause."
        )]
    except (ValueError, RecursionError):
        return None, [fix("The file is not valid JSON.")]
    if not isinstance(data, dict):
        return None, [fix("The file must be a single JSON object: fields inside { and }.")]
    return data, []


# --------------------------------------------------------------------------
# Field checks
# --------------------------------------------------------------------------

def _check_name(value, label: str, required: bool) -> list[Finding]:
    if value is None or value == "":
        return [fix(f"The {label} is missing.")] if required else []
    if not isinstance(value, str):
        return [fix(f"The {label} must be text in quotation marks.")]
    if len(value) > MAX_NAME_LENGTH:
        return [fix(f"The {label} is too long (limit {MAX_NAME_LENGTH} characters).")]
    if value != value.strip() or "  " in value:
        return [fix(f"The {label} has extra spaces at the start, the end, or doubled inside.")]
    if not NAME_RE.match(value):
        return [fix(
            f"The {label} contains characters that are not allowed. Use letters, "
            "numbers, spaces and simple punctuation only, and no web addresses."
        )]
    if sum(ch.isalnum() for ch in value) < 2:
        return [fix(f"The {label} is too short.")]
    return []


def parse_disclosed(value) -> tuple[date | None, datetime | None]:
    """Return (calendar date as written, exact moment if a time was given)."""
    if not isinstance(value, str):
        return None, None
    if DATE_RE.match(value):
        try:
            return date.fromisoformat(value), None
        except ValueError:
            return None, None
    match = DATETIME_RE.match(value)
    if not match:
        return None, None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        written = date.fromisoformat(match.group(1))
    except ValueError:
        return None, None
    offset = moment.utcoffset()
    if offset is None or not timedelta(hours=-12) <= offset <= timedelta(hours=14):
        return None, None
    return written, moment


def check_url(value) -> tuple[str | None, list[Finding]]:
    """Check one source link. Returns the lower-case host name when it is usable."""
    if not isinstance(value, str) or not value:
        return None, [fix("Each source must be a web address in quotation marks.")]
    if len(value) > MAX_URL_LENGTH:
        return None, [fix(f"A source link is too long (limit {MAX_URL_LENGTH} characters).")]
    if not value.isascii() or any(ch.isspace() or ord(ch) < 33 or ord(ch) == 127 for ch in value):
        return None, [fix("A source link contains spaces or unusual characters.")]
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None, [fix("A source link is not a valid web address.")]
    if parts.scheme != "https":
        return None, [fix("Source links must start with https://")]
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return None, [fix("A source link contains a username or password, which is not allowed.")]
    if port is not None:
        return None, [fix("A source link contains a port number, which is not allowed.")]
    host = (parts.hostname or "").lower()
    if not HOST_RE.match(host) or any(label.startswith("xn--") for label in host.split(".")):
        return None, [fix("A source link does not point to an ordinary website name.")]
    if parts.fragment:
        return None, [fix("Remove the part of the source link after the # sign.")]
    if "@" in parts.path or "@" in parts.query:
        return None, [fix("A source link contains an @ sign, which is not allowed.")]
    if not URL_PATH_RE.match(parts.path) or not URL_QUERY_RE.match(parts.query):
        return None, [fix("A source link contains characters that are not allowed.")]
    return host, []


def is_trusted(host: str, trusted: list[str]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in trusted)


def comparable_url(url: str) -> str:
    """A simplified form of a link, used to spot the same article submitted twice."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    query = f"?{parts.query}" if parts.query else ""
    return host + parts.path.rstrip("/") + query


def expected_id(entry: dict) -> str | None:
    """The file name (without .json) an entry should have, from its own fields."""
    written, _ = parse_disclosed(entry.get("disclosed"))
    organisation = entry.get("organisation")
    if written is None or not isinstance(organisation, str):
        return None
    slug = slugify(organisation)
    if not slug:
        return None
    return f"{written.isoformat()}-{slug}"


def check_entry(entry: dict, entry_id: str, settings: dict,
                now: datetime | None = None) -> list[Finding]:
    """Check the form of one entry. Used for every entry, however it arrived."""
    now = now or datetime.now(timezone.utc)
    findings: list[Finding] = []

    for key in entry:
        if key not in ALL_FIELDS:
            if isinstance(key, str) and SAFE_KEY_RE.match(key):
                findings.append(fix(f"The file has a field the tracker does not use: `{key}`."))
            else:
                findings.append(fix("The file has a field the tracker does not use."))

    organisation_problems = _check_name(
        entry.get("organisation"), "organisation name", required=True
    )
    findings += organisation_problems
    findings += _check_name(entry.get("parent"), "parent company name", required=False)
    findings += _check_name(entry.get("third_party"), "third party name", required=False)

    sector = entry.get("sector")
    if not isinstance(sector, str) or sector not in settings["sectors"]:
        options = ", ".join(f"`{key}`" for key in settings["sectors"])
        findings.append(fix(f"The sector must be one of: {options}."))

    written, moment = parse_disclosed(entry.get("disclosed"))
    if written is None:
        findings.append(fix(
            "The disclosed date must look like `2026-12-17`, or with a time and "
            "time zone like `2026-12-17T14:30+11:00`."
        ))
    else:
        latest_today_anywhere = (now + timedelta(hours=14)).date()
        if written > latest_today_anywhere or (moment and moment > now + timedelta(minutes=10)):
            findings.append(fix("The disclosed date is in the future."))
        if written < EARLIEST_DISCLOSED:
            findings.append(fix("The disclosed date is too far in the past."))

    updated = entry.get("updated")
    if updated not in (None, ""):
        updated_date = None
        if isinstance(updated, str) and DATE_RE.match(updated):
            try:
                updated_date = date.fromisoformat(updated)
            except ValueError:
                updated_date = None
        if updated_date is None:
            findings.append(fix("The updated date must look like `2026-12-22`."))
        elif updated_date > (now + timedelta(hours=14)).date():
            findings.append(fix("The updated date is in the future."))
        elif written is not None and updated_date < written:
            findings.append(fix("The updated date is earlier than the disclosed date."))

    occurred = entry.get("occurred")
    if occurred not in (None, ""):
        occurred_date = None
        if isinstance(occurred, str) and DATE_RE.match(occurred):
            try:
                occurred_date = date.fromisoformat(occurred)
            except ValueError:
                occurred_date = None
        if occurred_date is None:
            findings.append(fix("The occurred date must look like `2026-12-01`."))
        elif occurred_date < EARLIEST_OCCURRED:
            findings.append(fix("The occurred date is too far in the past."))
        elif written is not None and occurred_date > written:
            findings.append(fix("The occurred date is later than the disclosed date."))

    occurred_is = entry.get("occurred_is")
    if occurred_is not in (None, ""):
        if not isinstance(occurred_is, str) or occurred_is not in OCCURRED_KINDS:
            options = ", ".join(f"`{item}`" for item in OCCURRED_KINDS)
            findings.append(fix(f"`occurred_is` must be left empty or be one of: {options}."))
        elif occurred in (None, ""):
            findings.append(fix("`occurred_is` is filled in, but there is no occurred date."))

    max_sources = settings["limits"]["max_sources"]
    sources = entry.get("sources")
    if not isinstance(sources, list) or not 1 <= len(sources) <= max_sources:
        findings.append(fix(
            f"`sources` must be a list of 1 to {max_sources} web addresses inside [ and ]."
        ))
    else:
        seen = set()
        for url in sources:
            host, problems = check_url(url)
            findings += problems
            if host is not None:
                key = comparable_url(url)
                if key in seen:
                    findings.append(fix("The same source link is listed twice."))
                seen.add(key)

    data_exposed = entry.get("data_exposed")
    if data_exposed not in (None, []):
        allowed = settings["data_types"]
        if (not isinstance(data_exposed, list)
                or any(not isinstance(item, str) or item not in allowed for item in data_exposed)):
            options = ", ".join(f"`{item}`" for item in allowed)
            findings.append(fix(f"`data_exposed` must be a list using only: {options}."))
        elif len(set(data_exposed)) != len(data_exposed):
            findings.append(fix("`data_exposed` lists the same item twice."))

    summary = entry.get("summary")
    if summary not in (None, ""):
        if not isinstance(summary, str):
            findings.append(fix("The summary must be text in quotation marks."))
        elif len(summary) > MAX_SUMMARY_LENGTH:
            findings.append(fix(f"The summary is too long (limit {MAX_SUMMARY_LENGTH} characters)."))
        elif summary != summary.strip() or not SUMMARY_RE.match(summary):
            findings.append(fix(
                "The summary contains characters that are not allowed. Use plain "
                "sentences on one line."
            ))
        elif URLISH_RE.search(summary):
            findings.append(fix("The summary must not contain web addresses."))

    if not ENTRY_ID_RE.match(entry_id) or len(entry_id) > MAX_ID_LENGTH:
        findings.append(fix(
            "The file name must be the disclosed date, a hyphen, then the organisation "
            "name in lower case with hyphens, ending in .json."
        ))
    elif not organisation_problems and written is not None:
        expected = expected_id(entry)
        if expected is None or len(expected) > MAX_ID_LENGTH:
            findings.append(fix("The organisation name cannot be turned into a file name."))
        elif expected != entry_id:
            findings.append(fix(
                f"The file name does not match the entry. It should be `{expected}.json`."
            ))
    return findings


def check_trusted_sources(entry: dict, trusted: list[str]) -> list[Finding]:
    """What automatic acceptance needs from the links.

    Every link must be on the trusted list, and must be a plain article
    address. A search page on a trusted website repeats whatever words were
    searched for, so it could be used to make any organisation look reported.
    Links with a question mark, or to a search page, therefore wait for a person.
    """
    findings = []
    for url in entry.get("sources") or []:
        host, problems = check_url(url)
        if problems or host is None:
            continue
        if not is_trusted(host, trusted):
            findings.append(review(
                f"The source `{host}` is not on the trusted list, so a person needs to check it."
            ))
            continue
        parts = urlsplit(url)
        if parts.query:
            findings.append(review(
                f"The link on `{host}` has extra text after a question mark, so a person "
                "needs to check it. If the page opens without that part, remove it."
            ))
        elif any(segment.lower() == "search" for segment in parts.path.split("/")):
            findings.append(review(
                f"The link on `{host}` points to a search page, not an article, so a "
                "person needs to check it."
            ))
    return findings


def check_data_listed(entry: dict) -> list[Finding]:
    """What automatic acceptance needs from the list of what was exposed.

    The tracker is about hacks and leaked data. An outage on its own does not
    belong, and the robot cannot tell one from the other by reading a page.
    So an entry that names no kind of data waits for a person. The list is
    not compared with the source page.
    """
    if entry.get("data_exposed"):
        return []
    return [review(
        "The entry does not say what kind of data was exposed, so a person needs to "
        "check that it reports a hack or a data leak, and not an outage alone."
    )]


def check_crude_words(entry: dict, crude: list[str]) -> list[Finding]:
    """What automatic acceptance needs from the names.

    A name the robot accepts goes on the page before a person has seen it. So
    an entry waits for a person when its organisation, parent company or third
    party contains a word or phrase from `config/crude-words.txt`. Only whole
    words count: a listed word inside a longer word does not hold a name.
    `crude` is the list as `load_crude` returns it. The message does not
    repeat the word.
    """
    for key in ("organisation", "parent", "third_party"):
        value = entry.get(key)
        if not value:
            continue
        text = f" {normalise(value)} "
        if any(f" {word} " in text for word in crude):
            return [review(
                "A name in the entry contains a word on the tracker's crude-words list, "
                "so a person needs to check it."
            )]
    return []


def _comparable_links(entry: dict) -> set[str]:
    return {
        comparable_url(url) for url in entry.get("sources") or []
        if isinstance(url, str) and check_url(url)[0]
    }


def same_report(entry: dict, other: dict, settings: dict) -> str:
    """Why two entries may cover the same report: "link" when they share a
    source link, "organisation" when they name the same organisation within a
    few days of each other, or "" when neither is so."""
    if _comparable_links(entry) & _comparable_links(other):
        return "link"
    names = [item.get("organisation") for item in (entry, other)]
    slugs = [slugify(name) if isinstance(name, str) else "" for name in names]
    dates = [parse_disclosed(item.get("disclosed"))[0] for item in (entry, other)]
    window = timedelta(days=settings["limits"]["duplicate_window_days"])
    if slugs[0] and slugs[0] == slugs[1] and all(dates) and abs(dates[0] - dates[1]) <= window:
        return "organisation"
    return ""


def find_duplicates(entry: dict, entry_id: str, existing: dict[str, dict],
                    settings: dict) -> list[Finding]:
    """Look for an entry that already covers the same report."""
    findings = []
    for other_id, other in sorted(existing.items()):
        if other_id == entry_id:
            continue
        reason = same_report(entry, other, settings)
        if reason == "link":
            findings.append(review(
                f"A source link here is already used by the entry `{other_id}`. "
                "This may be a duplicate."
            ))
        elif reason == "organisation":
            findings.append(review(
                f"The entry `{other_id}` is for the same organisation within a few days. "
                "This may be a duplicate."
            ))
    return findings


def load_entries(root: Path, settings: dict,
                 now: datetime | None = None) -> tuple[dict[str, dict], dict[str, list[Finding]]]:
    """Read every entry file. Returns (good entries, problems by file name)."""
    good: dict[str, dict] = {}
    bad: dict[str, list[Finding]] = {}
    folder = root / "entries"
    if not folder.is_dir():
        return good, bad
    for path in sorted(folder.iterdir()):
        if path.name.startswith(".") or path.name == "README.md" or path.is_dir():
            continue
        relative = f"entries/{path.name}"
        match = ENTRY_PATH_RE.match(relative)
        if not match or path.is_symlink():
            bad[path.name] = [fix("The file name does not follow the entry naming pattern.")]
            continue
        entry, problems = parse_entry_bytes(path.read_bytes())
        if entry is not None:
            problems = check_entry(entry, match.group(1), settings, now)
        if problems:
            bad[path.name] = problems
        else:
            good[match.group(1)] = entry
    return good, bad


# --------------------------------------------------------------------------
# The wording of a notice
# --------------------------------------------------------------------------

def plain_label(value) -> bool:
    """True for short text made of letters, numbers and simple punctuation."""
    return not _check_name(value, "label", required=True)


def check_notice(raw: bytes) -> list[Finding]:
    """Check the text of one notice file.

    A notice is the wording an organisation sent to the people affected. A
    maintainer adds it by hand after taking out every personal detail. The
    checks here are a safety net: no email address and no link gets through.
    """
    if len(raw) > MAX_NOTICE_BYTES:
        return [fix(f"The notice is too long (limit {MAX_NOTICE_BYTES} bytes).")]
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [fix("The notice is not plain UTF-8 text.")]
    if not text.strip():
        return [fix("The notice is empty.")]
    for ch in text:
        code = ord(ch)
        if ((code < 32 and ch not in "\n\r\t") or code == 127
                or 0x202A <= code <= 0x202E or 0x2066 <= code <= 0x2069):
            return [fix("The notice contains hidden or control characters.")]
    if "@" in text:
        return [fix("The notice contains an @ sign. Take out every email address.")]
    if URLISH_RE.search(text):
        return [fix("The notice contains a web address. Take out every link.")]
    return []


def load_notices(root: Path, entry_ids) -> tuple[dict[str, str], dict[str, list[Finding]]]:
    """Read every notice file. Returns (text by entry name, problems by file name).

    A notice file sits in the `notices` folder and has the same name as its
    entry, ending in .txt.
    """
    good: dict[str, str] = {}
    bad: dict[str, list[Finding]] = {}
    folder = root / "notices"
    if not folder.is_dir():
        return good, bad
    for path in sorted(folder.iterdir()):
        if path.name.startswith(".") or path.is_dir():
            continue
        match = NOTICE_NAME_RE.match(path.name)
        if not match or path.is_symlink():
            bad[path.name] = [fix("The file name does not follow the notice naming pattern.")]
            continue
        raw = path.read_bytes()
        problems = check_notice(raw)
        if not problems and match.group(1) not in entry_ids:
            problems = [fix("There is no entry with this name.")]
        if problems:
            bad[path.name] = problems
        else:
            good[match.group(1)] = raw.decode("utf-8-sig").replace("\r\n", "\n").strip()
    return good, bad
