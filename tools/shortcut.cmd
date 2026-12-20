@echo off
setlocal
pushd "%~dp0.." || exit /b 1
".venv\Scripts\python.exe" -m phoneflow.shortcut %*
set "result=%ERRORLEVEL%"
popd
if not defined PHONEFLOW_NO_WAIT timeout /t 12 >nul
exit /b %result%
