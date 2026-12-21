@echo off
setlocal
cd /d "%~dp0" || exit /b 1
py -3 setup_web.py
set "result=%errorlevel%"
pause
exit /b %result%
