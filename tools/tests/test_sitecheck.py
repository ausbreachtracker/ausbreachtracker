import os
import shutil
import stat
import struct
import tempfile
import unittest
from pathlib import Path

from tracker import sitecheck
from tracker.sitecheck import (CLEAR, FLAGGED, UNCHECKED, Checker, LookupFailed, Reply,
                               make_question, read_reply)

from .helpers import good_entry

CLOUDFLARE, QUAD9 = sitecheck.SERVICES
FOUND, SERVER_FAILED, NO_SUCH_NAME = 0, 2, 3


def reply_bytes(name, code=FOUND, addresses=(), authority=0, extra_answers=0):
    """A lookup reply as a service would send it. `name` is the name asked about."""
    question = make_question(name)[12:]
    flags = 0x8180 | code
    header = struct.pack("!HHHHHH", 0, flags, 1, len(addresses) + extra_answers, authority, 0)
    answers = b""
    for _ in range(extra_answers):   # an alias record, which carries no address
        alias = b"\x05alias\xc0\x0c"
        answers += b"\xc0\x0c" + struct.pack("!HHIH", 5, 1, 60, len(alias)) + alias
    for address in addresses:
        answers += b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 60, 4) + bytes(
            int(part) for part in address.split("."))
    records = b"\xc0\x0c" + struct.pack("!HHIH", 6, 1, 60, 0)
    return header + question + answers + records * authority


def name_in(question):
    """The website name a question is about."""
    labels, position = [], 12
    while question[position]:
        length = question[position]
        labels.append(question[position + 1: position + 1 + length].decode("ascii"))
        position += 1 + length
    return ".".join(labels)


class FakeServices:
    """Answers the way the two real services were seen to answer.

    Cloudflare gives the address 0.0.0.0 for a name on its list. Quad9 says
    "no such name" with no authority record for a name on its list, and with
    one authority record for a name that really does not exist.
    """

    def __init__(self):
        self.listed = {CLOUDFLARE.url: {CLOUDFLARE.test_name}, QUAD9.url: {QUAD9.test_name}}
        self.missing = set()        # names that do not exist at all
        self.down = set()           # service addresses that give no answer
        self.fail_next = {}         # service address -> how many more questions fail
        self.garbled = set()        # service addresses that answer with rubbish
        self.codes = {}             # (service address, name) -> reply code to send
        self.asked = []             # (service address, name) for every question

    def ask(self, url, question):
        name = name_in(question)
        self.asked.append((url, name))
        if url in self.down:
            raise LookupFailed("no answer in time")
        if self.fail_next.get(url, 0) > 0:
            self.fail_next[url] -= 1
            raise LookupFailed("curl stopped with code 28")
        if url in self.garbled:
            return b"<html>Service unavailable</html>"
        if (url, name) in self.codes:
            return reply_bytes(name, self.codes[(url, name)])
        if name in self.listed[url]:
            if url == CLOUDFLARE.url:
                return reply_bytes(name, FOUND, ["0.0.0.0"])
            return reply_bytes(name, NO_SUCH_NAME, authority=0)
        if name in self.missing:
            return reply_bytes(name, NO_SUCH_NAME, authority=1)
        return reply_bytes(name, FOUND, ["203.0.113.10"])

    def questions_about(self, name):
        return [url for url, asked in self.asked if asked == name]


class CheckerCase(unittest.TestCase):
    def setUp(self):
        self.services = FakeServices()
        self.pauses = []
        self.checker = Checker(ask=self.services.ask, pause=self.pauses.append)


class Messages(unittest.TestCase):
    def test_question_asks_for_the_address_of_the_name(self):
        question = make_question("www.Example.com.")
        self.assertEqual(question[:12], struct.pack("!HHHHHH", 0, 0x0100, 1, 0, 0, 0))
        self.assertEqual(question[12:], b"\x03www\x07Example\x03com\x00\x00\x01\x00\x01")

    def test_names_that_cannot_be_looked_up_are_refused(self):
        for name in ("", "a..b", "a" * 64 + ".com", ".".join(["abc"] * 80), "caf\u00e9.com"):
            with self.subTest(name=name), self.assertRaises(LookupFailed):
                make_question(name)

    def test_reply_with_an_address(self):
        reply = read_reply(reply_bytes("abc.net.au", FOUND, ["23.14.140.133"], extra_answers=2),
                           "abc.net.au")
        self.assertEqual(reply, Reply(FOUND, 0, ("23.14.140.133",)))

    def test_reply_saying_no_such_name(self):
        reply = read_reply(reply_bytes("nowhere.example", NO_SUCH_NAME, authority=1),
                           "nowhere.example")
        self.assertEqual(reply, Reply(NO_SUCH_NAME, 1, ()))

    def test_name_is_compared_without_regard_to_capitals_or_a_final_dot(self):
        read_reply(reply_bytes("WWW.Example.COM"), "www.example.com.")

    def test_reply_about_a_different_name_is_refused(self):
        with self.assertRaises(LookupFailed):
            read_reply(reply_bytes("other.example"), "www.example.com")

    def test_rubbish_is_refused_and_never_trips_the_reader_up(self):
        good = reply_bytes("abc.net.au", FOUND, ["23.14.140.133"], authority=1)
        samples = [b"", b"\x00" * 5, b"<html>Service unavailable</html>", good[:20],
                   good[:-3][:40], make_question("abc.net.au"),          # a question, not a reply
                   good[:6] + b"\xff\xff" + good[8:],                    # claims 65,535 answers
                   good[:12] + b"\xc0\x0c" + good[14:],                  # a name that points at itself
                   bytes([255]) * 600]
        for sample in samples:
            with self.subTest(sample=sample[:16]), self.assertRaises(LookupFailed):
                read_reply(sample, "abc.net.au")

    def test_every_cut_short_reply_is_refused_or_read_without_error(self):
        good = reply_bytes("abc.net.au", FOUND, ["23.14.140.133", "23.14.140.134"],
                           authority=1, extra_answers=1)
        for length in range(len(good)):
            try:
                read_reply(good[:length], "abc.net.au")
            except LookupFailed:
                pass


class Verdicts(CheckerCase):
    def test_ordinary_website_is_clear_once_both_services_have_answered(self):
        self.assertEqual(self.checker.verdict("www.abc.net.au"), CLEAR)
        self.assertEqual(self.services.questions_about("www.abc.net.au"),
                         [CLOUDFLARE.url, QUAD9.url])
        self.assertEqual(self.checker.problems(), [])

    def test_only_the_website_name_is_ever_sent(self):
        self.checker.verdict("www.abc.net.au")
        self.assertEqual({name for _, name in self.services.asked},
                         {"www.abc.net.au", CLOUDFLARE.test_name, QUAD9.test_name})

    def test_website_on_cloudflares_list_is_flagged(self):
        self.services.listed[CLOUDFLARE.url].add("bad.example.com")
        self.assertEqual(self.checker.verdict("bad.example.com"), FLAGGED)

    def test_website_on_quad9s_list_is_flagged(self):
        self.services.listed[QUAD9.url].add("bad.example.com")
        self.assertEqual(self.checker.verdict("bad.example.com"), FLAGGED)

    def test_website_that_does_not_exist_is_not_mistaken_for_a_listed_one(self):
        self.services.missing.add("gone.example.com")
        self.assertEqual(self.checker.verdict("gone.example.com"), CLEAR)

    def test_one_service_flagging_is_enough_even_when_the_other_is_down(self):
        self.services.listed[QUAD9.url].add("bad.example.com")
        self.services.down.add(CLOUDFLARE.url)
        self.assertEqual(self.checker.verdict("bad.example.com"), FLAGGED)

    def test_nothing_is_clear_while_a_service_is_down(self):
        for down in (CLOUDFLARE, QUAD9):
            with self.subTest(down=down.name):
                self.setUp()
                self.services.down.add(down.url)
                self.assertEqual(self.checker.verdict("www.abc.net.au"), UNCHECKED)
                self.assertEqual(self.checker.problems(),
                                 [f"{down.name} gave no usable answer (no answer in time)"])

    def test_service_that_cannot_look_a_website_up_leaves_it_unchecked(self):
        self.services.codes[(QUAD9.url, "odd.example.com")] = SERVER_FAILED
        self.assertEqual(self.checker.verdict("odd.example.com"), UNCHECKED)
        self.assertEqual(self.checker.problems(), [], "the service itself is still working")
        self.assertEqual(self.checker.verdict("www.abc.net.au"), CLEAR)

    def test_name_that_cannot_be_looked_up_is_unchecked_without_asking(self):
        self.assertEqual(self.checker.verdict("a" * 64 + ".example.com"), UNCHECKED)
        self.assertEqual(self.services.asked, [])

    def test_answers_are_remembered_for_the_rest_of_the_run(self):
        self.checker.verdict("www.abc.net.au")
        asked = len(self.services.asked)
        self.assertEqual(self.checker.verdict("WWW.ABC.NET.AU."), CLEAR)
        self.assertEqual(len(self.services.asked), asked)


class ProvingItself(CheckerCase):
    def test_each_service_is_tested_with_its_own_name_before_its_first_question(self):
        self.checker.verdict("www.abc.net.au")
        self.assertEqual(self.services.asked[:2],
                         [(CLOUDFLARE.url, CLOUDFLARE.test_name), (CLOUDFLARE.url, "www.abc.net.au")])
        self.assertEqual(self.services.asked[2:],
                         [(QUAD9.url, QUAD9.test_name), (QUAD9.url, "www.abc.net.au")])

    def test_the_test_is_made_once_per_run(self):
        for host in ("a.example.com", "b.example.com", "c.example.com"):
            self.checker.verdict(host)
        self.assertEqual(len(self.services.questions_about(CLOUDFLARE.test_name)), 1)
        self.assertEqual(len(self.services.questions_about(QUAD9.test_name)), 1)

    def test_service_that_stops_refusing_its_test_name_is_not_believed(self):
        for service in (CLOUDFLARE, QUAD9):
            with self.subTest(service=service.name):
                self.setUp()
                self.services.listed[service.url].clear()
                self.assertEqual(self.checker.verdict("www.abc.net.au"), UNCHECKED)
                self.assertEqual(self.checker.problems(),
                                 [f"{service.name} did not refuse its own test name"])
                self.assertEqual(self.services.questions_about("www.abc.net.au").count(service.url),
                                 0, "a service that failed its test is not asked anything else")

    def test_confirm_working_tests_both_services_without_looking_anything_else_up(self):
        self.assertEqual(self.checker.confirm_working(), [])
        self.assertEqual(self.services.asked,
                         [(CLOUDFLARE.url, CLOUDFLARE.test_name), (QUAD9.url, QUAD9.test_name)])

    def test_confirm_working_says_what_is_wrong(self):
        self.services.down.add(CLOUDFLARE.url)
        self.services.garbled.add(QUAD9.url)
        self.assertEqual(self.checker.confirm_working(),
                         ["Cloudflare gave no usable answer (no answer in time)",
                          "Quad9 gave no usable answer (garbled reply)"])


class TryingTwice(CheckerCase):
    def test_one_failed_question_is_asked_again_after_a_pause(self):
        self.checker.confirm_working()
        self.services.fail_next[QUAD9.url] = 1
        self.assertEqual(self.checker.verdict("www.abc.net.au"), CLEAR)
        self.assertEqual(self.pauses, [sitecheck.RETRY_PAUSE])
        self.assertEqual(self.checker.problems(), [])

    def test_two_failures_switch_the_service_off_for_the_rest_of_the_run(self):
        self.checker.confirm_working()
        self.services.fail_next[QUAD9.url] = 2
        self.assertEqual(self.checker.verdict("www.abc.net.au"), UNCHECKED)
        self.assertEqual(self.checker.problems(),
                         ["Quad9 gave no usable answer (curl stopped with code 28)"])
        before = len(self.services.asked)
        self.assertEqual(self.checker.verdict("www.sbs.com.au"), UNCHECKED)
        self.assertEqual(self.services.asked[before:], [(CLOUDFLARE.url, "www.sbs.com.au")],
                         "the service that stopped is not asked again")

    def test_a_dead_service_costs_two_questions_in_a_whole_run(self):
        self.services.down.add(QUAD9.url)
        for number in range(30):
            self.checker.verdict(f"site{number}.example.com")
        self.assertEqual(sum(1 for url, _ in self.services.asked if url == QUAD9.url), 2)


class HeldSubmissions(unittest.TestCase):
    """The notes the robot adds to its comment on a held submission."""

    def setUp(self):
        from .helpers import FakeChecker
        self.checker = FakeChecker()

    def messages(self, sources):
        return [finding.message for finding in
                sitecheck.findings_for(good_entry(sources=sources), self.checker)]

    def test_warnings_come_before_notes(self):
        self.checker.verdicts = {"odd.example.com": "unchecked", "bad.example.com": "flagged"}
        messages = self.messages(["https://odd.example.com/a", "https://fine.example.com/b",
                                  "https://bad.example.com/c"])
        self.assertEqual(len(messages), 2)
        self.assertTrue(messages[0].startswith("**Warning: a safety service lists `bad.example.com`"))
        self.assertTrue(messages[1].startswith("The safety check on `odd.example.com`"))

    def test_only_website_names_that_pass_the_link_rules_are_printed(self):
        self.checker.verdicts = {"bad.example.com": "flagged"}
        tricky = ["https://bad.example.com/x", "https://@someone/x", "https://[::1]/x",
                  "https://EVIL.example.com/<script>", "https://xn--80ak6aa92e.com/",
                  "https://user:pw@bad.example.com/", "https://203.0.113.7/login", "javascript:1"]
        messages = self.messages(tricky)
        self.assertEqual(self.checker.asked, ["bad.example.com"])
        self.assertEqual(len(messages), 1)
        for message in messages:
            self.assertNotIn("@", message)
            self.assertNotIn("<", message)

    def test_all_findings_wait_for_a_person_rather_than_ask_for_a_fix(self):
        self.checker.verdicts = {"bad.example.com": "flagged"}
        findings = sitecheck.findings_for(good_entry(sources=["https://bad.example.com/x"]),
                                          self.checker)
        self.assertEqual([finding.kind for finding in findings], ["review"])


class RealAsker(unittest.TestCase):
    """The command that is run for a real question, tried against a stand-in `curl`."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="tracker-curl-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.old_path = os.environ["PATH"]
        self.addCleanup(os.environ.__setitem__, "PATH", self.old_path)

    def stand_in(self, script):
        program = self.folder / "curl"
        program.write_text("#!/bin/sh\n" + script, encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IEXEC)
        os.environ["PATH"] = f"{self.folder}{os.pathsep}{self.old_path}"

    def test_command_and_reply(self):
        reply = reply_bytes("www.abc.net.au", FOUND, ["23.14.140.133"])
        (self.folder / "reply.bin").write_bytes(reply)
        self.stand_in(f'printf "%s\\n" "$@" > "{self.folder}/arguments.txt"\n'
                      f'cat "{self.folder}/reply.bin"\n')
        question = make_question("www.abc.net.au")
        answer = sitecheck.make_asker()(QUAD9.url, question)
        self.assertEqual(answer, reply)
        arguments = (self.folder / "arguments.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(arguments[0], "--disable", "no settings file may change the command")
        for needed in ("--fail", "--http2", "--silent"):
            self.assertIn(needed, arguments)
        self.assertEqual(arguments[arguments.index("--proto") + 1], "=https")
        self.assertEqual(arguments[arguments.index("--max-time") + 1], str(sitecheck.SECONDS))
        self.assertEqual(arguments[arguments.index("--header") + 1],
                         "accept: application/dns-message")
        address = arguments[-1]
        self.assertTrue(address.startswith(QUAD9.url + "?dns="))
        self.assertRegex(address.split("?dns=")[1], r"^[A-Za-z0-9_-]+\Z")
        self.assertNotIn("www.abc.net.au", address, "the name travels inside the question only")

    def test_failed_command_is_a_failed_question(self):
        self.stand_in("exit 22\n")
        with self.assertRaises(LookupFailed) as failure:
            sitecheck.make_asker()(QUAD9.url, make_question("www.abc.net.au"))
        self.assertEqual(str(failure.exception), "curl stopped with code 22")

    def test_missing_curl_is_a_failed_question(self):
        os.environ["PATH"] = str(self.folder)
        with self.assertRaises(LookupFailed) as failure:
            sitecheck.make_asker()(QUAD9.url, make_question("www.abc.net.au"))
        self.assertEqual(str(failure.exception), "the curl program could not be started")

    def test_oversized_reply_is_cut_off(self):
        self.stand_in(f"head -c {sitecheck.MAX_REPLY_BYTES + 5000} /dev/zero\n")
        answer = sitecheck.make_asker()(QUAD9.url, make_question("www.abc.net.au"))
        self.assertEqual(len(answer), sitecheck.MAX_REPLY_BYTES)


if __name__ == "__main__":
    unittest.main()
