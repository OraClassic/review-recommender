@echo off
cd /d "%~dp0"
title Review Scout Web UI

set "PYEXE="
py -3 --version >nul 2>&1
if %errorlevel%==0 set "PYEXE=py -3"

if not defined PYEXE (
  python --version >nul 2>&1
  if %errorlevel%==0 set "PYEXE=python"
)

if not defined PYEXE (
  echo [ERROR] Python 3 is not installed or PATH is not configured.
  echo         Install with: winget install Python.Python.3.12
  echo         Or download: https://www.python.org/downloads/ ^(check "Add python.exe to PATH"^)
  echo.
  pause
  exit /b 1
)

echo Starting Review Scout Web UI...
echo URL: http://127.0.0.1:8765 ^(Press Ctrl+C to stop^)
echo.
%PYEXE% web_ui.py %*

if errorlevel 1 (
  echo.
  echo Server exited unexpectedly. Check the message above.
  pause
)
