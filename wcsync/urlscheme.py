"""Shortcut-friendly URL scheme helpers (x-callback-url)."""

from __future__ import annotations

import json
from urllib.parse import quote, urlencode

WORKING_COPY = "working-copy://"
SHORTCUTS = "shortcuts://"


def _url(scheme: str, host: str, path: str = "", params: dict | None = None) -> str:
    query = ""
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        query = "?" + urlencode(clean, quote_via=quote)
    return f"{scheme}{host}{path}{query}"


def repo_url(repo: str, path: str = "", command: str = "open",
             **params) -> str:
    """Open a repo, or a file inside it, in Working Copy.

    repo_url("bs4-url-scraper")                     -> open the repo
    repo_url("bs4-url-scraper", command="pull")     -> run a pull
    repo_url("bs4-url-scraper", command="commit", message="...")
    """
    return _url(WORKING_COPY, command, "", {"repo": repo,
                                            "path": path or None, **params})


def pull_url(repo: str, callback: str | None = None, **params) -> str:
    return repo_url(repo, command="pull", callbackurl=callback, **params)


def commit_url(repo: str, message: str, callback: str | None = None,
               **params) -> str:
    return repo_url(repo, command="commit", message=message,
                    callbackurl=callback, **params)


def push_url(repo: str, callback: str | None = None, **params) -> str:
    return repo_url(repo, command="push", callbackurl=callback, **params)


def run_shortcut_url(name: str, text: str | None = None,
                     x_success: str | None = None,
                     x_error: str | None = None) -> str:
    """Run an Apple Shortcut by name, optionally passing input text."""
    return _url(SHORTCUTS, "run-shortcut",
                params={"name": name, "input": "text" if text else None,
                        "text": text, "x-success": x_success,
                        "x-error": x_error})


def describe() -> str:
    """Human-readable cheat sheet, printed by `wcsync urls`."""
    examples = [
        ("Open repo", repo_url("bs4-url-scraper")),
        ("Pull in Working Copy", pull_url("bs4-url-scraper")),
        ("Commit with message",
         commit_url("bs4-url-scraper", "Edit from iPad")),
        ("Push", push_url("bs4-url-scraper")),
        ("Run a Shortcut", run_shortcut_url("Sync Repos")),
        ("Run a Shortcut with input",
         run_shortcut_url("Sync Repos", text="bs4-url-scraper")),
    ]
    lines = ["Working Copy / Shortcuts URL examples", ""]
    for label, url in examples:
        lines += [f"{label}:", f"  {url}", ""]
    lines += [
        "Notes",
        "  - Working Copy must have the repository cloned and 'URL schemes' "
        "enabled (Settings > URL Schemes).",
        "  - Percent-encode parameters; this module does it for you.",
        "  - x-success / x-error round-trips let one Shortcut chain pull -> "
        "commit -> push and report back.",
    ]
    return "\n".join(lines)


def as_json() -> str:
    return json.dumps({
        "open": repo_url("REPO"),
        "pull": pull_url("REPO"),
        "commit": commit_url("REPO", "MESSAGE"),
        "push": push_url("REPO"),
        "shortcut": run_shortcut_url("SHORTCUT"),
    }, indent=2)
