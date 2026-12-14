# Native Windows

Freehand runs natively on Windows 10 (1809 or later) and Windows 11, on ARM64 and x64, without WSL. The terminal
interface, `freehand -p`, `freehand web`, `freehand acp`, the integrated terminal and the desktop app all work.

## Install

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/VanGoghCode/FreeHand/main/install.ps1 | iex"
```

The script installs Git for Windows with winget when it is missing, installs uv when it is missing, then Freehand
with a Python for this machine's processor: on an ARM64 PC, an ARM64 Python (an x64 one would run emulated). From a
checkout:

```powershell
uv tool install --python cpython-3.12-windows-aarch64-none D:\path\to\FreeHand   # ARM64; use --python 3.12 on x64
```

`freehand doctor` shows which bash and which Python it found.

## What runs where

| | Runs in |
|---|---|
| The model's commands (the `bash` tool) | Git for Windows' bash, as `bash -lc` |
| Your `!command` in the terminal interface | the same bash |
| Hooks | the same bash, as `bash -c` (on POSIX: `sh -c`) |
| The integrated terminal (web and desktop) | PowerShell 7 if installed, else Windows PowerShell; `FREEHAND_TERMINAL_SHELL` picks another |

The model still has one tool, `bash`, and sees the same prompt. The first message's environment lines say
`os: Windows 11 (ARM64)` and `shell: bash`, and the working directory as Windows names it (`D:\work\app`); in bash
that is `/d/work/app`, and file links the model writes either way open in the web interface.

Freehand looks for bash in this order: `$FREEHAND_BASH`; the Git for Windows that `git` on PATH belongs to; Git in
Program Files or `%LOCALAPPDATA%\Programs`; MSYS2 in `C:\msys64`; another `bash` on PATH. It never uses
`C:\Windows\System32\bash.exe`, which is WSL's launcher and would run the commands in Linux.

## How it differs from POSIX

- **Command text.** Each command goes to bash through a temporary file, not the command line: Git Bash's runtime
  parses a Windows command line itself and folds `\\` into `\`, and a command line ends at 32,767 characters.
- **The login shell, faster.** Git for Windows' login profile takes about half a second, so `bash -lc` gets two
  things from Freehand: `LANG` already set to what the profile would set it to (when no locale variable is set),
  and `WINELOADERNOEXEC`, which makes the profile leave out git's completion, its branch in `PS1` and the scripts in
  `~/bash_completion.d`, none of which a command uses. The variable is taken away again before the command runs.
  Your own `~/.bash_profile` and `~/.bashrc` run as before. About 470 ms a command becomes about 260.
- **Stopping a command.** A command and everything it starts run in a Job Object, which stands in for a process
  group: a timeout, Esc or Ctrl-C kills the whole tree, and a job the command left running in the background keeps
  running.
- **Session locks.** Windows cannot move a folder while a file in it is open, so a session's lock file lives in
  `%USERPROFILE%\.freehand\locks\` rather than its `.state\` folder. The locks are byte-range locks far past the end of
  the file, so they exclude other lockers only, as `flock` does.
- **Private files.** `~/.freehand` is private through your user profile's ACL; mode bits mean little on Windows, so
  `freehand doctor` does not check them there.
- **Persistent MCP servers** (`"persistent": true`) need Unix sockets, which Python on Windows lacks: such a server is
  started per use instead. Session MCP servers from an ACP client use a loopback socket guarded by a random token.
- **Editor.** Ctrl-G and `/context` open `$VISUAL` or `$EDITOR`, whose backslashes are folder separators
  (`C:\Tools\vim.exe -f`; quote a path with spaces). With neither set: Git's `nano`, else Notepad.
- **Stopping `freehand web`.** Ctrl-C in its console, or Ctrl-Break, which is what another program can send it.

## ARM64 notes

Every dependency (pydantic-core, jiter, prompt_toolkit, rich) has native win_arm64 wheels, so an ARM64 Python runs
Freehand without emulation. Git for Windows' bash and its tools are x64 programs that Windows runs emulated on ARM64,
which adds about half a second to a command's start; the commands' own programs (an ARM64 Python, Node, git) run
natively.

Build the desktop app on the machine it is for: PyInstaller bundles the CLI for the Python it runs on.

```powershell
cd desktop
npm install
npm run bundle:cli                      # with an ARM64 Python on an ARM64 PC
npx electron-builder --win --arm64      # or --x64 on an x64 PC
```

## Keeping this fork up to date

The fork (github.com/VanGoghCode/FreeHand) has one branch, `main`: upstream's `main` plus native Windows support.
The Windows changes are mostly new files (`runtime/oscompat.py`, `conpty.py`, `install.ps1`, this page); in
upstream's files they swap a POSIX call for its `oscompat` counterpart, so upstream's changes seldom conflict.

```powershell
pwsh scripts/sync-upstream.ps1
```

It fetches `upstream` and merges `upstream/main` into `main` (a merge, not a rebase, so the history installs follow
is never rewritten), then runs the Windows checks. It pushes nothing. Done by hand:

```powershell
git switch main; git fetch upstream; git merge upstream/main
uv sync --extra dev; $env:PYTHONUTF8 = "1"; uv run pytest -q
git push origin main
```

When a merge conflicts, upstream changed a line the Windows work also changed. Keep upstream's change, written
with the `oscompat` call, commit, and run `pwsh scripts/sync-upstream.ps1 -Check`. `rerere` (the script turns it
on) replays that resolution at later syncs.
`tests/test_portability.py` names any new upstream code that calls what POSIX alone has (`fcntl`, `os.killpg`,
`bash -lc`, `os.replace`), so it can be ported before it breaks Windows.
The checks also run the fork's performance tests (`test_transcript_io`, `test_calltrace`, `test_startup`,
`test_terminal_scrollback`, `test_web_server_extras`): one fails when an upstream change undoes that work, for
example an eager `from freehand import ui` in `control.py`, which brings the terminal interface back into the start
of `freehand web` and `freehand acp`. Keep upstream's change and redo it on top of that work, as for a POSIX call.

Getting these changes merged upstream would end the syncing: once `microsoft/FreeHand` has them, the fork is
no longer needed.
