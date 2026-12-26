$pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if ($env:GITHUB_ACTIONS -eq 'true') {
    $pythonExe = 'python'
} elseif (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
    throw 'Project Python not found. Run uv sync before running the tests.'
}

Push-Location -LiteralPath $PSScriptRoot
try {
    & $pythonExe scripts/prepare_test_images.py
    if ($LASTEXITCODE -ne 0) { throw 'Failed to prepare offline test images.' }

    foreach ($test in Get-ChildItem -LiteralPath tests -Filter 'Test*.py' -File -ErrorAction Stop) {
        Write-Host "Running tests in $($test.FullName)"
        $timer = [System.Diagnostics.Stopwatch]::StartNew()
        & $pythonExe -m unittest --durations 3 $test.FullName
        if ($LASTEXITCODE -ne 0) {
            throw "Tests failed in $($test.FullName)"
        }
        Write-Host ("Completed {0} in {1:F2}s" -f $test.Name, $timer.Elapsed.TotalSeconds)
    }
} finally {
    Pop-Location
}
