@echo off
rem Enable autostart: writes a .vbs into the user Startup folder.
setlocal
set "HERE=%~dp0"
call "%HERE%_py.bat"

if not defined PY goto nopython
"%PY%" "%HERE%tools\startup.py" install
pause
exit /b 0

:nopython
echo [TaskbarZones] Python not found. Run setup_env.bat first.
pause
exit /b 1
