# Run all reproducible automated tests across Task 1, Task 2, and Task 3
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "=== Task 1 (Knowledge Brain - Python) ===" -ForegroundColor Cyan
& "$Root\task1-knowledge-brain\.venv\Scripts\pytest.exe" -c "$Root\task1-knowledge-brain\pytest.ini" "$Root\task1-knowledge-brain\tests" -v

Write-Host "`n=== Task 2 (Inbox Agent - TypeScript) ===" -ForegroundColor Cyan
npm --prefix "$Root\task2-inbox-agent" run typecheck
npm --prefix "$Root\task2-inbox-agent" test

Write-Host "`n=== Task 3 (Meeting to Scope - Python) ===" -ForegroundColor Cyan
& "$Root\task3-meeting-to-scope\.venv\Scripts\pytest.exe" -c "$Root\task3-meeting-to-scope\pytest.ini" "$Root\task3-meeting-to-scope\tests" -v

Write-Host "`nAll test suites passed!" -ForegroundColor Green
