@echo off
setlocal
pushd "%~dp0" || exit /b 1
".venv\Scripts\python.exe" -I -B -X utf8 "tests\browser_trust.py"
set "RESULT=%ERRORLEVEL%"
if "%~1"=="" pause
popd
exit /b %RESULT%
