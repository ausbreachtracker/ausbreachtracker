"""Turns the entry files into the folder that is published as the website.

Copies everything in `site/` and adds `data.json`, which the page reads. It
also writes a page for each report, a site map page, a stats page, an RSS
feed and a sitemap for search engines (see pages.py).
Every entry is checked again here. An entry that breaks the rules is left
out of the site and reported, so one bad file cannot break the page.

Every link is also looked up with two safety services before it is
published (see sitecheck.py). A link to a website they list as harmful is
left out, and so is an entry left with no link at all. If a safety service
is not working, nothing is built and the website stays as it was.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import pages, sitecheck, validate
from .github import BRANCH_RE, REPO_RE


def history_is_partial(root: Path) -> bool:
    """True when this copy of the repository holds only part of its history.

    Some build services fetch just the newest commit. Git then shows every
    file as added in that commit, so the times worked out below would all be
    the time of the latest change, which is wrong.
    """
    try:
        result = subprocess.run(["git", "rev-parse", "--is-shallow-repository"],
                                capture_output=True, cwd=root, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return (result.returncode == 0
            and result.stdout.decode("utf-8", errors="replace").strip() == "true")


def added_times(root: Path, published: bool = False) -> dict[str, str]:
    """When each entry file first arrived in the repository, from git history.

    With `published`, the time it reached the main branch instead. That is
    later for an entry that waited in a pull request before it was merged,
    and an entry whose file was renamed counts from the renaming.

    Gives no times at all when the history is partial. A missing time leaves
    the "Added" line off a report. A wrong one would mislead.
    """
    if history_is_partial(root):
        return {}
    try:
        result = subprocess.run(
            ["git", "log", *(["--first-parent", "-m", "--no-renames"] if published else []),
             "--diff-filter=A", "--name-only", "--format=%x00%cI", "--", "entries/"],
            capture_output=True, cwd=root, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if result.returncode != 0:
        return {}
    times: dict[str, str] = {}
    for block in result.stdout.decode("utf-8", errors="replace").split("\0"):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        stamp = lines[0]
        for name in lines[1:]:
            match = validate.ENTRY_PATH_RE.match(name)
            if match:
                times[match.group(1)] = stamp  # log is newest first, so the oldest wins
    return times


def current_branch(root: Path) -> str:
    """The branch the files came from. Used for the links back to GitHub."""
    try:
        result = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                                capture_output=True, cwd=root, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode != 0:
        return ""
    name = result.stdout.decode("utf-8", errors="replace").strip()
    return name if name != "HEAD" and BRANCH_RE.match(name) else ""


def site_name(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def sort_key(record: dict) -> tuple:
    written, moment = validate.parse_disclosed(record["disclosed"])
    instant = moment.astimezone(timezone.utc).isoformat() if moment else ""
    return (written.isoformat(), 1 if moment else 0, instant, record.get("added") or "")


def advice_link(settings: dict, checker) -> tuple[dict | None, str]:
    """The one link to advice for people caught in a breach, set in settings.json.

    Returns (the link for the page, or None) and why it was left out. It is
    looked up with the safety services like every other link.
    """
    link = settings["site"].get("advice_link")
    if link is None:
        return None, ""
    label = link.get("label") if isinstance(link, dict) else None
    url = link.get("url") if isinstance(link, dict) else None
    host, problems = validate.check_url(url)
    if host is None or problems or not validate.plain_label(label):
        return None, "the advice link in settings.json needs a plain label and a plain https address"
    verdict = checker.verdict(host)
    if verdict == sitecheck.FLAGGED:
        return None, f"a safety service lists `{host}` as a harmful website"
    if verdict != sitecheck.CLEAR:
        return None, f"the safety check on `{host}` could not be completed"
    return {"label": label, "url": url}, ""


def build_records(root: Path, settings: dict, now: datetime,
                  checker) -> tuple[list[dict], dict, dict, dict]:
    """Returns (records for the page, problems by file name, links not
    published, notice problems by file name).

    The third one is keyed by entry name. Each value says why links were left
    out, and whether that left the entry with no link, so it was left out too.
    """
    entries, problems = validate.load_entries(root, settings, now)
    verified = set(validate.load_verified(root))
    added = added_times(root)
    published = added_times(root, published=True)
    notices, notice_problems = validate.load_notices(root, set(entries))
    records = []
    withheld: dict[str, dict] = {}
    for entry_id, entry in entries.items():
        # A link is published only once both safety services have cleared its
        # website. Every link here has already passed validate.check_url, so
        # its website name is an ordinary lower-case name, safe to print.
        sources, reasons = [], []
        for url in entry["sources"]:
            host = (urlsplit(url).hostname or "").lower()
            verdict = checker.verdict(host)
            if verdict == sitecheck.CLEAR:
                sources.append({"url": url, "site": site_name(url)})
            elif verdict == sitecheck.FLAGGED:
                reasons.append(f"a safety service lists `{host}` as a harmful website")
            else:
                reasons.append(f"the safety check on `{host}` could not be completed")
        if reasons:
            withheld[entry_id] = {"reasons": reasons, "entry_left_out": not sources}
        if not sources:
            continue   # nothing is left to back the entry up, so it is not shown
        is_verified = entry_id in verified
        record = {
            "id": entry_id,
            "organisation": entry["organisation"],
            "parent": entry.get("parent") or "",
            "sector": entry["sector"],
            "disclosed": entry["disclosed"],
            "updated": entry.get("updated") or "",
            "occurred": entry.get("occurred") or "",
            "occurred_is": entry.get("occurred_is") or "",
            "sources": sources,
            "data_exposed": list(entry.get("data_exposed") or []),
            "third_party": entry.get("third_party") or "",
            # Free text from a submitter is only shown once a person has checked it.
            "summary": (entry.get("summary") or "") if is_verified else "",
            # The same goes for the wording of the organisation's notice.
            "notice": notices.get(entry_id, "") if is_verified else "",
            "status": "verified" if is_verified else "unverified",
            "added": added.get(entry_id, ""),
            "published": published.get(entry_id, ""),
        }
        records.append(record)
    records.sort(key=sort_key, reverse=True)
    return records, problems, withheld, notice_problems


def build(root: Path, out: Path, repo: str = "", now: datetime | None = None,
          branch: str | None = None, *, checker) -> dict:
    """Build the website into `out`.

    `checker` answers whether a website is known to be harmful. It is a
    sitecheck.Checker in real use. Raises sitecheck.NotWorking, before
    anything is written, when a safety service is not working.
    """
    now = now or datetime.now(timezone.utc)
    if branch is None:
        branch = current_branch(root)
    if not BRANCH_RE.match(branch or ""):
        branch = ""
    settings = validate.load_settings(root)
    # Both services are tested first, even when there is no link to look up,
    # and asked again after the last link in case one stopped part of the way.
    not_working = checker.confirm_working()
    if not_working:
        raise sitecheck.NotWorking(not_working)
    records, problems, withheld, notice_problems = build_records(root, settings, now, checker)
    advice, advice_problem = advice_link(settings, checker)
    not_working = checker.problems()
    if not_working:
        raise sitecheck.NotWorking(not_working)

    if out.exists():
        shutil.rmtree(out)
    # Only real files inside the site folder are published. A link to some
    # other file would otherwise have its target copied onto the website.
    if (root / "site").is_symlink():
        raise ValueError("the site folder must be a real folder, not a link")
    left_out: list[str] = []

    def leave_out_links(folder: str, names: list[str]) -> list[str]:
        links = [name for name in names if (Path(folder) / name).is_symlink()]
        left_out.extend((Path(folder) / name).relative_to(root).as_posix() for name in links)
        return links

    shutil.copytree(root / "site", out, ignore=leave_out_links)

    data = {
        "generated": now.replace(microsecond=0).isoformat(),
        "site": {
            "title": settings["site"]["title"],
            "tagline": settings["site"]["tagline"],
            "repo_url": f"https://github.com/{repo}" if REPO_RE.match(repo or "") else "",
            "branch": branch,
            "advice": advice,
        },
        "sectors": settings["sectors"],
        "entries": records,
    }
    (out / "data.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    site_url, address_problem = pages.site_address(settings)
    pages.write(out, records, settings, site_url, data["site"]["repo_url"], now)
    return {"records": records, "problems": problems, "branch": branch,
            "links_left_out": sorted(left_out), "withheld": withheld,
            "notice_problems": notice_problems, "advice_problem": advice_problem,
            "address_problem": address_problem}


def write_report(lines: list[str]) -> None:
    """Print the build report, and add it to the run's summary page on GitHub."""
    report = "\n".join(lines) + "\n"
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(report + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--out", default="_site")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--branch", default=None,
                        help="branch name for links back to GitHub (worked out from git if left off)")
    args = parser.parse_args(argv)

    root = Path(args.root)
    out = Path(args.out)
    if not out.is_absolute():
        out = root / out
    try:
        result = build(root, out, args.repo, branch=args.branch, checker=sitecheck.Checker())
    except sitecheck.NotWorking as stopped:
        print("::error::The website was not rebuilt because a safety service is not working.")
        write_report([
            "### Site build",
            "",
            "- STOPPED. Nothing was published, and the website stays as it was.",
            "- Links are only published once both safety services have checked them.",
            *[f"- {problem}." for problem in stopped.problems],
        ])
        return 1

    records = result["records"]
    verified = sum(1 for record in records if record["status"] == "verified")
    lines = [
        "### Site build",
        "",
        f"- {len(records)} entries published "
        f"({verified} verified, {len(records) - verified} unverified)",
        "- Both safety services answered and passed their own test.",
    ]
    for entry_id, detail in sorted(result["withheld"].items()):
        what = "ENTRY LEFT OUT" if detail["entry_left_out"] else "LINK LEFT OUT"
        why = "; ".join(detail["reasons"])
        if detail["entry_left_out"]:
            why += ". None of its links could be published"
        print(f"::warning file=entries/{entry_id}.json::{what}: {why}.")
        lines.append(f"- {what} `entries/{entry_id}.json`: {why}.")
    if result["advice_problem"]:
        print(f"::warning file=config/settings.json::ADVICE LINK LEFT OUT: {result['advice_problem']}.")
        lines.append(f"- ADVICE LINK LEFT OUT: {result['advice_problem']}.")
    if result["address_problem"]:
        what = "FEED, SITEMAP AND LINK PREVIEWS LEFT OUT"
        print(f"::warning file=config/settings.json::{what}: {result['address_problem']}.")
        lines.append(f"- {what}: {result['address_problem']}.")
    for name, findings in sorted(result["notice_problems"].items()):
        shown = "".join(ch if ch.isalnum() or ch in "._-" else "?" for ch in name)[:120]
        reasons = " ".join(finding.message for finding in findings)
        print(f"::warning file=notices/{shown}::Left out of the site. {reasons}")
        lines.append(f"- NOTICE LEFT OUT `notices/{shown}`: {reasons}")
    if not result["branch"]:
        lines.append("- The branch name could not be worked out, so the links to the "
                     "guide, the readme and the entries folder are left off the page.")
    if history_is_partial(root):
        lines.append('- This copy of the repository holds only part of its history, so the '
                     '"Added" times are left off the page.')
    for name in result["links_left_out"]:
        shown = "".join(ch if ch.isalnum() or ch in "._-/" else "?" for ch in name)[:120]
        print(f"::warning file={shown}::Not published. It is a link to another file.")
        lines.append(f"- NOT PUBLISHED `{shown}`: it is a link to another file.")
    for name, findings in sorted(result["problems"].items()):
        shown = "".join(ch if ch.isalnum() or ch in "._-" else "?" for ch in name)[:120]
        reasons = " ".join(finding.message for finding in findings)
        print(f"::warning file=entries/{shown}::Left out of the site. {reasons}")
        lines.append(f"- LEFT OUT `entries/{shown}`: {reasons}")
    write_report(lines)
    return 0


if __name__ == "__main__":
    sys.exit(main())
