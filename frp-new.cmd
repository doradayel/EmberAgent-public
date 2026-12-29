@echo off
setlocal
pushd "%~dp0" || exit /b 1
uv run --locked python -m tools.frp_kit new %*
set "status=%errorlevel%"
popd
if "%~1"=="" pause
exit /b %status%
