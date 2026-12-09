"""Thin, testable wrapper around the git command line."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

# Files that should never be committed by an automation.
SECRET_PATTERNS = (
    re.compile(r"(^|/)\.env(\..*)?$"),
    re.compile(r"(^|/)\.envrc$"),
    re.compile(r"\.(pem|key|p12|pfx|keystore|jks)$", re.IGNORECASE),
    re.compile(r"(^|/)id_(rsa|dsa|ecdsa|ed25519)$"),
    re.compile(r"(^|/)\.netrc$"),
    re.compile(r"(^|/)\.git-credentials$"),
    re.compile(r"(^|/)credentials(\.json)?$"),
    re.compile(r"(^|/)secrets?\.(json|ya?ml|toml|ini)$"),
    re.compile(r"(^|/)\.aws/credentials$", re.IGNORECASE),
)


class GitError(RuntimeError):
    """A git command failed, or git is not usable here."""

    def __init__(self, args: list[str], returncode: int, stderr: str):
        self.args_list = args
        self.returncode = returncode
        self.stderr = stderr.strip()
        super().__init__(
            f"{' '.join(args)} failed ({returncode}): "
            f"{self.stderr or 'no error output'}")


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class Git:
    """Runs git in `cwd`. `runner` is injectable so tests need no git."""

    def __init__(self, cwd: str | Path, runner=None, timeout: float = 120.0):
        self.cwd = Path(cwd).expanduser().resolve()
        self.timeout = timeout
        self._runner = runner

    # ---- plumbing ----------------------------------------------------
    def run(self, *args: str, check: bool = True,
            timeout: float | None = None) -> Result:
        argv = ["git", *args]
        if self._runner is not None:
            result = self._runner(argv, str(self.cwd))
            if isinstance(result, tuple):  # (rc, out, err)
                result = Result(*result)
        else:
            try:
                completed = subprocess.run(
                    argv, cwd=str(self.cwd), text=True, capture_output=True,
                    timeout=timeout or self.timeout,
                    env=_clean_env(),
                )
            except FileNotFoundError:
                raise GitError(argv, 127, "git executable not found")
            except subprocess.TimeoutExpired:
                raise GitError(argv, 124, f"timed out after "
                                          f"{timeout or self.timeout}s")
            except OSError as exc:
                # e.g. a sandbox that forbids spawning processes at all
                raise GitError(argv, 126, f"could not run git: {exc}")
            result = Result(completed.returncode, completed.stdout,
                            completed.stderr)
        if check and not result.ok:
            raise GitError(argv, result.returncode, result.stderr)
        return result

    def out(self, *args: str, check: bool = True) -> str:
        return self.run(*args, check=check).stdout.strip()

    # ---- repository facts --------------------------------------------
    def is_repo(self) -> bool:
        return self.run("rev-parse", "--git-dir", check=False).ok

    def root(self) -> Path:
        return Path(self.out("rev-parse", "--show-toplevel"))

    def branch(self) -> str:
        head = self.out("rev-parse", "--abbrev-ref", "HEAD", check=False)
        if head and head != "HEAD":
            return head
        ref = self.run("symbolic-ref", "--short", "refs/remotes/origin/HEAD",
                       check=False).stdout.strip()
        return ref.split("/", 1)[-1] if ref else "main"

    def remote_url(self, remote: str = "origin") -> str | None:
        result = self.run("remote", "get-url", remote, check=False)
        return result.stdout.strip() or None if result.ok else None

    def has_remote(self, remote: str = "origin") -> bool:
        return self.remote_url(remote) is not None

    def status_porcelain(self) -> list[str]:
        text = self.run("status", "--porcelain", check=True).stdout
        return [line for line in text.splitlines() if line.strip()]

    def is_dirty(self) -> bool:
        return bool(self.status_porcelain())

    def changed_files(self) -> list[str]:
        files = []
        for line in self.status_porcelain():
            path = line[3:].strip()
            if " -> " in path:  # rename
                path = path.split(" -> ", 1)[1]
            files.append(path.strip('"'))
        return files

    def has_upstream(self, branch: str | None = None) -> bool:
        branch = branch or self.branch()
        return self.run("rev-parse", "--abbrev-ref",
                        f"{branch}@{{upstream}}", check=False).ok

    def ahead_behind(self, upstream: str = "@{upstream}") -> tuple[int, int]:
        result = self.run("rev-list", "--left-right", "--count",
                          f"HEAD...{upstream}", check=False)
        if not result.ok:
            return 0, 0
        parts = result.stdout.split()
        if len(parts) != 2:
            return 0, 0
        return int(parts[0]), int(parts[1])

    def last_commit(self) -> str:
        return self.out("log", "-1", "--pretty=%h %s", check=False)

    # ---- operations --------------------------------------------------
    def fetch(self, remote: str = "origin", prune: bool = True) -> Result:
        args = ["fetch", remote]
        if prune:
            args.append("--prune")
        return self.run(*args, check=False)

    def pull_rebase(self, remote: str = "origin",
                    branch: str | None = None) -> Result:
        branch = branch or self.branch()
        return self.run("pull", "--rebase", "--autostash", remote, branch,
                        check=False)

    def add_all(self) -> None:
        self.run("add", "--all")

    def commit(self, message: str) -> Result:
        return self.run("commit", "-m", message, check=False)

    def push(self, remote: str = "origin",
             branch: str | None = None) -> Result:
        branch = branch or self.branch()
        return self.run("push", remote, branch, check=False)

    def set_upstream(self, remote: str = "origin",
                     branch: str | None = None) -> Result:
        branch = branch or self.branch()
        return self.run("push", "--set-upstream", remote, branch, check=False)

    def rebase_in_progress(self) -> bool:
        git_dir = self.run("rev-parse", "--git-dir", check=False)
        if not git_dir.ok:
            return False
        base = self.cwd / git_dir.stdout.strip()
        return any((base / name).exists() for name in
                   ("rebase-merge", "rebase-apply", "MERGE_HEAD"))


def find_secrets(paths: list[str]) -> list[str]:
    hits = []
    for path in paths:
        if any(pattern.search(path.replace("\\", "/")) for pattern in
               SECRET_PATTERNS):
            hits.append(path)
    return hits


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    # Never let an editor or credential prompt hang an automation.
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    env.setdefault("GIT_ASKPASS", "/bin/true")
    env.pop("GIT_EDITOR", None)
    return env
