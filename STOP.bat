@echo off
setlocal EnableExtensions

title Stop Student Assignment Tracker

rem Resolve project directory (handles spaces in path; strips trailing backslash)
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "SAT_APP_DIR=%APP_DIR%"

echo Stopping Student Assignment Tracker server...

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ErrorActionPreference = 'SilentlyContinue';" ^
    "$root = $env:SAT_APP_DIR.TrimEnd('\');" ^
    "$venvPy = Join-Path $root '.venv\Scripts\python.exe';" ^
    "$procs = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'python.exe','pythonw.exe' });" ^
    "$roots = @($procs | Where-Object { $_.CommandLine -match '(?i)(?:^|\s|\x22|\x27|\\)app\.py(?:\x22|\x27|\s|$)' -and ( ($_.ExecutablePath -and $_.ExecutablePath -ieq $venvPy) -or ($_.CommandLine -and $_.CommandLine.ToLower().Contains($root.ToLower())) ) });" ^
    "if ($roots.Count -eq 0) {" ^
    "  $listener = Get-NetTCPConnection -LocalPort 5000 -State Listen | Select-Object -First 1;" ^
    "  if ($listener) {" ^
    "    $owner = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $listener.OwningProcess);" ^
    "    $oname = if ($owner) { $owner.Name } else { 'unknown' };" ^
    "    Write-Host ('[INFO] No Student Assignment Tracker server found. (Port 5000 is used by unrelated process: ' + $oname + ' PID ' + $listener.OwningProcess + ', left untouched.)');" ^
    "  } else {" ^
    "    Write-Host '[INFO] Student Assignment Tracker server is not running.';" ^
    "  }" ^
    "  exit 0" ^
    "}" ^
    "$toStop = New-Object System.Collections.Generic.List[int];" ^
    "$queue = New-Object System.Collections.Generic.Queue[int];" ^
    "foreach ($r in $roots) { $queue.Enqueue([int]$r.ProcessId) }" ^
    "while ($queue.Count -gt 0) {" ^
    "  $cur = $queue.Dequeue();" ^
    "  if (-not $toStop.Contains($cur)) {" ^
    "    $toStop.Add($cur);" ^
    "    foreach ($c in ($procs | Where-Object { [int]$_.ParentProcessId -eq $cur })) { $queue.Enqueue([int]$c.ProcessId) }" ^
    "  }" ^
    "}" ^
    "[array]::Reverse($toStop);" ^
    "foreach ($pidToKill in $toStop) {" ^
    "  Stop-Process -Id $pidToKill -Force -ErrorAction SilentlyContinue;" ^
    "  Write-Host ('[OK] Stopped server process PID ' + $pidToKill);" ^
    "}" ^
    "$deadline = (Get-Date).AddSeconds(5);" ^
    "while ((Get-Date) -lt $deadline) {" ^
    "  $still = Get-NetTCPConnection -LocalPort 5000 -State Listen | Where-Object { $toStop -contains [int]$_.OwningProcess };" ^
    "  if (-not $still) { break }" ^
    "  Start-Sleep -Milliseconds 200;" ^
    "}" ^
    "$remaining = Get-NetTCPConnection -LocalPort 5000 -State Listen | Where-Object { $toStop -contains [int]$_.OwningProcess };" ^
    "if ($remaining) {" ^
    "  Write-Host '[WARN] Port 5000 is still occupied after stopping.';" ^
    "  exit 1" ^
    "}" ^
    "Write-Host '[OK] Student Assignment Tracker server stopped cleanly.';" ^
    "exit 0"

set "STOP_CODE=%ERRORLEVEL%"
echo.
if /I not "%~1"=="--no-wait" timeout /t 3 >nul 2>&1
exit /b %STOP_CODE%
