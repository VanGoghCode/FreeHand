# Bring microsoft/FreeHand's latest into this fork's main without losing its native Windows support.
#
#   pwsh scripts/sync-upstream.ps1            # or: powershell -ExecutionPolicy ByPass -File scripts/sync-upstream.ps1
#   pwsh scripts/sync-upstream.ps1 -Check     # only the checks, after resolving a conflicted merge
#
# main is the fork's one branch: upstream's main plus the Windows work. This merges upstream/main into it (a merge,
# never a rebase, so the history installs follow is not rewritten) and runs the checks that say whether Windows still
# works. It pushes nothing: it prints the push to run once the checks pass.
param([string]$Upstream = "upstream", [switch]$Check)
$ErrorActionPreference = "Stop"
Set-Location (git rev-parse --show-toplevel)

function Invoke-Git { git @args; if ($LASTEXITCODE -ne 0) { throw "git $args failed" } }

function Invoke-Checks {
    Write-Host ""
    Write-Host "Checking that Windows still works..." -ForegroundColor Cyan
    uv sync --extra dev                                    # upstream may have added a dependency
    if ($LASTEXITCODE -ne 0) { throw "uv sync failed: the checks would run on the old dependencies." }
    $env:PYTHONUTF8 = "1"
    # test_portability names any new upstream code that calls what POSIX alone has (fcntl, killpg, bash -lc, ...);
    # the second line, the fork's performance work: an upstream change that undoes it fails one of these
    uv run pytest -q tests/test_portability.py tests/test_oscompat.py tests/test_conpty.py tests/test_runtime.py `
        tests/test_hardening.py tests/test_acp.py `
        tests/test_transcript_io.py tests/test_calltrace.py tests/test_startup.py tests/test_terminal_scrollback.py `
        tests/test_web_server_extras.py
    if ($LASTEXITCODE -ne 0) {
        Write-Host "A check failed: fix it on main, commit, and run this again with -Check." -ForegroundColor Yellow
        exit 1
    }
    Write-Host ""
    Write-Host "Done. The whole suite: uv run pytest -q   Then publish it:" -ForegroundColor Green
    Write-Host "  git push origin main"
}

if (git status --porcelain) { throw "Commit or stash your changes first: the merge needs a clean working tree." }
Invoke-Git switch main
if ($Check) { Invoke-Checks; exit 0 }
if (-not (@(git remote) -contains $Upstream)) {           # the name itself: "upstream-old" is not it
    Invoke-Git remote add $Upstream https://github.com/microsoft/FreeHand.git
}
# A conflict resolved once is resolved the same way at the next sync
Invoke-Git config rerere.enabled true
Invoke-Git config rerere.autoupdate true

Invoke-Git fetch $Upstream
$before = git rev-parse HEAD
git merge --no-edit "$Upstream/main"
if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "Upstream changed lines the Windows work changes too. Conflicted files:" -ForegroundColor Yellow
    git diff --name-only --diff-filter=U | ForEach-Object { "  $_" }
    Write-Host ""
    Write-Host "Resolve each (keep upstream's change, with the oscompat call in place of the POSIX one), then:"
    Write-Host "  git add <files>; git commit --no-edit; pwsh scripts/sync-upstream.ps1 -Check"
    Write-Host "Or give up this merge: git merge --abort"
    exit 1
}
if ((git rev-parse HEAD) -eq $before) { Write-Host "Already up to date with $Upstream/main."; exit 0 }
Write-Host "Merged. To undo it: git reset --hard $before"
Invoke-Checks
