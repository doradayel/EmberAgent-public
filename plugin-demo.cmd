@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
uv run --locked python -m tools.plugin_demo
set "status=%errorlevel%"
popd
if not "%status%"=="0" pause
exit /b %status%
