@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PHONEFLOW_CAST_ONLY=1"
".venv\Scripts\python.exe" -B tools\cast_install.py
if errorlevel 1 pause
endlocal
