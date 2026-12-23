@echo off
cd /d "%~dp0"
title Stock Manager LAN - do not close this window
set PY=
where py >nul 2>nul
if not errorlevel 1 set PY=py -3
if "%PY%"=="" (
  where python >nul 2>nul
  if not errorlevel 1 set PY=python
)
if "%PY%"=="" goto nopy
echo Other devices on the same network can open the address shown in the program (Live scan page).
echo If the phone cannot connect, allow Python in the Windows firewall (Private network).
%PY% --version
%PY% app.py --host 0.0.0.0
echo.
echo ---- Program ended. If an error is shown above, send it to z2ro@r2view.com ----
pause
exit /b
:nopy
echo.
echo Python is not installed.
echo Install Python 3.9 or later from https://www.python.org/downloads/
echo Check "Add python.exe to PATH" on the first install screen, then run this again.
echo.
pause
