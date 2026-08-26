param(
    [string]$Remote = "origin",
    [string]$Branch = "main"
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$gitDir = Join-Path $repoRoot ".git"

if (-not (Test-Path -LiteralPath $gitDir -PathType Container)) {
    throw "Git repository metadata was not found at $gitDir"
}

$gitArgs = @(
    "--git-dir=$gitDir",
    "--work-tree=$repoRoot",
    "push",
    $Remote,
    "${Branch}:${Branch}"
)

$previousTerminalPrompt = $env:GIT_TERMINAL_PROMPT
$env:GIT_TERMINAL_PROMPT = "0"
try {
    & git @gitArgs
}
finally {
    $env:GIT_TERMINAL_PROMPT = $previousTerminalPrompt
}

if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
