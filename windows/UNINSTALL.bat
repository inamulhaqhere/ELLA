@echo off
setlocal
cd /d "%~dp0"
title ELLA Assistant - Uninstall

echo Removing ELLA Desktop shortcut...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$desk = [Environment]::GetFolderPath('Desktop'); $p = Join-Path $desk 'ELLA Assistant.lnk'; if (Test-Path $p) { Remove-Item $p -Force; Write-Host 'Removed Desktop shortcut.' }"

set /p CLEAN="Remove installed node_modules and web\dist too? [y/N]: "
if /i "%CLEAN%"=="y" (
  if exist "node_modules" rmdir /s /q "node_modules"
  if exist "web\dist" rmdir /s /q "web\dist"
  echo Cleaned build and packages. Your saved keys in var\ were kept safe.
)

echo Done.
pause
