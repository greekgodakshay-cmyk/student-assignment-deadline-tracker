@echo off
setlocal EnableExtensions

title Start Student Assignment Tracker

rem Resolve project directory (handles spaces in path; strips trailing backslash)
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"

set "PYTHON_EXE=%APP_DIR%\.venv\Scripts\python.exe"
set "APP_SCRIPT=%APP_DIR%\app.py"
set "APP_URL=http://127.0.0.1:5000"
set "HEALTH_URL=http://127.0.0.1:5000/login"
set "SAT_APP_DIR=%APP_DIR%"
set "SAT_APP_URL=%APP_URL%"
set "SAT_HEALTH_URL=%HEALTH_URL%"

if not exist "%PYTHON_EXE%" (
    echo [ERROR] Python virtual environment not found at:
    echo         "%PYTHON_EXE%"
    echo Please create .venv and install requirements.txt first.
    exit /b 1
)

if not exist "%APP_SCRIPT%" (
    echo [ERROR] app.py not found in:
    echo         "%APP_DIR%"
    exit /b 1
)

echo Checking for existing Student Assignment Tracker server...

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ErrorActionPreference = 'SilentlyContinue';" ^
    "$root = $env:SAT_APP_DIR.TrimEnd('\');" ^
    "$venvPy = Join-Path $root '.venv\Scripts\python.exe';" ^
    "$procs = Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'python.exe','pythonw.exe' };" ^
    "$roots = @($procs | Where-Object { $_.CommandLine -match '(?i)(?:^|\s|\x22|\x27|\\)app\.py(?:\x22|\x27|\s|$)' -and ( ($_.ExecutablePath -and $_.ExecutablePath -ieq $venvPy) -or ($_.CommandLine -and $_.CommandLine.ToLower().Contains($root.ToLower())) ) });" ^
    "$listener = Get-NetTCPConnection -LocalPort 5000 -State Listen | Select-Object -First 1;" ^
    "if ($roots.Count -gt 0) { Write-Host ('[INFO] Already running (PID: ' + (($roots | ForEach-Object { $_.ProcessId }) -join ', ') + ').'); exit 10 }" ^
    "if ($listener) {" ^
    "  $owner = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $listener.OwningProcess);" ^
    "  $oname = if ($owner) { $owner.Name } else { 'unknown' };" ^
    "  Write-Host ('[ERROR] Port 5000 is already used by another process: ' + $oname + ' (PID ' + $listener.OwningProcess + ').');" ^
    "  exit 20" ^
    "}" ^
    "exit 0"

set "CHECK_CODE=%ERRORLEVEL%"

if "%CHECK_CODE%"=="10" (
    echo Opening %APP_URL% without starting a duplicate instance...
    start "" "%APP_URL%"
    exit /b 0
)

if "%CHECK_CODE%"=="20" (
    echo Stop the other process using port 5000 and try again.
    exit /b 1
)

echo Starting Flask server in a visible console window...
start "Student Assignment Tracker Server" /D "%APP_DIR%" cmd /S /k "title Student Assignment Tracker Server & echo ================================================== & echo   Student Assignment Tracker - Local Flask Server & echo   URL: %APP_URL% & echo   Press Ctrl+C or run STOP.bat to stop the server. & echo ================================================== & echo. & "%PYTHON_EXE%" app.py"

echo Waiting for server to become ready at %APP_URL% ...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ErrorActionPreference = 'SilentlyContinue';" ^
    "$url = $env:SAT_HEALTH_URL;" ^
    "$root = $env:SAT_APP_DIR.TrimEnd('\');" ^
    "$venvPy = Join-Path $root '.venv\Scripts\python.exe';" ^
    "$deadline = (Get-Date).AddSeconds(30);" ^
    "while ((Get-Date) -lt $deadline) {" ^
    "  try {" ^
    "    $resp = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2 -MaximumRedirection 0;" ^
    "    if ($resp.StatusCode -in 200,301,302) { Write-Host '[OK] Server is ready.'; exit 0 }" ^
    "  } catch {" ^
    "    if ($_.Exception.Response -and ($_.Exception.Response.StatusCode.value__ -in 200,301,302)) { Write-Host '[OK] Server is ready.'; exit 0 }" ^
    "  }" ^
    "  Start-Sleep -Milliseconds 500;" ^
    "}" ^
    "Write-Host ('[ERROR] Timed out waiting for server at ' + $url);" ^
    "Write-Host 'Check the Student Assignment Tracker Server console window for error details.';" ^
    "exit 1"

if errorlevel 1 (
    exit /b 1
)

echo Opening %APP_URL% in your default browser...
start "" "%APP_URL%"
echo Done. Keep the "Student Assignment Tracker Server" window open while using the app.
exit /b 0
