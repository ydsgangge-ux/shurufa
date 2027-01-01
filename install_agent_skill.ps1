# Install the AI IME lexicon skill for coding agents (WorkBuddy / CodeBuddy / Claude Code)
# Usage:
#   .\install_agent_skill.ps1            # auto-detect agent skill dirs
#   .\install_agent_skill.ps1 -Quiet     # silent (used by installer)
#   .\install_agent_skill.ps1 -TargetDir "C:\path\to\skills\ai-ime-lexicon"

param(
    [string]$Source = "",
    [string]$TargetDir = "",
    [switch]$Quiet
)

$ErrorActionPreference = "Stop"

if (-not $Source) {
    $Source = Join-Path $PSScriptRoot "skills\ai-ime-lexicon\SKILL.md"
}
if (-not (Test-Path $Source)) {
    Write-Host "[install_agent_skill] SKILL.md not found: $Source"
    exit 1
}

$targets = @()
if ($TargetDir) {
    $targets += $TargetDir
} else {
    foreach ($agent in @(".workbuddy", ".codebuddy", ".claude")) {
        $base = Join-Path $env:USERPROFILE $agent
        if (Test-Path $base) {
            $targets += (Join-Path (Join-Path $base "skills") "ai-ime-lexicon")
        }
    }
    # Always keep a copy under the product's own user dir
    $targets += (Join-Path $env:APPDATA "AI_IME\skill\ai-ime-lexicon")
}

$installed = 0
foreach ($t in ($targets | Select-Object -Unique)) {
    try {
        if (-not (Test-Path $t)) {
            New-Item -ItemType Directory -Path $t -Force | Out-Null
        }
        Copy-Item -Path $Source -Destination (Join-Path $t "SKILL.md") -Force
        $installed++
        if (-not $Quiet) { Write-Host "Installed skill: $t" }
    } catch {
        if (-not $Quiet) { Write-Host "Failed: $t ($($_.Exception.Message))" -ForegroundColor Yellow }
    }
}

if (-not $Quiet) {
    Write-Host "Agent skill installed to $installed location(s)."
}
if ($installed -eq 0) { exit 1 }
exit 0
