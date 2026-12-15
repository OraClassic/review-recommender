@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 체험단 스카우트 웹 UI

set "PYEXE="
where py >nul 2>&1
if %errorlevel%==0 set "PYEXE=py -3"
if not defined PYEXE (
  where python >nul 2>&1
  if not errorlevel 1 set "PYEXE=python"
)
if not defined PYEXE (
  where python3 >nul 2>&1
  if not errorlevel 1 set "PYEXE=python3"
)

if not defined PYEXE (
  echo [오류] Python 3 이 설치되어 있지 않습니다.
  echo        https://www.python.org/downloads/ 에서 설치하고 "Add Python to PATH" 를 체크하세요.
  echo.
  pause
  exit /b 1
)

echo 체험단 스카우트 웹 UI 를 시작합니다. 잠시 뒤 브라우저가 자동으로 열립니다.
echo 주소: http://127.0.0.1:8765   (창을 닫거나 Ctrl+C 를 누르면 서버가 꺼집니다)
echo.
%PYEXE% web_ui.py %*

if errorlevel 1 (
  echo.
  echo 서버가 비정상 종료되었습니다. 위 메시지를 확인하세요.
  pause
)
