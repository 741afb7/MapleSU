param(
    [Parameter(Mandatory = $true)][string]$CandidateSource,
    [Parameter(Mandatory = $true)][string]$WorkflowSource,
    [Parameter(Mandatory = $true)][string]$CandidateRoot
)
$ErrorActionPreference = 'Stop'
$control = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
python (Join-Path $control '.github/scripts/next_acceptance_inputs.py') --source $CandidateSource --workflow-source $WorkflowSource --candidate-root $CandidateRoot guard
if ($LASTEXITCODE) { exit $LASTEXITCODE }
if ($env:GITHUB_REF -ne 'refs/heads/main' -or $env:DEFAULT_BRANCH -ne 'main') {
    throw 'Signed acceptance builds must run from the default branch.'
}
if ([string]::IsNullOrWhiteSpace($env:KEYSTORE) -or [string]::IsNullOrWhiteSpace($env:MAPLE_RELEASE_STORE_PASSWORD) -or [string]::IsNullOrWhiteSpace($env:MAPLE_RELEASE_KEY_ALIAS) -or [string]::IsNullOrWhiteSpace($env:MAPLE_RELEASE_KEY_PASSWORD)) {
    throw 'Configure KEYSTORE, KEYSTORE_PASSWORD, KEY_ALIAS and KEY_PASSWORD in Actions Secrets.'
}
$env:MAPLE_RELEASE_STORE_FILE = Join-Path $env:RUNNER_TEMP 'maplesu-acceptance.jks'
try {
    [IO.File]::WriteAllBytes($env:MAPLE_RELEASE_STORE_FILE, [Convert]::FromBase64String($env:KEYSTORE))
    Push-Location -LiteralPath $CandidateRoot
    try {
        ./gradlew.bat :manager:assembleRelease `
            "-PmaplesuNormalPayloadDirectory=$env:MAPLESU_RELEASE_NORMAL_PAYLOAD" `
            '-PmaplesuRustToolchain=1.99.1-x86_64-pc-windows-gnu' `
            "-PmaplesuMingwBin=$env:MINGW_ROOT/ucrt64/bin" `
            --dependency-verification strict --no-daemon --no-build-cache --no-configuration-cache --max-workers=2 --console=plain --stacktrace
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
    } finally {
        Pop-Location
    }
} finally {
    Remove-Item -LiteralPath $env:MAPLE_RELEASE_STORE_FILE -Force -ErrorAction SilentlyContinue
}
