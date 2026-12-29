@echo off
setlocal
pushd "%~dp0" || exit /b 1
".venv-acme\Scripts\python.exe" -I -B -X utf8 "scripts\trust_manager.py" rollback
set "RESULT=%ERRORLEVEL%"
pause
popd
exit /b %RESULT%
