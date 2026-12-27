param(
  [ValidateSet("all", "claude", "codex", "cursor", "agents", "gemini")]
  [string]$Agent = "all"
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Src = Join-Path $ScriptDir "organic-mechanism-draw"

switch ($Agent) {
  "all" {
    $Targets = @(
      "$env:USERPROFILE\.agents\skills\organic-mechanism-draw",
      "$env:USERPROFILE\.claude\skills\organic-mechanism-draw",
      "$env:USERPROFILE\.gemini\skills\organic-mechanism-draw",
      "$env:USERPROFILE\.gemini\config\skills\organic-mechanism-draw",
      "$env:USERPROFILE\.gemini\antigravity\skills\organic-mechanism-draw"
    )
  }
  "claude" { $Targets = @("$env:USERPROFILE\.claude\skills\organic-mechanism-draw") }
  { $_ -in @("codex", "cursor", "agents") } { $Targets = @("$env:USERPROFILE\.agents\skills\organic-mechanism-draw") }
  "gemini" {
    $Targets = @(
      "$env:USERPROFILE\.gemini\skills\organic-mechanism-draw",
      "$env:USERPROFILE\.gemini\config\skills\organic-mechanism-draw"
    )
  }
}

foreach ($dst in $Targets) {
  $parent = Split-Path -Parent $dst
  New-Item -ItemType Directory -Force -Path $parent | Out-Null
  if (Test-Path $dst) { Remove-Item -Recurse -Force $dst }
  Copy-Item -Recurse -Force $Src $dst
  Write-Host "Installed -> $dst"
}

Write-Host "Checking Python dependencies (rdkit, playwright + chromium)..."
$hasDeps = $true
try { python -c "import rdkit, playwright" 2>$null } catch { $hasDeps = $false }
if (-not $hasDeps) {
  pip install rdkit playwright
  python -m playwright install chromium
}

$cli = Join-Path $Targets[0] "scripts\mech_cli.py"
$out = "$env:TEMP\mech_setup_status.json"
if (Get-Command uv -ErrorAction SilentlyContinue) {
  uv run --no-project $cli setup --output $out
} else {
  python $cli setup --output $out
}
Get-Content $out
Write-Host "Done! organic-mechanism-draw is ready."
