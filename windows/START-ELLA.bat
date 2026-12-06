@echo off
setlocal
cd /d "%~dp0"
title ELLA Local Server (http://localhost:3000)

:: Check if dependencies are installed
if not exist "node_modules" (
  echo First-time setup needed. Running INSTALL.bat...
  call "%~dp0INSTALL.bat"
  exit /b %errorlevel%
)

:: Check if ELLA is already running on port 3000
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 http://127.0.0.1:3000/healthz; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"
if %errorlevel%==0 (
  echo ELLA is already running at http://localhost:3000
  start "" "http://localhost:3000"
  exit /b 0
)

if exist "web\dist\index.html" (
  set "NODE_ENV=production"
)

echo Starting ELLA on http://localhost:3000 ...
echo (Keep this window open while using ELLA; close it to stop the server.)
echo.

:: Open browser once /healthz responds
start "" /b powershell -NoProfile -Command "for ($i=0; $i -lt 30; $i++) { try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 http://127.0.0.1:3000/healthz; if ($r.StatusCode -eq 200) { Start-Process 'http://localhost:3000'; break } } catch {}; Start-Sleep -Milliseconds 400 }"

call .\node_modules\.bin\tsx.cmd server.ts
if errorlevel 1 (
  echo.
  echo Server stopped or failed to start.
  pause
)
