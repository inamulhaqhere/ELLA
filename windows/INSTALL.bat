@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
title ELLA Assistant - Windows Local Installer

echo.
echo  ============================================================
echo    ELLA Voice ^& HUD Assistant - Windows Local Setup
echo  ============================================================
echo.

:: 1. Check Node.js
where node >nul 2>&1
if errorlevel 1 (
  echo [1/5] Node.js not found. Installing Node.js LTS via winget...
  where winget >nul 2>&1
  if errorlevel 1 (
    echo ERROR: Node.js is required and winget is unavailable.
    echo Please install Node.js 22 LTS from https://nodejs.org/ and run INSTALL.bat again.
    pause
    exit /b 1
  )
  winget install -e --id OpenJS.NodeJS.LTS --accept-source-agreements --accept-package-agreements
  echo.
  echo Node.js installed! Please close this window and double-click INSTALL.bat again
  echo so Windows reloads your updated PATH.
  pause
  exit /b 0
)

for /f "tokens=1 delims=v." %%a in ('node -v') do set "NODE_MAJOR=%%a"
for /f "tokens=1 delims=." %%a in ("%NODE_MAJOR:v=%") do set "NODE_NUM=%%a"
if !NODE_NUM! LSS 20 (
  echo WARNING: Node.js v!NODE_NUM! detected. Node.js 20+ or 22 LTS is recommended.
)
echo [1/5] Node.js detected: & node -v

:: 2. Install dependencies
echo.
echo [2/5] Installing packages (npm install)...
call npm install --no-audit --no-fund
if errorlevel 1 (
  echo ERROR: npm install failed. Check your internet connection and retry.
  pause
  exit /b 1
)

:: 3. Build web HUD
echo.
echo [3/5] Building HUD frontend (npm run build)...
call npm run build
if errorlevel 1 (
  echo ERROR: Build failed.
  pause
  exit /b 1
)

:: 4. Prepare local environment & var folder
echo.
echo [4/5] Preparing local config...
if not exist "var" mkdir "var"
if not exist ".env" if exist ".env.example" copy /y ".env.example" ".env" >nul

:: 5. Create Desktop shortcut
echo.
echo [5/5] Creating Desktop shortcut (ELLA Assistant)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $sc = $ws.CreateShortcut((Join-Path $desk 'ELLA Assistant.lnk')); $sc.TargetPath = (Join-Path '%~dp0' 'START-ELLA.bat'); $sc.WorkingDirectory = '%~dp0'; $sc.Description = 'Launch ELLA Voice & HUD Assistant locally'; $sc.Save()" >nul 2>&1

echo.
echo  ============================================================
echo    Install Complete!
echo    - Desktop shortcut created: ELLA Assistant
echo    - Local URL: http://localhost:3000
echo    - Add your Gemini / ElevenLabs keys inside SYSTEMS ^> KEYS
echo  ============================================================
echo.
echo Launching ELLA now...
call "%~dp0START-ELLA.bat"
