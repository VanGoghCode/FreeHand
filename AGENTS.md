# Rules for coding agents in this repository

Freehand itself loads this file into the first message of a session started here. Other agents that read `AGENTS.md`
do the same.

## Commands

```bash
uv sync --extra dev                                # set up
uv run pyflakes src tests .github/scripts          # lint; must print nothing
uv run pytest -q tests/test_runtime.py -k <name>   # targeted test (fast: run this while iterating)
uv run pytest -q tests/test_web_e2e.py --require-browser  # targeted real-browser test file
# Broad local core check (3 parallel shards, ~1.5-2 min); avoid single-threaded `pytest -q` (~15 min with Chrome):
uv run --no-sync python .github/scripts/ci.py parallel --shards 3 -- uv run --no-sync pytest -q --suite=core
```

While iterating locally, run `pyflakes` and only the directly affected test file(s); leave the full cross-OS and full
browser suite to GitHub CI rather than running single-threaded `uv run pytest -q` after every edit.

When changing `src/freehand/runtime/`, verify stdlib-only Python 3.9 imports:

```bash
uv run --no-project --python 3.9 python -I -c \
  "import sys; sys.path.insert(0, 'src/freehand/runtime'); import agent, providers, auth, shellenv, wsclient, calltrace"
```

When changing `desktop/`, run `python3 ../.github/scripts/npm_audit.py`, `npm run test:build-deps`, and
`npm run test:updates` inside `desktop/`.

## Layout

- `src/freehand/runtime/`: the agent loop and providers. Standard library only, and it must import on Python 3.9,
  because it is copied into benchmark containers. Do not add a dependency or 3.10+ syntax here
  (`from __future__ import annotations` is what makes the type hints work).
- `src/freehand/`: the command line and the interactive interface (prompt_toolkit, rich), Python 3.10+.
- `src/freehand/control.py`, `server.py`, `web/`: the browser interface (`freehand web`). Standard library and plain
  JavaScript, no build step and no dependency. `desktop/` is an Electron shell around it and holds no agent code.
- `src/freehand/mcp.py`: the MCP client behind `freehand mcp`. Servers are reached from bash; they are never turned
  into tools of the model.
- `src/freehand/prompt.md`: the system prompt.
- `tests/`: offline tests. `fakes.py` and `fake_providers.py` script the model APIs; `repl_driver.py` drives the
  interactive interface in a pseudo-terminal.

## Rules

- What the model sees (`prompt.md`, the tool descriptions in `tool_specs`, the status line, harness notes, the
  first message's context block in `session.context_block`) is not changed as part of another task. Ask first.
- Do not add a feature that decides something for the model: no plan mode, todo tool, sub-agent tool, automatic
  compaction or approval prompt.
- A change in behaviour comes with a test. Never call a real model API from a test.
- The version lives in four places that must match: `__version__` in `src/freehand/__init__.py`, `VERSION` in
  `src/freehand/runtime/agent.py`, `version` in `desktop/package.json`, and `desktop/package-lock.json`.
- Do not edit `CHANGELOG.md` in ordinary pull requests; maintainers update it at release time to avoid merge conflicts.
- Lines are at most 120 characters. Comments say why, not what.
- Never write credentials, tokens or the contents of `~/.freehand/auth.json` to a log, transcript or test fixture.
- Do not commit temporary debugging or reproduction artifacts (such as local `reproductions/` scripts or screenshots).
- After implementing a feature and verifying that its tests pass, commit your changes for that feature.
- Commit only your own changes; leave unrelated or pre-existing changes untouched unless explicitly asked to
  include them.
- Do not push or tag unless asked.

## This fork: native Windows (VanGoghCode/FreeHand)

This checkout is a fork that adds native Windows (ARM64 and x64) support, without WSL.

- Remotes: `origin` is the fork, github.com/VanGoghCode/FreeHand: push there. `upstream` is microsoft/FreeHand:
  fetch only. Never push to it or open pull requests or issues there unless asked.
- Branches: `main` is upstream's `main` exactly; never commit to it. `windows-native` is `main` plus the Windows
  work. All work happens on `windows-native`, and installs (`install.ps1`, the README) follow it.
- Windows code goes through `src/freehand/runtime/oscompat.py`, not POSIX calls (`fcntl`, `os.killpg`,
  `start_new_session`, `bash -lc`, `os.replace`); `tests/test_portability.py` enforces this. On Windows, run tests
  with `PYTHONUTF8=1`. Details: `docs/windows.md`.

### Taking the latest pull from upstream

When the person asks to take the latest pull, sync with upstream or update the fork, that request includes pushing
both branches to `origin` once the checks pass:

1. On `windows-native` with a clean working tree. Commit your own work first; do not stash, reset or discard
   changes you did not make: ask.
2. Run `pwsh scripts/sync-upstream.ps1`. It fast-forwards `main` to `upstream/main`, merges `main` into
   `windows-native` and runs the Windows checks. "Already up to date": nothing to push; say so.
3. On a conflict: keep upstream's change and the Windows support both, writing upstream's new code with the
   `oscompat` call. Never resolve by taking upstream's side of a file wholesale, and never delete Windows files:
   `runtime/oscompat.py`, `conpty.py`, `install.ps1`, `scripts/sync-upstream.ps1`, `docs/windows.md`,
   `.gitattributes`, `tests/test_oscompat.py`, `tests/test_conpty.py`, `tests/test_portability.py`. Commit the merge,
   then run `pwsh scripts/sync-upstream.ps1 -Check`.
4. When a check fails (often `test_portability` naming new upstream code that calls what POSIX alone has): port it to
   `oscompat` with a test, commit on `windows-native`, and run `-Check` again. Push only when the checks pass.
5. Push with `git push origin main windows-native`, then report what came from upstream and any conflict resolved.

Never force-push, rebase `windows-native`, delete a branch, or move `main` anywhere but `upstream/main`. If `main`
has commits upstream does not have, the script stops: ask before moving them.
