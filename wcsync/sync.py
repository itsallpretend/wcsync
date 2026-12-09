"""The sync decision tree: fetch, rebase, commit, push - and stay safe."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from .git import Git, find_secrets

EXIT_OK = 0
EXIT_NOTHING_TO_DO = 0
EXIT_ERROR = 1
EXIT_CONFLICT = 3
EXIT_SECRET_BLOCKED = 4
EXIT_DIRTY_REFUSED = 5
EXIT_OFFLINE = 6


class Mode(str, Enum):
    SYNC = "sync"          # pull, commit local work, push
    PULL = "pull"          # pull only
    PUSH = "push"          # commit and push only, no pull
    STATUS = "status"      # report, change nothing


@dataclass
class Step:
    name: str
    ok: bool
    detail: str = ""

    def line(self) -> str:
        mark = "ok  " if self.ok else "FAIL"
        return f"[{mark}] {self.name}" + (f": {self.detail}" if self.detail else "")


@dataclass
class Report:
    mode: str
    repo: str
    branch: str = ""
    remote: str | None = None
    steps: list[Step] = field(default_factory=list)
    exit_code: int = EXIT_OK
    ahead: int = 0
    behind: int = 0
    changed: list[str] = field(default_factory=list)
    committed: str | None = None
    pushed: bool = False
    pulled: bool = False

    def step(self, name: str, ok: bool, detail: str = "") -> Step:
        item = Step(name, ok, detail)
        self.steps.append(item)
        return item

    @property
    def ok(self) -> bool:
        return self.exit_code == EXIT_OK

    def text(self) -> str:
        head = [f"repo    {self.repo}",
                f"branch  {self.branch or '?'}",
                f"remote  {self.remote or '(none)'}",
                f"mode    {self.mode}"]
        body = [s.line() for s in self.steps]
        if self.committed:
            body.append(f"commit  {self.committed}")
        tail = [f"result  {'ok' if self.ok else 'needs attention'} "
                f"(exit {self.exit_code})"]
        return "\n".join(head + [""] + body + [""] + tail)

    def as_dict(self) -> dict:
        return {
            "repo": self.repo,
            "branch": self.branch,
            "remote": self.remote,
            "mode": self.mode,
            "ahead": self.ahead,
            "behind": self.behind,
            "changed": self.changed,
            "committed": self.committed,
            "pushed": self.pushed,
            "pulled": self.pulled,
            "exit_code": self.exit_code,
            "steps": [{"name": s.name, "ok": s.ok, "detail": s.detail}
                      for s in self.steps],
        }


def default_message(changed: list[str], stamp: datetime | None = None) -> str:
    stamp = stamp or datetime.now()
    count = len(changed)
    plural = "" if count == 1 else "s"
    preview = ", ".join(changed[:5])
    if count > 5:
        preview += f", +{count - 5} more"
    return (f"Sync from Working Copy: {count} file{plural}\n\n"
            f"{preview}\n\n"
            f"Auto-committed {stamp:%Y-%m-%d %H:%M} by wcsync.")


def sync(git: Git, mode: Mode = Mode.SYNC, message: str | None = None,
         remote: str = "origin", allow_dirty_conflict: bool = False,
         dry_run: bool = False, commit_no_changes: bool = False) -> Report:
    """Run one sync pass. Never raises for expected problems; reports instead."""
    report = Report(mode=mode.value, repo=str(git.cwd))

    if not git.is_repo():
        report.step("find repository", False, "not a git repository")
        report.exit_code = EXIT_ERROR
        return report
    report.step("find repository", True, str(git.cwd))

    report.branch = git.branch()
    report.remote = git.remote_url(remote)
    report.step("detect branch", bool(report.branch), report.branch)
    if not report.remote:
        report.step("find remote", False,
                    f"no '{remote}' remote - add one with: git remote add "
                    f"{remote} git@github.com:USER/REPO.git")
        report.exit_code = EXIT_ERROR
        return report
    report.step("find remote", True, report.remote)

    if git.rebase_in_progress():
        report.step("check in-progress operation", False,
                    "a rebase or merge is unfinished - resolve it first "
                    "(git rebase --continue / --abort)")
        report.exit_code = EXIT_CONFLICT
        return report
    report.step("check in-progress operation", True)

    report.changed = git.changed_files()
    report.step("scan working tree", True,
                f"{len(report.changed)} changed file(s)"
                if report.changed else "clean")

    secrets = find_secrets(report.changed)
    if secrets and mode in (Mode.SYNC, Mode.PUSH):
        report.step("secret check", False,
                    "refusing to commit likely secrets: " + ", ".join(secrets))
        report.exit_code = EXIT_SECRET_BLOCKED
        return report
    report.step("secret check", True)

    if mode is Mode.STATUS:
        behind, ahead = _counts(git, report)
        report.step("status", True,
                    f"{ahead} ahead, {behind} behind upstream")
        return report

    # ---- pull --------------------------------------------------------
    if mode in (Mode.SYNC, Mode.PULL):
        if dry_run:
            report.step("pull --rebase", True, "would pull (dry run)")
        else:
            fetch = git.fetch(remote)
            report.step("fetch", fetch.ok,
                        "up to date" if fetch.ok else fetch.stderr.strip())
            if not fetch.ok:
                report.exit_code = EXIT_OFFLINE
                return report
            if git.is_dirty() and allow_dirty_conflict is False:
                report.step("pull --rebase", True,
                            "skipped: local changes will be committed first "
                            "and autostashed by pull")
            pull = git.pull_rebase(remote, report.branch)
            if pull.ok:
                report.pulled = True
                report.step("pull --rebase", True, "up to date or fast-forwarded")
            elif "CONFLICT" in (pull.stdout + pull.stderr).upper() or \
                    "conflict" in pull.stderr.lower():
                report.step("pull --rebase", False,
                            "conflict - resolve files, then "
                            "git rebase --continue (or git rebase --abort)")
                report.exit_code = EXIT_CONFLICT
                return report
            else:
                report.step("pull --rebase", False, pull.stderr.strip())
                report.exit_code = EXIT_ERROR
                return report

    # ---- commit ------------------------------------------------------
    if mode in (Mode.SYNC, Mode.PUSH):
        if not report.changed:
            report.step("commit", True, "nothing to commit")
            if not commit_no_changes:
                pass
        elif dry_run:
            report.step("commit", True,
                        f"would commit {len(report.changed)} file(s)")
        else:
            git.add_all()
            result = git.commit(message or default_message(report.changed))
            if result.ok:
                report.committed = git.last_commit()
                report.step("commit", True, report.committed)
            else:
                report.step("commit", False, result.stderr.strip() or
                            result.stdout.strip())
                report.exit_code = EXIT_ERROR
                return report

    # ---- push --------------------------------------------------------
    if mode in (Mode.SYNC, Mode.PUSH):
        if dry_run:
            report.step("push", True, "would push (dry run)")
        elif git.is_dirty() and not report.committed:
            report.step("push", False,
                        "working tree changed during the run - not pushing")
            report.exit_code = EXIT_ERROR
            return report
        else:
            push = (git.push(remote, report.branch) if git.has_upstream()
                    else git.set_upstream(remote, report.branch))
            text = push.stderr.strip()
            if push.ok:
                report.pushed = True
                report.step("push", True, "pushed")
            elif "up-to-date" in text or "Everything up-to-date" in text:
                report.pushed = True
                report.step("push", True, "already up to date")
            elif "rejected" in text or "non-fast-forward" in text:
                report.step("push", False,
                            "rejected: remote has commits you do not have - "
                            "pull --rebase, then push again")
                report.exit_code = EXIT_CONFLICT
                return report
            elif "Authentication failed" in text or "Permission denied" in text:
                report.step("push", False,
                            "authentication failed - check the SSH key or "
                            "token for this remote")
                report.exit_code = EXIT_ERROR
                return report
            else:
                report.step("push", False, text or "unknown push failure")
                report.exit_code = EXIT_ERROR
                return report

    _counts(git, report)
    report.step("done", True,
                f"{report.ahead} ahead, {report.behind} behind upstream")
    return report


def _counts(git: Git, report: Report) -> tuple[int, int]:
    ahead, behind = git.ahead_behind()
    report.ahead, report.behind = ahead, behind
    return behind, ahead
