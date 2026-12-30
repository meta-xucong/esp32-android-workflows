@echo off
setlocal
cd /d "%~dp0"
set "PHONEFLOW_CAST_ONLY=1"
set "PYTHONUTF8=1"
if "%~1"=="" (
  ".venv\Scripts\python.exe" -B -m phoneflow cast setup
  pause
) else (
  ".venv\Scripts\python.exe" -B -m phoneflow %*
)
endlocal
