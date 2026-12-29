@echo off
setlocal
pushd "%~dp0"
pwsh -NoProfile -File tools\campus.ps1 -SetPassword
set "status=%errorlevel%"
popd
pause
exit /b %status%
