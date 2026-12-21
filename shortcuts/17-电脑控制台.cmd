@echo off
setlocal
pushd "%~dp0.." || exit /b 1
set "py=.venv\Scripts\python.exe"
if not exist "%py%" set "py=python"
if not exist "console\dist\client\index.html" (
  call npm.cmd --prefix console ci --prefer-offline --no-audit --no-fund || goto error
  call npm.cmd --prefix console run build || goto error
)
"%py%" -m phoneflow.console --open %*
if errorlevel 1 goto error
popd
exit /b 0
:error
echo PhoneFlow failed to start. Check Python, Node.js and the messages above.
if not defined PHONEFLOW_NO_WAIT pause
popd
exit /b 1
