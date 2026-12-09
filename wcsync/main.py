"""Command line entry point: wcsync [options] [PATH]"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .git import Git, GitError
from .sync import (EXIT_ERROR, EXIT_OK, Mode, sync)

EXIT_CODES = """\
exit codes
  0  synced, or nothing to do
  1  error (bad path, auth failure, unexpected git output)
  3  conflict - resolve by hand, then run again
  4  refused: a likely secret was about to be committed
  6  network / remote unreachable - local work is untouched
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="wcsync",
        description="Sync a git working copy (Working Copy on iOS, a laptop "
                    "checkout, anything) with its GitHub remote.",
        epilog=EXIT_CODES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("path", nargs="?", default=".",
                   help="repository folder (default: current directory)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("-s", "--sync", action="store_const", const=Mode.SYNC,
                      dest="mode", help="pull --rebase, commit, push (default)")
    mode.add_argument("-p", "--pull", action="store_const", const=Mode.PULL,
                      dest="mode", help="pull --rebase only")
    mode.add_argument("-u", "--push", action="store_const", const=Mode.PUSH,
                      dest="mode", help="commit and push, no pull")
    mode.add_argument("-t", "--status", action="store_const", const=Mode.STATUS,
                      dest="mode", help="report state, change nothing")
    p.set_defaults(mode=Mode.SYNC)
    p.add_argument("-m", "--message", help="commit message (default is generated)")
    p.add_argument("-r", "--remote", default="origin", help="remote name (default origin)")
    p.add_argument("-n", "--dry-run", action="store_true",
                   help="report what would happen, change nothing")
    p.add_argument("-j", "--json", action="store_true",
                   help="machine-readable JSON on stdout (for Shortcuts)")
    p.add_argument("-q", "--quiet", action="store_true",
                   help="print nothing on success (exit code says it all)")
    p.add_argument("--notify", action="store_true",
                   help="post a local notification on macOS (best effort)")
    p.add_argument("--urls", action="store_true",
                   help="print Working Copy / Shortcuts URL examples and exit")
    p.add_argument("-V", "--version", action="version",
                   version=f"wcsync {__version__}")
    return p


def find_repo(path: str) -> Path:
    """Accept a repo root or any folder inside one."""
    candidate = Path(path).expanduser()
    if not candidate.exists():
        raise SystemExit(f"error: no such folder: {candidate}")
    candidate = candidate.resolve()
    if (candidate / ".git").exists():
        return candidate
    for parent in candidate.parents:
        if (parent / ".git").exists():
            return parent
    try:
        if Git(candidate).is_repo():
            return candidate
    except GitError as exc:
        raise SystemExit(f"error: {exc}\nhint: is git installed and on PATH?")
    raise SystemExit(
        f"error: {candidate} is not a git repository "
        "(no .git folder here or in a parent)")


def notify(title: str, message: str) -> None:
    """Best-effort desktop notification; silently ignored elsewhere."""
    if sys.platform == "darwin":
        script = (f'display notification {json.dumps(message)} '
                  f'with title {json.dumps(title)}')
        try:
            import subprocess
            subprocess.run(["osascript", "-e", script], check=False,
                           capture_output=True, timeout=10)
        except (OSError, Exception):
            pass


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.urls:
        from .urlscheme import describe
        print(describe())
        return EXIT_OK

    try:
        repo = find_repo(args.path)
        git = Git(repo)
        report = sync(git, mode=args.mode, message=args.message,
                      remote=args.remote, dry_run=args.dry_run)
    except GitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        print("hint: is git installed and on PATH?", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("interrupted - nothing was pushed", file=sys.stderr)
        return EXIT_ERROR

    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
    elif not (args.quiet and report.ok):
        print(report.text(), file=sys.stdout if report.ok else sys.stderr)

    if args.notify:
        summary = ("synced" if report.ok else f"needs attention "
                   f"(exit {report.exit_code})")
        notify("wcsync", f"{repo.name}: {summary}")

    if not report.ok and os.environ.get("WCSYNC_STRICT"):
        return report.exit_code
    return report.exit_code if not report.ok else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
