# wcsync

One command that keeps a git checkout — Working Copy on iOS, a laptop, a
server — in step with its GitHub remote: **pull --rebase → commit → push**,
with guards so an automation can run it unattended without eating your work.

No dependencies. Python 3.9+. Stdlib only.

```bash
uv run wcsync ~/repos/bs4-url-scraper          # sync (default)
uv run wcsync . -t                             # status only, nothing changes
uv run wcsync . -n                             # dry run: what would happen
uv run wcsync . -m "Edits from iPad" -j        # custom message, JSON output
uv run wcsync . -p                             # pull only
uv run wcsync . -u                             # commit + push only
uv run wcsync --urls                           # Working Copy / Shortcuts URLs
```

## Flags

| flag | meaning |
|---|---|
| `PATH` | repo root or any folder inside one (default `.`) |
| `-s`, `--sync` | pull --rebase, commit, push (default) |
| `-p`, `--pull` | fetch + pull --rebase only |
| `-u`, `--push` | commit + push, no pull |
| `-t`, `--status` | report state, change nothing |
| `-m`, `--message` | commit message (default: generated from the file list) |
| `-r`, `--remote` | remote name (default `origin`) |
| `-n`, `--dry-run` | report, don't touch anything |
| `-j`, `--json` | JSON on stdout — use this from Shortcuts |
| `-q`, `--quiet` | print nothing on success |
| `--notify` | macOS notification (ignored elsewhere) |
| `--urls` | print Working Copy / Shortcuts URL examples |

## Exit codes

| code | meaning |
|---|---|
| 0 | synced, or nothing to do |
| 1 | error (not a repo, no remote, auth failure, unexpected git output) |
| 3 | conflict — resolve by hand, then run again |
| 4 | refused: a likely secret was about to be committed |
| 6 | network/remote unreachable — your local commits are untouched |

Shortcuts branches on these with "If" on the exit status of *Run Shell Script*.

## What it will not do

- **No secrets.** If a changed path looks like `.env*`, `*.pem`, `*.key`,
  `id_rsa`, `.netrc`, `secrets.json`, `credentials`, `.aws/credentials`, it
  stops with exit 4 and lists the files. Nothing is committed.
- **No force, ever.** A rejected push (remote moved ahead) exits 3 with the
  fix suggestion; it never `--force`s.
- **No clobbering.** Pulls use `--rebase --autostash`, and an unfinished
  rebase/merge aborts the run before anything else happens.
- **No prompts.** `GIT_TERMINAL_PROMPT=0`, so a missing credential fails fast
  instead of hanging an automation forever.

## iOS: Working Copy ⇄ GitHub ⇄ this app

Working Copy does the syncing itself; wcsync is for the machines around it.
The bridge on iOS is Working Copy's URL scheme, which a Shortcut can call.

```bash
wcsync --urls
```

prints ready-made links:

```
working-copy://open?repo=bs4-url-scraper
working-copy://pull?repo=bs4-url-scraper
working-copy://commit?repo=bs4-url-scraper&message=Edit%20from%20iPad
working-copy://push?repo=bs4-url-scraper
shortcuts://run-shortcut?name=Sync%20Repos&input=text&text=bs4-url-scraper
```

A Shortcut that gets you round-trip sync:

1. **Text** → repo name.
2. **Open URLs** → `working-copy://pull?repo=[Text]` (worth adding
   `&callbackurl=` if you want to chain further).
3. **Run Shortcut / Open URLs** → commit + push, or hand off to a machine that
   runs `wcsync`.
4. On failure, Working Copy returns `x-error`; test for it and show an alert.

Enable **Settings → URL schemes** in Working Copy first, and use the repo's
name exactly as it appears in Working Copy's list.

On macOS/Linux, the equivalent unattended job is a single line in `cron` or
`launchd`:

```
*/10 * * * * cd ~/repos/bs4-url-scraper && /usr/local/bin/wcsync . -q
```

## Troubleshooting

**`error: git ... failed (126): could not run git ...`**
The environment cannot spawn processes (some sandboxes do this). Run it in a
real terminal, or from a Shortcut via *Run Shell Script* on a machine with git.

**`error: ... is not a git repository`**
The folder has no `.git` here or in any parent. Check `git -C <path> status`;
for Working Copy, make sure the repo is actually cloned, not just listed.

**`error: no 'origin' remote`**
`git remote add origin git@github.com:USER/REPO.git` (SSH), then run again.
Or pass `-r <name>` to use a different remote.

**`authentication failed - check the SSH key or token`**
`ssh -T git@github.com` should greet you by name. On HTTPS remotes use a PAT
(`Contents: read/write`) and let the credential helper store it — never put a
token in the URL.

**`rejected: remote has commits you do not have`**
Rerun without `-u` so it pulls with rebase first, or run `git pull --rebase`
by hand. wcsync will not force-push.

**`conflict - resolve files, then git rebase --continue`**
Edit the conflicted files, `git add` them, `git rebase --continue`. To bail
out: `git rebase --abort`. The run stops before committing or pushing.

**`refusing to commit likely secrets: ...`**
Rename the file (`.env` → `.env.example` with dummy values is usually the
intent), or add it to `.gitignore`, then run again.

**It says "nothing to commit" but you expected changes**
The files may already be committed locally and just not pushed, or ignored by
`.gitignore`. `wcsync . -t` shows ahead/behind; `git status --ignored` shows
ignored paths.

**Commits are authored by the wrong name**
wcsync uses your configured identity. Set it once:
`git config --global user.name "…"` and `user.email "…"`.

## Tests

```bash
python -m selftest      # 50+ checks against a scripted fake git
```

No repository, no network: the suite drives the whole decision tree —
clean tree, dirty tree, secrets, conflicts, rejected push, offline fetch, dry
run, status mode, missing repo/remote, commit messages and every URL helper.

## License

MIT — see [LICENSE](LICENSE).
