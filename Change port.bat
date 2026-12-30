@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python is missing. Install it from https://www.python.org/downloads/
  echo Then start this file again.
  pause
  exit /b 1
)
echo Checking Python. The first time, this can take a few minutes.
py -3 -c "import sys, importlib.util as u; sys.exit(u.find_spec('serial') is None)"
if errorlevel 1 py -3 -m pip install --user pyserial
py -3 rotor.py --choose-port
pause
