$ErrorActionPreference = 'Stop'

function Get-DependencyLines([string[]]$Lines) {
    $Lines | ForEach-Object { $_.Trim() } | Where-Object { $_ -and -not $_.StartsWith('#') }
}

$exported = uv export --locked --format requirements-txt --no-hashes --no-dev --no-header
if ($LASTEXITCODE -ne 0) { throw 'uv export failed' }
$expected = @(Get-DependencyLines $exported)
$actual = @(Get-DependencyLines (Get-Content -LiteralPath requirements.txt -Encoding utf8))
if (-not $expected.Count) { throw 'The delivery lock is empty' }
$diff = Compare-Object -ReferenceObject $expected -DifferenceObject $actual -CaseSensitive
if ($diff) {
    $diff | Format-Table -AutoSize | Out-Host
    throw 'Run uv export --format requirements-txt --no-hashes --no-dev -o requirements.txt'
}
Write-Host "Verified $($actual.Count) delivery dependencies."
