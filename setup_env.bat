@echo off
rem Create a local venv and install PySide6.
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 goto nopython

echo Creating venv ...
python -m venv venv
if errorlevel 1 goto fail

echo Installing PySide6 ...
venv\Scripts\python.exe -m pip install --upgrade pip
venv\Scripts\python.exe -m pip install PySide6-Essentials
if errorlevel 1 goto fail

echo Done. Double-click run.bat to start.
pause
exit /b 0

:nopython
echo [TaskbarZones] Python 3.10+ not found in PATH.
pause
exit /b 1

:fail
echo [TaskbarZones] Install failed. Check network or Python.
pause
exit /b 1
