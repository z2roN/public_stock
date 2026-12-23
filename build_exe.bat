@echo off
cd /d "%~dp0"
set PY=
where py >nul 2>nul
if not errorlevel 1 set PY=py -3
if "%PY%"=="" (
  where python >nul 2>nul
  if not errorlevel 1 set PY=python
)
if "%PY%"=="" goto nopy
%PY% -m pip install pyinstaller
%PY% -m PyInstaller --noconfirm --onefile --noconsole --name StockGeneric --add-data "static;static" app.py
echo.
echo Done: dist\StockGeneric.exe  (copy only this file. Data is saved in the data folder next to the exe)
pause
exit /b
:nopy
echo Python is not installed. Install Python 3.9+ first.
pause
