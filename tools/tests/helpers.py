"""Shared bits for the tests. All organisations and links here are made up."""

from __future__ import annotations

import json
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 18, 3, 0, tzinfo=timezone.utc)

GOOD_ID = "2026-12-17-sample-widgets"


def good_entry(**changes) -> dict:
    entry = {
        "organisation": "Sample Widgets",
        "parent": "",
        "sector": "retail",
        "disclosed": "2026-12-17",
        "occurred": "",
        "occurred_is": "",
        "sources": ["https://www.abc.net.au/news/2026-12-17/sample-widgets-breach/1"],
        "data_exposed": ["names", "email addresses"],
        "third_party": "",
        "summary": "",
    }
    entry.update(changes)
    return entry


def make_root() -> Path:
    """A throwaway copy of the repository's config and site folders."""
    root = Path(tempfile.mkdtemp(prefix="tracker-test-"))
    shutil.copytree(REPO_ROOT / "config", root / "config")
    shutil.copytree(REPO_ROOT / "site", root / "site")
    (root / "entries").mkdir()
    (root / "verified.txt").write_text("# test\n", encoding="utf-8")
    return root


def write_entry(root: Path, entry_id: str, entry: dict) -> None:
    (root / "entries" / f"{entry_id}.json").write_text(json.dumps(entry), encoding="utf-8")


class FakeChecker:
    """Stands in for the two safety services, so no test reaches the internet.

    Every website is clear unless a test says otherwise. `asked` records each
    name looked up, in order.
    """

    def __init__(self):
        self.verdicts: dict[str, str] = {}   # website name -> "flagged" or "unchecked"
        self.not_working: list[str] = []     # what is wrong with the services, if anything
        self.asked: list[str] = []
        self.tested = 0                      # how often the services were asked to prove themselves

    def verdict(self, host: str) -> str:
        self.asked.append(host)
        return self.verdicts.get(host, "clear")

    def confirm_working(self) -> list[str]:
        self.tested += 1
        return list(self.not_working)

    def problems(self) -> list[str]:
        return list(self.not_working)
