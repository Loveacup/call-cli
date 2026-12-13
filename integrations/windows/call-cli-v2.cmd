@echo off
setlocal
where node >nul 2>&1
if errorlevel 1 (
  echo call-cli v2 requires node on PATH >&2
  exit /b 127
)
set "MAIN=%USERPROFILE%\.local\share\call-cli-v2\dist\src\cli.js"
if not exist "%MAIN%" (
  echo call-cli v2 installation is unavailable: %MAIN% >&2
  exit /b 127
)
node "%MAIN%" %*
exit /b %ERRORLEVEL%
