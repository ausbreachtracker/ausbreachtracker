"""A thin layer over the `gh` and `git` command-line tools.

Every command is run as a list of arguments, never through a shell, so text
taken from a pull request can never be interpreted as a command. Pull request
code is never checked out or run: files are only read as data.

Every command also has a time limit. When the limit passes, the command and
any helpers it started are stopped, so one oversized pull request cannot hold
up the rest.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
from datetime import datetime, timezone
from pathlib import Path

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}\Z")
LOGIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,60}(?:\[bot\])?\Z")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}\Z")
SHA_RE = re.compile(r"^[0-9a-f]{40}\Z")

BOT_NAME = "github-actions[bot]"
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"

API_SECONDS = 90
GIT_SECONDS = 180
DOWNLOAD_SECONDS = 60   # limit for downloading one pull request
EVENT_PAGES = 10        # pages (of 100) of a pull request's history that are read
FILE_PAGES = 30         # pages (of 100) of a pull request's file list that are read
HISTORY_READ = 500      # newest commits on the main branch read when counting recent ones


class GitHubError(RuntimeError):
    pass


def run_limited(command: list[str], cwd: Path, seconds: int,
                data: bytes | None = None, env: dict | None = None) -> tuple[int, bytes, bytes]:
    """Run a command with a time limit. Returns (exit code, output, error text).

    The command gets its own process group, so when time runs out its helper
    programs are stopped as well.
    """
    process = subprocess.Popen(
        command, cwd=cwd, env=env,
        stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
    )
    try:
        output, errors = process.communicate(data, timeout=seconds)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            process.kill()
        process.communicate()
        raise GitHubError(f"{' '.join(command[:2])}: took longer than {seconds} seconds") from None
    return process.returncode, output, errors


class GitHub:
    def __init__(self, repo: str, root: Path):
        if not REPO_RE.match(repo):
            raise ValueError("unexpected repository name")
        self.repo = repo
        self.root = root

    # ---- GitHub API -------------------------------------------------------

    def api(self, path: str, method: str = "GET", body: dict | None = None):
        command = ["gh", "api", "--method", method,
                   "-H", "Accept: application/vnd.github+json", path]
        data = None
        if body is not None:
            command += ["--input", "-"]
            data = json.dumps(body).encode("utf-8")
        code, output, errors = run_limited(command, self.root, API_SECONDS, data)
        if code != 0:
            detail = errors.decode("utf-8", errors="replace").strip()[:300]
            raise GitHubError(f"{method} {path}: {detail}")
        text = output.decode("utf-8", errors="replace")
        return json.loads(text) if text.strip() else None

    def repo_info(self) -> dict:
        return self.api(f"repos/{self.repo}")

    def list_pulls(self, state: str, base: str, sort: str, direction: str,
                   limit: int) -> list[dict]:
        pulls: list[dict] = []
        page = 1
        while len(pulls) < limit:
            batch = self.api(
                f"repos/{self.repo}/pulls?state={state}&base={base}&sort={sort}"
                f"&direction={direction}&per_page=100&page={page}"
            ) or []
            pulls += batch
            if len(batch) < 100:
                break
            page += 1
        return pulls[:limit]

    def pull(self, number: int) -> dict:
        return self.api(f"repos/{self.repo}/pulls/{int(number)}")

    def pull_commits(self, number: int) -> list[dict]:
        """The commits of a pull request (one page of 100)."""
        return self.api(f"repos/{self.repo}/pulls/{int(number)}/commits?per_page=100") or []

    def rename_pull(self, number: int, title: str) -> None:
        self.api(f"repos/{self.repo}/pulls/{int(number)}", "PATCH", {"title": title})

    def pull_files(self, number: int) -> list[dict]:
        """Every file a pull request changes, read page by page up to FILE_PAGES."""
        files: list[dict] = []
        for page in range(1, FILE_PAGES + 1):
            batch = self.api(
                f"repos/{self.repo}/pulls/{int(number)}/files?per_page=100&page={page}"
            ) or []
            files += batch
            if len(batch) < 100:
                break
        return files

    def comments(self, number: int) -> list[dict]:
        return self.api(f"repos/{self.repo}/issues/{int(number)}/comments?per_page=100") or []

    def issue_events(self, number: int) -> list[dict]:
        """The history of a pull request: who added which label, and when.

        A submitter can pad this history (every rename of the pull request
        adds a line), so it is read page by page up to EVENT_PAGES.
        """
        events: list[dict] = []
        for page in range(1, EVENT_PAGES + 1):
            batch = self.api(
                f"repos/{self.repo}/issues/{int(number)}/events?per_page=100&page={page}"
            ) or []
            events += batch
            if len(batch) < 100:
                break
        return events

    def user(self, login: str) -> dict:
        if not LOGIN_RE.match(login):
            raise GitHubError("unexpected username")
        return self.api(f"users/{login}")

    def issue(self, number: int) -> dict:
        return self.api(f"repos/{self.repo}/issues/{int(number)}")

    def close_issue(self, number: int) -> None:
        self.api(f"repos/{self.repo}/issues/{int(number)}", "PATCH",
                 {"state": "closed", "state_reason": "not_planned"})

    def list_issues_by(self, login: str, since: datetime) -> list[dict]:
        """Issues (not pull requests) a login opened, among those touched since a moment.

        One page of 100, newest first. GitHub's `since` goes by the time an
        issue was last touched, so the caller still checks when each was opened.
        """
        if not LOGIN_RE.match(login):
            raise GitHubError("unexpected username")
        stamp = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        items = self.api(
            f"repos/{self.repo}/issues?creator={login}&state=all&since={stamp}"
            "&sort=created&direction=desc&per_page=100"
        ) or []
        return [item for item in items if "pull_request" not in item]

    def list_recent_issues(self, since: datetime) -> list[dict]:
        """Issues (not pull requests) touched since a moment, by anyone.

        One page of 100, newest first. GitHub's `since` goes by the time an
        issue was last touched, so the caller still checks when each was opened.
        """
        stamp = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        items = self.api(
            f"repos/{self.repo}/issues?state=all&since={stamp}"
            "&sort=created&direction=desc&per_page=100"
        ) or []
        return [item for item in items if "pull_request" not in item]

    def ensure_labels(self, labels: dict[str, tuple[str, str]]) -> None:
        existing = {item["name"] for item in
                    self.api(f"repos/{self.repo}/labels?per_page=100") or []}
        for name, (colour, description) in labels.items():
            if name not in existing:
                self.api(f"repos/{self.repo}/labels", "POST",
                         {"name": name, "color": colour, "description": description})

    def add_label(self, number: int, label: str) -> None:
        self.api(f"repos/{self.repo}/issues/{int(number)}/labels", "POST", {"labels": [label]})

    def remove_label(self, number: int, label: str) -> None:
        try:
            self.api(f"repos/{self.repo}/issues/{int(number)}/labels/{label}", "DELETE")
        except GitHubError:
            pass  # it was not there

    def comment(self, number: int, text: str) -> None:
        self.api(f"repos/{self.repo}/issues/{int(number)}/comments", "POST", {"body": text})

    def pulls_for_branch(self, branch: str) -> list[dict]:
        """Pull requests, open or closed, whose head is a branch of this repository."""
        if not BRANCH_RE.match(branch):
            raise GitHubError("unexpected branch name")
        owner = self.repo.split("/")[0]
        return self.api(
            f"repos/{self.repo}/pulls?head={owner}:{branch}&state=all&per_page=10"
        ) or []

    def create_pull(self, title: str, head: str, base: str, body: str) -> dict:
        for name in (head, base):
            if not BRANCH_RE.match(name):
                raise GitHubError("unexpected branch name")
        return self.api(f"repos/{self.repo}/pulls", "POST",
                        {"title": title, "head": head, "base": base, "body": body})

    def merge(self, number: int, sha: str, title: str, message: str) -> None:
        self.api(f"repos/{self.repo}/pulls/{int(number)}/merge", "PUT", {
            "merge_method": "squash",
            "sha": sha,
            "commit_title": title,
            "commit_message": message,
        })

    # ---- git --------------------------------------------------------------

    def git(self, *args: str, binary: bool = False, seconds: int = GIT_SECONDS):
        # GIT_TERMINAL_PROMPT=0: never stop to ask for a password, fail instead.
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        code, output, errors = run_limited(["git", *args], self.root, seconds, env=env)
        if code != 0:
            detail = errors.decode("utf-8", errors="replace").strip()[:300]
            raise GitHubError(f"git {args[0]}: {detail}")
        return output if binary else output.decode("utf-8", errors="replace")

    def update_base(self, base: str) -> None:
        """Bring the local copy of the main branch up to date."""
        if not BRANCH_RE.match(base):
            raise GitHubError("unexpected branch name")
        self.git("fetch", "--no-tags", "--no-recurse-submodules", "--quiet", "origin",
                 f"+refs/heads/{base}:refs/remotes/origin/{base}")

    def current_branch(self) -> str:
        return self.git("rev-parse", "--abbrev-ref", "HEAD").strip()

    def branch_exists(self, branch: str) -> bool:
        """Whether origin already has a branch of this name."""
        if not BRANCH_RE.match(branch):
            raise GitHubError("unexpected branch name")
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        code, _, errors = run_limited(
            ["git", "ls-remote", "--exit-code", "--heads", "origin", f"refs/heads/{branch}"],
            self.root, GIT_SECONDS, env=env,
        )
        if code == 0:
            return True
        if code == 2:    # ls-remote's own code for "no such branch"
            return False
        detail = errors.decode("utf-8", errors="replace").strip()[:300]
        raise GitHubError(f"git ls-remote: {detail}")

    def fast_forward(self, base: str) -> None:
        self.update_base(base)
        self.git("merge", "--ff-only", "--quiet", f"refs/remotes/origin/{base}")

    def fetch_pull(self, number: int) -> str:
        """Download a pull request's commits (as data only) and return its head commit.

        Gives up after DOWNLOAD_SECONDS and throws away whatever arrived.
        """
        ref = f"refs/remotes/pr/{int(number)}"
        try:
            self.git("fetch", "--no-tags", "--no-recurse-submodules", "--quiet", "origin",
                     f"+refs/pull/{int(number)}/head:{ref}", seconds=DOWNLOAD_SECONDS)
        except GitHubError:
            self.discard_partial_downloads()
            raise
        return self.git("rev-parse", ref).strip()

    def discard_partial_downloads(self) -> None:
        """Delete the half-received files an interrupted download leaves behind."""
        try:
            git_dir = Path(self.git("rev-parse", "--absolute-git-dir").strip())
        except GitHubError:
            return
        for leftover in (git_dir / "objects" / "pack").glob("tmp_*"):
            try:
                leftover.unlink()
            except OSError:
                pass

    def changed_files(self, base: str, number: int) -> list[tuple[str, str]]:
        """Files a pull request changes, as (status letter, path)."""
        output = self.git("diff", "--no-renames", "--name-status", "-z",
                          f"refs/remotes/origin/{base}...refs/remotes/pr/{int(number)}",
                          binary=True)
        parts = output.split(b"\0")
        changes = []
        for index in range(0, len(parts) - 1, 2):
            status = parts[index].decode("ascii", errors="replace")
            path = parts[index + 1].decode("utf-8", errors="replace")
            changes.append((status, path))
        return changes

    def tree_entry(self, number: int, path: str) -> tuple[str, str, str] | None:
        """(mode, type, object id) of one file in a pull request."""
        output = self.git("ls-tree", "-z", f"refs/remotes/pr/{int(number)}", "--", path,
                          binary=True)
        first = output.split(b"\0")[0].decode("utf-8", errors="replace")
        if "\t" not in first:
            return None
        meta = first.split("\t", 1)[0].split()
        if len(meta) != 3:
            return None
        return meta[0], meta[1], meta[2]

    def blob_size(self, object_id: str) -> int:
        if not SHA_RE.match(object_id):
            raise GitHubError("unexpected object id")
        return int(self.git("cat-file", "-s", object_id).strip())

    def blob(self, object_id: str) -> bytes:
        if not SHA_RE.match(object_id):
            raise GitHubError("unexpected object id")
        return self.git("cat-file", "blob", object_id, binary=True)

    def ever_existed(self, base: str, path: str) -> bool:
        """True when a file of this name has been on the main branch before,
        even if it was deleted since."""
        if not BRANCH_RE.match(base):
            raise GitHubError("unexpected branch name")
        output = self.git("--literal-pathspecs", "log", "-1", "--format=%H",
                          f"refs/remotes/origin/{base}", "--", path)
        return bool(output.strip())

    def ever_listed(self, base: str, path: str) -> set[str]:
        """Every line a file on the main branch has ever held, including
        lines taken out since. Read from the branch's own history."""
        if not BRANCH_RE.match(base):
            raise GitHubError("unexpected branch name")
        output = self.git("--literal-pathspecs", "log", "--format=", "-p", "--unified=0",
                          "--no-renames", "--no-ext-diff", "--no-textconv",
                          f"refs/remotes/origin/{base}", "--", path)
        return {line[1:].strip() for line in output.splitlines()
                if line.startswith("+") and not line.startswith("+++")}

    def subjects_since(self, base: str, since: datetime) -> list[str]:
        """First lines of the commits put on the main branch since a given moment.

        This comes from the branch's own history, which nobody outside can
        alter, so it is a safe thing to count from. The newest HISTORY_READ
        commits are read and each is judged by its own date. (git's own
        "--since" is not used: it stops at the first older commit it meets,
        so one commit with a wrong date would hide everything beneath it.)
        """
        if not BRANCH_RE.match(base):
            raise GitHubError("unexpected branch name")
        output = self.git("log", f"-n{HISTORY_READ}", "--format=%ct%x09%s",
                          f"refs/remotes/origin/{base}")
        earliest = since.timestamp()
        subjects = []
        for line in output.splitlines():
            stamp, _, subject = line.partition("\t")
            if stamp.isdigit() and int(stamp) >= earliest:
                subjects.append(subject)
        return subjects

    def commit_and_push(self, base: str, path: str, message: str, replacing: str = "") -> None:
        """Commit one file and push it to a branch. With `replacing`, the new
        commit takes the place of everything on that branch, but only while the
        branch is still at the commit named. If anyone has pushed to it since,
        git refuses."""
        if replacing and not SHA_RE.match(replacing):
            raise GitHubError("unexpected commit id")
        lease = [f"--force-with-lease=refs/heads/{base}:{replacing}"] if replacing else []
        self.git("add", "--", path)
        self.git("-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}",
                 "commit", "--quiet", "-m", message)
        self.git("push", "--quiet", *lease, "origin", f"HEAD:refs/heads/{base}")
