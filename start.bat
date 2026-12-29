@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo [ScopeVoice] Missing .venv\Scripts\python.exe. See WINDOWS.md.
    if "%~1"=="" pause
    popd
    exit /b 1
)
".venv\Scripts\python.exe" -I -B -X utf8 "scripts\studio.py" start %*
set "SV_RESULT=%ERRORLEVEL%"
if "%~1"=="" if not "%SV_RESULT%"=="0" pause
popd
exit /b %SV_RESULT%
