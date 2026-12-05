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
  where py >nul 2>nul
  if errorlevel 1 (
    python -m venv .venv
  ) else (
    py -3.11 -m venv .venv
  )
  if errorlevel 1 (
    echo [ella] python 3.11+ is required. Install it from https://python.org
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

if not exist "web\node_modules" (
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
