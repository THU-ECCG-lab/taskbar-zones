@echo off
rem TaskbarZones launcher (no console window).
rem pythonw.exe is a GUI subsystem binary, so it returns immediately by itself.
setlocal
set "HERE=%~dp0"
call "%HERE%_py.bat"

if not defined PYW goto nopython
start "" /b "%PYW%" "%HERE%run.py"
exit /b 0

:nopython
echo [TaskbarZones] pythonw.exe not found.
echo Run setup_env.bat first, or set TASKBARZONES_PYTHON.
pause
exit /b 1
