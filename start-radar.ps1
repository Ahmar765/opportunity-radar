param([int]$Port = 8770, [string]$ReacherBinary = $env:REACHER_BINARY)
$ErrorActionPreference = 'Stop'
$workspace = $PSScriptRoot
$pythonExe = Join-Path $workspace '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) { $pythonExe = 'python' }
$reacherProcess = $null
try {
    if (-not $env:RADAR_CHROMIUM_PATH) {
        $browserRoot = Join-Path $env:LOCALAPPDATA 'ms-playwright'
        $chromium = Get-ChildItem -LiteralPath $browserRoot -Directory -Filter 'chromium-*' -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending |
            ForEach-Object { Join-Path $_.FullName 'chrome-win64/chrome.exe' } |
            Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if ($chromium) { $env:RADAR_CHROMIUM_PATH = $chromium }
    }
    if (-not $env:REACHER_URL) {
        if (-not $ReacherBinary) {
            $candidates = @(
                (Join-Path $workspace 'integrations/reacher/target/release/reacher_backend.exe'),
                (Join-Path $workspace 'integrations/reacher/target/debug/reacher_backend.exe'),
                (Join-Path $workspace '.runtime/reacher/reacher_backend.exe'),
                (Join-Path (Split-Path $workspace -Parent) 'Email Verifier/check-if-email-exists/target/debug/reacher_backend.exe')
            )
            $ReacherBinary = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        }
        if ($ReacherBinary) {
            $env:REACHER_URL = 'http://127.0.0.1:8080'
            $env:RCH__HTTP_HOST = '127.0.0.1'
            $env:RCH__HTTP_PORT = '8080'
            $env:RCH__SMTP_TIMEOUT = '25'
            $env:RCH__WORKER__ENABLE = 'false'
            if (-not $env:REACHER_SECRET) { $env:REACHER_SECRET = [guid]::NewGuid().ToString('N') }
            $env:RCH__HEADER_SECRET = $env:REACHER_SECRET
            $reacherProcess = Start-Process -FilePath $ReacherBinary -WorkingDirectory (Join-Path $workspace 'integrations/reacher/backend') -WindowStyle Hidden -PassThru
            Start-Sleep -Seconds 2
            if ($reacherProcess.HasExited) { throw 'Reacher could not start. Check that port 8080 is free and the binary dependencies are available.' }
            Write-Host 'Self-hosted Reacher started on localhost:8080.'
        } else {
            Write-Host 'Reacher binary not found. Set REACHER_URL or build integrations/reacher. Mailbox checks will be unavailable.'
        }
    }
    Write-Host "Opportunity radar: http://127.0.0.1:$Port"
    & $pythonExe (Join-Path $workspace 'salon_verifier/app.py') --port $Port
} finally {
    if ($reacherProcess -and -not $reacherProcess.HasExited) { Stop-Process -Id $reacherProcess.Id }
}
