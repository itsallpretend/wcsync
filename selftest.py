"""Offline self-test: a scripted fake git, no repository and no network.

Run:  python -m selftest
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from wcsync.git import Git, GitError, Result, SECRET_PATTERNS, find_secrets
from wcsync.sync import (EXIT_CONFLICT, EXIT_ERROR, EXIT_OFFLINE,
                         EXIT_OK, EXIT_SECRET_BLOCKED, Mode, default_message,
                         sync)
from wcsync.urlscheme import (commit_url, describe, pull_url, push_url,
                              repo_url, run_shortcut_url)

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        FAILURES.append(name)


def fake_git(script: dict, status: str = "", branch: str = "main",
             remote: str = "git@github.com:user/repo.git",
             ahead_behind: tuple[int, int] = (0, 0), repo: bool = True,
             rebase: bool = False):
    """Build a Git whose commands answer from `script` (keyed by subcommand)."""
    calls: list[str] = []

    def runner(argv: list[str], cwd: str):
        key = " ".join(argv[1:])
        calls.append(key)
        first = argv[1] if len(argv) > 1 else ""
        if key.startswith("rev-parse --git-dir"):
            return (0, ".git\n", "") if repo else (128, "", "not a repo")
        if key.startswith("rev-parse --show-toplevel"):
            return (0, cwd + "\n", "")
        if key.startswith("rev-parse --abbrev-ref HEAD"):
            return (0, branch + "\n", "")
        if key.startswith("rev-parse --abbrev-ref main@") or \
                "upstream" in key and key.startswith("rev-parse"):
            return (0, "origin/main\n", "")
        if key.startswith("remote get-url"):
            return (0, remote + "\n", "") if remote else (2, "", "no remote")
        if key.startswith("status --porcelain"):
            return (0, status, "", ) if status else (0, script.get(key, ""), "")
        if key.startswith("rev-list --left-right"):
            return (0, f"{ahead_behind[0]}\t{ahead_behind[1]}\n", "")
        if key.startswith("log -1"):
            return (0, "abc1234 Sync from Working Copy\n", "")
        for name, response in script.items():
            if key.startswith(name):
                if isinstance(response, tuple):
                    return response
                return (0, response, "")
        return (0, "", "")

    git = Git(Path.cwd(), runner=runner)
    git.calls = calls  # type: ignore[attr-defined]
    return git


def test_git_layer() -> None:
    git = fake_git({"status --porcelain": " M a.py\n?? b.txt\n"})
    check("is_repo", git.is_repo())
    check("branch", git.branch() == "main")
    check("remote url", git.remote_url() == "git@github.com:user/repo.git")
    check("changed files parsed",
          git.changed_files() == ["a.py", "b.txt"], str(git.changed_files()))
    check("is_dirty", git.is_dirty())

    clean = fake_git({})
    check("clean tree", not clean.is_dirty())
    check("no remote", fake_git({}, remote="").remote_url() is None)

    try:
        bad = Git(Path.cwd(), runner=lambda a, c: (1, "", "boom"))
        bad.out("rev-parse")
        check("GitError raised", False)
    except GitError as exc:
        check("GitError raised", exc.returncode == 1 and "boom" in str(exc))


def test_secrets() -> None:
    blocked = [".env", "config/.env.local", "deploy/id_rsa", "certs/server.pem",
               "secrets.json", "app/.netrc", "x/credentials"]
    allowed = ["README.md", "src/app.py", "requirements.txt", "docs/env.md"]
    check("secrets detected", find_secrets(blocked) == blocked,
          str(find_secrets(blocked)))
    check("normal files allowed", find_secrets(allowed) == [])
    check("pattern list non-empty", len(SECRET_PATTERNS) >= 5)


def test_sync_happy_path() -> None:
    git = fake_git({"fetch": "", "pull --rebase": "Fast-forward",
                    "commit": "[main abc1234] msg", "push": ""},
                   status=" M a.py\n")
    report = sync(git)
    names = [s.name for s in report.steps]
    check("sync commits", report.committed == "abc1234 Sync from Working Copy",
          str(report.committed))
    check("sync pushes", report.pushed)
    check("sync pulls", report.pulled)
    check("sync ok", report.ok and report.exit_code == EXIT_OK)
    check("steps recorded", names[:3] == ["find repository", "detect branch",
                                          "find remote"], str(names))
    check("pull after commit",
          any(c.startswith("pull --rebase") for c in git.calls), str(git.calls))


def test_sync_clean_tree() -> None:
    git = fake_git({"fetch": "", "pull --rebase": ""})
    report = sync(git)
    details = {s.name: s.detail for s in report.steps}
    check("clean tree commits nothing", report.committed is None)
    check("clean tree explains", details.get("commit") == "nothing to commit",
          str(details))
    check("clean tree still ok", report.ok)


def test_secret_blocked() -> None:
    git = fake_git({}, status="?? .env\n")
    report = sync(git)
    check("secret blocks commit", report.exit_code == EXIT_SECRET_BLOCKED,
          str(report.exit_code))
    check("secret named in step",
          any(".env" in s.detail for s in report.steps))
    check("nothing committed", report.committed is None)
    check("no push attempted", not any(c.startswith("push") for c in git.calls))


def test_conflict() -> None:
    git = fake_git({"fetch": "",
                    "pull --rebase": (1, "", "CONFLICT (content): a.py")})
    report = sync(git)
    check("conflict exit code", report.exit_code == EXIT_CONFLICT,
          str(report.exit_code))
    check("conflict named", any("conflict" in s.detail.lower()
                                for s in report.steps))


def test_push_rejected() -> None:
    git = fake_git({"fetch": "", "pull --rebase": "",
                    "push": (1, "", "! [rejected] main -> main "
                                    "(non-fast-forward)")})
    report = sync(git, mode=Mode.PUSH)
    check("rejected push is a conflict", report.exit_code == EXIT_CONFLICT,
          str(report.exit_code))
    check("rejected hint", any("pull --rebase" in s.detail
                               for s in report.steps))


def test_offline() -> None:
    git = fake_git({"fetch": (1, "", "Could not resolve host: github.com")})
    report = sync(git)
    check("offline exit code", report.exit_code == EXIT_OFFLINE,
          str(report.exit_code))
    check("offline stops early", report.committed is None)


def test_dry_run() -> None:
    git = fake_git({}, status=" M a.py\n")
    report = sync(git, dry_run=True)
    check("dry run ok", report.ok)
    check("dry run commits nothing", report.committed is None)
    check("dry run does not call commit",
          not any(c.startswith("commit") for c in git.calls), str(git.calls))
    check("dry run does not push",
          not any(c.startswith("push") for c in git.calls))


def test_status_mode() -> None:
    git = fake_git({}, status=" M a.py\n", ahead_behind=(2, 0))
    report = sync(git, mode=Mode.STATUS)
    check("status mode ok", report.ok)
    check("status reports ahead", report.ahead == 2, str(report.ahead))
    check("status changes nothing",
          not any(c.startswith(("commit", "push", "pull")) for c in git.calls))


def test_no_repo() -> None:
    git = fake_git({}, repo=False)
    report = sync(git)
    check("no repo error", report.exit_code == EXIT_ERROR)
    check("no repo message", any("not a git repository" in s.detail
                                 for s in report.steps))


def test_no_remote() -> None:
    git = fake_git({}, remote="")
    report = sync(git)
    check("no remote error", report.exit_code == EXIT_ERROR)
    check("no remote hint", any("git remote add" in s.detail
                                for s in report.steps))


def test_messages_and_report() -> None:
    msg = default_message(["a.py", "b.py"])
    check("message counts files", "2 files" in msg, msg)
    one = default_message(["a.py"])
    check("message singular", "1 file\n" in one, one)
    many = default_message([f"f{i}.py" for i in range(9)])
    check("message truncates preview", "+4 more" in many, many)

    git = fake_git({"fetch": "", "pull --rebase": "",
                    "commit": "", "push": ""}, status=" M a.py\n")
    report = sync(git)
    text = report.text()
    check("report has branch/remote", "branch  main" in text and
          "git@github.com" in text, text)
    check("report json serialisable", isinstance(json.loads(
        json.dumps(report.as_dict())), dict))


def test_urls() -> None:
    check("repo url", repo_url("demo") == "working-copy://open?repo=demo",
          repo_url("demo"))
    check("pull url", pull_url("demo").startswith("working-copy://pull?repo=demo"))
    check("commit url encodes", commit_url("demo", "a b&c") ==
          "working-copy://commit?repo=demo&message=a%20b%26c", commit_url("demo", "a b&c"))
    check("push url", "working-copy://push?repo=demo" == push_url("demo"))
    check("shortcut url", run_shortcut_url("Sync Repos") ==
          "shortcuts://run-shortcut?name=Sync%20Repos", run_shortcut_url("Sync Repos"))
    check("describe mentions x-success", "x-success" in describe())
    check("callback passes through",
          "callbackurl=wcsync%3A%2F%2Fdone" in pull_url("demo", callback="wcsync://done"))


def main() -> int:
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            print(f"\n# {name}")
            fn()
    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed: {', '.join(FAILURES)}")
        return 1
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
