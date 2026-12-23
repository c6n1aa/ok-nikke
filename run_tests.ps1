$pythonExe = if (Test-Path ".\.venv\Scripts\python.exe") { ".\.venv\Scripts\python.exe" } else { "python" }

Get-ChildItem -Path ".\tests\*.py" | ForEach-Object {
  Write-Host "Running tests in $($_.FullName)"
  try {
      $timer = [System.Diagnostics.Stopwatch]::StartNew()
      & $pythonExe -m unittest --durations 3 $_.FullName

      # Check if the previous command succeeded
      if ($LASTEXITCODE -ne 0) {
          throw "Tests failed in $($_.FullName)"
      }
      Write-Host ("Completed {0} in {1:F2}s" -f $_.Name, $timer.Elapsed.TotalSeconds)
  } catch {
      # Stop the loop and return the error
      Write-Error $_
      exit 1
  }
}
