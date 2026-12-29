@echo off
setlocal
pushd "%~dp0" || exit /b 1
".venv\Scripts\python.exe" -I -B -X utf8 "scripts\activate_lan_v053.py" %*
set "SV_RESULT=%ERRORLEVEL%"
if "%~1"=="" pause
popd
exit /b %SV_RESULT%
