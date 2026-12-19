"""Asks two public safety services whether a website is known to be harmful.

Both are lookup services: given a website name they normally answer with its
address, and they refuse for names on their lists of malware and phishing
websites.

  * Cloudflare 1.1.1.1 for Families
  * Quad9

How the answers are used:

  * FLAGGED    either service refuses the name as harmful.
  * CLEAR      both services answered, and neither refused it.
  * UNCHECKED  neither of those could be established.

Built to fail safe:
  * Only the website name is sent, never the full link.
  * A service is believed only while it proves it is working. Before its
    first real question in a run it is asked about its own published test
    name, which it must refuse. A service that does not is treated as not
    working, and then nothing can come back CLEAR.
  * Each question is tried twice. A service that still gives no usable
    answer is not asked again in that run.
  * A reply is read as data, at most 64 KB of it, with a time limit.

The questions are sent with the `curl` program, because Quad9 only answers
over HTTP/2, which Python's own tools do not speak.
"""

from __future__ import annotations

import base64
import struct
import subprocess
import time
from dataclasses import dataclass
from typing import Callable

from .validate import Finding, check_url, review

CLEAR = "clear"
FLAGGED = "flagged"
UNCHECKED = "unchecked"

SECONDS = 10                 # time allowed for one question
RETRY_PAUSE = 2              # seconds to wait before the second try
MAX_REPLY_BYTES = 65536
MAX_NAME_LENGTH = 253        # the longest website name a lookup can carry
LOOKUPS_PER_SUBMISSION = 6   # websites looked up for one held submission

FOUND = 0                    # reply codes every lookup service uses
NO_SUCH_NAME = 3


class LookupFailed(Exception):
    """A question got no usable answer."""


class NotWorking(Exception):
    """A safety service is not working, so no link can be confirmed as clear."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = list(problems)


@dataclass(frozen=True)
class Reply:
    code: int                    # FOUND, NO_SUCH_NAME or another reply code
    authority: int               # how many authority records came with it
    addresses: tuple[str, ...]   # the addresses in the answer, if any


@dataclass(frozen=True)
class Service:
    name: str
    url: str
    test_name: str                       # a name the service itself says it always refuses
    refuses: Callable[[Reply], bool]


def _cloudflare_refuses(reply: Reply) -> bool:
    # Cloudflare answers a listed name with the placeholder address 0.0.0.0.
    return "0.0.0.0" in reply.addresses


def _quad9_refuses(reply: Reply) -> bool:
    # Quad9 answers a listed name with "no such name". It marks the difference
    # from a name that really does not exist by sending no authority record.
    return reply.code == NO_SUCH_NAME and reply.authority == 0


SERVICES = (
    Service("Cloudflare", "https://security.cloudflare-dns.com/dns-query",
            "malware.testcategory.com", _cloudflare_refuses),
    Service("Quad9", "https://dns.quad9.net/dns-query",
            "isitblocked.org", _quad9_refuses),
)


# --------------------------------------------------------------------------
# The standard lookup message: writing the question, reading the reply
# --------------------------------------------------------------------------

def make_question(name: str) -> bytes:
    """The message that asks a lookup service for the address of a website name."""
    name = name.rstrip(".")
    labels = name.split(".")
    if (not name.isascii() or len(name) > MAX_NAME_LENGTH
            or any(not 0 < len(label) < 64 for label in labels)):
        raise LookupFailed("the name cannot be looked up")
    header = struct.pack("!HHHHHH", 0, 0x0100, 1, 0, 0, 0)
    body = b"".join(bytes([len(label)]) + label.encode("ascii") for label in labels)
    return header + body + b"\x00" + struct.pack("!HH", 1, 1)


def _read_name(message: bytes, position: int) -> tuple[str, int]:
    """Read one name from a reply. Returns (name, position just after it)."""
    labels: list[str] = []
    after = None           # where reading carries on once a pointer has been followed
    for _ in range(128):   # no real name needs more steps than this
        length = message[position]
        if length == 0:
            return ".".join(labels), after if after is not None else position + 1
        if length & 0xC0 == 0xC0:
            if after is None:
                after = position + 2
            position = ((length & 0x3F) << 8) | message[position + 1]
            continue
        if length & 0xC0:
            break
        label = message[position + 1: position + 1 + length]
        if len(label) != length:
            break
        labels.append(label.decode("ascii", errors="replace"))
        position += 1 + length
    raise LookupFailed("garbled reply")


def read_reply(message: bytes, name: str) -> Reply:
    """Pick out of a reply the few facts that are used. Raises LookupFailed."""
    try:
        _, flags, questions, answers, authority, _ = struct.unpack("!HHHHHH", message[:12])
        if not flags & 0x8000 or questions != 1:
            raise LookupFailed("garbled reply")
        asked, position = _read_name(message, 12)
        if asked.lower() != name.rstrip(".").lower():
            raise LookupFailed("the reply is about a different name")
        position += 4
        addresses = []
        for _ in range(answers):
            _, position = _read_name(message, position)
            kind, _, _, length = struct.unpack("!HHIH", message[position:position + 10])
            position += 10
            data = message[position:position + length]
            if len(data) != length:
                raise LookupFailed("garbled reply")
            if kind == 1 and length == 4:
                addresses.append(".".join(str(part) for part in data))
            position += length
    except (IndexError, struct.error):
        raise LookupFailed("garbled reply") from None
    return Reply(flags & 0x000F, authority, tuple(addresses))


# --------------------------------------------------------------------------
# Asking a service
# --------------------------------------------------------------------------

Asker = Callable[[str, bytes], bytes]


def make_asker() -> Asker:
    """The real way of asking a service. Tests supply their own instead.

    The command is run as a list of arguments, never through a shell. The
    only part that varies is the question, which is written in letters,
    digits, "-" and "_" alone.
    """

    def ask(url: str, question: bytes) -> bytes:
        encoded = base64.urlsafe_b64encode(question).rstrip(b"=").decode("ascii")
        command = [
            "curl", "--disable", "--silent", "--show-error", "--fail", "--http2",
            "--proto", "=https", "--max-time", str(SECONDS),
            "--max-filesize", str(MAX_REPLY_BYTES),
            "--header", "accept: application/dns-message",
            f"{url}?dns={encoded}",
        ]
        try:
            done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=SECONDS + 5)
        except subprocess.TimeoutExpired:
            raise LookupFailed("no answer in time") from None
        except OSError:
            raise LookupFailed("the curl program could not be started") from None
        if done.returncode != 0:
            raise LookupFailed(f"curl stopped with code {done.returncode}")
        return done.stdout[:MAX_REPLY_BYTES]

    return ask


class Checker:
    """Looks website names up for one run, and remembers every answer."""

    def __init__(self, ask: Asker | None = None,
                 pause: Callable[[float], None] = time.sleep,
                 services: tuple[Service, ...] = SERVICES):
        self._ask = ask or make_asker()
        self._pause = pause
        self._services = services
        # Service name -> None while it is working, or what is wrong with it.
        # A service that has not been used yet is not in here.
        self._status: dict[str, str | None] = {}
        self._verdicts: dict[str, str] = {}

    def _put(self, service: Service, name: str) -> Reply:
        """Ask one question, trying twice. A second failure switches the service off."""
        question = make_question(name)
        reason = ""
        for attempt in (1, 2):
            try:
                return read_reply(self._ask(service.url, question), name)
            except LookupFailed as err:
                reason = str(err)
                if attempt == 1:
                    self._pause(RETRY_PAUSE)
        self._status[service.name] = f"{service.name} gave no usable answer ({reason})"
        raise LookupFailed(reason)

    def _working(self, service: Service) -> bool:
        """Has this service proved itself in this run? It is tested on first use."""
        if service.name not in self._status:
            self._status[service.name] = None
            try:
                reply = self._put(service, service.test_name)
            except LookupFailed:
                pass   # _put has recorded what went wrong
            else:
                if not service.refuses(reply):
                    self._status[service.name] = (
                        f"{service.name} did not refuse its own test name"
                    )
        return self._status[service.name] is None

    def _look_up(self, host: str) -> str:
        try:
            make_question(host)
        except LookupFailed:
            return UNCHECKED
        cleared = 0
        for service in self._services:
            if not self._working(service):
                continue
            try:
                reply = self._put(service, host)
            except LookupFailed:
                continue
            if service.refuses(reply):
                return FLAGGED
            if reply.code in (FOUND, NO_SUCH_NAME):
                cleared += 1
        return CLEAR if cleared == len(self._services) else UNCHECKED

    def verdict(self, host: str) -> str:
        """CLEAR, FLAGGED or UNCHECKED for one website name."""
        host = host.rstrip(".").lower()
        if host not in self._verdicts:
            self._verdicts[host] = self._look_up(host)
        return self._verdicts[host]

    def confirm_working(self) -> list[str]:
        """Test every service now. Returns what is wrong, or an empty list."""
        for service in self._services:
            self._working(service)
        return self.problems()

    def problems(self) -> list[str]:
        """What is known to be wrong with the services so far in this run."""
        return [reason for reason in self._status.values() if reason]


# --------------------------------------------------------------------------
# What the robot tells a maintainer about a held submission
# --------------------------------------------------------------------------

def findings_for(entry: dict, checker) -> list[Finding]:
    """Warnings about the websites a held submission links to, worst first.

    A website name is only looked up or printed once it has passed the same
    checks as any link: an ordinary lower-case name with no odd characters.
    """
    sources = entry.get("sources")
    if not isinstance(sources, list):
        return []
    hosts: list[str] = []
    for url in sources:
        host, problems = check_url(url)
        if host is not None and not problems and host not in hosts:
            hosts.append(host)
    warnings, notes = [], []
    for host in hosts[:LOOKUPS_PER_SUBMISSION]:
        verdict = checker.verdict(host)
        if verdict == FLAGGED:
            warnings.append(review(
                f"**Warning: a safety service lists `{host}` as a harmful website. "
                "Do not open that link.**"
            ))
        elif verdict == UNCHECKED:
            notes.append(review(
                f"The safety check on `{host}` could not be completed, so take care "
                "with that link."
            ))
    if len(hosts) > LOOKUPS_PER_SUBMISSION:
        notes.append(review(
            "This submission links to more websites than the safety check looks at, "
            "so take care with the others."
        ))
    return warnings + notes
