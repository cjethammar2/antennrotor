@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python saknas. Installera det fran https://www.python.org/downloads/
  echo Starta sedan den har filen igen.
  pause
  exit /b 1
)
py -3 -c "import serial" >nul 2>nul
if errorlevel 1 py -3 -m pip install --user pyserial
py -3 rotor.py --valj-port
pause
