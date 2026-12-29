@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo [ScopeVoice] Missing .venv\Scripts\python.exe. See WINDOWS.md.
    if "%~1"=="" pause
    popd
    exit /b 1
)
".venv\Scripts\python.exe" -I -B -X utf8 "scripts\studio.py" check -Lan %*
set "SV_RESULT=%ERRORLEVEL%"
if not "%SV_RESULT%"=="0" goto done
".venv\Scripts\python.exe" -I -B -X utf8 scripts\verify_lan.py
set "SV_RESULT=%ERRORLEVEL%"
if not "%SV_RESULT%"=="0" goto done
powershell.exe -NoProfile -NonInteractive -File "scripts\network-check.ps1"
set "SV_RESULT=%ERRORLEVEL%"
:done
if "%~1"=="" pause
popd
exit /b %SV_RESULT%
