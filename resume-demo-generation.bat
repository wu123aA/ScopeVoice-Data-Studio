@echo off
setlocal
pushd "%~dp0" || exit /b 1
".venv\Scripts\python.exe" -I -B -X utf8 "scripts\pause_demo_queue.py" resume
if "%~1"=="" pause
popd
