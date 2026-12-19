@echo off
rem Disable autostart.
setlocal
set "HERE=%~dp0"
call "%HERE%_py.bat"

if not defined PY goto manual
"%PY%" "%HERE%tools\startup.py" remove
pause
exit /b 0

:manual
set "DST=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\TaskbarZones.vbs"
if exist "%DST%" del /f /q "%DST%"
echo [TaskbarZones] Autostart entry removed (if it existed).
pause
exit /b 0
