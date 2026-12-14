# One-command launcher for AI Tech Consultant (Task 1 + Task 2 + Task 3)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

if (-not (Test-Path "$Root\.env")) {
    Copy-Item "$Root\.env.example" "$Root\.env"
    Write-Host "Created .env from .env.example. Add your GROQ_API_KEY in .env before running live AI queries." -ForegroundColor Yellow
}

Write-Host "Starting Task 1: Knowledge Brain API on http://localhost:8001 ..." -ForegroundColor Cyan
$t1 = Start-Process -PassThru -NoNewWindow -WorkingDirectory "$Root\task1-knowledge-brain" `
    -FilePath "$Root\task1-knowledge-brain\.venv\Scripts\uvicorn.exe" `
    -ArgumentList "app.main:app", "--host", "0.0.0.0", "--port", "8001"

Write-Host "Starting Task 3: Meeting-to-Scope API on http://localhost:8003 ..." -ForegroundColor Cyan
$t3 = Start-Process -PassThru -NoNewWindow -WorkingDirectory "$Root\task3-meeting-to-scope" `
    -FilePath "$Root\task3-meeting-to-scope\.venv\Scripts\uvicorn.exe" `
    -ArgumentList "app.main:app", "--host", "0.0.0.0", "--port", "8003"

Write-Host "Starting Task 2: Inbox Agent + Unified Web UI on http://localhost:3000 ..." -ForegroundColor Cyan
$t2 = Start-Process -PassThru -NoNewWindow -WorkingDirectory "$Root\task2-inbox-agent" `
    -FilePath "npm.cmd" `
    -ArgumentList "run", "dev"

Write-Host "`nAll 3 services started! Open http://localhost:3000 (Press Ctrl+C to stop)." -ForegroundColor Green

try {
    while ($true) {
        Start-Sleep -Seconds 2
        if ($t1.HasExited -or $t2.HasExited -or $t3.HasExited) {
            Write-Host "One of the services exited. Shutting down remaining services..." -ForegroundColor Red
            break
        }
    }
} finally {
    foreach ($p in @($t1, $t2, $t3)) {
        if ($p -and -not $p.HasExited) {
            Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
