@echo off
rem ELLA - one click on Windows.
rem First run creates the python env and installs the HUD deps; every run after
rem this just starts the stack and opens the browser.
setlocal
cd /d "%~dp0"

where node >nul 2>nul
if errorlevel 1 (
  echo [ella] Node.js is not installed. Get it from https://nodejs.org ^(LTS^).
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [ella] creating the python environment...
  call :make_venv
  if errorlevel 1 (
    echo [ella] Python 3.11+ was not found.
    echo [ella] Install it from https://python.org ^(tick "Add python.exe to PATH"^) and run this file again.
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r server\requirements.txt
  if errorlevel 1 (
    echo [ella] dependency install failed - see the output above.
    pause
    exit /b 1
  )
)

rem Check for tsc itself, not just the node_modules folder: an interrupted or
rem mis-placed first run can leave a partial install that skips this step but cannot build.
if not exist "web\node_modules\.bin\tsc.cmd" (
  echo [ella] installing the HUD deps...
  call npm --prefix web install
  if errorlevel 1 (
    echo [ella] npm install failed.
    pause
    exit /b 1
  )
)

echo [ella] building the HUD...
call npm run build
if errorlevel 1 (
  echo [ella] HUD build failed - see the output above.
  pause
  exit /b 1
)

echo [ella] starting on http://127.0.0.1:3000
start "" http://127.0.0.1:3000
call npm start
exit /b %errorlevel%

:make_venv
rem The "py" launcher can exist with no runtime behind it (or point at the Store
rem stub), so every candidate is checked for a real 3.11+ interpreter first.
rem py -3.11 aborts with "No suitable Python runtime found" when 3.11 is missing;
rem the plain "python" command covers Store and PATH installs.
for %%C in ("py -3.13" "py -3.12" "py -3.11" "py -3" "python" "python3") do (
  %%~C -c "import sys;raise SystemExit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul
  if not errorlevel 1 (
    echo [ella] using %%~C
    %%~C -m venv "%~dp0.venv" >nul 2>nul
    if not errorlevel 1 exit /b 0
  )
)
exit /b 1
