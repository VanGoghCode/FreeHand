# Bring microsoft/FreeHand's latest into this fork and keep native Windows support on top of it.
#
#   pwsh scripts/sync-upstream.ps1            # or: powershell -ExecutionPolicy ByPass -File scripts/sync-upstream.ps1
#   pwsh scripts/sync-upstream.ps1 -Check     # only the checks, after resolving a conflicted merge
#
# The branches: main is upstream's main as it is (nothing of ours is committed there), windows-native is main plus
# the Windows work. This fast-forwards main to upstream, merges it into windows-native, and runs the checks that
# say whether Windows still works. It pushes nothing: it prints the push to run once you are content.
param([string]$Branch = "windows-native", [string]$Upstream = "upstream", [switch]$Check)
$ErrorActionPreference = "Stop"
Set-Location (git rev-parse --show-toplevel)

function Invoke-Git { git @args; if ($LASTEXITCODE -ne 0) { throw "git $args failed" } }

function Invoke-Checks {
    Write-Host ""
    Write-Host "Checking that Windows still works..." -ForegroundColor Cyan
    uv sync --extra dev                                    # upstream may have added a dependency
    $env:PYTHONUTF8 = "1"
    # test_portability names any new upstream code that calls what POSIX alone has (fcntl, killpg, bash -lc, ...)
    uv run pytest -q tests/test_portability.py tests/test_oscompat.py tests/test_conpty.py tests/test_runtime.py `
        tests/test_hardening.py tests/test_acp.py
    if ($LASTEXITCODE -ne 0) {
        Write-Host "A check failed: fix it on $Branch, commit, and run this again with -Check." -ForegroundColor Yellow
        exit 1
    }
    Write-Host ""
    Write-Host "Done. The whole suite: uv run pytest -q   Then publish both branches:" -ForegroundColor Green
    Write-Host "  git push origin main $Branch"
}

if (git status --porcelain) { throw "Commit or stash your changes first: the merge needs a clean working tree." }
if ($Check) { Invoke-Git switch $Branch; Invoke-Checks; exit 0 }
if (-not (git remote | Select-String -SimpleMatch -Pattern $Upstream -Quiet)) {
    Invoke-Git remote add $Upstream https://github.com/microsoft/FreeHand.git
}
# A conflict resolved once is resolved the same way at the next sync
Invoke-Git config rerere.enabled true
Invoke-Git config rerere.autoupdate true

Invoke-Git fetch $Upstream
Invoke-Git switch main
git merge --ff-only "$Upstream/main"
if ($LASTEXITCODE -ne 0) {
    throw "main has commits upstream does not have. Move them to $Branch, then: git reset --hard $Upstream/main"
}

Invoke-Git switch $Branch
$before = git rev-parse HEAD
git merge --no-edit main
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
