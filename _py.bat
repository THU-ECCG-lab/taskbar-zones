@echo off
rem Locate a Python interpreter and set PY (console) / PYW (GUI, no console).
rem Order: local venv, TASKBARZONES_PYTHON, then PATH.
set "PY="
set "PYW="

if exist "%~dp0venv\Scripts\python.exe" set "PY=%~dp0venv\Scripts\python.exe"
if exist "%~dp0venv\Scripts\pythonw.exe" set "PYW=%~dp0venv\Scripts\pythonw.exe"
if defined PY goto :done

if defined TASKBARZONES_PYTHON if exist "%TASKBARZONES_PYTHON%" set "PY=%TASKBARZONES_PYTHON%"
if defined PY if not defined PYW set "PYW=%PY%"
if defined PY goto :done

for %%P in (python.exe) do set "PY=%%~$PATH:P"
if defined PY for %%P in (pythonw.exe) do set "PYW=%%~$PATH:P"
if not defined PYW if defined PY set "PYW=%PY%"

:done
exit /b 0
