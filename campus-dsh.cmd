@echo off
setlocal
pushd "%~dp0"
pwsh -NoProfile -File tools\campus.ps1 -Dsh
set "status=%errorlevel%"
popd
if not "%status%"=="0" pause
exit /b %status%
