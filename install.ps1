# Install Freehand on native Windows (ARM64 or x64) with uv, which also provides the Python it runs on.
#
# In PowerShell (with -ExecutionPolicy ByPass if scripts are blocked):
#   irm https://raw.githubusercontent.com/VanGoghCode/FreeHand/windows-native/install.ps1 | iex
#
# The model's commands run in bash: Git for Windows' bash, installed with winget when it is missing.
# FREEHAND_INSTALL_SPEC picks something else to install, for example a local checkout. Run it again, or
# `freehand update`, to upgrade.
$ErrorActionPreference = "Stop"

# Native Windows support lives on this fork's windows-native branch until it is merged upstream.
$spec = "git+https://github.com/VanGoghCode/FreeHand@windows-native"
if ($env:FREEHAND_INSTALL_SPEC) { $spec = $env:FREEHAND_INSTALL_SPEC }

# A native Python for this machine: on ARM64 an x64 one would run emulated, and slower.
$arch = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
$python = if ($arch -eq "ARM64") { "cpython-3.12-windows-aarch64-none" } else { "3.12" }

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "Installing Git for Windows, whose bash runs the model's commands..."
        winget install --id Git.Git -e --source winget --accept-package-agreements --accept-source-agreements
        $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                    [Environment]::GetEnvironmentVariable("Path", "User")
    } else {
        Write-Warning ("Git for Windows is not installed. Install it from https://git-scm.com/download/win; " +
                       "Freehand needs its bash.")
    }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv (https://docs.astral.sh/uv/), which manages Freehand's Python environment..."
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}

uv tool install --upgrade --python $python $spec
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$bin = (uv tool dir --bin 2>$null)
if (-not $bin) { $bin = "$env:USERPROFILE\.local\bin" }
Write-Host ""
Write-Host "Freehand is installed. Next:"
if (-not (($env:Path -split ";") -contains $bin)) {
    Write-Host "  uv tool update-shell   # then open a new terminal: $bin is not on PATH yet"
}
Write-Host "  freehand login      # Continue with ChatGPT (or an API key: freehand login openai | anthropic)"
Write-Host "  cd your\project; freehand"
