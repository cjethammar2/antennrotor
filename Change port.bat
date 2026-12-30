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
py -3 -c "import serial" >nul 2>nul
if errorlevel 1 py -3 -m pip install --user pyserial
py -3 rotor.py --choose-port
pause
