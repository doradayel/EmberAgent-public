@echo off
setlocal
pushd "%~dp0"
uv run --locked python -m ember demo
set "status=%errorlevel%"
popd
if not "%status%"=="0" pause
exit /b %status%
